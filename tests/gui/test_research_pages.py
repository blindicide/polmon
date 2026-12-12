import json

from conftest import connect, l0_topology, ping_scenario, wait_connected

from polmon.client.pages.analytics import graph


def test_reference_suite_runs_without_deployment(window, qtbot, live_backend):
    connect(qtbot, window, live_backend)
    wait_connected(qtbot, window)
    window.navigate("scenarios")
    page = window.pages["scenarios"]
    page.document_tabs.setCurrentIndex(2)
    page.evaluate.click()
    qtbot.waitUntil(lambda: page.reference_case.count() == 12)
    assert page.reference_result["passed"] == 12
    page.reference_case.setCurrentText("congestion")
    assert '"rejected": 4' in page.reference_detail.toPlainText()
    assert not live_backend.plane.deployments


def test_pair_and_reconstruct_l0_runs(window, qtbot, live_backend, tmp_path, monkeypatch):
    plane = live_backend.plane
    plane.load_topology(l0_topology())
    for identifier in ("first", "second"):
        plane.deploy("hybrid-small")
        plane.run_experiment(identifier, "hybrid-small", ping_scenario(cleanup="always"))
    connect(qtbot, window, live_backend)
    wait_connected(qtbot, window)
    window.navigate("comparison")
    page = window.pages["comparison"]
    qtbot.waitUntil(page.compare.isEnabled)
    page.compare.click()
    qtbot.waitUntil(lambda: page.actions.rowCount() == 1)
    assert page.result["status"] == "compared"
    assert page.metrics.rowCount() == 4
    assert "ARP" in page.plot.svg and "ICMP" in page.plot.svg
    assert page.save_plot.isEnabled()
    path = tmp_path / "input.yml"
    monkeypatch.setattr(window.context, "ask_save", lambda *_: path)
    page.inputs["scenario"].click()
    qtbot.waitUntil(path.exists)
    assert "gui-ping" in path.read_text()
    page.candidate.setCurrentIndex(page.reference.currentIndex())
    assert not page.save.isEnabled() and not page.compare.isEnabled()
    assert not page.plot.svg and not page.save_plot.isEnabled()
    window.navigate("traffic")
    inspector = window.pages["traffic"]
    qtbot.waitUntil(inspector.inspect.isEnabled)
    inspector.protocol.setCurrentText("ICMP")
    inspector.inspect.click()
    qtbot.waitUntil(lambda: inspector.flows.rowCount() == 2)
    assert inspector.packets.rowCount() == 2 and "sensor-1" in inspector.plot.svg
    inspector.fields["node"].setText("absent")
    assert not inspector.plot.svg and inspector.packets.rowCount() == 0


def test_optimizer_and_resource_history_with_live_api(window, qtbot, live_backend):
    live_backend.plane.load_topology(l0_topology())
    connect(qtbot, window, live_backend)
    wait_connected(qtbot, window)
    window.navigate("optimizer")
    page = window.pages["optimizer"]
    page.method.setCurrentIndex(1)
    page.calculate.click()
    qtbot.waitUntil(lambda: bool(page.output.toPlainText()), timeout=10000)
    result = json.loads(page.output.toPlainText())
    assert result["allocation"]["c"]["class"] == "l2" and result["optimal"]
    qtbot.waitUntil(page.load.isEnabled)
    page.load.click()
    qtbot.waitUntil(lambda: "hybrid-small" in page.source.toPlainText())
    page.calculate.click()
    qtbot.waitUntil(page.save.isEnabled)
    assert "hybrid-small" in page.proposal
    page.source.insertPlainText(" ")
    assert not page.save.isEnabled()
    window.navigate("analytics")
    history = window.pages["analytics"]
    qtbot.waitUntil(lambda: history.table.rowCount() > 0, timeout=10000)
    assert history.data["samples"][0]["sequence"] >= 1
    assert history.save.isEnabled()


def test_chart_preserves_missing_data_and_escapes_title():
    def sample(second, rss, gap=False):
        return {
            "timestamp": f"2026-01-01T00:00:0{second}+00:00", "sampling_gap": gap,
            "nodes": [{"deployment": "lab", "node_uuid": "id", "rss_bytes": rss}],
        }

    data = [sample(0, 0), sample(1, None), sample(2, 300), sample(5, 400, True), sample(6, 70)]
    svg = graph(data, ("lab", "id"), "A < B")
    assert svg.count("<line ") == 1 and svg.count("<circle ") == 4
    assert "A &lt; B" in svg
    assert not graph(data, ("lab", "absent"), "test")
