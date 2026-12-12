"""Reconstruct validated inputs and compare observations without deploying a lab."""

import hashlib
import json
import statistics
from datetime import datetime
from importlib.metadata import PackageNotFoundError, version

from polmon.research.analysis import discrepancy
from polmon.scenarios.engine import ScenarioEngine
from polmon.scenarios.io import dump_scenario
from polmon.scenarios.models import Scenario
from polmon.topology.io import dump_topology
from polmon.topology.models import Topology


def _digest(value: object) -> str:
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(encoded.encode()).hexdigest()


def _inputs(document: dict) -> tuple[Topology, Scenario]:
    topology = Topology.model_validate(document["topology"])
    scenario = Scenario.model_validate(document["scenario"])
    ScenarioEngine().validate_against(scenario, topology)
    return topology, scenario


def manifest(topology: Topology, scenario: Scenario, measurement: dict) -> dict:
    dependencies = {}
    for package in ("fastapi", "pydantic", "PyYAML", "starlette", "uvicorn"):
        try:
            dependencies[package] = version(package)
        except PackageNotFoundError:
            dependencies[package] = None
    inputs = scenario.model_dump(mode="json", by_alias=True)
    inputs["permitted_actions"].sort()
    definition = topology.model_dump(mode="json", by_alias=True, exclude_none=True)
    return {
        "dependencies": dependencies,
        "configuration_sha256": _digest([definition, inputs, measurement]),
        "measurement": measurement,
        "initial_conditions": inputs["initial_conditions"],
        "allocation": {node.id: node.node_class.value for node in topology.nodes},
        "allocation_source": "topology",
        "seed": None,
        "reproducibility": {
            "configuration": "deterministic",
            "time_and_resources": "statistical",
            "runtime_state": "not_snapshotted",
        },
    }


def recreate(document: dict) -> dict:
    """Return inputs for normal import; never overwrite active lab state."""
    topology, scenario = _inputs(document)
    recorded = document.get("reproducibility", {})
    measurement = recorded.get("measurement", {})
    current = manifest(topology, scenario, measurement)
    digest = recorded.get("configuration_sha256")
    if digest and digest != current["configuration_sha256"]:
        raise ValueError("configuration checksum mismatch")
    return {
        "experiment_id": document["experiment_id"],
        "topology_yaml": dump_topology(topology),
        "scenario_yaml": dump_scenario(scenario),
        "measurement": measurement,
        "checksum_verified": bool(digest),
        "dependency_changes": [
            name for name, old in recorded.get("dependencies", {}).items()
            if old != current["dependencies"].get(name)
        ],
    }


def resource_summary(samples: list[dict]) -> dict:
    """Successive readings are correlated: no independent-run confidence intervals."""
    result = {}
    for key in ("process_rss_bytes", "process_cpu_percent", "available_memory_bytes"):
        values = [row[key] for row in samples if row.get(key) is not None]
        result[key] = {
            "n": len(values), "missing": len(samples) - len(values),
            "median": statistics.median(values) if values else None,
            "peak": max(values, default=None),
        }
    return result


def _workload(document: dict) -> str:
    topology, scenario = _inputs(document)
    recorded = document.get("reproducibility") or {}
    if recorded.get("configuration_sha256"):
        expected = manifest(topology, scenario, recorded["measurement"])
        if expected["configuration_sha256"] != recorded["configuration_sha256"]:
            raise ValueError("configuration checksum mismatch")
    # Ignore machine placement, fidelity and class-specific budgets, but preserve
    # logical identities, service definitions, address plan and action ordering.
    graph = topology.model_dump(mode="json", by_alias=True)
    # A saved copy may have a different library ID; references were validated above.
    graph.pop("id")
    for collection in ("nodes", "networks"):
        graph[collection].sort(key=lambda row: row["id"])
    for node in graph["nodes"]:
        for key in ("class", "resources", "uuid", "name", "layout", "group"):
            node.pop(key, None)
    for network in graph["networks"]:
        network.pop("layout", None)
        network.pop("group", None)
    actions = scenario.model_dump(mode="json", by_alias=True)
    for key in ("id", "purpose", "required_topology"):
        actions.pop(key, None)
    actions["permitted_actions"].sort()
    return _digest([graph, actions])


