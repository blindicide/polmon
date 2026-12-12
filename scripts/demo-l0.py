"""Fixed, rootless L0 diploma demonstration through the public in-process API."""

from __future__ import annotations

import argparse
import csv
import io
import json
import os
import socket
import sys
import tempfile
from pathlib import Path

import yaml
from fastapi.testclient import TestClient

from polmon.api.control import ControlPlane
from polmon.backend import create_app

TOPOLOGY_ID = "diploma-l0"
TOPOLOGY = """id: diploma-l0
networks:
  - id: lab
    ipv4_subnet: 192.168.235.0/24
nodes:
  - id: client
    uuid: 00000000-0000-4000-8000-000000000001
    class: l0
    interfaces:
      - id: eth0
        network: lab
        mac: "02:00:00:00:00:01"
        ipv4: 192.168.235.10
  - id: server
    uuid: 00000000-0000-4000-8000-000000000002
    class: l0
    interfaces:
      - id: eth0
        network: lab
        mac: "02:00:00:00:00:02"
        ipv4: 192.168.235.20
"""
SCENARIO = """id: diploma-icmp
required_topology: diploma-l0
initial_conditions: [topology_deployed]
permitted_actions: [icmp_probe]
sequence:
  - id: echo
    kind: icmp_probe
    source: client
    target: server
timeout_seconds: 5
success_conditions:
  - {action: echo, field: success, equals: true}
failure_conditions:
  - {action: echo, field: success, equals: false}
cleanup_policy: always
"""


def require(condition: object, message: str) -> None:
    """Keep checks enabled even when Python runs with -O."""
    if not condition:
        raise RuntimeError(message)


def install_local_only_guard() -> list[str]:
    """Fail closed on network sockets/process launch; AF_UNIX serves asyncio wakeups."""
    blocked: list[str] = []

    def audit(event: str, args: tuple) -> None:
        forbidden = event in {
            "socket.bind", "socket.connect", "socket.sendto", "socket.getaddrinfo",
            "subprocess.Popen", "os.system", "os.posix_spawn", "os.exec", "os.fork",
        }
        if event == "socket.__new__":
            forbidden = args[1] in {socket.AF_INET, socket.AF_INET6}
        if forbidden:
            blocked.append(event)
            raise RuntimeError(f"Local-only demonstration forbids {event}")

    # This script is a standalone process: audit hooks deliberately live until exit.
    sys.addaudithook(audit)
    return blocked


def request(client: TestClient, method: str, path: str, *, expected: int = 200, **kwargs):
    response = client.request(method, path, **kwargs)
    require(response.status_code == expected, f"{method} {path}: HTTP {response.status_code}")
    return response


def validate_and_import(client: TestClient, topology: str, scenario: str) -> None:
    validated = request(client, "POST", "/v1/topologies/validate", json={"yaml": topology}).json()
    require(validated["valid"], "Topology validation failed")
    nodes = validated["topology"]["nodes"]
    require(len(nodes) == 2 and all(n["class"] == "l0" for n in nodes), "Not two L0 nodes")
    request(client, "POST", "/v1/topologies/import", json={"yaml": topology})
    checked = request(client, "POST", "/v1/scenarios/validate", json={"yaml": scenario}).json()
    require(checked["topology_check"]["compatible"], "Scenario is incompatible")
    request(client, "POST", "/v1/scenarios/import", json={"yaml": scenario})


def run(client: TestClient, experiment_id: str, scenario: str) -> dict:
    deployed = request(client, "POST", f"/v1/deployments/{TOPOLOGY_ID}").json()
    require(deployed["state"] == "running", "Deployment did not start")
    result = request(
        client, "POST", "/v1/experiments",
        json={"experiment_id": experiment_id, "topology_id": TOPOLOGY_ID,
              "scenario_yaml": scenario},
    ).json()
    require(result["status"] == "succeeded", "Synthetic ICMP experiment failed")
    telemetry = request(client, "GET", f"/v1/experiments/{experiment_id}/telemetry").json()
    echoes = [e for e in telemetry if e["category"] == "network_observation"]
    require(len(echoes) == 1 and echoes[0]["payload"]["success"], "Missing successful echo")
    resources = request(client, "GET", "/v1/resources").json()["snapshot"]
    require(resources["active_endpoints"] == resources["active_namespaces"] == 0,
            "cleanup_policy did not reclaim the deployment")
    return {"experiment_id": experiment_id, "status": result["status"],
            "successful_icmp_observations": len(echoes), "active_endpoints_after": 0,
            "active_namespaces_after": 0}


