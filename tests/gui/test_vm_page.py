"""Страница виртуальных машин L2: реальные виджеты, бэкенд и поддельная команда дополнения."""

import hashlib
import json
import os
import sys
from pathlib import Path

from conftest import connect, wait_connected

from polmon.api import vm as vm_module
from polmon.api.vm import VMJobs
from polmon.topology import load_topology

FAKE = """
import json, os, signal, sys, time
signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
action = sys.argv[1]
behavior = os.environ.get("FAKE", "ok")
if action == "readiness":
    print(json.dumps({"ready": True, "modes": {"userns": True, "netns": False}, "missing": [],
                      "version": "0.8.0", "integration_verified": False}))
elif action == "plan":
    print(json.dumps({"topology_id": "vm-clones", "vm_nodes": ["alpha", "bravo"],
                      "namespace_nodes": [], "l0_nodes": [], "guest_vcpus": 2,
                      "estimated_memory_mb": 640, "planning_only": True}))
elif action == "run":
    if behavior == "hang":
        time.sleep(60)
    if behavior == "fail":
        print(json.dumps({"error_code": "vm.host_memory"}), file=sys.stderr)
        sys.exit(2)
    node = {"pid": 1, "cpu_seconds": 1.5, "rss_bytes": 300 << 20,
            "overlay_allocated_bytes": 1 << 20,
            "interfaces": {"eth0": {"rx_bytes": 2048, "rx_packets": 3, "tx_bytes": 1024,
                                    "tx_packets": 2}}}
    print(json.dumps({"ready_seconds": 4.5, "probes": {"alpha": [True], "beta": [True, False]},
                      "sample": {"nodes": {"alpha": node, "beta": node},
                                 "guest_memory_mb_each": 256, "uptime_seconds": 12.0}}))
elif action == "display":
    print(json.dumps({"guests": {"alpha": {"serial": "boot log",
                      "frame": {"width": 1, "height": 1, "rgb": "/wAA"}}}}))
elif action == "recover":
    print(json.dumps({"recovered": True}))
"""


def install_fake(backend, tmp_path, behavior: str = "ok", image: bool = True) -> VMJobs:
    """Подменяет задания ВМ бэкенда: вместо QEMU запускается короткий скрипт."""
    script = tmp_path / "fake_addon.py"
    script.write_text(FAKE, encoding="utf-8")
    jobs = VMJobs(
        tmp_path / "vm",
        command=lambda *arguments: [sys.executable, str(script), *arguments],
        environment=lambda: {**os.environ, "FAKE": behavior},
        available=lambda: True,
        bundled=lambda: tmp_path / "no-bundled-image",
    )
    if image:
        jobs.image_path.parent.mkdir(parents=True)
        jobs.image_path.write_text("image")
    backend.plane.vm = jobs
    return jobs


def open_page(qtbot, window, backend):
    connect(qtbot, window, backend)
    wait_connected(qtbot, window)
    window.navigate("vm")
    return window.pages["vm"]


def test_page_explains_a_missing_addon(window, qtbot, live_backend, monkeypatch) -> None:
    monkeypatch.setattr(vm_module, "addon_available", lambda: False)
    connect(qtbot, window, live_backend)
    wait_connected(qtbot, window)
    window.navigate("vm")
    page = window.pages["vm"]
    assert not page.advertised
    assert page.view.state == "empty"
    assert not page.run_button.isEnabled()


def test_page_shows_readiness_and_keeps_unavailable_mode_disabled(
    window, qtbot, live_backend, tmp_path
) -> None:
    install_fake(live_backend, tmp_path)
    page = open_page(qtbot, window, live_backend)
    qtbot.waitUntil(lambda: page.view.state == "content", timeout=10_000)
    assert page.host_badge.status == "ok"
    model = page.mode.model()
    assert model.item(0).isEnabled() and not model.item(1).isEnabled()
    assert page.mode.currentData() == "userns"
    assert (page.cores.value(), page.memory.value(), page.disk.value()) == (1, 256, 1536)
    assert page.run_button.isEnabled() and not page.cancel_button.isEnabled()


def test_plan_without_image_is_distinct_from_run(window, qtbot, live_backend, tmp_path):
    install_fake(live_backend, tmp_path, image=False)
    page = open_page(qtbot, window, live_backend)
    qtbot.waitUntil(page.plan_button.isEnabled, timeout=10_000)
    assert not page.run_button.isEnabled()
    page.plan_button.click()
    qtbot.waitUntil(lambda: "vm-clones" in page.job_detail.text(), timeout=10_000)
    assert "L2 × 2" in page.job_detail.text() and "640" in page.job_detail.text()
    assert page.guests.rowCount() == 0


