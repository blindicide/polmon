from copy import deepcopy
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from polmon.api.control import ControlPlane
from polmon.backend import create_app
from polmon.reporting.records import compare
from polmon.version import __version__

TOPOLOGY = Path(__file__).parents[2] / "examples/topologies/hybrid-small.yml"


def l0_source() -> str:
    source = TOPOLOGY.read_text(encoding="utf-8").replace("class: l1", "class: l0")
    return source.replace(
        """    services:
      - id: web
        protocol: tcp
        port: 8080
        implementation: static_http
""",
        "",
    )


def test_api_validates_loads_deploys_and_resets_l0(tmp_path) -> None:
    client = TestClient(create_app(ControlPlane(tmp_path)))
    assert client.get("/v1/health").json()["version"] == __version__
    validated = client.post("/v1/topologies/validate", json={"yaml": l0_source()})
    assert validated.status_code == 200 and validated.json()["valid"] is True
    loaded = client.post("/v1/topologies", json={"yaml": l0_source()}).json()
    deployed = client.post(f"/v1/deployments/{loaded['topology_id']}")
    assert deployed.status_code == 200
    assert deployed.json()["state"] == "running"
    reset = client.delete(f"/v1/deployments/{loaded['topology_id']}")
    assert reset.json()["state"] == "destroyed"


def test_canvas_can_only_stop_the_original_deployment(tmp_path) -> None:
    client = TestClient(create_app(ControlPlane(tmp_path)))
    path = "/v1/deployments/hybrid-small"
    source = client.post("/v1/topologies/validate", json={"yaml": l0_source()}).json()
    payload = {"yaml": source["normalized_yaml"]}
    first = client.post(path + "/start", json=payload).json()
    assert first["topology_key"] == source["topology_key"]
    assert client.post(path + "/start", json=payload).status_code == 422
    change = {"yaml": payload["yaml"].replace("name: sensor-1", "name: edited")}
    assert client.post("/v1/topologies", json=change).status_code == 422
    stop = f"{path}/instances/{first['instance']}"
    assert client.delete(stop).json()["state"] == "destroyed"
    second = client.post(path + "/start", json=payload).json()
    assert second["instance"] != first["instance"]
    assert client.delete(stop).status_code == 422
    assert client.get(path).json()["instance"] == second["instance"]
    assert client.delete(path).status_code == 200


def test_api_returns_consistent_validation_error(tmp_path) -> None:
    client = TestClient(create_app(ControlPlane(tmp_path)))
    response = client.post("/v1/topologies/validate", json={"yaml": "nodes: nope"})
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "configuration_error"


def test_l0_only_backend_advertises_and_enforces_fidelity(tmp_path) -> None:
    plane = ControlPlane(tmp_path, l0_only=True)
    client = TestClient(create_app(plane))
    health = client.get("/v1/health").json()
    capabilities = dict(health["capabilities"])
    # Виртуальные машины зависят от хоста и не меняют границу L0.
    assert isinstance(capabilities.pop("vm"), bool)
    assert capabilities == {
        "fidelity": "l0_only",
        "l0": True,
        "l1": False,
        "l2": False,
        "hybrid_tap": False,
    }
    hybrid = TOPOLOGY.read_text(encoding="utf-8")
    assert client.post("/v1/topologies", json={"yaml": hybrid}).status_code == 200
    refused = client.post("/v1/deployments/hybrid-small")
    assert refused.status_code == 422
    assert refused.json()["error"]["message"] == (
        "Local backend supports L0 synthetic nodes only; L1/L2 requires a polmon backend on a "
        "Linux host with network namespace privileges."
    )
    l2 = l0_source().replace("id: hybrid-small", "id: needs-l2").replace(
        "class: l0", "class: l2", 1
    )
    assert client.post("/v1/topologies", json={"yaml": l2}).status_code == 200
    l2_refused = client.post("/v1/deployments/needs-l2")
    assert l2_refused.status_code == 422
    assert l2_refused.json()["error"]["message"] == refused.json()["error"]["message"]
    assert plane.deployments == {}


