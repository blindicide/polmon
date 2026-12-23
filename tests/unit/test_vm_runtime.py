"""Жизненный цикл ВМ без гостя: допуск, QMP, команда QEMU, откат и восстановление."""

import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
from collections import namedtuple
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from polmon_l1_vm import backend as module
from polmon_l1_vm import cli, host, qmp, recovery
from polmon_l1_vm import lab as lab_module
from polmon_l1_vm.backend import VMBackend
from polmon_l1_vm.images import ImageManifest, VMError
from polmon_l1_vm.lab import Lab, file_identity
from polmon_l1_vm.recovery import inspect_run, read_state, recover, write_state

from polmon.backends.namespace.runner import CommandResult
from polmon.topology import load_topology

EXAMPLE = Path(__file__).parents[2] / "examples/topologies/l1-vm-addon.yml"
MANIFEST = ImageManifest(
    sha256="0" * 64,
    source_url="https://example.invalid/pinned-test.qcow2",
    distribution="alpine-3.24.1-x86_64-bios-cloudinit",
    license_notice="Test fixture only",
)


# -- допуск -------------------------------------------------------------------------------


def _admit(**overrides):
    values = {
        "count": 2,
        "memory_mb": 256,
        "memory_reserve_mb": 256,
        "directory": Path("/nonexistent/run"),
        "disk_reserve_mb": 512,
        "max_total_disk_mb": 4096,
        "virtual_bytes": 200 * 1024 * 1024,
    }
    return host.admit(**{**values, **overrides})


def test_admission_checks_memory_disk_and_kvm(monkeypatch):
    Usage = namedtuple("Usage", "total used free")
    monkeypatch.setattr(host, "memory_available_mb", lambda: 2000)
    monkeypatch.setattr(host.shutil, "disk_usage", lambda _: Usage(0, 0, 10_000 * 1_048_576))
    monkeypatch.setattr(host.os, "access", lambda *args: True)
    result = _admit()
    assert result["requested_memory_mb"] == 640 and result["worst_case_disk_mb"] == 400
    # 640 МБ запроса + запас 256 МБ не помещаются в 800 МБ доступной памяти.
    monkeypatch.setattr(host, "memory_available_mb", lambda: 800)
    with pytest.raises(VMError, match="vm.host_memory"):
        _admit()
    monkeypatch.setattr(host, "memory_available_mb", lambda: None)
    with pytest.raises(VMError, match="vm.host_memory"):
        _admit()
    monkeypatch.setattr(host, "memory_available_mb", lambda: 2000)
    with pytest.raises(VMError, match="vm.disk_limit"):
        _admit(max_total_disk_mb=300)
    monkeypatch.setattr(host.shutil, "disk_usage", lambda _: Usage(0, 0, 800 * 1_048_576))
    with pytest.raises(VMError, match="vm.host_disk"):
        _admit()
    monkeypatch.setattr(host.shutil, "disk_usage", lambda _: Usage(0, 0, 10_000 * 1_048_576))
    monkeypatch.setattr(host.os, "access", lambda *args: False)
    with pytest.raises(VMError, match="vm.kvm_unavailable"):
        _admit()


def test_guest_admission_counts_ancestor_cgroup_limits(tmp_path, monkeypatch):
    child = tmp_path / "child"
    child.mkdir()
    monkeypatch.setattr(host, "_cgroups", lambda: (child, tmp_path))
    monkeypatch.setattr(host.os, "cpu_count", lambda: 16)
    monkeypatch.setattr(host.os, "sched_getaffinity", lambda _: set(range(8)), raising=False)
    (child / "cpu.max").write_text("max 100000")
    (tmp_path / "cpu.max").write_text("250000 100000")
    assert host.cpu_capacity() == 2
    assert host.cpu_capacity_millicores() == 2500
    (child / "cpu.max").write_text("25000 100000")
    assert host.cpu_capacity_millicores() == 250 and host.cpu_capacity() == 0
    if sys.platform == "linux":
        (child / "memory.max").write_text("max")
        (tmp_path / "memory.max").write_text(str(1024 * 2**20))
        (tmp_path / "memory.current").write_text(str(1000 * 2**20))
        assert host.memory_available_mb() == 24


