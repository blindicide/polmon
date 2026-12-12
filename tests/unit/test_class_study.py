"""Pairing is by block, not by success order. Guest reports are opt-in."""

import runpy
from pathlib import Path

from polmon_l1_vm.seed import seed_documents

study = runpy.run_path(str(Path(__file__).parents[2] / "scripts/compare-classes.py"))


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