def test_linux_backend_cleanly_refuses_l1_when_host_is_not_ready(tmp_path, monkeypatch) -> None:
    from polmon.api import control as control_module

    checks = {
        "tool_ip": {"ok": False},
        "tool_sudo": {"ok": True},
        "tool_setpriv": {"ok": True},
        "tool_ping": {"ok": True},
        "ping_unprivileged": {"ok": True},
        "passwordless_sudo_ip": {"ok": False},
        "tun_device": {"ok": False},
    }
    monkeypatch.setattr(
        control_module,
        "fidelity_readiness",
        lambda: {"l1_ready": False, "hybrid_ready": False, "checks": checks},
    )
    plane = ControlPlane(tmp_path)
    client = TestClient(create_app(plane))
    l1 = l0_source().replace("id: hybrid-small", "id: needs-l1").replace(
        "class: l0", "class: l1"
    )
    assert client.post("/v1/topologies", json={"yaml": l1}).status_code == 200
    refused = client.post("/v1/deployments/needs-l1")
    assert refused.status_code == 422
    assert refused.json()["error"]["message"] == (
        "L1/hybrid deployment requires a Linux host with iproute2, unprivileged ping, and "
        "passwordless sudo restricted to network namespace operations."
    )
    assert refused.json()["error"]["details"]["unavailable_checks"] == [
        "tool_ip",
        "passwordless_sudo_ip",
    ]
    assert plane.deployments == {}


def test_api_runs_synthetic_experiment_and_returns_telemetry(tmp_path) -> None:
    client = TestClient(create_app(ControlPlane(tmp_path)))
    topology_id = client.post("/v1/topologies", json={"yaml": l0_source()}).json()["topology_id"]
    client.post(f"/v1/deployments/{topology_id}")
    scenario = f"""id: api-ping
required_topology: {topology_id}
initial_conditions: [topology_deployed]
permitted_actions: [icmp_probe]
sequence:
  - id: ping
    kind: icmp_probe
    source: sensor-1
    target: service-1
timeout_seconds: 5
success_conditions:
  - action: ping
    field: success
    equals: true
cleanup_policy: always
"""
    response = client.post(
        "/v1/experiments",
        json={"experiment_id": "api-test", "topology_id": topology_id, "scenario_yaml": scenario},
    )
    assert response.status_code == 200
    assert response.json()["status"] == "succeeded"
    telemetry = client.get("/v1/experiments/api-test/telemetry").json()
    categories = {item["category"] for item in telemetry}
    assert categories >= {"scenario", "network_observation", "resource"}


