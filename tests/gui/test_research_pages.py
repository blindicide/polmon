import json

from conftest import connect, wait_connected

from polmon.client.pages.analytics import graph


def test_optimizer_and_resource_history_with_live_api(window, qtbot, live_backend):
    connect(qtbot, window, live_backend)
    wait_connected(qtbot, window)
    window.navigate("optimizer")
    page = window.pages["optimizer"]
    page.method.setCurrentIndex(1)
    page.calculate.click()
    qtbot.waitUntil(lambda: bool(page.output.toPlainText()), timeout=10000)
    result = json.loads(page.output.toPlainText())
    assert result["allocation"]["c"]["class"] == "l2" and result["optimal"]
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