def test_optimizer_reviews_exact_mixed_draft_without_deploy_or_overwrite(
    window, qtbot, live_backend, tmp_path
):
    jobs = install_fake(live_backend, tmp_path, image=False)
    original = Path(__file__).parents[2] / "examples/topologies/three-classes.yml"
    live_backend.plane.load_topology(original.read_text())
    page = open_page(qtbot, window, live_backend)
    window.navigate("optimizer")
    optimizer = window.pages["optimizer"]
    qtbot.waitUntil(optimizer.load.isEnabled)
    optimizer.load.click()
    qtbot.waitUntil(lambda: "three-classes" in optimizer.source.toPlainText())
    config = json.loads(optimizer.source.toPlainText())
    next(n for n in config["topology"]["nodes"] if n["id"] == "guest")["name"] = "draft-guest"
    optimizer.source.setPlainText(json.dumps(config))
    optimizer.calculate.click()
    qtbot.waitUntil(optimizer.review.isEnabled)
    optimizer.review.click()
    deployment = window.pages["deployment"]
    qtbot.waitUntil(
        lambda: window.current_page == deployment and deployment.deploy_button.isEnabled()
    )
    assert not jobs.jobs() and not live_backend.plane.deployments
    deployment.deploy_button.click()
    qtbot.waitUntil(lambda: window.current_page == page and page.plan_button.isEnabled())
    assert page.draft["id"] == "three-classes" and not jobs.jobs()
    page.plan_button.click()
    qtbot.waitUntil(lambda: page.jobs.rowCount() == 1)
    planned = load_topology(jobs.directory / "topology.yml")
    assert next(n for n in planned.nodes if n.id == "guest").name == "draft-guest"
    assert live_backend.plane.topologies["three-classes"] == load_topology(original)
    assert jobs.jobs()[0]["action"] == "plan" and not live_backend.plane.deployments


def test_mixed_rows_report_endpoint_direction_and_preserve_missing_values():
    from polmon.client.formatting import format_bytes
    from polmon.client.pages.vm import _guest_rows

    sample = {
        "nodes": {"guest": {"interface_perspective": "host_tap",
                            "interfaces": {"eth0": {"rx_bytes": 12, "tx_bytes": 50}}}},
        "mixed": {"peers": {
            "peer": {"fidelity": "l1", "interfaces": {
                "eth0": {"rx_bytes": 0, "tx_bytes": 10}, "eth1": {"rx_bytes": 0},
            }},
            "synthetic": {"fidelity": "l0", "interfaces": None},
        }},
    }
    rows = _guest_rows({"result": {"sample": sample}})
    assert [row[0] for row in rows] == ["L2 · guest", "L1 · peer", "L0 · synthetic"]
    assert rows[0][-2:] == [format_bytes(50), format_bytes(12)]
    assert rows[1][-2:] == [format_bytes(0), "—"]
    assert rows[2][-2:] == ["—", "—"]


def test_run_fills_the_guest_table(window, qtbot, live_backend, tmp_path, monkeypatch) -> None:
    install_fake(live_backend, tmp_path)
    page = open_page(qtbot, window, live_backend)
    qtbot.waitUntil(lambda: page.view.state == "content", timeout=10_000)
    page.run_button.click()
    qtbot.waitUntil(lambda: page.job_badge.status == "succeeded", timeout=30_000)
    qtbot.waitUntil(lambda: page.guests.rowCount() == 2, timeout=10_000)
    assert page.jobs.rowCount() == 1
    assert page.summary.text() and page.summary.text() != str(page.summary.toolTip())
    assert not window.context.busy
    path = tmp_path / "vm.json"
    monkeypatch.setattr(window.context, "ask_save", lambda *_: path)
    page.jobs.selectRow(0)
    page.export_job.click()
    document = json.loads(path.read_text())
    assert document["archived"] and "stderr_tail" not in document
    assert document["result"]["probes"]["alpha"] == [True]


def test_failed_job_reports_the_addon_code(window, qtbot, live_backend, tmp_path) -> None:
    install_fake(live_backend, tmp_path, behavior="fail")
    page = open_page(qtbot, window, live_backend)
    qtbot.waitUntil(lambda: page.view.state == "content", timeout=10_000)
    page.run_button.click()
    qtbot.waitUntil(lambda: page.job_badge.status == "failed", timeout=30_000)
    assert "vm.host_memory" not in page.job_detail.text()
    assert page.guests_state.state == "empty"