def test_experiment_can_be_reported_reset_and_repeated(tmp_path) -> None:
    client = TestClient(create_app(ControlPlane(tmp_path)))
    topology_id = client.post("/v1/topologies", json={"yaml": l0_source()}).json()["topology_id"]

    def run(experiment_id: str) -> dict[str, object]:
        deployed = client.post(f"/v1/deployments/{topology_id}")
        assert deployed.status_code == 200
        scenario = f"""id: report-ping
required_topology: {topology_id}
initial_conditions: [topology_deployed]
permitted_actions: [icmp_probe]
sequence:
  - id: ping
    kind: icmp_probe
    source: sensor-1
    target: service-1
timeout_seconds: 5
success_conditions:
  - action: ping
    field: success
    equals: true
failure_conditions:
  - action: ping
    field: success
    equals: false
cleanup_policy: never
"""
        response = client.post(
            "/v1/experiments",
            json={
                "experiment_id": experiment_id,
                "topology_id": topology_id,
                "scenario_yaml": scenario,
            },
        )
        assert response.status_code == 200
        return response.json()

    first = run("repeat-one")
    report = client.get("/v1/experiments/repeat-one/report")
    assert report.status_code == 200
    document = report.json()
    assert document["polmon_version"] == __version__
    assert document["status"] == "succeeded"
    assert document["topology"]["id"] == topology_id
    assert document["scenario"]["id"] == "report-ping"
    html = client.get("/v1/experiments/repeat-one/report/html")
    assert html.headers["content-type"].startswith("text/html")
    assert "repeat-one" in html.text and "report-ping" in html.text
    assert "<svg" in html.text and "sensor-1" in html.text
    printable = html.text.split("<pre>", 1)[0]
    assert "Не сработало" in printable and "Выполнено" in printable
    assert document["reproducibility"]["configuration_sha256"] in printable
    assert "Медиана" in printable and "Пропуски" in printable
    url = "/v1/experiments/repeat-one/traffic"
    traffic = client.get(url, params={"node": "sensor-1", "protocol": "ICMP"}).json()
    assert len(traffic["flows"]) == len(traffic["packets"]) == 2
    assert {flow["source"] for flow in traffic["flows"]} == {"sensor-1", "service-1"}
    assert traffic["time_source"] == "observation_wall_clock"
    assert client.get(url, params={"start_us": 4, "end_us": 2}).status_code == 422
    assert client.get(url, params={"node": "absent"}).json()["packets"] == []
    csv = client.get("/v1/experiments/repeat-one/report/csv")
    assert csv.headers["content-type"].startswith("text/csv")
    assert "report-ping" in csv.text and "expected_vs_actual" in csv.text
    assert document["expected_vs_actual"][0]["matched"] is True
    outcomes = [(item["role"], item["outcome"]) for item in document["expected_vs_actual"]]
    assert outcomes == [("success_requirement", "met"), ("failure_trigger", "not_triggered")]
    markdown = Path(first["reports"]["markdown"]).read_text(encoding="utf-8")
    assert "failure trigger `ping.success == False`: observed `True` — not triggered" in markdown
    assert "MISMATCH" not in markdown
    assert len(document["resource_statistics"]) >= 2
    samples = document["resource_statistics"]
    expected = client.get("/v1/resources").json()["snapshot"]["active_endpoints"]
    assert expected > 0 and all(item["active_endpoints"] == expected for item in samples)
    assert all(item["topology_deployment_seconds"] > 0 for item in samples)
    assert Path(first["reports"]["json"]).is_file()
    assert Path(first["reports"]["markdown"]).is_file()

    reset = client.post("/v1/reset")
    assert reset.json() == {"state": "reset", "deployments_destroyed": 1, "lab_reclaimed": 0}
    second = run("repeat-two")
    assert second["status"] == "succeeded"
    inputs = client.get("/v1/experiments/repeat-one/inputs").json()
    assert inputs["checksum_verified"] and not inputs["dependency_changes"]
    assert "report-ping" in inputs["scenario_yaml"]
    assert document["topology"]["nodes"][0]["uuid"] in inputs["topology_yaml"]
    paired = client.get("/v1/experiments/repeat-one/compare/repeat-two").json()
    assert paired["status"] == "compared"
    assert paired["observations"][0]["status"] == "compatible"
    assert paired["metrics"]["captured_frames"]["difference"] == 0
    assert paired["protocols"]["ARP"]["reference"] == 2
    assert paired["protocols"]["ICMP"]["normalized_error"] == 0
    assert paired["observations"][0]["elapsed_difference_seconds"] is not None
    modified = deepcopy(document)
    modified["environment"]["logical_cpus"] += 1
    pair = compare(document, modified)
    assert pair["status"] == "partial"
    assert pair["metrics"]["duration_seconds"]["difference"] is None
    assert pair["observations"][0]["elapsed_difference_seconds"] is None
    modified = deepcopy(document)
    modified["capture"]["dropped_frames"] = 1
    assert not compare(document, modified)["protocols"]
    modified["scenario"]["id"] = "renamed"
    with pytest.raises(ValueError, match="checksum"):
        compare(document, modified)
    assert client.post("/v1/reset").json()["deployments_destroyed"] == 1


def test_isolated_l0_pair_is_an_observed_negative_not_an_executor_failure(tmp_path):
    source = yaml.safe_load(l0_source())
    source["networks"].append({"id": "other", "ipv4_subnet": "192.168.236.0/24"})
    source["nodes"][1]["interfaces"][0].update(network="other", ipv4="192.168.236.20")
    with TestClient(create_app(ControlPlane(tmp_path, l0_only=True))) as client:
        for index in (1, 2):
            name = f"copy-{index}"
            source["id"] = name
            assert client.post("/v1/topologies", json={"yaml": yaml.safe_dump(source)}).is_success
            assert client.post(f"/v1/deployments/{name}").is_success
            scenario = f"""id: segmented-{index}
required_topology: {name}
initial_conditions: [topology_deployed]
permitted_actions: [icmp_probe]
sequence:
  - {{id: isolated, kind: icmp_probe, source: sensor-1, target: service-1}}
timeout_seconds: 5
success_conditions:
  - {{action: isolated, field: success, equals: false}}
cleanup_policy: always
"""
            result = client.post("/v1/experiments", json={
                "experiment_id": f"negative-{index}", "topology_id": name,
                "scenario_yaml": scenario,
            }).json()
            assert result["status"] == "succeeded"
            assert result["observations"][0]["detail"] == "unreachable"
        pair = client.get("/v1/experiments/negative-1/compare/negative-2").json()
        assert pair["same_workload"] and pair["observations"][0]["status"] == "compatible"
        assert pair["observations"][0]["reference"] is False
        assert pair["metrics"]["captured_frames"]["reference"] == 0


