"""Проверки локальных проектов без подключения к стенду."""

import json
from pathlib import Path
from uuid import UUID

import pytest
import yaml

from polmon.client.projects import LabProject, ProjectError

EXAMPLES = Path(__file__).parents[2] / "examples"
TOPOLOGY = (EXAMPLES / "topologies/scenario-studio.yml").read_text("utf-8")
SCENARIO = (EXAMPLES / "scenarios/operator-authored.yml").read_text("utf-8")


def test_project_round_trip_and_atomic_save(tmp_path):
    path = tmp_path / "стенд.polmon"
    saved = LabProject(TOPOLOGY, SCENARIO, ("run-123",)).save(path)
    assert LabProject.read(path) == saved
    nodes = yaml.safe_load(saved.topology)["nodes"]
    assert len({UUID(n["uuid"]) for n in nodes}) == 2
    assert saved.scenario == SCENARIO
    assert saved.save(path) == saved
    original = path.read_bytes()
    for bad in ("scenario-studio", "client", "web"):
        with pytest.raises(ProjectError, match="scenario_error"):
            LabProject(TOPOLOGY, SCENARIO.replace(bad, "absent")).save(path)
        assert path.read_bytes() == original


@pytest.mark.parametrize("changes", [
    {"format": "unknown"}, {"unknown": True}, {"reports": ["../other"]},
    {"reports": ["a", "a"]}, {"reports": [{}]}, {"topology": None},
    {"topology": "id: &id x\nnodes: [*id]"}, {"scenario": ["unexpected"]},
    {"topology": TOPOLOGY + "\nid: duplicate\n"},
    {"scenario": SCENARIO.replace("seconds: 0.1", "seconds: []")},
])
def test_reject_invalid_project(tmp_path, changes):
    path = tmp_path / "lab.polmon"
    LabProject(TOPOLOGY).save(path)
    path.write_text(json.dumps(json.loads(path.read_bytes()) | changes), "utf-8")
    with pytest.raises(ProjectError):
        LabProject.read(path)


def test_project_window(window, monkeypatch, tmp_path):
    path = tmp_path / "lab.polmon"
    monkeypatch.setattr(window.context, "ask_save", lambda *_: path.with_suffix(""))
    monkeypatch.setattr(window.context, "ask_open", lambda *_: path)
    monkeypatch.setattr("polmon.client.mainwindow.confirm", lambda *_: True)
    top = window.pages["topologies"]
    page = window.pages["scenarios"]
    top.set_source(TOPOLOGY, "lab.yml")
    page.set_source(SCENARIO, "steps.yml")
    page.run_source = page.source()
    page.last_record = {"experiment_id": "test-1"}
    window._project_report_menu()
    window.project_menu.actions()[0].trigger()
    window.save_project()
    saved = LabProject.read(path)
    assert saved.reports == ("test-1",)
    assert saved == window._project()
    assert top.path is page.path is None
    assert "lab.polmon" in window.windowTitle() and "•" not in window.windowTitle()
    page.editor.clear()
    assert "•" in window.windowTitle()
    with monkeypatch.context() as patch:
        patch.setattr("polmon.client.mainwindow.confirm", lambda *_: False)
        window.open_project()
        assert not page.source()
        assert not window.close()
    monkeypatch.setattr(window.context, "run", lambda *_a, **_kw: pytest.fail("Запуск задания"))
    window.open_project()
    assert window._project() == saved and "•" not in window.windowTitle()
    assert page.last_record is None and not page.run_source
    assert page.step_editor.steps.count() == 4
    assert not top._auto.isActive() and not page._auto.isActive()
    path.write_text("{}", "utf-8")
    window.open_project()
    assert window._project() == saved


def test_new_project_mixed_canvas(window, monkeypatch, tmp_path):
    monkeypatch.setattr("polmon.client.mainwindow.confirm", lambda *_: True)
    original = tmp_path / "old.polmon"
    previous = LabProject(TOPOLOGY, SCENARIO, ("run-123",)).save(original)
    window._replace_project(original, previous)
    window.new_project_action.trigger()
    assert window.project_path is None and not window.project_reports
    assert not window.pages["scenarios"].step_editor.target.text()
    page = window.pages["topologies"]
    dialog = page.canvas_dialog
    dialog.studio.mixed.click()
    dialog.accept()
    new = tmp_path / "new.polmon"
    monkeypatch.setattr(window.context, "ask_save", lambda *_: new)
    window.save_project()
    assert LabProject.read(original) == previous
    mixed = LabProject.read(new)
    assert not mixed.scenario and not mixed.reports
    assert len(yaml.safe_load(mixed.topology)["nodes"]) == 3
    monkeypatch.setattr(window.context, "ask_open", lambda *_: new)
    window.open_project()
    page.open_canvas()
    assert dialog.studio.model.source() == mixed.topology
    dialog.reject()
