"""Pairing is by block, not by success order. Guest reports are opt-in."""

import runpy
from pathlib import Path

from polmon_l1_vm.seed import seed_documents

study = runpy.run_path(str(Path(__file__).parents[2] / "scripts/compare-classes.py"))


def test_savings_use_each_paired_baseline_and_keep_disagreements():
    path = Path(__file__).parents[2] / "scripts/analyze-paired.py"
    compare = runpy.run_path(str(path))["compare"]
    rows = [
        {"block": block, "arm": arm, "status": "measured", "ready_seconds": duration,
         "answers": {"peer": ok}}
        for block, arm, duration, ok in (
            (1, "manual", 2, True), (1, "optimized", 4, False),
            (2, "manual", 10, True), (3, "optimized", 4, True), (3, "manual", 8, True),
        )
    ]
    groups = {g["arm"]: g for g in compare(rows, 3)}
    manual = groups["manual"]
    assert manual["missing"] == [2] and manual["different_answers"] == 1
    assert manual["metrics"]["saved_seconds"]["statistics"]["mean"] == 1
    assert manual["metrics"]["reduction_percent"]["statistics"]["mean"] == -25
    assert groups["l2"]["metrics"]["saved_seconds"]["statistics"] is None


def test_frontier_requires_paired_reference_and_capability_before_cost():
    path = Path(__file__).parents[2] / "scripts/analyze-paired.py"
    frontiers = runpy.run_path(str(path))["frontiers"]
    rows = [{"block": 1, "arm": arm, "status": "measured", "ready_seconds": duration,
             "answers": dict.fromkeys(study["PEERS"], True)}
            for arm, duration in (("l0", 1), ("optimized", 2), ("manual", 3), ("l2", 4))]
    assert all(not p["pareto"] for p in frontiers(rows[:-1], 1)["profiles"].values())
    profiles = frontiers(rows, 1)["profiles"]
    assert profiles["Только ICMP"]["pareto"] == ["l0"]
    assert profiles["Источник"]["pareto"] == ["optimized"]
    assert profiles["Первые два"]["pareto"] == ["manual"]
    rows[1]["answers"]["node-001"] = False
    source = frontiers(rows, 1)["profiles"]["Источник"]
    assert source["pareto"] == ["manual"]
    assert source["excluded"] == {"l0": "unsupported", "optimized": "incompatible",
                                  "l1": "incomplete"}


def test_blocked_effects_keep_negatives_and_exclude_missing_references():
    def run(block, arm, duration, ok):
        return {"arm": arm, "block": block, "status": "measured", "ready_seconds": duration,
                "controller_rss_delta_bytes": 100,
                "answers": {"node-001": True, "node-002": ok, "node-003": True}}

    summary = study["analyze"]([
        run(1, "optimized", 20, True), {"block": 1, "arm": "l1", "status": "failed"},
        run(2, "l1", 10, True), run(2, "optimized", 7, False),
        {"block": 3, "arm": "optimized", "status": "not_run"}, run(3, "l1", 50, True),
    ])
    opt = summary["optimized"]
    assert opt["measured"] == 2 and opt["all_reachable"] == 1
    assert opt["against_l1"] == {"observations": 3, "different": 1}
    assert opt["paired_minus_l1_ready_seconds"]["mean"] == -3
    assert opt["paired_ready_effect"] == {
        "blocks": 1, "faster": 1, "slower": 0, "ties": 0, "net_faster_fraction": 1,
    }
    assert "against_l1" not in summary["l2"]


def test_same_endpoints_and_source_only_guest_instrumentation():
    arms, optimizer = study["design"]()
    assert optimizer["proposal"]["status"] == "feasible"
    assert [n.node_class.value for n in arms["optimized"].nodes] == ["l1", "l0", "l0", "l0"]
    for definition in arms.values():
        assert [(n.id, n.uuid, n.interfaces) for n in definition.nodes] == [
            (n.id, n.uuid, n.interfaces) for n in arms["l0"].nodes
        ]
    guests = arms["l2"]
    for i, node in enumerate(guests.nodes):
        seed = seed_documents(node, guests, peer_report=True)["user-data"]
        assert ("polmon-pings.py" in seed) == (i == 0)
        assert "polmon-pings.py" not in seed_documents(node, guests)["user-data"]


def test_native_comparison_preserves_loss_missing_rtt_and_service_failure():
    native = runpy.run_path(str(Path(__file__).parents[2] / "scripts/compare-native.py"))
    rows = [{"block": block, "arm": arm, "cleanup": True, "http": True,
             "ping": {"transmitted": 5, "received": 5, "loss_percent": 0, "rtt_avg_ms": 0.05}}
            for block, arm in native["order"]()]
    hybrid = [row for row in rows if row["arm"] == "manual"]
    hybrid[0]["ping"].update(received=0, loss_percent=100, rtt_avg_ms=None)
    hybrid[1]["http"] = False
    hybrid[2]["ping"]["rtt_avg_ms"] = 0.2
    metrics = native["analyze"](rows)
    assert metrics["loss_percent"]["pairs"][0]["normalized_error"] == 1
    assert metrics["http"]["pairs"][1]["status"] == "different"
    assert metrics["rtt_avg_ms"]["counts"] == {"unavailable": 1, "different": 1, "compatible": 8}
    assert metrics["rtt_avg_ms"]["paired_delta_ms"]["n"] == 9
