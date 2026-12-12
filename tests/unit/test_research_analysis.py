import json
from dataclasses import asdict

import pytest

from polmon.research.analysis import (
    cliffs_delta,
    discrepancy,
    pareto,
    prediction_error,
    summarize,
)
from polmon.research.prediction import admission_profile, fit_l0_heap, fit_profile


def test_prediction_requires_calibration_and_uses_an_intercept():
    model = fit_l0_heap([(1, 15), (2, 20), (3, 25)])
    assert model.estimate({"l0": 8})["predicted_bytes"] == 50
    assert model.estimate({"l0": 8, "l2": 1}) == {"status": "unsupported", "missing": ["l2"]}
    with pytest.raises(ValueError):
        fit_l0_heap([(1, 2), (1, 3)])


def test_statistics_keep_outliers_and_preserve_missing_intervals():
    stats = summarize([10, 20, 30])
    assert stats["mean"] == stats["median"] == 20
    assert stats["stdev"] == 10 and stats["p95"] == 29
    assert stats["bootstrap_mean_ci95"] is None
    assert summarize([42] * 10)["bootstrap_mean_ci95"] == [42, 42]
    assert summarize([1, 1, 1, 1000])["maximum"] == 1000
    assert cliffs_delta([1, 2], [2, 3]) == -0.75
    assert cliffs_delta([3], [2, 2]) == 1
    with pytest.raises(ValueError):
        summarize([float("nan")])


def test_joint_calibration_distinguishes_overhead_and_rejects_collinear_data():
    rows = [
        ({"l0": n, "networks": b}, 1024 + 30 * n + 4 * b)
        for n in (1, 2, 8, 20) for b in (1, 2)
    ]
    profile = fit_profile("incremental_memory_bytes", rows)
    predicted = profile.estimate({"l0": 30, "networks": 3})
    assert predicted["status"] == "extrapolated"
    assert predicted["outside_ranges"] == ["l0", "networks"]
    assert predicted["predicted_bytes"] == pytest.approx(1936)
    assert predicted["with_margin_bytes"] >= 1936
    with pytest.raises(ValueError, match="collinear"):
        fit_profile("rss", [({"l0": n, "interfaces": n}, n) for n in range(5)])


def test_calibrated_ranges_survive_json_and_exclude_post_run_features():
    model = fit_profile("incremental_memory_bytes", [({"l0": n}, 12 * n) for n in (2, 4, 8)])
    data = json.loads(json.dumps(asdict(model)))
    imported = admission_profile(data)
    assert imported.estimate({"l0": 6})["status"] == "estimated"
    assert imported.estimate({"l0": 12})["status"] == "extrapolated"
    assert imported.estimate({"l0": 3, "l1": 1})["status"] == "unsupported"
    with pytest.raises(ValueError, match="invalid_ranges"):
        admission_profile({**data, "ranges": {"l0": [8, 2]}})
    with pytest.raises(ValueError, match="unknown_admission_feature"):
        admission_profile({"metric": "incremental_memory_bytes", "fixed": 0,
                           "coefficients": {"retained_frame_bytes": 1}})


def test_error_and_unsupported_are_distinct():
    settings = dict(scale=100, tolerance=0.01)
    assert discrepancy(1, 0, **settings)["status"] == "compatible"
    assert discrepancy(False, True, **settings)["status"] == "different"
    assert discrepancy(None, 0, **settings) == {"status": "unavailable"}
    assert discrepancy(0, 0, supported=False, **settings) == {"status": "unsupported"}
    with pytest.raises(ValueError):
        discrepancy(1, True, **settings)


def test_dominance_with_ties_and_signed_prediction_bias():
    assert pareto({"a": [1, 2], "b": [2, 1], "c": [1, 3], "d": [1, 2]}) == ["a", "b", "d"]
    errors = prediction_error([10, 12, 14], [10, 13, 12])
    assert errors["bias"] == pytest.approx(1 / 3)
    assert errors["underestimates"] == errors["overestimates"] == 1
    assert errors["mae"] == errors["largest_shortfall"] == 1
