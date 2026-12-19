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
def mixed_server(backend_factory, tmp_path, qtbot):
    executable = os.getenv("POLMON_GUI_PACKAGED_BACKEND")
    if not executable:
        yield backend_factory()
        return
    launcher = Path(executable).resolve(strict=True)
    binary = launcher.with_name("polmon-client")
    with binary.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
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
def test_real_mixed_desktop_recreation(window, qtbot, mixed_server):
    source = Path(__file__).parents[2] / "examples/topologies/three-classes.yml"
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
