import json

import pytest
from PySide6.QtCore import Qt

from polmon.client.i18n import tr
from polmon.scenarios.timeline import Experiment, simulate


@pytest.mark.parametrize(("kind", "value", "outcome"), [
    (Experiment.LOSS, 3, "lost"),
    (Experiment.SLOW_HTTP, 415, "slow"),
    (Experiment.DNS, 52, "mismatch"),
])
def test_extra_models(window, kind, value, outcome):
    from polmon.scenarios.replay import parse_replay

    window.navigate("topologies")
    page = window.pages["topologies"]
    page.new_topology()
    dialog = page.canvas_dialog
    dialog.studio.pair.click()
    dialog.scenarios.click()
    player = dialog.player
    player.kind.setCurrentIndex(player.kind.findData(kind.value))
    param, field, _ = player.options[kind]
    assert field.isVisible()
    field.setValue(value)
    player.slider.setValue(4)
    assert player.events[player.index].outcome == outcome
    assert player.summary.text()
    saved = parse_replay(player.report().encode())
    assert getattr(saved, param) == value
    field.setValue(value + 1)
    player.restore(saved)
    assert field.value() == value
    assert player.events[-1].phase == "recovery"
    dialog.accept()


def test_synthetic_timeline_boundaries():
    outage = simulate(Experiment.AVAILABILITY, 1, 2)
    assert [e.reachable for e in outage] == [True, False, False, True, True, True]
    service = simulate(Experiment.HTTP, 1, 2)
    assert all(e.reachable for e in service)
    assert [e.http_status for e in service] == [200, None, None, 200, 200, 200]
    limited = simulate(Experiment.THROUGHPUT, 1, 2, 4)
    assert [e.delivered_mbps for e in limited] == [10, 4, 4, 10, 10, 10]
    assert limited == simulate(Experiment.THROUGHPUT, 1, 2, 4)


def test_offline_canvas_playback(window, qtbot, tmp_path, monkeypatch):
    window.navigate("topologies")
    page = window.pages["topologies"]
    page.new_topology()
    dialog = page.canvas_dialog
    dialog.studio.pair.click()
    draft = page.source()
    dialog.scenarios.click()
    player = dialog.player
    assert player.isVisible() and not dialog.studio.isVisible()
    assert player.table.rowCount() == 10 and player.index == -1
    assert player.network == "link-1"
    player.step.click()
    assert player.index == 0 and tr("player.reply") in player.details.text()
    player.play.click()
    qtbot.waitUntil(lambda: player.index == 1, timeout=3000)
    player.pause.click()
    assert not player.timer.isActive() and player.index == 1
    player.table.selectRow(3)
    target = player.target.currentText()
    assert player.lab.links[target, "eth0"].pen().style() == Qt.PenStyle.DashLine
    assert tr("player.timeout") in player.details.text()
    player.kind.setCurrentIndex(1)
    assert player.index == -1
    player.slider.setValue(4)
    assert tr("player.refused") in player.details.text()
    assert player.lab.links[target, "eth0"].pen().style() == Qt.PenStyle.SolidLine
    player.kind.setCurrentIndex(2)
    player.limit.setValue(5)
    player.start.setValue(2)
    player.duration.setValue(1)
    assert player.table.rowCount() == 6 and player.limit.isVisible()
    player.slider.setValue(3)
    assert "5" in player.details.text()
    window.set_language("en")
    assert player.index == 2 and "Limited" in player.details.text()
    path = tmp_path / "events.json"
    monkeypatch.setattr(page.context, "ask_save", lambda *_: path)
    player.export.click()
    report = json.loads(path.read_text())
    assert report["simulated"] and report["scenario"] == "throughput"
    assert report["events"][2]["delivered_mbps"] == 5
    assert report["topology"]["id"] == dialog.studio.model.document["id"]
    player.slider.setValue(6)
    assert not player.step.isEnabled()
    player.play.click()
    assert player.index == 0 and player.timer.isActive()
    player.lab.devices[player.source.currentText()].setSelected(True)
    assert not player.events and not player.timer.isActive() and not player.play.isEnabled()
    player.target.setCurrentText(target)
    player.play.click()
    dialog.back.click()
    assert dialog.studio.isVisible() and not player.timer.isActive()
    assert page.source() == draft
    dialog.scenarios.click()
    player.play.click()
    dialog.accept()
    assert not player.timer.isActive()