def _metrics(document: dict) -> dict:
    execution = document["execution"]
    start, end = (datetime.fromisoformat(execution[k]) for k in ("started_at", "finished_at"))
    capture = document["capture"]
    samples = resource_summary(document["resource_statistics"])
    complete = not (capture["dropped_frames"] or capture["truncated_frames"])
    return {
        "duration_seconds": (end - start).total_seconds(),
        "peak_process_rss_bytes": samples["process_rss_bytes"]["peak"],
        "captured_frames": capture["frame_count"] if complete else None,
        "captured_bytes": capture["captured_bytes"] if complete else None,
    }


def compare(reference: dict, candidate: dict) -> dict:
    """Descriptive paired differences, not a declaration of ground truth."""
    left, right = _workload(reference), _workload(candidate)
    result = {
        "reference": reference["experiment_id"], "candidate": candidate["experiment_id"],
        "statuses": [reference["status"], candidate["status"]],
        "same_workload": left == right,
        "same_environment": bool(reference.get("environment")) and (
            reference.get("environment") == candidate.get("environment")
            and reference.get("polmon_version") == candidate.get("polmon_version")
            and reference.get("reproducibility", {}).get("dependencies")
            == candidate.get("reproducibility", {}).get("dependencies")
        ),
        "allocations": [
            {n["id"]: n["class"] for n in doc["topology"]["nodes"]}
            for doc in (reference, candidate)
        ],
        "metrics": {}, "observations": [], "protocols": {},
    }
    if left != right:
        return result | {"status": "incomparable"}
    a, b = _metrics(reference), _metrics(candidate)
    successful = all(status == "succeeded" for status in result["statuses"])
    measurements = [
        doc.get("reproducibility", {}).get("measurement") for doc in (reference, candidate)
    ]
    same_settings = bool(measurements[0]) and measurements[0] == measurements[1]
    same_allocation = result["allocations"][0] == result["allocations"][1]
    result["same_allocation"] = same_allocation
    result["same_measurement"] = same_settings
    packets_comparable = (
        same_settings and measurements[0].get("capture") in {"synthetic", "hybrid"}
        and same_allocation and successful
        and a["captured_frames"] is not None and b["captured_frames"] is not None
    )
    comparison_ready = successful and same_settings and result["same_environment"]
    for key, value in a.items():
        other = b[key]
        usable = (packets_comparable if key.startswith("captured_") else comparison_ready)
        usable = usable and value is not None and other is not None
        result["metrics"][key] = {
            "reference": value, "candidate": other,
            "difference": other - value if usable else None,
        }
    counts = [doc.get("protocol_counts", {}) for doc in (reference, candidate)]
    if packets_comparable and all(c.get("status") == "complete" for c in counts):
        first, second = (c["counts"] for c in counts)
        for protocol in sorted(first.keys() | second.keys()):
            x, y = first.get(protocol, 0), second.get(protocol, 0)
            result["protocols"][protocol] = {
                "reference": x, "candidate": y, "difference": y - x,
                **discrepancy(y, x, scale=max(1, x), tolerance=0),
            }
    observations = [
        {e["event"]: e["payload"] for e in doc["observed_events"]
         if e["category"] == "network_observation"}
        for doc in (reference, candidate)
    ]
    for step in reference["scenario"]["sequence"]:
        key = step["id"]
        pair = [events.get(key, {}) for events in observations]
        supported = all(row.get("detail") != "unsupported" for row in pair)
        expected, observed = (row.get("success") if row.get("detail") != "unsupported"
                              else None for row in pair)
        durations = [row.get("action_elapsed_seconds") for row in pair]
        comparable_time = comparison_ready and supported and None not in durations
        paths = []
        for allocation, row in zip(result["allocations"], pair, strict=True):
            route = [allocation[step[k]] for k in ("source", "target") if step.get(k)]
            paths.append(row.get("path") or "->".join(route) or None)
        result["observations"].append({
            "action": key, "kind": step["kind"], "reference": expected, "candidate": observed,
            "paths": paths,
            "service": step.get("service"),
            "elapsed_seconds": durations,
            "elapsed_difference_seconds": durations[1] - durations[0] if comparable_time else None,
            **discrepancy(observed, expected, scale=1, tolerance=0, supported=supported),
        })
    return result | {"status": "compared" if comparison_ready else "partial"}