@pytest.mark.skipif(sys.platform != "linux", reason="Библиотека ВМ требует Linux")
def test_library_cpu_quota_validation(monkeypatch):
    from polmon_l1_vm.library import Settings

    legacy = dict(memory_mb=256, disk_mb=1536, vcpus=1)
    assert Settings(**legacy).cpu_millicores == 1000
    for invalid in (0, 249, 251, 1250, True):
        with pytest.raises(ValueError):
            Settings(**legacy, cpu_millicores=invalid)
    limited = Settings(**legacy, cpu_millicores=250)
    monkeypatch.setattr("shutil.which", lambda _: None)
    assert not Settings(**legacy).scope_args()
    with pytest.raises(VMError, match="vm.cpu_quota_unavailable"):
        limited.scope_args()
    for limit in ("max 100000", "50000 100000", "0 0", "invalid"):
        monkeypatch.setattr(Path, "read_text",
                            lambda p, value=limit: value if p.name == "cpu.max" else "0::/test")
        with pytest.raises(VMError, match="vm.cpu_quota_unavailable"):
            limited.verify_quota(1)


# -- QMP ----------------------------------------------------------------------------------


class QmpServer:
    """Минимальный сервер QMP; сокет в коротком каталоге из-за предела в 108 байт."""

    def __init__(self, script, monkeypatch):
        self.directory = tempfile.mkdtemp(prefix="pmvm-test-")
        self.path = os.path.join(self.directory, "q.sock")
        self.received = []
        self.unix = hasattr(socket, "AF_UNIX")
        self.listener = socket.socket(socket.AF_UNIX if self.unix else socket.AF_INET)
        self.listener.bind(self.path if self.unix else ("127.0.0.1", 0))
        if not self.unix:
            # Only replace the OS connection boundary; run the full QMP protocol
            # and byte/time bounds over a real stream on Windows as well.
            def connect(path, timeout):
                if path != self.path:
                    raise OSError("unknown fixture socket")
                return socket.create_connection(self.listener.getsockname(), timeout)

            monkeypatch.setattr(qmp, "_connect", connect)
        self.listener.listen(1)
        self.thread = threading.Thread(target=self._serve, args=(script,), daemon=True)
        self.thread.start()

    def _serve(self, script):
        connection, _ = self.listener.accept()
        with connection:
            reader = connection.makefile("rb")
            script(connection, reader, self.received)

    def close(self):
        self.thread.join(timeout=3)
        self.listener.close()
        if self.unix:
            os.unlink(self.path)
        os.rmdir(self.directory)


def test_qmp_sends_negotiation_then_command_and_returns_result(monkeypatch):
    def script(connection, reader, received):
        connection.sendall(b'{"QMP": {"version": {}}}\n')
        for reply in (b'{"return": {}}\n', b'{"event": "SHUTDOWN"}\n{"return": {"ok": 1}}\n'):
            received.append(reader.readline())
            connection.sendall(reply)

    server = QmpServer(script, monkeypatch)
    try:
        assert qmp.command(server.path, "query-status", timeout=3) == {"ok": 1}
    finally:
        server.close()
    assert server.received == [
        b'{"execute":"qmp_capabilities"}\n',
        b'{"execute": "query-status"}\n',
    ]


@pytest.mark.parametrize("restore", [False, True])
def test_fixed_checkpoint_monitor_request(monkeypatch, restore):
    def script(connection, reader, received):
        connection.sendall(b'{"QMP":{}}\n')
        received.append(reader.readline())
        connection.sendall(b'{"return":{}}\n')
        received.append(reader.readline())
        connection.sendall(b'{"return":""}\n')

    server = QmpServer(script, monkeypatch)
    try:
        qmp.checkpoint(server.path, restore=restore)
    finally:
        server.close()
    assert json.loads(server.received[1]) == {
        "execute": "human-monitor-command",
        "arguments": {"command-line": ("loadvm" if restore else "savevm") + " polmon-initial"},
    }


def test_checkpoint_rejects_text_error_and_reserves_disk(monkeypatch, tmp_path):
    monkeypatch.setattr(qmp, "command", lambda *_a, **_kw: "Error: no snapshot support")
    with pytest.raises(VMError, match="vm.checkpoint_failed"):
        qmp.checkpoint("unused", restore=False)
    vm = VMBackend(base=tmp_path / "base", manifest=MANIFEST, directory=tmp_path / "run",
                   limits=module.VMLimits(checkpoint=True, disk_mb=1536))
    with pytest.raises(VMError, match="vm.disk_limit"):
        vm.validate(load_topology(EXAMPLE))
    with pytest.raises(VMError, match="vm.checkpoint_failed"):
        vm.checkpoint(restore=True)