def test_unlinked_devices_do_not_simulate(window, qtbot):
    window.navigate("topologies")
    page = window.pages["topologies"]
    page.new_topology()
    dialog = page.canvas_dialog
    for level in ("l0", "l2"):
        dialog.studio.model.add_node(level)
    dialog.scenarios.click()
    player = dialog.player
    assert not player.export.isEnabled() and not player.step.isEnabled()
    assert player.details.text() == tr("vm.model.unreachable")
    dialog.reject()
    assert dialog.studio.isVisible()
    dialog.close()


def test_segment_switch_and_end_of_playback(qtbot):
    from polmon.client.pages.scenario_player import ScenarioPlayer
    from polmon.client.studio import TopologyStudioModel

    model = TopologyStudioModel()
    qtbot.addWidget(model)
    a, b = model.add_node("l1"), model.add_node("l2")
    for network in ("first", "second"):
        model.add_network(network)
        model.connect(a, network)
        model.connect(b, network)
    player = ScenarioPlayer()
    qtbot.addWidget(player)
    player.build(model.document)
    player.segment.setCurrentText("second")
    for node in model.document["nodes"]:
        ip = node["interfaces"][1]["ipv4"]
        assert ip in player.details.text()
        assert ip in player.lab.devices[node["id"]].caption.text()
    player.kind.setCurrentIndex(2)
    player.timer.setInterval(45)
    player.play.click()
    qtbot.waitUntil(lambda: not player.timer.isActive(), timeout=3000)
    assert player.index == len(player.events) - 1
    assert "68" in player.summary.text() and "100" in player.summary.text()
    assert player.dot.isVisible()
    player.rewind.click()
    assert not player.dot.isVisible() and player.index == -1


def test_import_from_blank_canvas_preserves_draft(window, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    window.navigate("topologies")
    page = window.pages["topologies"]
    page.new_topology()
    dialog = page.canvas_dialog
    dialog.studio.pair.click()
    dialog.scenarios.click()
    player = dialog.player
    player.kind.setCurrentIndex(2)
    player.start.setValue(7)
    player.limit.setValue(6)
    player.source.setCurrentIndex(1)
    player.target.setCurrentIndex(0)
    path = tmp_path / "saved.json"
    path.write_text(player.report())
    saved = json.loads(path.read_text())
    dialog.back.click()
    dialog.studio.model.undo_stack.undo()
    draft = page.source()
    dialog.scenarios.click()
    assert not player.events
    monkeypatch.setattr(page.context, "ask_open", lambda *_: path)
    player.kind.setCurrentIndex(0)
    player.load.click()
    assert player.origin.isVisible() and not player.timer.isActive()
    assert player.index == -1 and player.start.value() == 7 and player.limit.value() == 6
    restored = json.loads(player.report())
    for key in ("source", "target", "network", "scenario", "events"):
        assert restored[key] == saved[key]
    player.step.click()
    path.write_text("{")
    errors = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: errors.append(args[-1]))
    player.load.click()
    assert errors == [tr("player.invalid")]
    assert player.index == 0 and json.loads(player.report()) == restored
    dialog.back.click()
    assert page.source() == draft and dialog.studio.model.undo_stack.canRedo()
    dialog.studio.model.undo_stack.redo()
    assert len(dialog.studio.model.document["nodes"]) == 2
    dialog.close()


def test_invalid_simulation_is_rejected_before_save(window, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    window.navigate("topologies")
    page = window.pages["topologies"]
    page.new_topology()
    dialog = page.canvas_dialog
    dialog.studio.pair.click()
    dialog.scenarios.click()
    player = dialog.player
    original = player.report()
    monkeypatch.setattr(player, "report", lambda: original.replace("shared-segment-v1", "other"))
    errors = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: errors.append(args[-1]))
    monkeypatch.setattr(page.context, "ask_save", lambda *_: errors.append("unexpected"))
    player.export.click()
    assert errors == [tr("player.unsavable")]
    dialog.accept()