def export_reports(client: TestClient, experiment_id: str, directory: Path) -> dict:
    """Actually download, write and parse exports, retaining only stable evidence."""
    base = f"/v1/experiments/{experiment_id}/report"
    report = request(client, "GET", base).json()
    require(report["status"] == "succeeded", "Report is not successful")
    require(report["expected_vs_actual"][0]["matched"], "Expected echo was not observed")
    (directory / "report.json").write_text(json.dumps(report), encoding="utf-8")
    require(json.loads((directory / "report.json").read_text()) == report, "JSON roundtrip")
    for extension, media in (("html", "text/html"), ("csv", "text/csv")):
        response = request(client, "GET", f"{base}/{extension}")
        require(response.headers["content-type"].startswith(media), "Unexpected export media")
        (directory / f"report.{extension}").write_bytes(response.content)
        require(experiment_id in response.text, "Export lacks experiment identity")
        if extension == "html":
            require("<svg" in response.text, "HTML lacks topology illustration")
        else:
            require(len(list(csv.reader(io.StringIO(response.text)))) > 1, "Empty CSV")
    markdown = request(client, "GET", f"{base}/markdown").json()["markdown"]
    require(experiment_id in markdown, "Markdown lacks experiment identity")
    (directory / "report.md").write_text(markdown, encoding="utf-8")
    return {"formats": ["json", "html", "csv", "markdown"], "downloaded_and_written": True,
            "expected_echo_matched": True}