@pytest.mark.parametrize("reply", ["a" * 32 + ":2", "b" * 32 + ":1", "invalid", ""])
def test_checkpoint_witness_rejects_noop_reboot_or_missing_response(tmp_path, monkeypatch, reply):
    vm = VMBackend(base=tmp_path / "base", manifest=MANIFEST, directory=tmp_path / "run")
    vm.topology = load_topology(EXAMPLE)
    vm.topology.nodes = vm.topology.nodes[:1]
    responses = iter([(200, "a" * 32 + ":1"), (200, reply) if reply else None])
    monkeypatch.setattr(vm, "fetch_http", lambda *_: next(responses))
    vm._verify_witnesses(restore=False)
    with pytest.raises(VMError, match="vm.checkpoint_failed"):
        vm._verify_witnesses(restore=True)
    assert not vm.restore_evidence


def test_read_only_guest_view_validates_pixels_and_liveness(tmp_path, monkeypatch):
    import base64

    from polmon_l1_vm import display

    log = tmp_path / "alpha-qemu.log"
    log.write_bytes(b"x" * 20000 + b"\x00hello\n")
    state = {"display": True, "ready": True, "processes": {"alpha": [123, "44"]},
             "files": [log.name]}
    monkeypatch.setattr(display, "read_state", lambda _: state)
    monkeypatch.setattr(display, "_socket_dir", lambda _: tmp_path)
    monkeypatch.setattr(display, "alive", lambda _: True)
    images = iter([b"P6\n2 1\n255\nabcdef", b"P6\n4097 1\n255\n", b"P6\n2 1\n255\nabc"])

    def dump(path, command, *, timeout, arguments):
        assert path == str(tmp_path / "alpha.qmp") and command == "screendump"
        Path(arguments["filename"]).write_bytes(next(images))

    monkeypatch.setattr(qmp, "command", dump)
    guest = display.inspect_displays(tmp_path)["guests"]["alpha"]
    assert guest["serial"].endswith("hello\n") and len(guest["serial"]) == 16383
    assert base64.b64decode(guest["frame"]["rgb"]) == b"abcdef"
    for _ in range(2):
        assert display.inspect_displays(tmp_path)["guests"]["alpha"]["frame"] is None
    assert list(tmp_path.iterdir()) == [log]
    monkeypatch.setattr(display, "alive", lambda _: False)
    assert display.inspect_displays(tmp_path)["guests"] == {}


def test_qmp_failures_are_bounded_and_coded(monkeypatch):
    def flood(connection, reader, received):
        connection.sendall(b"x" * (qmp.MAX_BYTES + 10))

    server = QmpServer(flood, monkeypatch)
    try:
        with pytest.raises(VMError, match="vm.qmp_failed"):
            qmp.command(server.path, "quit", timeout=3)
    finally:
        server.close()

    def reject(connection, reader, received):
        connection.sendall(b'{"QMP": {}}\n')
        reader.readline()
        connection.sendall(b'{"error": {"class": "GenericError"}}\n')

    server = QmpServer(reject, monkeypatch)
    try:
        with pytest.raises(VMError, match="vm.qmp_failed"):
            qmp.command(server.path, "quit", timeout=3)
    finally:
        server.close()
    with pytest.raises(VMError, match="vm.qmp_failed"):
        qmp.command("/nonexistent/q.sock", "quit")


def test_qmp_unavailable_socket_family_is_a_coded_error(monkeypatch):
    monkeypatch.delattr(socket, "AF_UNIX", raising=False)
    with pytest.raises(VMError, match="vm.qmp_failed"):
        qmp.command("unavailable.sock", "quit")


# -- команда QEMU -------------------------------------------------------------------------


def test_recovery_socket_directory_accepts_canonical_temp_alias(tmp_path, monkeypatch):
    temporary = tmp_path / "canonical"
    temporary.mkdir()
    alias = tmp_path / "alias"
    alias.symlink_to(temporary, target_is_directory=True)
    directory = temporary / "pmvm-owned"
    directory.mkdir()
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(alias))
    assert (
        recovery._socket_dir(
            {"socket_dir": str(directory), "socket_identity": file_identity(directory)}
        )
        == directory
    )


