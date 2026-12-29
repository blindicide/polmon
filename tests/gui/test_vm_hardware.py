"""Натурный цикл Qt → HTTP → KVM. Только при явном выборе оператора."""

import hashlib
import json
import os
import secrets
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from conftest import connect, free_port, wait_connected

from polmon.api.vm import MANIFEST
from polmon.benchmarks.common import source_revision
from polmon.client.api import ApiClient, ApiClientError


@pytest.fixture
def mixed_server(backend_factory, tmp_path, qtbot, window, monkeypatch):
    executable = os.getenv("POLMON_GUI_PACKAGED_BACKEND")
    if not executable:
        yield backend_factory()
        return
    launcher = Path(executable).resolve(strict=True)
    binary = launcher.with_name("polmon-client")
    with binary.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    if os.getenv("POLMON_GUI_OWNED_LAB") == "1":
        monkeypatch.setenv("POLMON_BACKEND_EXECUTABLE", str(launcher))
        window.local_backend.state_directory = tmp_path / "owned"
        window.dashboard.launch.click()
        wait_connected(qtbot, window, timeout=30_000)
        assert window.session.connection_kind == "lab" and not window.session.l0_only
        qtbot.waitUntil(lambda: "l2" in window.session.lab_checks, timeout=55_000)
        assert window.session.lab_checks["l2"]
        process = window.local_backend.process
        try:
            yield SimpleNamespace(url=window.session.url, token=window.session.token,
                                  binary_sha256=digest)
        finally:
            window.disconnect_backend()
            qtbot.waitUntil(lambda: process.poll() is not None, timeout=65_000)
            assert process.returncode == 0
        return
    port = free_port()
    server = SimpleNamespace(url=f"http://127.0.0.1:{port}", token=secrets.token_hex(32),
                             binary_sha256=digest)
    client = ApiClient(server.url, token=server.token)
    env = {"HOME": str(tmp_path), "PATH": os.environ["PATH"], "POLMON_API_TOKEN": server.token,
           "QT_QPA_PLATFORM": "offscreen", "LANG": "C.UTF-8"}
    process = subprocess.Popen(
        [launcher, "--port", str(port), "--data-dir", str(tmp_path / "data"), "--exit-with-stdin"],
        cwd=tmp_path, env=env, stdin=subprocess.PIPE,
    )

    def ready():
        assert process.poll() is None, "Сервер из поставки завершился при запуске"
        try:
            return bool(client.health())
        except ApiClientError:
            return False

    try:
        qtbot.waitUntil(ready, timeout=30000)
        yield server
    finally:
        process.stdin.close()
        try:
            assert process.wait(timeout=60) == 0
        except subprocess.TimeoutExpired:
            process.terminate()
            process.wait(timeout=30)
            raise


@pytest.mark.skipif(os.getenv("POLMON_GUI_KVM") != "1", reason="NOT RUN: POLMON_GUI_KVM=1")
@pytest.mark.parametrize("reopen", [False, True], ids=["direct", "project"])
def test_mixed_starter_from_blank_canvas(
    window, qtbot, mixed_server, reopen, tmp_path, monkeypatch
):
    if not window.session.connected:
        connect(qtbot, window, mixed_server)
        wait_connected(qtbot, window)
    window.navigate("topologies")
    editor = window.pages["topologies"]
    editor.new_button.click()
    dialog = editor.canvas_dialog
    qtbot.waitUntil(dialog.studio.mixed.isVisible)
    dialog.studio.mixed.click()
    if reopen:
        dialog.accept()
        path = tmp_path / "mixed.polmon"
        monkeypatch.setattr(window.context, "ask_save", lambda *_: path)
        monkeypatch.setattr(window.context, "ask_open", lambda *_: path)
        source = editor.source()
        window.save_project()
        assert path.is_file()
        qtbot.waitUntil(window.new_project_action.isEnabled)
        window.new_project_action.trigger()
        dialog.accept()
        assert editor.source() != source
        qtbot.waitUntil(window.open_project_action.isEnabled)
        window.open_project_action.trigger()
        assert editor.source() == source
        assert not window.session.client().vm_status()["running"]
        editor.open_canvas()
        assert dialog.studio.model.source() == source
    qtbot.waitUntil(dialog.launch.isEnabled)
    dialog.launch.click()
    page = window.pages["vm"]
    qtbot.waitUntil(lambda: page.lab_topology.currentData() == "@draft", timeout=20000)
    qtbot.waitUntil(page.run_button.isEnabled, timeout=30000)
    page.hold.setValue(0)
    page.run_button.click()
    qtbot.waitUntil(lambda: page.job_badge.status in {"succeeded", "failed", "error"},
                    timeout=240000)
    assert page.job_badge.status == "succeeded", page.job_detail.text()
    qtbot.waitUntil(lambda: page.jobs.rowCount() == 1, timeout=15000)
    page.jobs.selectRow(0)
    result = page._selected_record()["result"]
    assert result["probes"] == {"l0-1": [], "l1-1": [True], "l2-1": [True]}
    assert result["sample"]["mixed"]["l0"]["running"]
    assert not window.session.client().vm_status()["running"]