def demonstrate(storage: Path, blocked: list[str]) -> tuple[dict, str, str]:
    with TestClient(create_app(ControlPlane(storage, l0_only=True))) as client:
        health = request(client, "GET", "/v1/health").json()
        require(health["capabilities"]["fidelity"] == "l0_only", "L0 restriction missing")
        invalid = request(client, "POST", "/v1/topologies/validate", expected=422,
                          json={"yaml": "nodes: nope"}).json()
        require(invalid["error"]["code"] == "configuration_error", "Wrong validation error")
        request(client, "POST", "/v1/scenarios/validate", expected=422, json={"yaml": "id: x"})
        validate_and_import(client, TOPOLOGY, SCENARIO)
        first = run(client, "diploma-first", SCENARIO)
        exports = storage / "downloaded"
        exports.mkdir()
        exported = export_reports(client, "diploma-first", exports)
        inputs = request(client, "GET", "/v1/experiments/diploma-first/inputs").json()
        require(inputs["checksum_verified"] and not inputs["dependency_changes"],
                "Input manifest did not verify")
        # Remove definitions, not just the deployment: the second run must use recovered YAML.
        request(client, "POST", "/v1/reset")
        request(client, "DELETE", f"/v1/topologies/{TOPOLOGY_ID}")
        request(client, "DELETE", "/v1/scenarios/diploma-icmp")
        require(request(client, "GET", "/v1/topologies").json() == [], "Topology remained")
        require(request(client, "GET", "/v1/scenarios").json() == [], "Scenario remained")
        validate_and_import(client, inputs["topology_yaml"], inputs["scenario_yaml"])
        second = run(client, "diploma-rerun", inputs["scenario_yaml"])
        comparison = request(
            client, "GET", "/v1/experiments/diploma-first/compare/diploma-rerun"
        ).json()
        require(comparison["status"] == "compared" and comparison["same_workload"],
                "Fresh rerun was not the same comparable workload")
        for protocol in ("ARP", "ICMP"):
            paired = comparison["protocols"][protocol]
            require(paired["reference"] == paired["candidate"] == 2,
                    f"Unexpected {protocol} frame count")
            require(paired["normalized_error"] == 0, "Protocol mismatch")

    # A new control plane/app, after lifespan shutdown, reads the same temporary disk state.
    with TestClient(create_app(ControlPlane(storage, l0_only=True))) as restarted:
        restored = []
        for experiment_id in ("diploma-first", "diploma-rerun"):
            record = request(restarted, "GET", f"/v1/experiments/{experiment_id}").json()
            require(record["persisted"] and record["status"] == "succeeded",
                    "Experiment did not survive application restart")
            recovered = request(restarted, "GET", f"/v1/experiments/{experiment_id}/inputs").json()
            require(recovered["checksum_verified"], "Persisted inputs failed verification")
            report = request(restarted, "GET", f"/v1/experiments/{experiment_id}/report").json()
            require(report["status"] == "succeeded", "Persisted report missing")
            telemetry = request(
                restarted, "GET", f"/v1/experiments/{experiment_id}/telemetry"
            ).json()
            require(any(e["category"] == "network_observation" for e in telemetry),
                    "Persisted telemetry missing")
            restored.append(experiment_id)
        topology = request(restarted, "GET", f"/v1/topologies/{TOPOLOGY_ID}").json()
        require(not topology["deployed"], "Restart unexpectedly restored a live deployment")
        request(restarted, "GET", "/v1/scenarios/diploma-icmp")
        again = request(
            restarted, "GET", "/v1/experiments/diploma-first/compare/diploma-rerun"
        ).json()
        require(again == comparison,
                "Comparison failed after restart")
    require(not blocked, "Forbidden operation was attempted, even if application caught it")
    return ({
        "status": "passed", "transport": "FastAPI TestClient (in-process)",
        "fidelity": "l0_only", "endpoints": 2, "action": "icmp_probe",
        "invalid_topology_http": 422, "invalid_scenario_http": 422,
        "runs": [first, second], "report_export": exported,
        "recreated_inputs": {"checksum_verified": True, "dependency_changes": [],
                             "definitions_removed_then_reimported": True},
        "comparison": {"status": comparison["status"],
                       "same_workload": comparison["same_workload"],
                       "protocols": comparison["protocols"]},
        "after_application_restart": {
            "persisted_experiments": restored, "reports_inputs_telemetry_readable": True,
            "topology_and_scenario_restored": True, "live_deployment_restored": False,
            "comparison_verified": True,
        },
        "safety": {"network_socket_creation_and_process_launch_guarded": True,
                   "forbidden_attempts": blocked, "temporary_storage_removed": True},
    }, inputs["topology_yaml"], inputs["scenario_yaml"])


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=(
        Path(__file__).resolve().parents[1] / "docs/evidence/demo-l0"
    ), help="Directory for stable evidence and reconstructed YAML (no raw reports)")
    args = parser.parse_args()
    require(not hasattr(os, "geteuid") or os.geteuid() != 0, "Run as a non-root user")
    # Respect TMPDIR; all backend artifacts and raw report downloads are disposable.
    blocked = install_local_only_guard()
    with tempfile.TemporaryDirectory(prefix="polmon-demo-l0-") as temporary:
        storage = Path(temporary)
        document, topology, scenario = demonstrate(storage, blocked)
    require(not storage.exists(), "Temporary storage was not removed")
    # Only allow-listed stable fields leave temporary storage.
    require(yaml.safe_load(topology)["id"] == TOPOLOGY_ID, "Unexpected recovered topology")
    args.output.mkdir(parents=True, exist_ok=True)
    for name, content in (
        ("evidence.json", json.dumps(document, ensure_ascii=False, indent=2) + "\n"),
        ("topology.yml", topology), ("scenario.yml", scenario),
    ):
        (args.output / name).write_text(content, encoding="utf-8")
    print("PASS: fixed two-endpoint L0 ICMP; exports, recreation, fresh rerun, restart.")


if __name__ == "__main__":
    main()