def test_qemu_command_is_kvm_only_isolated_and_per_node(tmp_path):
    topology = load_topology(EXAMPLE)
    vm = VMBackend(base=tmp_path / "base.qcow2", manifest=MANIFEST, directory=tmp_path / "run")
    vm.lab = Lab(topology, vm.runner)
    vm.socket_dir = Path("/tmp/pmvm-x")
    vm.pidfiles = {node.id: tmp_path / f"{node.id}.pid" for node in topology.nodes}
    first, second = (
        vm._command(node, tmp_path / f"{node.id}.qcow2", tmp_path / f"{node.id}-seed.iso")
        for node in topology.nodes
    )
    joined = " ".join(first)
    assert "pc,accel=kvm" in joined and "tcg" not in joined.lower()
    assert "-nodefaults" in first and "-no-user-config" in first and "-no-reboot" in first
    assert "-m 256" in joined and "-smp 1" in joined
    assert "-sandbox" in first and "spawn=deny" in joined
    # Единственная сеть — TAP лаборатории; пользовательской сети (и выхода наружу) нет.
    assert "user," not in joined and "-nic" not in first
    mac = topology.nodes[0].interfaces[0].mac
    assert f"virtio-net-pci,netdev=net0,mac={mac}" in joined
    assert f"ifname={vm.lab.names.taps[('alpha', 'eth0')]}" in joined
    assert f"-uuid {topology.nodes[0].uuid}" in joined
    assert first != second and str(topology.nodes[1].uuid) in " ".join(second)
    assert "format=raw,readonly=on" in joined


# -- откат при ошибке создания ------------------------------------------------------------


class FakeLab:
    instances: list = []

    def __init__(self, topology, runner, mode="userns"):
        self.destroyed = 0
        self.names = Lab(topology, runner).names
        FakeLab.instances.append(self)

    def create(self):
        pass

    def destroy(self):
        self.destroyed += 1

    def resources(self):
        return frozenset()

    def state(self):
        return {"mode": "userns", "namespace": self.names.namespace, "holder": None}


class FailingOverlayRunner:
    def __init__(self):
        self.calls = []

    def run(self, argv, **kwargs):
        self.calls.append(argv)
        if argv[0] == "qemu-img":
            raise RuntimeError("qemu-img failed")
        return CommandResult("", "", 0)


def test_failed_create_rolls_back_everything(tmp_path, monkeypatch):
    FakeLab.instances.clear()
    monkeypatch.setattr(module, "Lab", FakeLab)
    monkeypatch.setattr(
        module, "verify_image", lambda *a: {"virtual_bytes": 200 * 1024 * 1024, "sha256": "0" * 64}
    )
    monkeypatch.setattr(module, "admit", lambda **kw: {})
    vm = VMBackend(
        base=tmp_path / "base.qcow2",
        manifest=MANIFEST,
        directory=tmp_path / "run",
        runner=FailingOverlayRunner(),
    )
    sockets_before = set(Path(tempfile.gettempdir()).glob("pmvm-*"))
    (tmp_path / "base.qcow2").write_bytes(b"verified base")
    with pytest.raises(RuntimeError, match="qemu-img failed"):
        vm.create(load_topology(EXAMPLE))
    assert FakeLab.instances[0].destroyed >= 1
    assert list((tmp_path / "run").iterdir()) == []
    assert vm.socket_dir is None and not vm.inspect().resources
    assert set(Path(tempfile.gettempdir()).glob("pmvm-*")) == sockets_before


# -- восстановление -----------------------------------------------------------------------


def _sleeper():
    process = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    return process, [process.pid, host.process_start(process.pid)]