def test_scenario_validation_failure_cleans_deployment(tmp_path) -> None:
    client = TestClient(create_app(ControlPlane(tmp_path)))
    topology_id = client.post("/v1/topologies", json={"yaml": l0_source()}).json()["topology_id"]
    client.post(f"/v1/deployments/{topology_id}")
    scenario = f"""id: invalid-source
required_topology: {topology_id}
initial_conditions: [topology_deployed]
permitted_actions: [icmp_probe]
sequence:
  - id: ping
    kind: icmp_probe
    source: outside-lab
    target: service-1
timeout_seconds: 5
success_conditions:
  - action: ping
    field: success
    equals: true
cleanup_policy: always
"""
    response = client.post(
        "/v1/experiments",
        json={
            "experiment_id": "failed-validation",
            "topology_id": topology_id,
            "scenario_yaml": scenario,
        },
    )
    assert response.status_code == 422
    assert client.get(f"/v1/deployments/{topology_id}").status_code == 422


def test_reset_continues_after_failure_and_retains_failed_deployment(tmp_path) -> None:
    class Control:
        def __init__(self, fail: bool) -> None:
            self.fail = fail
            self.destroyed = False

        def destroy(self) -> None:
            self.destroyed = True
            if self.fail:
                raise RuntimeError("injected teardown failure")

    plane = ControlPlane(tmp_path)
    failed = Control(True)
    cleaned = Control(False)
    plane.deployments = {"failed": failed, "cleaned": cleaned}  # type: ignore[dict-item]
    try:
        plane.reset_all()
    except Exception as error:
        assert "did not clean every deployment" in str(error)
    else:
        raise AssertionError("reset should report incomplete cleanup")
    assert failed.destroyed is True and cleaned.destroyed is True
    assert set(plane.deployments) == {"failed"}


def test_api_rejects_path_like_identifiers_before_touching_files(tmp_path) -> None:
    client = TestClient(create_app(ControlPlane(tmp_path)), raise_server_exceptions=False)
    topology_id = client.post("/v1/topologies", json={"yaml": l0_source()}).json()["topology_id"]
    for experiment_id in ("../escape", "a/b", ".hidden", "x" * 65):
        response = client.post(
            "/v1/experiments",
            json={"experiment_id": experiment_id, "topology_id": topology_id, "scenario_yaml": "x"},
        )
        assert response.status_code == 422, experiment_id
    for path in ("/v1/experiments/..escape/report", "/v1/deployments/Bad_Id"):
        assert client.get(path).status_code == 422, path
    assert not (tmp_path / "reports").exists() and not (tmp_path / "captures").exists()
    assert all(
        item.name.startswith("telemetry.sqlite3") or item.name == "library"
        for item in tmp_path.iterdir()
    )


def test_report_writer_refuses_unsafe_identifiers(tmp_path) -> None:
    import pytest

    from polmon.reporting import write_experiment_report

    with pytest.raises(ValueError, match="invalid experiment identifier"):
        write_experiment_report(tmp_path, "../escape", None, None, None, [], None)  # type: ignore[arg-type]


def test_backend_shutdown_tears_down_every_deployment(tmp_path) -> None:
    control = ControlPlane(tmp_path)
    with TestClient(create_app(control)) as client:
        topology_id = client.post("/v1/topologies", json={"yaml": l0_source()}).json()[
            "topology_id"
        ]
        assert client.post(f"/v1/deployments/{topology_id}").status_code == 200
        assert control.deployments
    assert not control.deployments  # lifespan shutdown ran reset_all()
    assert topology_id in control.topologies  # definitions survive for a restart