def test_archived_inputs_preserve_mixed_nodes_without_switching_privilege(
    window, qtbot, live_backend, tmp_path
):
    jobs = install_fake(live_backend, tmp_path)
    topology = load_topology(Path(__file__).parents[2] / "examples/topologies/three-classes.yml")
    config = {
        "topology": topology.model_dump(mode="json", by_alias=True),
        "legacy_vm_nodes": [], "mode": "netns", "hold_seconds": 30,
        "image_sha256": vm_module.MANIFEST["sha256"],
        "limits": {"disk_mb": 1536, "memory_mb": 320, "checkpoint": True, "vcpus": 1},
    }
    digest = hashlib.sha256(json.dumps(config, sort_keys=True, separators=(",", ":")).encode())
    record = vm_module.VMJob("a123456789ab", vm_module.VMRequest(action="run", mode="netns"), None)
    record.state = "succeeded"
    record.result = {"configuration": config, "configuration_sha256": digest.hexdigest()}
    jobs._archive(record)
    live_backend.plane.vm = VMJobs(
        jobs.directory, command=jobs._command, environment=jobs._environment,
        bundled=jobs._bundled, available=lambda: True,
    )
    page = open_page(qtbot, window, live_backend)
    qtbot.waitUntil(lambda: page.jobs.rowCount() == 1, timeout=10000)
    page.jobs.selectRow(0)
    page.recreate.click()
    qtbot.waitUntil(lambda: page.memory.value() == 320, timeout=10000)
    assert page.checkpoint.isChecked() and page.disk.value() == 1536 and page.hold.value() == 30
    assert page.mode.currentData() == "userns" and page.jobs.rowCount() == 1
    page.plan_button.click()
    qtbot.waitUntil(lambda: page.jobs.rowCount() == 2, timeout=10000)
    assert load_topology(jobs.directory / "topology.yml") == topology


def test_vm_history_uses_saved_samples_and_breaks_chart_on_restore(
    window, qtbot, live_backend, tmp_path
):
    jobs = install_fake(live_backend, tmp_path)
    evidence = Path(__file__).parents[2] / "docs/evidence/gui-kvm-laptop/jobs.json"
    saved = json.loads(evidence.read_bytes())["jobs"][0]
    record = vm_module.VMJob(saved["job_id"], vm_module.VMRequest(action="run"), None)
    record.state = "succeeded"
    record.result = saved["result"]
    jobs._archive(record)
    live_backend.plane.vm = VMJobs(
        jobs.directory, command=jobs._command, environment=jobs._environment,
        bundled=jobs._bundled, available=lambda: True,
    )
    page = open_page(qtbot, window, live_backend)
    qtbot.waitUntil(lambda: page.jobs.rowCount() == 1, timeout=10000)
    page.jobs.selectRow(0)
    page.history_button.click()
    view = window.pages["analytics"]
    assert window.current_page == view and not view.timer.isActive()
    assert view.data["job_id"] == record.job_id
    assert view.table.rowCount() == 3 and view.node.count() == 3
    samples = view.data["samples"]
    assert samples[1]["nodes"][0]["cpu_percent"] is not None
    assert samples[-1]["nodes"][0]["cpu_percent"] is None
    assert samples[-1]["nodes"][2]["rss_bytes"] is None
    assert view.plot.svg.count("<circle") == 4 and view.plot.svg.count("<line") == 2
    view.metric_box.setCurrentIndex(view.metric_box.findData("cpu_percent"))
    assert view.plot.svg.count("<circle") == 2 and view.plot.svg.count("<line") == 1
    view.metric_box.setCurrentIndex(view.metric_box.findData("rx_bytes"))
    assert view.plot.svg.count("<circle") == 4
    view.metric_box.setCurrentIndex(view.metric_box.findData("overlay_allocated_bytes"))
    assert view.plot.svg.count("<circle") == 4
    view.node.setCurrentIndex(1)
    assert not view.plot.svg and not view.save_graph.isEnabled()
    view.refresh_button.click()
    qtbot.waitUntil(lambda: "samples" in view.data, timeout=10000)
    assert view.timer.isActive() and "job_id" not in view.data