@pytest.mark.skipif(os.getenv("POLMON_GUI_KVM") != "1", reason="NOT RUN: POLMON_GUI_KVM=1")
def test_direct_guests_without_services(window, qtbot, mixed_server):
    from polmon.client.studio import TopologyStudioModel
    from polmon.topology import parse_topology

    if not window.session.connected:
        connect(qtbot, window, mixed_server)
        wait_connected(qtbot, window)
    model = TopologyStudioModel()
    qtbot.addWidget(model)
    first, second = model.add_node("l2"), model.add_node("l2")
    model.connect_devices(("node", first), ("node", second), "eth0", "eth0")
    topology = parse_topology(model.source())
    assert not any(node.services for node in topology.nodes)
    window.navigate("vm", {"draft": topology.model_dump(mode="json", by_alias=True)})
    page = window.pages["vm"]
    qtbot.waitUntil(page.run_button.isEnabled, timeout=30000)
    assert page.lab_topology.currentData() == "@draft"
    page.hold.setValue(0)
    page.run_button.click()
    qtbot.waitUntil(lambda: page.job_badge.status in {"succeeded", "failed", "error"},
                    timeout=240000)
    assert page.job_badge.status == "succeeded", page.job_detail.text()
    qtbot.waitUntil(lambda: page.jobs.rowCount() == 1, timeout=15000)
    page.jobs.selectRow(0)
    record = page._selected_record()
    nodes = record["result"]["sample"]["nodes"]
    assert set(nodes) == {first, second}
    assert all(node["rss_bytes"] > 0 for node in nodes.values())


@pytest.mark.skipif(os.getenv("POLMON_GUI_KVM") != "1", reason="NOT RUN: POLMON_GUI_KVM=1")
def test_canvas_controls_mixed_lab(window, qtbot, mixed_server):
    if not window.session.connected:
        connect(qtbot, window, mixed_server)
        wait_connected(qtbot, window)
    window.navigate("topologies")
    editor = window.pages["topologies"]
    editor.new_button.click()
    dialog = editor.canvas_dialog
    dialog.studio.mixed.click()
    dialog.launch.click()
    page = window.pages["vm"]
    qtbot.waitUntil(lambda: page.lab_topology.currentData() == "@draft", timeout=20000)
    qtbot.waitUntil(page.run_button.isEnabled, timeout=30000)
    page.hold.setValue(120)
    page.run_button.click()
    qtbot.waitUntil(lambda: bool(page.current_job.get("live")), timeout=150000)
    page.viewer.close()
    window.navigate("topologies", "canvas")
    runtime = dialog.runtime
    qtbot.waitUntil(runtime.stop.isEnabled, timeout=15000)
    assert runtime.job == page.job_id
    dialog.studio.items["node", "l2-1"].setSelected(True)
    assert runtime.console.isEnabled()
    runtime.console.click()
    qtbot.waitUntil(page.viewer.isVisible)
    assert page.viewer.nodes.currentText() == "l2-1"
    if window.session.connection_kind == "lab":
        qtbot.waitUntil(lambda: page.viewer.terminal.sock is not None, timeout=10000)
    page.viewer.close()
    editor.open_canvas()
    qtbot.waitUntil(runtime.stop.isEnabled, timeout=15000)
    runtime.stop.click()
    qtbot.waitUntil(lambda: page.job_badge.status == "cancelled", timeout=60000)
    assert not runtime.stop.isEnabled() and not window.session.client().vm_status()["running"]
    dialog.reject()


