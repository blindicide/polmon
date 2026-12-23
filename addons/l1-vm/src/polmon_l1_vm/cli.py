"""Командная строка дополнения: планирование, проверка образа, запуск гостей, восстановление."""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import http.client
import ipaddress
import json
import os
import re
import select
import signal
import sys
import time
from pathlib import Path
from threading import Event, Thread

from polmon.topology import load_topology
from polmon.topology.models import NodeClass, Topology
from polmon.version import __version__
from polmon_l1_vm.backend import VMBackend, VMLimits, readiness
from polmon_l1_vm.host import alive
from polmon_l1_vm.images import ImageManifest, VMError, acquire_image, verify_image
from polmon_l1_vm.lab import MODES
from polmon_l1_vm.recovery import inspect_run, recover

MAX_HOLD_SECONDS = 600


@contextlib.contextmanager
def _parent_guard(pid: int | None, start: str | None):
    """An API backend killed without shutdown must not orphan its VM command."""
    if pid is None and start is None:
        yield
        return
    if pid is None or pid <= 0 or start is None or not start.isdigit():
        raise VMError("vm.state_invalid")
    stopped = Event()

    def watch() -> None:
        while not stopped.is_set():
            if not alive((pid, start)):
                # The dead supervisor may also have closed our stderr pipe.
                with contextlib.suppress(OSError):
                    print(
                        json.dumps({"error_code": "vm.parent_exited"}),
                        file=sys.stderr, flush=True,
                    )
                os.kill(os.getpid(), signal.SIGTERM)
                return
            stopped.wait(0.25)

    watcher = Thread(target=watch, name="polmon-vm-parent", daemon=True)
    watcher.start()
    try:
        yield
    finally:
        stopped.set()
        watcher.join(timeout=1)


def _manifest(path: Path) -> ImageManifest:
    if path.stat().st_size > 16384:
        raise VMError("vm.manifest_size")
    return ImageManifest.model_validate_json(path.read_text(encoding="utf-8"))


def _backend(args: argparse.Namespace, topology: Topology) -> VMBackend:
    backend, extra = VMBackend, {}
    explicit = [node.id for node in topology.nodes if node.node_class == NodeClass.L2]
    if explicit and args.vm_node:
        raise VMError("vm.mixed_unsupported")
    selection = explicit if explicit and len(explicit) < len(topology.nodes) else args.vm_node
    if selection:
        from polmon_l1_vm.mixed import MixedBackend

        backend, extra = MixedBackend, {"vm_nodes": selection}
    study = {}
    capacity = getattr(args, "study_capacity", None)
    if capacity is not None:
        if (len(explicit) != len(topology.nodes) or len(explicit) != capacity
                or args.checkpoint or getattr(args, "hold_seconds", 0)
                or args.memory_mb != 256 or args.vcpus != 1 or args.disk_mb != 1536):
            raise VMError("vm.mixed_unsupported")
        study = {
            "max_vms": capacity, "max_vcpus": capacity,
            "max_total_memory_mb": capacity * 384, "max_total_disk_mb": capacity * 2048,
            "memory_reserve_mb": 1024, "disk_reserve_mb": 1024,
        }
    return backend(
        limits=VMLimits(
            memory_mb=args.memory_mb, vcpus=args.vcpus, disk_mb=args.disk_mb,
            checkpoint=args.checkpoint,
            display=bool(getattr(args, "hold_seconds", 0)),
            **study,
        ),
        base=args.image,
        manifest=_manifest(args.manifest),
        directory=args.directory,
        mode=getattr(args, "mode", "userns"),
        **extra,
    )


