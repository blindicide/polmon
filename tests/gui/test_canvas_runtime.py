"""Управление только тем стендом, которому соответствует открытая схема."""

from conftest import connect, l0_topology, wait_connected

from polmon.client.i18n import tr


def test_canvas_start_reconnect_and_stop(window, qtbot, live_backend):
    connect(qtbot, window, live_backend)
    wait_connected(qtbot, window)
    window.navigate("topologies")
    page = window.pages["topologies"]
    page.set_source(l0_topology(), "lab.yml")
    page.open_canvas()
    dialog = page.canvas_dialog
    runtime = dialog.runtime
    qtbot.waitUntil(runtime.start.isEnabled, timeout=10000)
    runtime.start.click()
    qtbot.waitUntil(runtime.stop.isEnabled, timeout=15000)
    instance = runtime.instance
    assert instance and not dialog.launch.isEnabled()
    node = dialog.studio.items["node", "sensor-1"]
    node.setSelected(True)
    assert not runtime.console.isVisible()
    assert tr("canvas.active") in node.caption.text()
    dialog.studio.model.add_node("l0")
    assert not runtime.stop.isEnabled()
    qtbot.waitUntil(lambda: runtime.status.text() == tr("canvas.different"), timeout=10000)
    assert not runtime.start.isEnabled()
    dialog.studio.model.undo_stack.undo()
    qtbot.waitUntil(runtime.stop.isEnabled, timeout=10000)
    window.disconnect_backend()
    assert not runtime.stop.isEnabled()
    connect(qtbot, window, live_backend)
    wait_connected(qtbot, window)
    qtbot.waitUntil(runtime.stop.isEnabled, timeout=10000)
    assert runtime.instance == instance
    runtime.stop.click()
    qtbot.waitUntil(runtime.start.isEnabled, timeout=15000)
    assert "vm.stop" in window.asked
    assert not live_backend.plane.deployments
    dialog.reject()