@pytest.mark.skipif(os.getenv("POLMON_GUI_KVM") != "1", reason="NOT RUN: POLMON_GUI_KVM=1")
def test_live_guest_power_and_stop(window, qtbot, mixed_server):
    if not window.session.connected:
        connect(qtbot, window, mixed_server)
        wait_connected(qtbot, window)
    window.navigate("vm")
    page = window.pages["vm"]
    qtbot.waitUntil(page.run_button.isEnabled, timeout=30000)
    page.run_button.click()
    qtbot.waitUntil(lambda: bool(page.current_job.get("live")), timeout=150000)
    page.links[0].click()
    viewer = page.viewer
    qtbot.waitUntil(viewer.off.isEnabled, timeout=15000)
    assert viewer.lab.ports.rowCount() == 2
    viewer.nodes.setCurrentText("alpha")
    if window.session.connection_kind == "lab":
        from PySide6.QtCore import Qt

        from polmon.client.i18n import tr

        assert str(window.context.operation_name) == tr("vm.active")
        viewer.tabs.setCurrentIndex(1)
        terminal = viewer.terminal
        qtbot.waitUntil(lambda: terminal.sock is not None, timeout=10000)
        qtbot.keyClick(terminal, Qt.Key.Key_Return)
        qtbot.waitUntil(lambda: "login:" in terminal.toPlainText(), timeout=30000)
        for text, expected in (("root", "Password:"), ("root", "alpha:~#"),
                               ("hostname", "\nalpha\n")):
            qtbot.keyClicks(terminal, text)
            qtbot.keyClick(terminal, Qt.Key.Key_Return)
            qtbot.waitUntil(lambda e=expected: e in terminal.toPlainText(), timeout=10000)
        viewer.tabs.setCurrentIndex(0)
        assert terminal.sock is None
    viewer.off.click()
    qtbot.waitUntil(lambda: "alpha" in viewer.job["live"]["stopped"], timeout=30000)
    nodes = viewer.job["live"]["sample"]["nodes"]
    assert nodes["alpha"]["pid"] is None and nodes["bravo"]["pid"]
    viewer.stop_lab.click()
    qtbot.waitUntil(lambda: page.job_badge.status == "cancelled", timeout=60000)
    assert not viewer.isVisible() and not window.session.client().vm_status()["running"]


@pytest.mark.skipif(os.getenv("POLMON_GUI_KVM") != "1", reason="NOT RUN: POLMON_GUI_KVM=1")
def test_real_mixed_desktop_recreation(window, qtbot, mixed_server):
    source = Path(__file__).parents[2] / "examples/topologies/three-classes.yml"
    if not window.session.connected:
        connect(qtbot, window, mixed_server)
        wait_connected(qtbot, window)
    window.navigate("topologies")
    editor = window.pages["topologies"]
    editor.set_source(source.read_text("utf-8"), source.name)
    qtbot.waitUntil(editor.load_button.isEnabled, timeout=10000)
    editor.load_button.click()
    page = window.pages["vm"]
    window.navigate("vm")
    qtbot.waitUntil(lambda: page.lab_topology.findData("three-classes") >= 0, timeout=20000)
    page.lab_topology.setCurrentIndex(page.lab_topology.findData("three-classes"))
    assert page.disk.value() == 1536
    page.checkpoint.setChecked(True)
    page.hold.setValue(10)

    def submit(button):
        qtbot.waitUntil(button.isEnabled, timeout=15000)
        assert page.mode.currentData() == "userns"
        previous = {page.jobs.item(i, 0).text() for i in range(page.jobs.rowCount())}
        button.click()
        qtbot.waitUntil(lambda: page.job_badge.status in {"succeeded", "failed", "error"},
                        timeout=300000)
        assert page.job_badge.status == "succeeded", page.job_detail.text()
        qtbot.waitUntil(lambda: page.jobs.rowCount() == len(previous) + 1, timeout=15000)
        index, = [i for i in range(page.jobs.rowCount()) if page.jobs.item(i, 0).text()
                  not in previous]
        page.jobs.selectRow(index)
        record = page._selected_record()
        assert record["state"] == "succeeded" and record["job_id"] not in previous
        return record

    records = []
    for attempt in range(2):
        if attempt:
            page.recreate.click()
            qtbot.waitUntil(lambda: page.lab_topology.currentData() == "@record", timeout=15000)
        assert page.checkpoint.isChecked()
        plan = submit(page.plan_button)["result"]
        assert plan["vm_nodes"] == ["guest"] and plan["namespace_nodes"] == ["namespace"]
        assert plan["l0_nodes"] == ["synthetic"]
        record = submit(page.run_button)
        assert record["archived"] and page.guests.rowCount() == 3
        result = record["result"]
        assert result["configuration"]["image_sha256"] == MANIFEST["sha256"]
        assert result["sample"]["nodes"]["guest"]["rss_bytes"] > 0
        assert result["probes"]["guest"] == result["probes"]["namespace"] == [True]
        assert set(result["sample"]["mixed"]["peers"]) == {"namespace", "synthetic"}
        assert result["checkpoint"]["guest_state"]["guest"]["status"] == "verified"
        assert result["restored_sample"]["nodes"]["guest"]["rss_bytes"] > 0
        assert result["observations"]
        assert ApiClient(mixed_server.url, token=mixed_server.token).vm_status()["running"] is None
        records.append({k: v for k, v in record.items() if k != "stderr_tail"})
    assert records[0]["job_id"] != records[1]["job_id"]
    assert (records[0]["result"]["configuration_sha256"]
            == records[1]["result"]["configuration_sha256"])
    print("GUI-KVM-EVIDENCE " + json.dumps({
        "source": source_revision(), "jobs": records,
        "backend_binary_sha256": getattr(mixed_server, "binary_sha256", None),
    }))