def _observe(vm: VMBackend, seconds: int) -> list[dict]:
    """At most twelve additional samples; never extend the hold by sleeping after a sample."""
    started = time.monotonic()
    deadline = started + seconds
    interval = max(5, (seconds + 11) // 12)
    history = []
    while time.monotonic() < deadline and len(history) < 12:
        time.sleep(max(0, min(interval, deadline - time.monotonic())))
        if not all(alive(identity) for identity in vm.identities.values()):
            raise VMError("vm.qemu_exited")
        history.append(vm.sample())
    return history


def _live(vm: VMBackend, seconds: int, report: dict) -> list[dict]:
    """Канал управления принадлежит родительскому процессу, а не гостям."""
    deadline = time.monotonic() + seconds
    interval = max(5, (seconds + 11) // 12)
    next_record = time.monotonic() + interval
    history = []
    stopped: list[str] = []
    sample = report["sample"]
    while True:
        remaining = max(0, deadline - time.monotonic())
        live = {"sample": sample, "stopped": stopped, "remaining": int(remaining),
                "topology": report["configuration"]["topology"]}
        print(json.dumps({"vm_live": live}), file=sys.stderr, flush=True)
        if not remaining or len(stopped) == len(vm.identities):
            break
        if select.select([sys.stdin], [], [], min(3, remaining))[0]:
            line = sys.stdin.buffer.readline(64)
            if not line:
                raise VMError("vm.parent_exited")
            node = line.decode("ascii").strip()
            if node in vm.identities and node not in stopped and not vm.limits.checkpoint:
                vm.power_off(node)
                stopped.append(node)
                report["powered_off"] = stopped
        if any(not alive(pid) for name, pid in vm.identities.items() if name not in stopped):
            raise VMError("vm.qemu_exited")
        sample = vm.sample()
        if time.monotonic() >= next_record or time.monotonic() >= deadline:
            if len(history) < 12:
                history.append(sample)
            next_record += interval
    return history


def _run(args: argparse.Namespace) -> dict:
    """Создаёт гостей, ждёт готовности, снимает измерения и всегда всё удаляет."""
    topology = load_topology(args.topology)
    vm = _backend(args, topology)
    started = time.monotonic()
    try:
        vm.create(topology)
        vm.start()
        vm.wait_ready()
        ready_seconds = round(time.monotonic() - started, 1)
        checkpoint = {}
        if args.checkpoint:
            checkpoint = {"scope": "l2_guests_only", "save_seconds": vm.checkpoint()}
        configuration = {
            "topology": topology.model_dump(mode="json", by_alias=True),
            "legacy_vm_nodes": sorted(args.vm_node),
            "mode": args.mode, "hold_seconds": args.hold_seconds,
            "limits": vm.limits.model_dump(mode="json"),
            "image_sha256": vm.manifest.sha256,
        }
        encoded = json.dumps(configuration, sort_keys=True, separators=(",", ":")).encode()
        report = {
            "polmon_version": __version__,
            "configuration": configuration,
            "configuration_sha256": hashlib.sha256(encoded).hexdigest(),
            "guest_fidelity": "l2",
            "integration_verified": False,
            "ready_seconds": ready_seconds,
            "probes": {
                node.id: [
                    vm.probe_http(str(node.interfaces[0].ipv4), service.port, node.id)
                    for service in node.services
                ]
                for node in topology.nodes
            },
            "sample": vm.sample(),
        }
        if args.hold_seconds and getattr(args, "live", False):
            report["observations"] = _live(vm, args.hold_seconds, report)
        else:
            report["observations"] = _observe(vm, args.hold_seconds)
        if args.checkpoint:
            checkpoint["restore_seconds"] = vm.checkpoint(restore=True)
            checkpoint["guest_state"] = vm.restore_evidence
            report["checkpoint"] = checkpoint
            report["restored_sample"] = vm.sample()
        report["duration_before_cleanup_seconds"] = time.monotonic() - started
        return report
    finally:
        vm.destroy()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Виртуальные машины L2 (KVM, экспериментально)")
    parser.add_argument("--version", action="version", version=f"polmon {__version__}")
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("readiness")
    library = sub.add_parser("library")
    library.add_argument("--directory", type=Path, required=True)
    sub.add_parser("bundle-check")
    helper = sub.add_parser("mixed-helper")
    helper.add_argument("arguments", nargs=argparse.REMAINDER)
    probe = sub.add_parser("probe-http")
    probe.add_argument("address")
    probe.add_argument("port", type=int, choices=range(1, 65536), metavar="PORT")
    probe.add_argument("path")
    commands = {}
    for name in ("plan", "run", "verify-image", "acquire-image", "recover", "inspect"):
        commands[name] = sub.add_parser(name)
    for name in ("plan", "run"):
        commands[name].add_argument("--topology", type=Path, required=True)
        commands[name].add_argument("--directory", type=Path, required=True)
        commands[name].add_argument("--vm-node", action="append", default=[])
        commands[name].add_argument("--memory-mb", type=int, default=256)
        commands[name].add_argument("--vcpus", type=int, default=1)
        commands[name].add_argument("--disk-mb", type=int)
        commands[name].add_argument("--checkpoint", action="store_true")
        commands[name].add_argument("--study-capacity", type=int, choices=(1, 2, 4, 8, 12))
    for name in ("plan", "run", "verify-image", "acquire-image"):
        commands[name].add_argument("--manifest", type=Path, required=True)
        commands[name].add_argument("--image", type=Path, required=True)
    commands["display"] = sub.add_parser("display")
    for name in ("recover", "inspect", "display"):
        commands[name].add_argument("--directory", type=Path, required=True)
    commands["run"].add_argument("--mode", choices=MODES, default="userns")
    commands["run"].add_argument("--parent-pid", type=int)
    commands["run"].add_argument("--parent-start")
    commands["run"].add_argument("--live", action="store_true")
    commands["run"].add_argument(
        "--hold-seconds", type=int, default=0, choices=range(MAX_HOLD_SECONDS + 1), metavar="N"
    )
    args = parser.parse_args(argv)
    # SIGTERM проходит через блоки finally: иначе остались бы гости, пространство, частичный образ.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    try:
        if args.action == "library":
            from polmon_l1_vm.library import serve

            return serve(args.directory)
        if args.action == "mixed-helper":
            from polmon_l1_vm.mixed import helper_main

            return helper_main(args.arguments)
        if args.action == "probe-http":
            address = str(ipaddress.IPv4Address(args.address))
            if not re.fullmatch(r"/[A-Za-z0-9._/-]{0,64}", args.path):
                raise VMError("vm.path_invalid")
            connection = http.client.HTTPConnection(address, args.port, timeout=3)
            try:
                connection.request("GET", args.path)
                response = connection.getresponse()
                print(
                    str(response.status) + " " + response.read(512).decode("utf-8", "replace"),
                    end="",
                )
            finally:
                connection.close()
            return 0
        if args.action == "bundle-check":
            import stat

            from polmon.api.vm import MANIFEST, bundled_image
            from polmon_l1_vm.images import digest

            image = bundled_image()
            manifest = ImageManifest.model_validate(MANIFEST)
            if image.is_symlink() or not image.is_file() or image.stat().st_mode & 0o222:
                raise VMError("vm.base_not_readonly")
            if not stat.S_ISREG(image.stat().st_mode):
                raise VMError("vm.image_missing")
            if digest(image, limit=manifest.max_file_bytes) != manifest.sha256:
                raise VMError("vm.image_checksum")
            result = {
                "version": __version__,
                "sha256": manifest.sha256,
                "image_bytes": image.stat().st_size,
                "integration_verified": False,
            }
        elif args.action == "readiness":
            result = readiness()
            print(json.dumps(result))
            return 0 if result["ready"] else 2
        elif args.action == "verify-image":
            from polmon.backends.namespace.runner import CommandRunner

            result = verify_image(args.image, _manifest(args.manifest), CommandRunner())
        elif args.action == "acquire-image":
            result = acquire_image(args.image, _manifest(args.manifest))
        elif args.action == "recover":
            result = recover(args.directory)
        elif args.action == "inspect":
            result = inspect_run(args.directory)
        elif args.action == "display":
            from polmon_l1_vm.display import inspect_displays

            result = inspect_displays(args.directory)
        elif args.action == "run":
            with _parent_guard(args.parent_pid, args.parent_start):
                result = _run(args)
        else:
            topology = load_topology(args.topology)
            result = _backend(args, topology).plan(topology)
        print(json.dumps(result, default=list))
        return 0
    except Exception as error:
        code = error.code if isinstance(error, VMError) else type(error).__name__
        print(json.dumps({"error_code": code}), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