def test_topology_library_survives_restart_and_supports_upsert_delete(tmp_path) -> None:
    first = TestClient(create_app(ControlPlane(tmp_path)))
    source = l0_source()
    created = first.post("/v1/topologies/import", json={"yaml": source})
    assert created.status_code == 200 and created.json()["persisted"] is True
    path = tmp_path / "library" / "topologies" / "hybrid-small.yml"
    assert path.is_file() and not list(path.parent.glob("*.tmp"))

    restarted = TestClient(create_app(ControlPlane(tmp_path)))
    detail = restarted.get("/v1/topologies/hybrid-small")
    assert detail.status_code == 200
    uuid_before = detail.json()["topology"]["nodes"][0]["uuid"]
    renamed = detail.json()["normalized_yaml"].replace("name: sensor-1", "name: Lobby sensor")
    updated = restarted.put("/v1/topologies/hybrid-small", json={"yaml": renamed})
    assert updated.status_code == 200
    assert updated.json()["topology"]["nodes"][0]["uuid"] == uuid_before
    assert ControlPlane(tmp_path).topologies["hybrid-small"].nodes[0].name == "Lobby sensor"

    mismatch = restarted.put("/v1/topologies/other-id", json={"yaml": renamed})
    assert mismatch.status_code == 422
    assert mismatch.json()["error"]["message_code"] == "library.id_mismatch"
    deleted = restarted.delete("/v1/topologies/hybrid-small")
    assert deleted.json()["state"] == "deleted" and not path.exists()
    assert ControlPlane(tmp_path).topologies == {}


def test_console_readiness_refuses_l0_and_exec_catalogue_is_closed(tmp_path) -> None:
    client = TestClient(create_app(ControlPlane(tmp_path)))
    topology_id = client.post("/v1/topologies", json={"yaml": l0_source()}).json()["topology_id"]
    readiness = client.get(
        f"/v1/deployments/{topology_id}/nodes/sensor-1/console/readiness"
    )
    assert readiness.status_code == 200
    document = readiness.json()
    assert document["node"]["name"] == "sensor-1"
    assert document["node"]["uuid"]
    assert document["ssh"]["available"] is False
    assert "console.l1_required" in document["reason_codes"]
    refused = client.post(
        f"/v1/deployments/{topology_id}/nodes/sensor-1/console/exec",
        json={"argv": ["sh", "-c", "id"]},
    )
    assert refused.status_code == 422
    assert refused.json()["error"]["message_code"] == "console.command_not_allowed"


def test_oversized_bodies_are_rejected_before_parsing(tmp_path) -> None:
    from polmon.api.limits import MAX_REQUEST_BYTES

    client = TestClient(create_app(ControlPlane(tmp_path)))
    oversized = b"{" + b" " * MAX_REQUEST_BYTES + b"}"
    declared = client.post(
        "/v1/topologies/validate", content=oversized, headers={"content-type": "application/json"}
    )
    assert declared.status_code == 413
    assert declared.json()["error"]["code"] == "request_too_large"

    def chunks():
        for _ in range(6):
            yield b" " * 1_048_576

    chunked = client.post(
        "/v1/topologies/validate", content=chunks(), headers={"content-type": "application/json"}
    )
    assert chunked.status_code == 413
    assert client.get("/v1/health").status_code == 200  # the server keeps serving


def test_experiments_are_refused_when_storage_bounds_would_be_crossed(tmp_path) -> None:
    from polmon.resources import ResourceLimits

    scenario = """id: storage
required_topology: hybrid-small
initial_conditions: [topology_deployed]
permitted_actions: [icmp_probe]
sequence:
  - {id: ping, kind: icmp_probe, source: sensor-1, target: service-1}
timeout_seconds: 5
success_conditions:
  - {action: ping, field: success, equals: true}
"""
    cases = {
        "data_directory": ResourceLimits(max_data_directory_mb=1),
        "disk_free": ResourceLimits(disk_free_reserve_mb=10_485_760),
    }
    for violation, limits in cases.items():
        directory = tmp_path / violation
        control = ControlPlane(directory, limits=limits)
        (directory / "earlier-artifacts.bin").write_bytes(b"\0" * 600_000)
        client = TestClient(create_app(control))
        # A nonzero deployment disk request is rejected before the experiment gate.
        source = l0_source().replace("disk_mb: 8", "disk_mb: 0")
        topology_id = client.post("/v1/topologies", json={"yaml": source}).json()[
            "topology_id"
        ]
        assert client.post(f"/v1/deployments/{topology_id}").is_success
        response = client.post(
            "/v1/experiments",
            json={
                "experiment_id": "blocked",
                "topology_id": topology_id,
                "scenario_yaml": scenario,
            },
        )
        assert response.status_code == 429, violation
        assert violation in response.json()["error"]["details"]
        assert not (directory / "reports").exists() and not (directory / "captures").exists()
        assert client.get("/v1/resources").json()["data_directory_bytes"] >= 600_000
        client.post("/v1/reset")