def test_recover_stops_recorded_processes_and_removes_only_owned_files(tmp_path, monkeypatch):
    run = tmp_path / "run"
    run.mkdir()
    outside = tmp_path / "evil"
    outside.write_text("keep")
    (run / "operator.txt").write_text("keep")
    owned = [
        "alpha.qcow2", "alpha-seed.iso", "alpha-qemu.log",
        "peer-go", "peer-ready", "peer-peer.log",
    ]
    for name in owned:
        (run / name).write_text("x")
    socket_dir = Path(tempfile.mkdtemp(prefix="pmvm-"))
    process, identity = _sleeper()
    bystander, _ = _sleeper()
    if sys.platform == "win32":
        # Inject procfs identity on Windows while retaining real child termination.
        children = {item.pid: item for item in (process, bystander)}
        monkeypatch.setattr(
            host,
            "process_start",
            lambda pid: "1" if pid in children and children[pid].poll() is None else None,
        )
        monkeypatch.setattr(host, "_zombie", lambda pid: children[pid].poll() is not None)
        identity[1] = "1"
    try:
        write_state(
            run,
            {
                "mode": "userns",
                "owner": _dead_owner(),
                "socket_identity": file_identity(socket_dir),
                "holder": None,
                "files": [*owned, "../evil", "operator.txt"],
                "pidfiles": ["alpha.pid"],
                "socket_dir": str(socket_dir),
                "processes": {"alpha": identity, "stale": [bystander.pid, "0"]},
            },
        )
        assert inspect_run(run)["processes"]["alpha"]["alive"]
        assert sorted(inspect_run(run)["files"]) == sorted(owned)
        result = recover(run)
        process.wait(timeout=5)
        # Запись с чужим временем старта не принадлежит запуску: процесс не тронут.
        assert bystander.poll() is None
    finally:
        for item in (process, bystander):
            item.kill()
            item.wait()
    assert result["recovered"] and result["processes"] == ["alpha"]
    assert sorted(result["files"]) == sorted(owned)
    assert outside.read_text() == "keep" and (run / "operator.txt").read_text() == "keep"
    assert not socket_dir.exists() and read_state(run) is None
    assert recover(run) == {"recovered": False, "processes": [], "released": [], "files": []}
    assert inspect_run(run)["state"] == "absent"


def test_initial_journal_is_complete_and_exclusive(tmp_path, monkeypatch):
    original = json.dump

    def during_write(document, stream):
        assert read_state(tmp_path) is None
        original(document, stream)

    with monkeypatch.context() as patch:
        patch.setattr(json, "dump", during_write)
        write_state(tmp_path, {"owner": "first"}, initial=True)
    with pytest.raises(FileExistsError):
        write_state(tmp_path, {"owner": "second"}, initial=True)
    assert read_state(tmp_path)["owner"] == "first"
    assert list(tmp_path.iterdir()) == [tmp_path / "state.json"]


def _dead_owner():
    return {"pid": 2147483647, "start_ticks": 1, "boot_id": recovery.boot_id()}


def test_recover_refuses_foreign_socket_dir_and_bad_state(tmp_path, monkeypatch):
    run = tmp_path / "run"
    run.mkdir()
    victim = tmp_path / "pmvm-unowned"
    victim.mkdir()
    write_state(
        run,
        {
            "owner": _dead_owner(),
            "mode": "userns",
            "files": [],
            "socket_dir": str(victim),
            "socket_identity": file_identity(victim),
        },
    )
    with pytest.raises(VMError, match="vm.state_invalid"):
        recover(run)
    assert victim.exists()
    (run / "state.json").write_text("{not json")
    with pytest.raises(VMError, match="vm.state_invalid"):
        recover(run)
    write_state(run, {"owner": _dead_owner(), "mode": "netns", "namespace": "eth0", "files": []})
    with pytest.raises(VMError, match="vm.state_invalid"):
        recover(run, runner=None)


def test_recovery_validates_namespace_and_socket_identity_before_mutation(tmp_path, monkeypatch):
    run = tmp_path / "run"
    run.mkdir()
    owned = run / "alpha.qcow2"
    owned.write_text("keep until ownership is proven")
    calls = []
    monkeypatch.setattr(recovery, "terminate", lambda *a, **kw: calls.append(a))
    monkeypatch.setattr(lab_module, "namespace_identity", lambda _: [1, 200])
    state = {
        "owner": _dead_owner(),
        "mode": "netns",
        "namespace": "polmon12345678n",
        "namespace_identity": [1, 100],
        "files": [owned.name],
        "processes": {"alpha": [123, "1"]},
    }
    write_state(run, state)
    with pytest.raises(VMError, match="vm.state_invalid"):
        recover(run)
    assert not calls and owned.exists() and read_state(run)
    # A missing identity must not authorize deleting a same-named namespace either.
    state.pop("namespace_identity")
    write_state(run, state)
    with pytest.raises(VMError, match="vm.state_invalid"):
        recover(run)
    assert not calls and owned.exists()
    with tempfile.TemporaryDirectory(prefix="pmvm-") as socket_dir:
        state.update(mode="userns", holder=None, socket_dir=socket_dir, socket_identity=[0, 0])
        write_state(run, state)
        with pytest.raises(VMError, match="vm.state_invalid"):
            recover(run)
        assert Path(socket_dir).exists() and not calls and owned.exists()


