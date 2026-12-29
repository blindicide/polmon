"""Изолированные KVM-гости L2: жизненный цикл, ограничения, измерения."""

from __future__ import annotations

import contextlib
import ipaddress
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import asdict
from pathlib import Path

from pydantic import Field

from polmon.backends.namespace.journal import LabOwner
from polmon.backends.namespace.runner import CommandRunner, stop_process_group
from polmon.orchestration.base import BackendInspection, ExecutionBackend
from polmon.topology.models import Node, NodeClass, StrictModel, Topology
from polmon.version import __version__
from polmon_l1_vm import qmp
from polmon_l1_vm.host import admit, alive, cpu_capacity, process_start, terminate
from polmon_l1_vm.images import ImageManifest, OverlayStore, VMError, verify_image
from polmon_l1_vm.lab import MODES, Lab, file_identity
from polmon_l1_vm.recovery import SOCKET_PREFIX, STATE_NAME, write_state
from polmon_l1_vm.seed import create_seed

LOG_LIMIT_BYTES = 262_144


class VMLimits(StrictModel):
    max_vms: int = Field(default=2, ge=1, le=12)
    memory_mb: int = Field(default=256, ge=128, le=512)
    vcpus: int = Field(default=1, ge=1, le=2)
    disk_mb: int | None = Field(default=None, ge=256, le=4096)
    checkpoint: bool = False
    display: bool = False
    max_total_memory_mb: int = Field(default=768, ge=256, le=4608)
    memory_reserve_mb: int = Field(default=256, ge=256, le=4096)
    disk_reserve_mb: int = Field(default=512, ge=128, le=4096)
    max_total_disk_mb: int = Field(default=4096, ge=128, le=24576)
    boot_timeout_seconds: int = Field(default=90, ge=10, le=180)
    # Общий предел для всех гостей; ни подмены на TCG, ни переподписки.
    max_vcpus: int = Field(default=2, ge=1, le=12)


def _userns_works() -> bool:
    try:
        return (
            subprocess.run(
                ["unshare", "--user", "--map-root-user", "--net", "true"],
                capture_output=True,
                timeout=5,
            ).returncode
            == 0
        )
    except (OSError, subprocess.TimeoutExpired):
        return False


def _sudo_works() -> bool:
    try:
        return (
            subprocess.run(["sudo", "-n", "true"], capture_output=True, timeout=5).returncode == 0
        )
    except (OSError, subprocess.TimeoutExpired):
        return False


def readiness() -> dict:
    missing = []
    if platform.system() != "Linux" or platform.machine() not in ("x86_64", "amd64"):
        missing.append("vm.linux_x86_64_required")
    for name, code in [
        ("qemu-system-x86_64", "vm.qemu_missing"),
        ("qemu-img", "vm.qemu_img_missing"),
        ("genisoimage", "vm.seed_tool_missing"),
        ("ip", "vm.ip_missing"),
    ]:
        if shutil.which(name) is None:
            missing.append(code)
    if not os.access("/dev/kvm", os.R_OK | os.W_OK):
        missing.append("vm.kvm_unavailable")
    if not os.access("/dev/net/tun", os.R_OK | os.W_OK):
        missing.append("vm.tun_unavailable")
    # Режимы сети проверяются отдельно: достаточно любого одного.
    modes = {"userns": False, "netns": False}
    reasons = []
    if shutil.which("unshare") and shutil.which("nsenter"):
        modes["userns"] = _userns_works()
    if not modes["userns"]:
        reasons.append("vm.userns_unavailable")
    if shutil.which("sudo") and shutil.which("setpriv"):
        modes["netns"] = _sudo_works()
    if not modes["netns"]:
        reasons.append("vm.sudo_unavailable")
    if not any(modes.values()):
        missing.extend(reasons)
    return {
        "version": __version__,
        "backend": "l1-vm-addon",
        "ready": not missing,
        "runtime_implemented": True,
        "modes": modes,
        "missing": missing,
        "fidelity": "full Linux VM; namespace L1 remains unchanged",
        "integration_verified": False,
    }