def test_reconnected_window_stops_existing_vm_job(window, qtbot, live_backend, tmp_path):
    jobs = install_fake(live_backend, tmp_path, behavior="hang")
    job = jobs.start(vm_module.VMRequest(action="run", hold_seconds=60))
    page = open_page(qtbot, window, live_backend)
    qtbot.waitUntil(page.cancel_button.isEnabled, timeout=10000)
    assert not window.context.busy
    page.cancel_button.click()
    qtbot.waitUntil(lambda: jobs.job(job["job_id"])["state"] == "cancelled", timeout=30000)
    qtbot.waitUntil(page.run_button.isEnabled, timeout=10000)
    assert not page.cancel_button.isEnabled()


def test_canvas_simulation_and_vm_review(window, qtbot, live_backend, tmp_path):
    install_fake(live_backend, tmp_path)
    connect(qtbot, window, live_backend)
    wait_connected(qtbot, window)
    window.dashboard.workspace.click()
    dialog = window.pages["topologies"].canvas_dialog
    model = dialog.studio.model
    a, b = model.add_node("l2"), model.add_node("l2")
    model.connect_devices(("node", a), ("node", b), "eth0", "eth0")
    dialog.simulate.click()
    view = dialog.model_view
    view.scenario.setCurrentIndex(1)
    for _ in range(5):
        view.next.click()
    assert view.trace.text().split(" → ") == [a, "link-1", b, "link-1", a]
    assert view.ports.rowCount() == 0
    dialog.preview.close()
    dialog.launch.click()
    page = window.pages["vm"]
    qtbot.waitUntil(page.run_button.isEnabled, timeout=10000)
    assert page.lab_topology.currentData() == "@draft"
    assert [n["id"] for n in page.draft["nodes"]] == [a, b]


def test_packet_changes_use_guest_direction_and_skip_resets(qtbot):
    from polmon.client.pages.live_lab import LiveLab

    lab = LiveLab()
    qtbot.addWidget(lab)
    topology = load_topology(Path("examples/topologies/l2-guests.yml"))

    def show(rx, tx):
        node = {"interfaces": {"eth0": {"rx_packets": rx, "tx_packets": tx}}}
        lab.update_sample({
            "topology": topology.model_dump(mode="json", by_alias=True),
            "sample": {"sampled_at": 1000, "nodes": {"alpha": node}},
        })

    show(10, 4)
    show(14, 5)
    show(0, 0)
    assert len(lab.events) == 1
    assert lab.events[0][2:] == (1, 4)
    show(2, 1)
    report = lab.counter_report()
    assert not report["individual_packets_available"]
    assert report["origin"] == "host_tap" and report["perspective"] == "guest"
    latest, reset, initial = report["intervals"]
    assert reset["reset"] and reset["rx"] is None and reset["tx"] is None
    assert (latest["rx"], latest["tx"]) == (1, 2)
    assert (initial["rx"], initial["tx"]) == (1, 4)
    show(None, None)
    show(90, 90)
    assert len(lab.counter_report()["intervals"]) == 3
    lab.build({})
    assert not lab.save_counters.isEnabled() and not lab.intervals


def test_running_job_can_be_cancelled(window, qtbot, live_backend, tmp_path) -> None:
    install_fake(live_backend, tmp_path, behavior="hang")
    page = open_page(qtbot, window, live_backend)
    qtbot.waitUntil(lambda: page.view.state == "content", timeout=10_000)
    page.run_button.click()
    qtbot.waitUntil(lambda: page.cancel_button.isEnabled(), timeout=10_000)
    assert not page.run_button.isEnabled()
    page.cancel_button.click()
    qtbot.waitUntil(lambda: page.job_badge.status == "cancelled", timeout=30_000)
    qtbot.waitUntil(lambda: page.run_button.isEnabled(), timeout=10_000)


def test_held_guest_view_is_read_only_and_cleared_on_cancel(
    window, qtbot, live_backend, tmp_path
):
    install_fake(live_backend, tmp_path, behavior="hang")
    page = open_page(qtbot, window, live_backend)
    qtbot.waitUntil(page.run_button.isEnabled, timeout=10_000)
    page.hold.setValue(30)
    page.run_button.click()
    qtbot.waitUntil(page.display_button.isEnabled, timeout=10_000)
    page.display_button.click()
    viewer = page.viewer
    qtbot.waitUntil(lambda: viewer.console.toPlainText() == "boot log", timeout=10_000)
    assert viewer.console.isReadOnly()
    assert viewer.screen.pixmap().toImage().pixelColor(0, 0).name() == "#ff0000"
    page.cancel_button.click()
    qtbot.waitUntil(lambda: not viewer.isVisible(), timeout=10_000)
    assert not viewer.timer.isActive() and not viewer.views and not viewer.console.toPlainText()
