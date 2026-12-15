import json
from pathlib import Path

import pytest

from polmon.research.calibration import Study
from polmon.research.prediction import admission_profile
from polmon.resources import AdmissionController, ResourceLimits
from polmon.topology import load_topology


def trial(run, a, b, c, *, split="train", extra=0):
    return {
        "run": run, "split": split,
        "features": {"l0": a, "l1": b, "l2": c, "guest_ram_mb": 256 * c, "services": 2,
                     "networks": 1, "interfaces": a + b + c, "monitor": 1, "capture_bytes": 1024},
        "incremental_memory_bytes": 100 + 5 * a + 40 * b + 800 * c + extra,
    }


def evaluate(*held_out):
    train = [trial("a", 1, 0, 0), trial("b", 3, 0, 0),
             trial("c", 1, 2, 0), trial("d", 1, 0, 2)]
    study = Study(environment="test", measurement="synthetic", trials=train + list(held_out))
    return study.evaluate()


def test_mixed_profile_roundtrip_and_holdout_errors():
    changed = trial("changed", 1, 1, 1, split="test")
    changed["features"]["guest_ram_mb"] = 512
    result = evaluate(trial("mixed", 1, 1, 1, split="test", extra=300),
                      trial("large", 5, 1, 1, split="test"), changed)
    assert result["groups"]["estimated"]["predicted_bytes"]["bias"] == pytest.approx(-300)
    assert result["groups"]["estimated"]["with_margin_bytes"]["underestimates"] == 1
    assert result["groups"]["extrapolated"]["n"] == 1
    assert result["groups"]["unsupported"] == {"n": 1}
    profile = admission_profile(json.loads(json.dumps(result["profile"])))
    topology = load_topology(Path(__file__).parents[2] / "examples/topologies/three-classes.yml")
    estimate = profile.topology_estimate(topology, monitor=True, capture_bytes=1024)
    assert estimate["predicted_bytes"] == pytest.approx(945)
    assert profile.topology_estimate(topology, monitor=False, capture_bytes=1024) == {
        "status": "unsupported", "outside_scope": ["monitor"],
    }
    assert result["test"][-1]["outside_scope"] == ["guest_ram_mb"]


def test_fixed_capture_limit_falls_back_to_static_reservation():
    result = evaluate(trial("mixed", 1, 1, 1, split="test"))
    profile = admission_profile(result["profile"])
    topology = load_topology(Path(__file__).parents[2] / "examples/topologies/three-classes.yml")
    admission = AdmissionController(ResourceLimits(), profile=profile)
    assert admission.prediction(topology) == {
        "status": "unsupported", "outside_scope": ["capture_bytes"],
    }
    assert admission.reserved_memory_mb(topology) == topology.estimate_resources().memory_mb


def test_scope_cannot_hide_a_missing_or_double_counted_feature():
    document = evaluate(trial("mixed", 1, 1, 1, split="test"))["profile"]
    with pytest.raises(ValueError, match="invalid_scope"):
        admission_profile({**document, "single_interface": False})
    with pytest.raises(ValueError, match="invalid_scope"):
        admission_profile({**document, "constants": {**document["constants"], "l2": 1}})


def test_reject_leakage_and_incomplete_measurements():
    with pytest.raises(ValueError, match="overlapping_configurations"):
        evaluate(trial("repeat", 1, 0, 0, split="test"))
    with pytest.raises(ValueError, match="duplicate_run"):
        evaluate(trial("a", 1, 1, 1, split="test"))
    row = trial("missing", 1, 1, 1, split="test")
    del row["features"]["monitor"]
    with pytest.raises(ValueError, match="invalid_features"):
        evaluate(row)
