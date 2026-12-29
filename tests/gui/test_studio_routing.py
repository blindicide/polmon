"""Маршрут между двумя сегментами и изоляция при повторном запуске."""

import os
import time

import pytest
import yaml
from PySide6.QtWidgets import QInputDialog

from polmon.backends.namespace.backend import NamespaceBackend
from polmon.backends.namespace.runner import CommandResult, CommandRunner
from polmon.client.projects import LabProject
from polmon.client.studio import TopologyStudio
from polmon.core.errors import ConfigurationError
from polmon.scenarios import ScenarioEngine, parse_scenario
from polmon.scenarios.executors import NamespaceScenarioExecutor
from polmon.topology import parse_topology


@pytest.fixture
def studio(qtbot, monkeypatch):
    editor = TopologyStudio()
    qtbot.addWidget(editor)
    editor.show()
    editor.segments.click()
    monkeypatch.setattr(QInputDialog, "getItem", lambda *args: (args[3][0], True))
    return editor


def test_route_edit_and_reopen(studio, tmp_path):
    model = studio.model
    before = model.source()
    assert studio.route.isVisible() and not parse_topology(before).http_route
    studio.route.click()
    enabled = model.source()
    route = parse_topology(enabled).http_route
    assert (route.source, route.router, route.target, route.service) == (
        "l1-1", "l1-2", "l1-3", "web"
    )
    path = tmp_path / "routed.polmon"
    LabProject(enabled).save(path)
    studio.route.click()
    assert model.source() == before
    model.undo_stack.undo()
    assert model.source() == enabled
    model.set_http_services(route.target, [])
    assert not parse_topology(model.source()).http_route
    studio.set_source(LabProject.read(path).topology)
    assert model.source() == enabled
    model.delete_nodes({route.router})
    assert "http_route" not in model.document
    model.undo_stack.undo()
    assert model.source() == enabled


@pytest.mark.parametrize("change", [
    {"source": "missing"}, {"target": "l1-1"}, {"router": "l1-3"}, {"service": "missing"},
])
def test_invalid_route_rejected(studio, change):
    studio.route.click()
    data = yaml.safe_load(studio.model.source())
    data["http_route"].update(change)
    with pytest.raises(ConfigurationError):
        parse_topology(yaml.safe_dump(data))
    with pytest.raises(ValueError, match="invalid_http_route"):
        studio.model.set_http_route(data["http_route"])


def test_filter_failure_rolls_back_before_forwarding(studio, monkeypatch):
    studio.route.click()
    lab = parse_topology(studio.model.source())
    calls = []

    def run(command, **kwargs):
        calls.append((command, kwargs.get("input") or ""))
        if "nft" in command:
            raise RuntimeError("nft")
        return CommandResult("", "", 0)

    runner = CommandRunner()
    monkeypatch.setattr(runner, "run", run)
    backend = NamespaceBackend(runner=runner, require_linux=False)
    monkeypatch.setattr("shutil.which", lambda _: None)
    with pytest.raises(ConfigurationError, match="nft"):
        backend.validate(lab)
    assert not calls
    monkeypatch.setattr("shutil.which", lambda tool: tool)
    backend.validate(lab)
    with pytest.raises(RuntimeError, match="nft"):
        backend.create(lab)
    assert all("sysctl" not in cmd and "route add" not in text for cmd, text in calls)
    assert calls[-1][1].count("netns del") == 3
    assert not backend.created_namespaces and not backend.created_bridges


def generate_scenario(window, text, monkeypatch):
    monkeypatch.setattr("polmon.client.pages.scenarios.confirm", lambda *_: True)
    window.navigate("topologies")
    page = window.pages["topologies"]
    page.set_source(text, "lab.yml")
    page.open_canvas()
    page.canvas_dialog.studio.route_check.click()
    return parse_scenario(window.pages["scenarios"].source())


def test_scenario_from_canvas(window, studio, monkeypatch):
    for allowed in (False, True):
        source = studio.model.source()
        scenario = generate_scenario(window, source, monkeypatch)
        ScenarioEngine().validate_against(scenario, parse_topology(source))
        assert [step.source for step in scenario.sequence] == ["l1-2", "l1-1"]
        assert [condition.equals for condition in scenario.success_conditions] == [True, allowed]
        assert window.pages["scenarios"].path is None
        studio.route.click()


class PrivateRunner(CommandRunner):
    """В одноразовом userns нет sudo и запрещён системный вызов setgroups."""

    def run(self, command, *, privileged=False, **kwargs):
        return super().run(self._private(command), **kwargs)

    def start(self, command, *, privileged=False, **kwargs):
        return super().start(self._private(command), **kwargs)

    @staticmethod
    def _private(command):
        return ["--keep-groups" if arg == "--clear-groups" else arg for arg in command]


@pytest.mark.skipif(os.getenv("POLMON_PRIVATE_ROUTING") != "1", reason="Нужен отдельный userns")
def test_live_routed_service(studio, tmp_path, window, monkeypatch):
    runner = PrivateRunner()
    assert os.getuid() == 0 and len(runner.run(["ip", "-o", "link"]).stdout.splitlines()) == 1
    server = studio.model.document["nodes"][2]
    web = server["services"][0]
    studio.model.set_http_services(server["id"], [web, web | {"id": "other", "port": 8081}])
    isolated = studio.model.source()
    studio.route.click()
    path = tmp_path / "two.polmon"
    for text, allowed in ((isolated, False), (studio.model.source(), True), (None, True)):
        if text is None:
            project = LabProject.read(path)
            lab = parse_topology(project.topology)
            scenario = parse_scenario(project.scenario)
        else:
            lab = parse_topology(text)
            scenario = generate_scenario(window, text, monkeypatch)
            if allowed:
                LabProject(text, window.pages["scenarios"].source()).save(path)
        client, router, server = lab.nodes
        address = str(server.interfaces[0].ipv4)
        backend = NamespaceBackend(runner=runner)
        backend.validate(lab)
        try:
            backend.create(lab)
            backend.start()
            for port in (8080, 8081):
                deadline = time.monotonic() + 5
                while not backend.probe_tcp(router.id, address, port):
                    assert time.monotonic() < deadline
                    time.sleep(0.05)
            assert not backend.probe_tcp(client.id, address, 8081)
            for ns in backend.names.namespaces.values():
                assert not runner.run(["ip", "-n", ns, "route", "show", "default"]).stdout
            result = ScenarioEngine().run(
                scenario, lab, NamespaceScenarioExecutor(backend), backend.destroy,
                precondition=lambda _, lab_backend=backend: lab_backend.running and all(
                    process.poll() is None for process in lab_backend.services.values()
                ),
            )
            assert result.status == "succeeded" and result.cleanup_performed
            assert [obs.success for obs in result.observations] == [True, allowed]
        finally:
            backend.destroy()
        assert not runner.run(["ip", "netns", "list"]).stdout
        assert len(runner.run(["ip", "-o", "link"]).stdout.splitlines()) == 1
