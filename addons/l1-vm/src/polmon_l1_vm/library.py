"""Локальная библиотека: один владелец, постоянные диски и изолированный Ethernet."""

import asyncio
import contextlib
import fcntl
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
from pathlib import Path
from uuid import UUID, uuid4

from pydantic import Field, model_validator

from polmon.api.vm import MANIFEST, bundled_image
from polmon.backends.namespace.runner import CommandRunner
from polmon.topology.models import StrictModel, Topology
from polmon_l1_vm.host import PER_VM_OVERHEAD_MB, admit, cpu_capacity_millicores
from polmon_l1_vm.images import ImageManifest, OverlayStore, VMError, verify_image
from polmon_l1_vm.seed import create_seed


class Settings(StrictModel):
    nat: bool = Field(default=False, strict=True)
    memory_mb: int = Field(strict=True, ge=256, le=2048)
    vcpus: int = Field(strict=True, ge=1, le=4)
    cpu_millicores: int | None = Field(default=None, strict=True, ge=250, le=4000,
                                       multiple_of=250)
    disk_mb: int = Field(strict=True, ge=1536, le=4096)

    @model_validator(mode="after")
    def check_cpu(self):
        if self.cpu_millicores is None:
            self.cpu_millicores = self.vcpus * 1000
        if (self.cpu_millicores + 999) // 1000 != self.vcpus:
            raise ValueError("Число виртуальных процессоров не соответствует бюджету")
        return self

    def scope_args(self):
        if self.cpu_millicores == self.vcpus * 1000:
            return []
        if not shutil.which("systemd-run"):
            raise VMError("vm.cpu_quota_unavailable")
        return ["systemd-run", "--user", "--scope", "--quiet",
                "--property", f"CPUQuota={self.cpu_millicores // 10}%", "--"]

    def verify_quota(self, pid):
        # Проверяем реальную квоту процесса, а не только успешный запуск systemd-run.
        try:
            group = next(line[4:] for line in Path(f"/proc/{pid}/cgroup").read_text().splitlines()
                         if line.startswith("0::/"))
            limit = Path("/sys/fs/cgroup") / group / "cpu.max"
            quota, period = map(int, limit.read_text().split())
            if period > 0 and quota * 1000 == self.cpu_millicores * period:
                return
        except (OSError, ValueError, StopIteration):
            pass
        raise VMError("vm.cpu_quota_unavailable")


class Machine(Settings):
    name: str = Field(pattern=r"^[a-z][a-z0-9-]{0,30}[a-z0-9]$")
    uuid: UUID
    slot: int = Field(ge=11, le=254)

    @property
    def ip(self) -> str:
        return f"192.168.239.{self.slot}"

    @property
    def mac(self) -> str:
        return f"02:50:4f:07:00:{self.slot:02x}"

    @property
    def nat_mac(self) -> str:
        return f"02:50:4f:08:00:{self.slot:02x}" if self.nat else ""

    @property
    def seed_name(self) -> str:
        return f"{self.name}-nat.iso" if self.nat else f"{self.name}-seed.iso"

    @property
    def nat_ip(self) -> str:
        return f"10.180.128.{self.slot}" if self.nat else ""

    def nat_args(self) -> list[str]:
        if not self.nat:
            return []
        return [
            "-netdev", "user,id=nat,ipv6=off,net=10.180.128.0/17,host=10.180.128.2,"
            f"dns=10.180.128.3,dhcpstart={self.nat_ip}",
            "-device", f"virtio-net-pci,netdev=nat,mac={self.nat_mac}",
        ]

    def topology(self) -> Topology:
        return Topology.model_validate({
            "id": "library",
            "networks": [{"id": "lab", "ipv4_subnet": "192.168.239.0/24"}],
            "nodes": [{"id": self.name, "uuid": self.uuid, "class": "l2",
                       "interfaces": [{"id": "eth0", "network": "lab",
                                       "mac": self.mac, "ipv4": self.ip}]}],
        })