def addon_command(*arguments: str) -> list[str]:
    """Dispatch addon helpers without depending on inherited Python environment."""
    if getattr(sys, "frozen", False):
        command = [sys.executable, "--run-vm"]
    else:
        # sudo strips PYTHONPATH in netns mode. Pass this addon's source location
        # explicitly, after Lab.wrap has dropped privileges; never preserve the
        # caller's Python environment across sudo.
        command = [
            sys.executable,
            "-c",
            "import runpy, sys; sys.path.insert(0, sys.argv.pop(1)); "
            "runpy.run_module('polmon_l1_vm.cli', run_name='__main__')",
            str(Path(__file__).resolve().parent.parent),
        ]
    return [*command, *arguments]


def http_probe_command(address: str, port: int, path: str = "/") -> list[str]:
    """Use the same probe dispatch for readiness and failure diagnostics."""
    return addon_command("probe-http", address, str(int(port)), path)


class VMBackend(ExecutionBackend):
    """Гости QEMU/KVM в отдельной лабораторной сети; владеет только созданными им ресурсами."""

    name = "l1-vm-addon"

    def __init__(
        self,
        *,
        base: Path,
        manifest: ImageManifest,
        directory: Path,
        limits: VMLimits | None = None,
        runner: CommandRunner | None = None,
        mode: str = "userns",
        peer_report: bool = False,
    ):
        self.base, self.manifest = base.resolve(), manifest
        self.directory = directory.resolve()
        if any(c in str(path) for path in (self.base, self.directory) for c in ",\n\r"):
            raise VMError("vm.path_invalid")
        if mode not in MODES:
            raise VMError("vm.mode_invalid")
        self.limits = limits or VMLimits()
        self.runner = runner or CommandRunner()
        self.mode = mode
        self.peer_report = peer_report
        self.topology: Topology | None = None
        self.lab: Lab | None = None
        self.overlays: OverlayStore | None = None
        self.seeds: list[Path] = []
        self.socket_dir: Path | None = None
        self.launchers: dict[str, subprocess.Popen[bytes]] = {}
        self.identities: dict[str, tuple[int, str]] = {}
        self.auxiliary_processes: dict[str, tuple[int, str]] = {}
        self.auxiliary_files: set[Path] = set()
        self.child_namespaces: list[dict] = []
        self.pidfiles: dict[str, Path] = {}
        self.owner = LabOwner.current()
        self.socket_identity = None
        self.phase = "new"
        self.image_info: dict = {}
        self.base_identity: tuple[int, ...] | None = None
        self.admission: dict = {}
        self.started_at: float | None = None
        self.ready = False
        self.checkpoint_saved = False
        self._witnesses: dict[str, tuple[str, int]] = {}
        self.restore_evidence: dict[str, dict] = {}

    def validate(self, topology: Topology) -> None:
        if topology.http_route:
            raise VMError("vm.mixed_unsupported")
        if topology.diagram_only:
            raise VMError("vm.diagram_only")
        if not 1 <= len(topology.nodes) <= self.limits.max_vms:
            raise VMError("vm.node_limit")
        if not 1 <= len(topology.networks) <= 4:
            raise VMError("vm.network_limit")
        # Старые документы только из L1 читаются лишь в явно выбранном дополнении.
        guest_class = (
            NodeClass.L2 if any(n.node_class == NodeClass.L2 for n in topology.nodes)
            else NodeClass.L1
        )
        for node in topology.nodes:
            if node.node_class != guest_class:
                raise VMError("vm.l1_only")
            if not 1 <= len(node.interfaces) <= 4:
                raise VMError("vm.interface_limit")
            if node.resources is not None:
                # Бюджет ВМ задаётся в VMLimits, оценки пространств имён не переосмысливаются.
                raise VMError("vm.use_addon_limits")
            if any(s.implementation != "static_http" or s.protocol != "tcp" for s in node.services):
                raise VMError("vm.service_unsupported")
            if len(node.services) > 4:
                raise VMError("vm.service_limit")
        vcpus = len(topology.nodes) * self.limits.vcpus
        if vcpus > self.limits.max_vcpus:
            raise VMError("vm.cpu_limit")
        requested = len(topology.nodes) * (self.limits.memory_mb + 64)
        if requested > self.limits.max_total_memory_mb:
            raise VMError("vm.memory_limit")
        if vcpus > cpu_capacity():
            raise VMError("vm.host_cpu_limit")
        if self.limits.disk_mb is not None:
            self._disk_budget(len(topology.nodes), self.limits.disk_mb * 1_048_576)

    def _disk_budget(self, count: int, virtual_bytes: int) -> int:
        # A saved state can retain every old block plus guest RAM and device state.
        if self.limits.checkpoint:
            virtual_bytes = 2 * virtual_bytes + (self.limits.memory_mb + 64) * 1_048_576
        if count * -(-virtual_bytes // 1_048_576) > self.limits.max_total_disk_mb:
            raise VMError("vm.disk_limit")
        return virtual_bytes

    def plan(self, topology: Topology) -> dict:
        self.validate(topology)
        return {
            "runtime_implemented": True,
            "planning_only": True,
            "topology_id": topology.id,
            "vm_nodes": [node.id for node in topology.nodes],
            "namespace_nodes": [],
            "l0_nodes": [],
            "guest_vcpus": len(topology.nodes) * self.limits.vcpus,
            "guest_disk_mb_each": self.limits.disk_mb,
            "checkpoint_requested": self.limits.checkpoint,
            "guest_memory_mb_each": self.limits.memory_mb,
            "guest_fidelity": "l2",
            "legacy_selection": all(n.node_class == NodeClass.L1 for n in topology.nodes),
            "integration_verified": False,
            "estimated_memory_mb": len(topology.nodes) * (self.limits.memory_mb + 64),
            "host_memory_reserve_mb": self.limits.memory_reserve_mb,
            "storage": "reviewed read-only base; exclusive per-node QCOW2 overlays",
            "network": "TAPs/bridges inside a dedicated lab namespace; no host uplink or NAT",
            "nodes": [
                {
                    "id": node.id,
                    "uuid": str(node.uuid),
                    "overlay": f"{node.id}.qcow2",
                    "interfaces": [
                        interface.model_dump(mode="json") for interface in node.interfaces
                    ],
                }
                for node in topology.nodes
            ],
            "modes": list(MODES),
        }

    # -- жизненный цикл -------------------------------------------------------------------

    def _make_lab(self, topology: Topology) -> Lab:
        return Lab(topology, self.runner, mode=self.mode)

    def _seed_topology(self, topology: Topology) -> Topology:
        return topology

    def _journal(self, *, initial: bool = False) -> None:
        # Journal intended filenames before creation; the run directory was admitted empty.
        files = sorted(
            name
            for node in (self.topology.nodes if self.topology else [])
            for name in (f"{node.id}.qcow2", f"{node.id}-seed.iso", f"{node.id}-qemu.log")
        )
        write_state(
            self.directory,
            {
                "owner": asdict(self.owner),
                "socket_identity": self.socket_identity,
                "mode": self.mode,
                "topology": self.topology.id if self.topology else None,
                **(self.lab.state() if self.lab else {}),
                "files": [*files, *sorted(path.name for path in self.auxiliary_files)],
                "pidfiles": sorted(path.name for path in self.pidfiles.values()),
                "socket_dir": str(self.socket_dir) if self.socket_dir else None,
                "processes": {
                    node: list(identity)
                    for node, identity in {
                        **self.identities, **self.auxiliary_processes
                    }.items()
                },
                "child_namespaces": self.child_namespaces,
                "ready": self.ready,
                "display": self.limits.display,
            },
            initial=initial,
        )

    def create(self, topology: Topology) -> set[str]:
        self.validate(topology)
        if self.phase != "new":
            raise VMError("vm.already_created")
        if self.directory.exists() and (
            not self.directory.is_dir() or any(self.directory.iterdir())
        ):
            raise VMError("vm.directory_not_empty")
        self.image_info = verify_image(self.base, self.manifest, self.runner)
        self.base_identity = self._base_identity()
        original_size = self.image_info["virtual_bytes"]
        disk_size = self.limits.disk_mb * 1_048_576 if self.limits.disk_mb else original_size
        if disk_size < original_size:
            raise VMError("vm.disk_shrink")
        self.admission = admit(
            count=len(topology.nodes),
            memory_mb=self.limits.memory_mb,
            memory_reserve_mb=self.limits.memory_reserve_mb,
            directory=self.directory,
            disk_reserve_mb=self.limits.disk_reserve_mb,
            max_total_disk_mb=self.limits.max_total_disk_mb,
            virtual_bytes=self._disk_budget(len(topology.nodes), disk_size),
        )
        self.topology = topology
        self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        self._journal(initial=True)
        self.phase = "creating"
        self.overlays = OverlayStore(self.directory, self.base, self.runner)
        try:
            # Короткий каталог: путь UNIX-сокета QMP не должен превышать 108 байт.
            self.socket_dir = Path(tempfile.mkdtemp(prefix=SOCKET_PREFIX)).resolve()
            self.socket_identity = file_identity(self.socket_dir)
            # Запятая в пути сокета добавила бы собственные параметры в -qmp.
            if any(c in str(self.socket_dir) for c in ",\n\r"):
                raise VMError("vm.path_invalid")
            self._journal()
            self.lab = self._make_lab(topology)
            self.lab.on_created = self._journal
            self.lab.create()
            self._journal()
            for node in topology.nodes:
                overlay = self.overlays.create(node.id)
                self._journal()
                if disk_size > original_size:
                    self.runner.run(
                        ["qemu-img", "resize", "-f", "qcow2", str(overlay), str(disk_size)],
                        timeout=30,
                    )
                self.seeds.append(
                    create_seed(
                        self.directory, node, self._seed_topology(topology), self.runner,
                        peer_report=self.peer_report, checkpoint=self.limits.checkpoint,
                        console=self.limits.display,
                    )
                )
                self._journal()
        except BaseException:
            self.destroy()
            raise
        self.phase = "created"
        return self.resources()

    def resources(self) -> set[str]:
        found: set[str] = set()
        if self.lab is not None:
            found |= set(self.lab.resources())
        if self.overlays is not None:
            found |= {f"file:{path}" for path in self.overlays.owned if path.exists()}
        found |= {f"file:{path}" for path in self.seeds if path.exists()}
        found |= {
            f"qemu:{pid}:{start}" for pid, start in self.identities.values() if alive((pid, start))
        }
        found |= {
            f"process:{pid}:{start}"
            for pid, start in self.auxiliary_processes.values() if alive((pid, start))
        }
        found |= {f"file:{path}" for path in self.auxiliary_files if path.exists()}
        if self.socket_dir is not None and self.socket_dir.exists():
            found.add(f"dir:{self.socket_dir}")
        return found

    def _base_identity(self) -> tuple[int, ...]:
        info = self.base.stat()
        return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns)

    def _command(self, node: Node, overlay: Path, seed: Path) -> list[str]:
        assert self.lab is not None and self.socket_dir is not None
        argv = [
            "qemu-system-x86_64",
            "-name",
            node.id,
            "-uuid",
            str(node.uuid),
            # Только KVM: без него гость не запускается, подмены на TCG нет.
            "-machine",
            "pc,accel=kvm",
            "-cpu",
            "host",
            "-m",
            str(self.limits.memory_mb),
            "-smp",
            str(self.limits.vcpus),
            "-nodefaults",
            "-no-user-config",
            "-display",
            "none",
            "-no-reboot",
            "-chardev",
            "stdio,id=serial0,signal=off",
            "-serial",
            "chardev:serial0",
            "-drive",
            f"file={overlay},if=virtio,format=qcow2",
            "-drive",
            f"file={seed},if=virtio,format=raw,readonly=on",
            "-qmp",
            f"unix:{self.socket_dir / (node.id + '.qmp')},server=on,wait=off",
            "-pidfile",
            str(self.pidfiles[node.id]),
            # Фильтр системных вызовов QEMU: без запуска процессов и повышения привилегий.
            "-sandbox",
            "on,obsolete=deny,elevateprivileges=deny,spawn=deny,resourcecontrol=deny",
        ]
        if self.limits.display:
            # ttyS0 остаётся журналом загрузки. ttyS1 доступен только владельцу стенда.
            argv += [
                "-device", "VGA,vgamem_mb=8",
                "-chardev", f"socket,id=console,path={self.socket_dir / (node.id + '.tty')},"
                "server=on,wait=off",
                "-serial", "chardev:console",
            ]
        for index, interface in enumerate(node.interfaces):
            tap = self.lab.names.taps[(node.id, interface.id)]
            argv += [
                "-netdev",
                f"tap,id=net{index},ifname={tap},script=no,downscript=no",
                "-device",
                f"virtio-net-pci,netdev=net{index},mac={interface.mac}",
            ]
        return argv

    def start(self) -> None:
        if self.phase != "created" or self.topology is None or self.lab is None:
            raise VMError("vm.not_created")
        assert self.overlays is not None
        self.ready = False
        # Образ хэшируется при создании, а читается гостями позже: подмену файла не пропускаем.
        try:
            unchanged = self._base_identity() == self.base_identity
        except OSError:
            unchanged = False
        if not unchanged:
            raise VMError("vm.image_changed")
        self.phase = "starting"
        try:
            for node, seed in zip(self.topology.nodes, self.seeds, strict=True):
                self.pidfiles[node.id] = self.directory / f"{node.id}.pid"
                self._journal()
                overlay = self.directory / f"{node.id}.qcow2"
                self.launchers[node.id] = self.lab.start(
                    self._command(node, overlay, seed),
                    log_path=self.directory / f"{node.id}-qemu.log",
                    max_output_bytes=LOG_LIMIT_BYTES,
                )
                self._await_process(node.id)
                self._journal()
        except BaseException:
            self.stop()
            self.phase = "created"
            raise
        self.started_at = time.monotonic()
        self.phase = "started"

    def _await_process(self, node_id: str) -> None:
        """Ждёт pid-файл и сокет QMP; сразу отказывает, если QEMU завершился."""
        assert self.socket_dir is not None
        launcher, pidfile = self.launchers[node_id], self.pidfiles[node_id]
        socket_path = self.socket_dir / f"{node_id}.qmp"
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            if launcher.poll() is not None:
                raise VMError("vm.qemu_exited")
            if pidfile.exists() and socket_path.exists():
                try:
                    pid = int(pidfile.read_text().strip())
                except ValueError:
                    pid = 0
                start = process_start(pid) if pid else None
                if start is not None:
                    self.identities[node_id] = (pid, start)
                    return
            time.sleep(0.05)
        raise VMError("vm.qemu_start_timeout")

    @property
    def qemu_pids(self) -> list[int]:
        return [pid for pid, start in self.identities.values() if alive((pid, start))]

    def power_off(self, node_id: str) -> None:
        """Выключает только выбранный процесс гостя, сохраняя общую сеть."""
        identity = self.identities[node_id]
        if alive(identity) and self.socket_dir is not None:
            with contextlib.suppress(VMError):
                qmp.command(str(self.socket_dir / f"{node_id}.qmp"), "quit", timeout=2)
        if not terminate(identity, grace=3) and alive(identity):
            raise VMError("vm.cleanup_failed")

    def stop(self) -> None:
        # Каждый гость получает свою попытку остановки: отказ одного не оставляет остальных.
        failed = False
        self.ready = False
        for node_id in list(self.identities):
            try:
                self.power_off(node_id)
            except VMError:
                failed = True
        for identity in self.auxiliary_processes.values():
            if not terminate(identity, grace=3) and alive(identity):
                failed = True
        for launcher in self.launchers.values():
            if launcher.poll() is None:
                stop_process_group(launcher, grace=1)
        self.launchers.clear()
        if failed:
            raise VMError("vm.cleanup_failed")
        if self.phase in ("started", "starting"):
            self.phase = "stopped"

    def destroy(self) -> None:
        """Идемпотентно: процессы, пространство, диски, образы начальной конфигурации, сокеты."""
        if self.phase == "new":
            return
        if self.socket_dir is not None and (
            self.socket_dir.is_symlink()
            or (self.socket_dir.exists() and file_identity(self.socket_dir) != self.socket_identity)
        ):
            raise VMError("vm.state_invalid")
        self.stop()
        if self.lab is not None:
            self.lab.destroy()
        if self.overlays is not None:
            self.overlays.destroy()
        for path in self.seeds:
            path.unlink(missing_ok=True)
        self.seeds.clear()
        for path in self.pidfiles.values():
            path.unlink(missing_ok=True)
        self.pidfiles.clear()
        # Журналы QEMU принадлежат запуску; оставленные, они мешают повторному созданию.
        for node in self.topology.nodes if self.topology else []:
            (self.directory / f"{node.id}-qemu.log").unlink(missing_ok=True)
        for path in self.auxiliary_files:
            if path.parent != self.directory:
                raise VMError("vm.state_invalid")
            path.unlink(missing_ok=True)
        self.auxiliary_files.clear()
        self.auxiliary_processes.clear()
        self.child_namespaces.clear()
        self.identities.clear()
        if self.socket_dir is not None:
            if self.socket_dir.exists():
                shutil.rmtree(self.socket_dir)
            self.socket_dir = None
        (self.directory / STATE_NAME).unlink(missing_ok=True)
        self.phase = "destroyed"

    # -- готовность, опрос, измерения -----------------------------------------------------

    def _node(self, node_id: str) -> Node:
        assert self.topology is not None
        return next(item for item in self.topology.nodes if item.id == node_id)

    def fetch_http(self, address: str, port: int, path: str = "/") -> tuple[int, str] | None:
        """GET из лаборатории от имени владельца; None, если гость не ответил."""
        if self.lab is None or self.topology is None:
            raise VMError("vm.not_created")
        host = str(ipaddress.IPv4Address(address))
        if not re.fullmatch(r"/[A-Za-z0-9._/-]{0,64}", path):
            raise VMError("vm.path_invalid")
        result = self.lab.run(
            http_probe_command(host, port, path),
            as_owner=True,
            check=False,
            timeout=8,
        )
        status, _, body = result.stdout.partition(" ")
        if result.returncode != 0 or not status.isdigit():
            return None
        return int(status), body

    def probe_http(self, address: str, port: int, node_id: str) -> bool:
        """Запрашивает страницу узла и сверяет идентичность именно этого клона."""
        if self.topology is None:
            raise VMError("vm.not_created")
        node = self._node(node_id)
        return self.fetch_http(address, port) == (200, f"POLMON {node.id} {node.uuid}\n")

    def _node_ready(self, node: Node) -> bool:
        address = str(node.interfaces[0].ipv4)
        if node.services:
            return self.probe_http(address, node.services[0].port, node.id)
        assert self.lab is not None
        return (
            self.lab.run(["ping", "-c", "1", "-W", "1", address], check=False, timeout=5).returncode
            == 0
        )

    def wait_ready(self) -> None:
        if self.phase != "started" or self.topology is None:
            raise VMError("vm.not_started")
        deadline = time.monotonic() + self.limits.boot_timeout_seconds
        self.ready = False
        pending = list(self.topology.nodes)
        while pending:
            for node in pending:
                if not alive(self.identities[node.id]):
                    raise VMError("vm.qemu_exited")
            pending = [node for node in pending if not self._node_ready(node)]
            if pending and time.monotonic() > deadline:
                raise VMError("vm.boot_timeout")
            if pending:
                time.sleep(1)
        self._additional_ready()
        self.ready = True
        self._journal()

    def _witness(self, node: Node) -> tuple[str, int]:
        reply = self.fetch_http(
            str(node.interfaces[0].ipv4), node.services[0].port, "/polmon-checkpoint"
        )
        if reply is not None and reply[0] == 200:
            match = re.fullmatch(r"([0-9a-f]{32}):([1-9][0-9]{0,9})", reply[1])
            if match:
                return match[1], int(match[2])
        raise VMError("vm.checkpoint_failed")

    def _verify_witnesses(self, *, restore: bool) -> None:
        assert self.topology is not None
        for node in self.topology.nodes:
            if not node.services:
                self.restore_evidence[node.id] = {"status": "unavailable", "reason": "no_http"}
                continue
            observed = self._witness(node)
            if not restore:
                self._witnesses[node.id] = observed
                continue
            saved = self._witnesses.get(node.id)
            if observed != saved:
                raise VMError("vm.checkpoint_failed")
            self.restore_evidence[node.id] = {
                "status": "verified", "first_after_save": saved[1],
                "first_after_restore": observed[1], "same_instance": True,
            }

    def checkpoint(self, *, restore: bool = False) -> float:
        """One coordinated guest-only checkpoint. Any partial failure requires teardown."""
        if (
            not self.limits.checkpoint or self.phase != "started" or not self.ready
            or self.socket_dir is None or self.topology is None
            or restore != self.checkpoint_saved
        ):
            raise VMError("vm.checkpoint_failed")
        started = time.monotonic()
        self.ready = False
        self._journal()
        sockets = []
        for node in self.topology.nodes:
            identity = self.identities.get(node.id)
            if not identity or not alive(identity):
                raise VMError("vm.qemu_exited")
            path = str(self.socket_dir / f"{node.id}.qmp")
            qmp.command(path, "stop")
            sockets.append(path)
        for path in sockets:
            qmp.checkpoint(path, restore=restore)
        for path in sockets:
            qmp.command(path, "cont")
            status = qmp.command(path, "query-status")
            if not isinstance(status, dict) or status.get("running") is not True:
                raise VMError("vm.checkpoint_failed")
        self.wait_ready()
        try:
            self._verify_witnesses(restore=restore)
        except BaseException:
            self.ready = False
            self._journal()
            raise
        self.checkpoint_saved = True
        return time.monotonic() - started

    def _additional_ready(self) -> None:
        """Subclasses validate their peers before publishing all-lab readiness."""

    def sample(self) -> dict:
        """Измерения из /proc и ip; недоступное значение — null, а не выдуманное число."""
        if self.topology is None:
            raise VMError("vm.not_created")
        nodes = {}
        for node in self.topology.nodes:
            identity = self.identities.get(node.id)
            entry: dict = {"pid": None, "cpu_seconds": None, "rss_bytes": None, "io": None}
            if identity and alive(identity):
                entry.update(self._process_sample(identity[0]))
            entry.update(
                fidelity="l2", uuid=str(node.uuid), attribution="guest_process",
                interface_perspective="host_tap",
            )
            entry["interfaces"] = {
                interface.id: self._link_counters(node.id, interface.id)
                for interface in node.interfaces
            }
            overlay = self.directory / f"{node.id}.qcow2"
            entry["overlay_allocated_bytes"] = (
                overlay.stat().st_blocks * 512 if overlay.exists() else None
            )
            nodes[node.id] = entry
        return {
            "nodes": nodes,
            "sampled_at": time.time(),
            "topology_id": self.topology.id,
            "guest_memory_mb_each": self.limits.memory_mb,
            "uptime_seconds": None
            if self.started_at is None
            else time.monotonic() - self.started_at,
            "admission": self.admission,
            "image": {
                key: self.image_info.get(key) for key in ("sha256", "distribution", "virtual_bytes")
            },
        }

    @staticmethod
    def _process_sample(pid: int) -> dict:
        out: dict = {"pid": pid, "cpu_seconds": None, "rss_bytes": None, "io": None}
        with contextlib.suppress(OSError, ValueError, IndexError):
            fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
            ticks = os.sysconf("SC_CLK_TCK")
            out["cpu_seconds"] = (int(fields[11]) + int(fields[12])) / ticks
        with contextlib.suppress(OSError, ValueError, IndexError):
            for line in Path(f"/proc/{pid}/status").read_text().splitlines():
                if line.startswith("VmRSS:"):
                    out["rss_bytes"] = int(line.split()[1]) * 1024
        with contextlib.suppress(OSError, ValueError):
            counters = dict(
                line.split(": ") for line in Path(f"/proc/{pid}/io").read_text().splitlines()
            )
            out["io"] = {
                "read_bytes": int(counters["read_bytes"]),
                "write_bytes": int(counters["write_bytes"]),
            }
        return out

    def _link_counters(self, node_id: str, interface_id: str) -> dict | None:
        assert self.lab is not None
        tap = self.lab.names.taps[(node_id, interface_id)]
        try:
            result = self.lab.run(["ip", "-s", "-j", "link", "show", "dev", tap], timeout=5)
            return self._counters(json.loads(result.stdout)[0])
        except (RuntimeError, ValueError, KeyError, IndexError, TypeError):
            return None

    @staticmethod
    def _counters(link: dict) -> dict | None:
        try:
            stats = link["stats64"]
            return {
                f"{direction}_{unit}": stats[direction][unit]
                for direction in ("rx", "tx") for unit in ("bytes", "packets")
            }
        except (KeyError, TypeError):
            return None

    def inspect(self) -> BackendInspection:
        return BackendInspection(
            self.name,
            frozenset(self.resources()),
            {
                "version": __version__,
                "runtime_implemented": True,
                "integration_verified": False,
                "phase": self.phase,
                "mode": self.mode,
                "qemu_pids": self.qemu_pids,
                "configured_memory_mb_per_vm": self.limits.memory_mb,
                "configured_vcpus_per_vm": self.limits.vcpus,
            },
        )