def test_recovery_refuses_live_owner_and_retains_failed_cleanup(tmp_path, monkeypatch):
    run = tmp_path / "run"
    run.mkdir()
    write_state(
        run,
        {
            "owner": {"pid": os.getpid(), "start_ticks": 1, "boot_id": recovery.boot_id()},
            "mode": "userns",
        },
    )
    monkeypatch.setattr(recovery.LabOwner, "alive", lambda *a, **kw: True)
    with pytest.raises(VMError, match="vm.lab_exists"):
        recover(run)
    monkeypatch.setattr(recovery.LabOwner, "alive", lambda *a, **kw: False)
    monkeypatch.setattr(lab_module, "_stop_members", lambda *a, **kw: None)
    monkeypatch.setattr(lab_module, "namespace_identity", lambda _: [1, 2])
    write_state(
        run,
        {
            "owner": _dead_owner(),
            "mode": "netns",
            "namespace": "polmon12345678n",
            "namespace_identity": [1, 2],
        },
    )

    class FailedRunner:
        def run(self, *a, **kw):
            raise RuntimeError("deletion failed")

    with pytest.raises(RuntimeError, match="deletion failed"):
        recover(run, FailedRunner())
    assert read_state(run) is not None
    monkeypatch.setattr(host, "process_start", lambda _: None)
    assert not host.alive([123, None])


@pytest.fixture
def http_guest():
    body = b""

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    def respond(text):
        nonlocal body
        body = text.encode("utf-8")
        return server.server_port

    try:
        yield respond
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)


@pytest.mark.parametrize("body", ["", "no newline", "identity\n", "peers\n\n"])
def test_http_probe_cli_preserves_exact_body(http_guest, body, capsys):
    port = http_guest(body)
    assert cli.main(["probe-http", "127.0.0.1", str(port), "/"]) == 0
    assert capsys.readouterr().out == f"200 {body}"


def test_source_http_probe_works_without_pythonpath(tmp_path, monkeypatch, http_guest):
    class ProbeLab:
        def run(self, argv, **kwargs):
            # Like sudo in netns mode: no inherited source path, and no repository cwd.
            env = {key: value for key, value in os.environ.items() if key != "PYTHONPATH"}
            result = subprocess.run(
                argv, env=env, cwd=tmp_path, capture_output=True, text=True, timeout=8
            )
            assert result.returncode == 0, result.stderr
            assert kwargs["as_owner"]
            return CommandResult(result.stdout, result.stderr, result.returncode)

    vm = VMBackend(base=tmp_path / "base", manifest=MANIFEST, directory=tmp_path / "run")
    vm.topology = load_topology(EXAMPLE)
    vm.lab = ProbeLab()
    monkeypatch.setattr(sys, "frozen", False, raising=False)
    node = vm.topology.nodes[0]
    body = f"POLMON {node.id} {node.uuid}\n"
    port = http_guest(body)
    assert vm.fetch_http("127.0.0.1", port) == (200, body)
    assert vm.probe_http("127.0.0.1", port, node.id)
    assert not vm.probe_http("127.0.0.1", port, vm.topology.nodes[1].id)


def test_http_probe_uses_fixed_frozen_dispatch(tmp_path, monkeypatch):
    calls = []

    class ProbeLab:
        def run(self, argv, **kwargs):
            calls.append((argv, kwargs))
            return CommandResult("200 alpha", "", 0)

    vm = VMBackend(base=tmp_path / "base", manifest=MANIFEST, directory=tmp_path / "run")
    vm.topology = load_topology(EXAMPLE)
    vm.lab = ProbeLab()
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    assert vm.fetch_http("192.168.240.11", 8080) == (200, "alpha")
    assert calls[0][0] == [sys.executable, "--run-vm", "probe-http", "192.168.240.11", "8080", "/"]
    assert calls[0][1]["as_owner"] and calls[0][1]["timeout"] == 8


