"""Журнал владения запуском ВМ и восстановление после аварийного завершения."""

from __future__ import annotations

import contextlib
import json
import os
import re
import shutil
import tempfile
from pathlib import Path

from polmon.backends.namespace.journal import LabOwner, boot_id
from polmon.backends.namespace.runner import CommandRunner
from polmon_l1_vm.host import alive, terminate
from polmon_l1_vm.images import VMError
from polmon_l1_vm.lab import _stop_members, file_identity, release, validate_release

STATE_NAME = "state.json"
STATE_VERSION = 2
SOCKET_PREFIX = "pmvm-"
OWNED_FILE = re.compile(
    r"[a-z][a-z0-9-]{0,31}(\.qcow2|-seed\.iso|-qemu\.log|-peer\.log|-go|-ready)"
)


def write_state(directory: Path, state: dict, *, initial: bool = False) -> None:
    """Атомарно записывает журнал: частично записанный файл не должен подменять прежний."""
    path = directory / STATE_NAME
    fd, name = tempfile.mkstemp(dir=directory, prefix=f".{STATE_NAME}-")
    temporary = Path(name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump({"version": STATE_VERSION, **state}, stream)
            stream.flush()
            os.fsync(stream.fileno())
        if initial:
            # Публикуем готовый журнал, не перезаписывая запись другого владельца.
            os.link(temporary, path)
        else:
            os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def read_state(directory: Path) -> dict | None:
    path = directory / STATE_NAME
    if path.is_symlink() or not path.is_file():
        return None
    if path.stat().st_size > 65_536:
        raise VMError("vm.state_invalid")
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as error:
        raise VMError("vm.state_invalid") from error
    if not isinstance(state, dict) or state.get("version") != STATE_VERSION:
        raise VMError("vm.state_invalid")
    return state


def _owned_files(directory: Path, state: dict) -> list[Path]:
    """Только файлы в каталоге запуска с ожидаемыми именами: журнал не даёт права удалять чужое."""
    found = []
    for name in state.get("files", []):
        path = directory / str(name)
        if OWNED_FILE.fullmatch(str(name)) and path.parent == directory:
            found.append(path)
    return found


def _socket_dir(state: dict) -> Path | None:
    value = state.get("socket_dir")
    if not value:
        return None
    path = Path(value)
    if (
        path.parent.resolve() != Path(tempfile.gettempdir()).resolve()
        or not path.name.startswith(SOCKET_PREFIX)
        or path.is_symlink()
        or not state.get("socket_identity")
        or (path.exists() and file_identity(path) != state["socket_identity"])
    ):
        raise VMError("vm.state_invalid")
    return path


def inspect_run(directory: Path) -> dict:
    """Описывает записанное владение и то, что из него ещё живо; ничего не меняет."""
    state = read_state(directory.resolve())
    if state is None:
        return {"state": "absent", "processes": {}, "files": []}
    return {
        "state": "present",
        "mode": state.get("mode"),
        "processes": {
            node: {"pid": identity[0], "alive": alive(identity)}
            for node, identity in state.get("processes", {}).items()
        },
        "holder_alive": bool(state.get("holder") and alive(state["holder"])),
        "files": [str(path.name) for path in _owned_files(directory.resolve(), state)],
    }


def _child_namespaces(state: dict) -> list[list[int]]:
    """Validate every nested namespace before any cleanup operation is allowed."""
    entries = state.get("child_namespaces", [])
    if not isinstance(entries, list):
        raise VMError("vm.state_invalid")
    namespaces = []
    host = file_identity(Path("/proc/self/ns/net"))
    for entry in entries:
        if not isinstance(entry, dict):
            raise VMError("vm.state_invalid")
        holder, namespace = entry.get("holder"), entry.get("namespace_identity")
        if (
            not isinstance(holder, list) or len(holder) != 2
            or holder not in state.get("processes", {}).values()
            or not isinstance(namespace, list) or len(namespace) != 2
            or not all(isinstance(value, int) and value > 0 for value in namespace)
            or namespace == host
        ):
            raise VMError("vm.state_invalid")
        if alive(holder) and file_identity(Path(f"/proc/{holder[0]}/ns/net")) != namespace:
            raise VMError("vm.state_invalid")
        namespaces.append(namespace)
    return namespaces


def recover(directory: Path, runner: CommandRunner | None = None) -> dict:
    """Останавливает записанные процессы, снимает пространство, удаляет файлы запуска."""
    directory = directory.resolve()
    runner = runner or CommandRunner()
    state = read_state(directory)
    if state is None:
        return {"recovered": False, "processes": [], "released": [], "files": []}
    # Old/ambiguous journals are never authority to reclaim live resources.
    raw_owner = state.get("owner", {})
    try:
        owner = LabOwner(**raw_owner)
    except (TypeError, ValueError) as error:
        raise VMError("vm.state_invalid") from error
    if owner.pid <= 0 or owner.start_ticks is None or owner.boot_id != boot_id():
        raise VMError("vm.state_invalid")
    if owner.alive(current_boot=boot_id()):
        raise VMError("vm.lab_exists")
    socket_dir = _socket_dir(state)
    validate_release(state)
    children = _child_namespaces(state)
    stopped = [
        node
        for node, identity in state.get("processes", {}).items()
        if terminate(identity, grace=3)
    ]
    if any(alive(identity) for identity in state.get("processes", {}).values()):
        raise VMError("vm.cleanup_failed")
    for namespace in children:
        _stop_members(namespace)
    released = release(state, runner)
    removed = []
    for path in _owned_files(directory, state):
        if path.exists() or path.is_symlink():
            path.unlink()
            removed.append(path.name)
    if socket_dir is not None and socket_dir.is_dir():
        shutil.rmtree(socket_dir)
    for name in state.get("pidfiles", []):
        if re.fullmatch(r"[a-z][a-z0-9-]{0,31}\.pid", str(name)):
            (directory / name).unlink(missing_ok=True)
    with contextlib.suppress(FileNotFoundError):
        (directory / STATE_NAME).unlink()
    return {"recovered": True, "processes": stopped, "released": released, "files": removed}