class Library:
    def __init__(self, directory: Path, sockets: Path):
        self.directory = directory
        self.sockets = sockets
        self.runner = CommandRunner()
        self.base = directory / (MANIFEST["sha256"] + ".qcow2")
        self.machines = {}
        self.running = {}
        self.ports = {}
        self.tasks = set()
        self.counters = {}
        for path in directory.glob("*/machine.json"):
            vm = Machine.model_validate_json(path.read_bytes())
            if path.parent != directory / vm.name or path.parent.is_symlink():
                raise VMError("vm.configuration_invalid")
            self.machines[vm.name] = vm

    def save(self, folder: Path, vm: Machine) -> None:
        tmp = folder / ".settings"
        tmp.write_text(vm.model_dump_json(), encoding="utf-8")
        tmp.replace(folder / "machine.json")

    def template(self) -> None:
        manifest = ImageManifest.model_validate(MANIFEST)
        if not self.base.exists():
            tmp = self.directory / ".template"
            tmp.unlink(missing_ok=True)
            shutil.copyfile(bundled_image(), tmp)
            tmp.chmod(0o400)
            verify_image(tmp, manifest, self.runner)
            tmp.replace(self.base)
        else:
            verify_image(self.base, manifest, self.runner)

    def prepare_seed(self, folder: Path, vm: Machine) -> None:
        # Для каждого режима свой ISO. До атомарной записи machine.json активен старый режим.
        topology = vm.topology()
        with tempfile.TemporaryDirectory(dir=folder) as tmp:
            seed = create_seed(Path(tmp), topology.nodes[0], topology, self.runner,
                               console=True, nat_mac=vm.nat_mac)
            seed.replace(folder / vm.seed_name)

    def create(self, name: str, settings: dict) -> None:
        used = {vm.slot for vm in self.machines.values()}
        slot = next((i for i in range(11, 255) if i not in used), None)
        vm = Machine(name=name, uuid=uuid4(), slot=slot, **settings)
        if (self.directory / name).exists():
            raise VMError("vm.duplicate")
        self.template()
        with tempfile.TemporaryDirectory(dir=self.directory) as tmp:
            folder = Path(tmp)
            disk = OverlayStore(folder, self.base, self.runner).create(name)
            self.runner.run(["qemu-img", "resize", "-f", "qcow2", str(disk), f"{vm.disk_mb}M"])
            self.prepare_seed(folder, vm)
            self.save(folder, vm)
            folder.rename(self.directory / name)
        self.machines[name] = vm

    async def forward(self, name, reader, writer):
        # Формат QEMU socket: длина кадра в сетевом порядке, затем кадр без FCS.
        try:
            while True:
                header = await reader.readexactly(4)
                size = int.from_bytes(header, "big")
                if not 14 <= size <= 65535:
                    return
                frame = await reader.readexactly(size)
                if self.ports.get(name) is not writer:
                    return
                self.counters[name]["tx"] += 1
                for peer, port in self.ports.items():
                    if peer != name and port.transport.get_write_buffer_size() < 262144:
                        port.write(header + frame)
                        self.counters[peer]["rx"] += 1
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            writer.close()

    async def start(self, vm: Machine):
        active = [self.machines[key] for key in self.running]
        if vm.cpu_millicores + sum(m.cpu_millicores for m in active) > cpu_capacity_millicores():
            raise VMError("vm.host_cpu_limit")
        scope = vm.scope_args()
        admit(count=1, memory_mb=vm.memory_mb,
              memory_reserve_mb=256 + sum(m.memory_mb + PER_VM_OVERHEAD_MB for m in active),
              directory=self.directory, disk_reserve_mb=512, max_total_disk_mb=24576,
              virtual_bytes=(vm.disk_mb + sum(m.disk_mb for m in active)) * 2**20)
        self.template()
        name = vm.name
        folder = self.directory / name
        tty = self.sockets / f"{name}.tty"
        tty.unlink(missing_ok=True)
        host, guest = socket.socketpair()
        with guest, (folder / "boot.log").open("wb") as log:
            try:
                process = subprocess.Popen([
                    *scope,
                    "qemu-system-x86_64", "-machine", "pc,accel=kvm", "-cpu", "host",
                    "-name", name, "-uuid", str(vm.uuid), "-m", str(vm.memory_mb),
                    "-smp", str(vm.vcpus), "-nodefaults", "-no-user-config", "-display", "none",
                    "-serial", "stdio", "-serial", f"unix:{tty},server=on,wait=off",
                    "-drive", f"file={name}.qcow2,if=virtio,format=qcow2",
                    "-drive", f"file={vm.seed_name},if=virtio,format=raw,readonly=on",
                    "-netdev", f"socket,id=lab,fd={guest.fileno()}",
                    "-device", f"virtio-net-pci,netdev=lab,mac={vm.mac}",
                    *vm.nat_args(),
                    "-sandbox",
                    "on,obsolete=deny,elevateprivileges=deny,spawn=deny,resourcecontrol=deny",
                ], cwd=folder, stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                    pass_fds=(guest.fileno(),))
            except BaseException:
                host.close()
                raise
        self.running[name] = process
        try:
            reader, writer = await asyncio.open_connection(sock=host)
            self.ports[name] = writer
            self.counters[name] = {"tx": 0, "rx": 0}
            task = asyncio.create_task(self.forward(name, reader, writer))
            self.tasks.add(task)
            task.add_done_callback(self.tasks.discard)
            for _ in range(100):
                await asyncio.sleep(.05)
                if process.poll() is not None:
                    break
                if tty.is_socket():
                    if scope:
                        vm.verify_quota(process.pid)
                    return
            if scope and not tty.is_socket():
                raise VMError("vm.cpu_quota_unavailable")
            raise VMError("vm.start_failed")
        except BaseException:
            await self.stop(name)
            raise

    async def stop(self, name):
        proc = self.running[name]
        if proc.poll() is None:
            proc.terminate()
            try:
                await asyncio.to_thread(proc.wait, timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
                await asyncio.to_thread(proc.wait)
        self.running.pop(name)
        if name in self.ports:
            self.ports.pop(name).close()
        (self.sockets / f"{name}.tty").unlink(missing_ok=True)

    async def request(self, action, name="", **settings):
        for key, proc in list(self.running.items()):
            if proc.poll() is not None:
                await self.stop(key)
        if action == "list":
            return
        if action == "create":
            self.create(name, settings)
            return
        vm = self.machines[name]
        if action in ("stop", "restart"):
            await self.stop(name)
        elif name in self.running:
            raise VMError("vm.job_running")
        if action in ("start", "restart"):
            await self.start(vm)
        elif action == "edit":
            model = Settings(**{"nat": vm.nat, **settings})
            if model.disk_mb != vm.disk_mb:
                raise VMError("vm.configuration_invalid")
            updated = vm.model_copy(update=model.model_dump())
            if updated.nat != vm.nat:
                self.prepare_seed(self.directory / name, updated)
            self.save(self.directory / name, updated)
            self.machines[name] = updated
        elif action == "delete":
            shutil.rmtree(self.directory / name)
            self.machines.pop(name)
            self.counters.pop(name, None)

    def rows(self):
        return [
            dict(vm.model_dump(mode="json"), ip=vm.ip, nat_ip=vm.nat_ip,
                 tty=str(self.sockets / f"{name}.tty") if name in self.running else "",
                 **self.counters.get(name, {"tx": 0, "rx": 0}))
            for name, vm in sorted(self.machines.items())
        ]

    async def run(self):
        reader = asyncio.StreamReader()
        await asyncio.get_running_loop().connect_read_pipe(
            lambda: asyncio.StreamReaderProtocol(reader), sys.stdin.buffer
        )
        try:
            while line := await reader.readline():
                error = ""
                try:
                    await self.request(**json.loads(line))
                except VMError as exc:
                    error = exc.code
                except (KeyError, TypeError, ValueError):
                    error = "vm.configuration_invalid"
                except (OSError, RuntimeError):
                    error = "vm.start_failed"
                print(json.dumps({"machines": self.rows(), "error": error}), flush=True)
        finally:
            await asyncio.gather(*(self.stop(key) for key in list(self.running)))


def serve(directory: Path) -> int:
    if os.geteuid() == 0:
        raise VMError("vm.running_as_root")
    directory = directory.resolve()
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    directory.chmod(0o700)
    with (directory / ".lock").open("a") as lock, tempfile.TemporaryDirectory() as tmp:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if any(c in str(tmp) for c in ",\r\n"):
            raise VMError("vm.path_invalid")
        with contextlib.suppress(BrokenPipeError):
            asyncio.run(Library(directory, Path(tmp)).run())
    return 0