def test_mixed_helper_uses_fixed_frozen_dispatch(monkeypatch):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    assert module.addon_command("mixed-helper", "ports", "private.sock") == [
        sys.executable, "--run-vm", "mixed-helper", "ports", "private.sock"
    ]


@pytest.mark.parametrize("peer_ready", [True, False])
def test_readiness_is_published_only_after_additional_peers_pass(tmp_path, monkeypatch, peer_ready):
    vm = VMBackend(base=tmp_path / "base", manifest=MANIFEST, directory=tmp_path / "run")
    vm.topology = load_topology(EXAMPLE)
    vm.phase = "started"
    vm.identities = {node.id: (123, "1") for node in vm.topology.nodes}
    published = []
    monkeypatch.setattr(module, "alive", lambda identity: True)
    monkeypatch.setattr(vm, "_node_ready", lambda node: True)
    monkeypatch.setattr(vm, "_journal", lambda: published.append(vm.ready))

    def check_peers():
        assert not vm.ready and not published
        if not peer_ready:
            raise VMError("vm.mixed_start_failed")

    monkeypatch.setattr(vm, "_additional_ready", check_peers)
    if peer_ready:
        vm.wait_ready()
        assert vm.ready and published == [True]
    else:
        with pytest.raises(VMError, match="vm.mixed_start_failed"):
            vm.wait_ready()
        assert not vm.ready and not published


def test_parent_guard_still_signals_when_dead_supervisor_closed_stderr(monkeypatch):
    signalled = threading.Event()

    class BrokenPipe:
        def write(self, text):
            raise BrokenPipeError("supervisor exited")

    monkeypatch.setattr(cli, "alive", lambda identity: False)
    monkeypatch.setattr(cli.os, "kill", lambda *args: signalled.set())
    with monkeypatch.context() as patch:
        patch.setattr(sys, "stderr", BrokenPipe())
        with cli._parent_guard(123, "1"):
            assert signalled.wait(timeout=3)


@pytest.mark.parametrize(("pid", "start"), [(0, "1"), (1, None), (None, "1"), (1, "bad")])
def test_parent_guard_refuses_incomplete_identity(pid, start):
    with pytest.raises(VMError, match="vm.state_invalid"), cli._parent_guard(pid, start):
        pass


def test_nested_namespace_ownership_is_validated_before_cleanup(tmp_path, monkeypatch):
    run = tmp_path / "run"
    run.mkdir()
    calls = []
    monkeypatch.setattr(recovery, "file_identity", lambda path: [1, 99])
    monkeypatch.setattr(recovery, "terminate", lambda *a, **kw: calls.append(a))
    monkeypatch.setattr(recovery, "_stop_members", lambda *a: calls.append(a))
    monkeypatch.setattr(recovery, "validate_release", lambda state: None)
    state = {
        "owner": _dead_owner(), "mode": "userns", "processes": {"peer": [123, "5"]},
        "child_namespaces": [{"holder": [123, "5"], "namespace_identity": [1, 99]}],
    }
    write_state(run, state)
    with pytest.raises(VMError, match="vm.state_invalid"):
        recover(run)
    assert not calls and read_state(run)
    state["child_namespaces"][0]["namespace_identity"] = [1, 100]
    monkeypatch.setattr(recovery, "alive", lambda identity: True)
    write_state(run, state)
    with pytest.raises(VMError, match="vm.state_invalid"):
        recover(run)
    assert not calls and read_state(run)


def test_recovery_reclaims_recorded_nested_namespace_members(tmp_path, monkeypatch):
    run = tmp_path / "run"
    run.mkdir()
    calls = []
    monkeypatch.setattr(recovery, "file_identity", lambda path: [1, 99])
    monkeypatch.setattr(recovery, "alive", lambda identity: False)
    monkeypatch.setattr(recovery, "terminate", lambda *a, **kw: True)
    monkeypatch.setattr(recovery, "validate_release", lambda state: None)
    monkeypatch.setattr(recovery, "release", lambda *args: [])
    monkeypatch.setattr(recovery, "_stop_members", lambda ns: calls.append(ns))
    write_state(run, {
        "owner": _dead_owner(), "mode": "userns", "processes": {"peer": [123, "5"]},
        "child_namespaces": [{"holder": [123, "5"], "namespace_identity": [1, 100]}],
    })
    assert recover(run)["recovered"]
    assert calls == [[1, 100]]
