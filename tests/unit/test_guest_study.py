import pytest

from polmon.research.guests import analyze_guests


def matrix():
    groups = []
    for size in (1, 2, 4, 8, 12):
        nodes = {f"g{i}": {"pid": i + 1, "fidelity": "l2", "rss_bytes": 100,
                           "cpu_seconds": 1.5, "overlay_allocated_bytes": 512}
                 for i in range(size)}
        group = {"guests": size, "plan": {"vm_nodes": list(nodes)}, "runs": [],
                 "status": "not_run", "reason": "capacity"}
        if size < 12:
            group.pop("reason")
            group["status"] = "complete"
            group["runs"].append({
                "status": "passed", "repeat": 1, "directory_empty": True, "elapsed_seconds": 12,
                "result": {"ready_seconds": 10, "sample": {"nodes": nodes},
                           "probes": {k: [True] for k in nodes}},
            })
        groups.append(group)
    return {"groups": groups, "seed": 1, "repeats": 1}


def test_missing_guest_is_not_zero_or_a_partial_total():
    study = matrix()
    study["groups"][1]["runs"][0]["result"]["sample"]["nodes"]["g0"]["rss_bytes"] = None
    result = analyze_guests(study)
    assert not result["complete"]
    assert result["groups"][-1]["not_run"] == 1
    metrics = result["groups"][1]["metrics"]
    assert metrics["rss_bytes"] == {"statistics": None, "missing": 1}
    assert metrics["cpu_seconds"]["statistics"]["mean"] == 3
    folds = result["rss_leave_one_size_out"]
    assert [f["held_out"] for f in folds] == [1, 4, 8]
    assert folds[1]["estimate"]["status"] == "estimated"
    assert folds[2]["estimate"]["status"] == "extrapolated"
    assert folds[2]["estimate"]["predicted_bytes"] == pytest.approx(800)


def test_invalid_process_identity_and_failed_runs():
    study = matrix()
    row = study["groups"][1]["runs"][0]
    row["result"]["sample"]["nodes"]["g1"]["pid"] = 1
    with pytest.raises(ValueError, match="invalid_run"):
        analyze_guests(study)
    row["status"] = study["groups"][1]["status"] = "failed"
    result = analyze_guests(study)
    assert result["groups"][1]["failed"] == 1
    assert result["groups"][1]["metrics"]["ready_seconds"]["statistics"] is None
