from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from polmon.api.control import ControlPlane
from polmon.backend import create_app
from polmon.research.fidelity import PlanRequest, plan
from polmon.topology.io import load_topology, parse_topology

BUDGET = dict(memory_mb=1024, cpu_millicores=2000, disk_mb=8192)


def request(nodes, **kwargs):
    return PlanRequest(nodes=nodes, available=["l0", "l1", "l2"], budget=BUDGET, **kwargs)


def test_assignment_order_independence_and_missing_capabilities():
    nodes = [
        {"id": "c", "required": ["independent_kernel"]},
        {"id": "a", "required": ["icmp"]},
        {"id": "b", "required": ["native_stack"]},
    ]
    heuristic = plan(request(nodes))
    exact = plan(request(nodes[::-1], method="exact"))
    assert heuristic["allocation"] == exact["allocation"]
    assert [s["class"] for s in exact["allocation"].values()] == ["l0", "l1", "l2"]
    assert exact["optimal"] and exact["estimated"]["memory_mb"] == 545
    assert plan(request([{"id": "a", "required": ["snapshot"]}]))["status"] == "infeasible"
    assert plan(request([{"id": "a", "fixed": "l0", "required": ["native_stack"]}]))[
        "status"
    ] == "infeasible"


def test_exact_finds_feasible_assignment_after_greedy_dead_end():
    nodes = [
        {"id": "a", "costs": {"l0": dict(BUDGET, memory_mb=700, disk_mb=0, cpu_millicores=0),
                               "l1": dict(BUDGET, memory_mb=50, disk_mb=8192, cpu_millicores=0)}},
        {"id": "b", "costs": {"l0": dict(BUDGET, memory_mb=500, disk_mb=0, cpu_millicores=0),
                               "l1": dict(BUDGET, memory_mb=600, disk_mb=0, cpu_millicores=0)}},
    ]
    heuristic = request(nodes, capacities={"l2": 0})
    assert plan(heuristic)["status"] == "no_solution_found"
    result = plan(heuristic.model_copy(update={"method": "exact"}))
    assert result["allocation"]["a"]["class"] == "l1"
    assert result["estimated"]["memory_mb"] == 550


def test_search_limit_and_manual_constraints():
    nodes = [{"id": f"n{i}"} for i in range(250)]
    assert plan(request(nodes, method="exact"))["status"] == "not_run"
    with pytest.raises(ValidationError):
        request(nodes, method="manual")
    with pytest.raises(ValidationError):
        request([nodes[0], nodes[0]])
    assert plan(request(nodes, capacities={"l0": 0, "l1": 0}))["status"] == "infeasible"


def test_plan_api_is_advisory_and_does_not_change_runtime(tmp_path):
    with TestClient(create_app(ControlPlane(tmp_path, l0_only=True))) as client:
        body = request([{"id": "vm", "fixed": "l2"}]).model_dump(mode="json")
        response = client.post("/v1/fidelity/plan", json=body)
        assert response.json()["planning_only"]
        assert not client.get("/v1/health").json()["capabilities"]["l2"]
        assert client.get("/v1/topologies").json() == []


def test_optimizer_preserves_services_and_identity_in_importable_proposal():
    topology = load_topology(Path(__file__).parents[2] / "examples/topologies/three-classes.yml")
    nodes = [{"id": n.id} for n in topology.nodes]
    result = plan(request(nodes, topology=topology))
    proposed = parse_topology(result["topology_yaml"])
    assert [n.node_class for n in proposed.nodes] == ["l1", "l1", "l0"]
    assert [n.uuid for n in proposed.nodes] == [n.uuid for n in topology.nodes]
    assert result["execution_path"] == "deployment"
    assert result["rejected"]["guest"]["l0"] == ["static_http"]
    assert topology.nodes[0].node_class == "l2"
    nodes[0]["required"] = ["independent_kernel"]
    assert plan(request(nodes, topology=topology))["execution_path"] == "vm_job"
    with pytest.raises(ValidationError):
        request(nodes[1:], topology=topology)
