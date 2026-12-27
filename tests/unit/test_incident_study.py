import pytest

from polmon.scenarios.incidents import Case, metrics, study


@pytest.mark.parametrize("case", list(Case))
def test_paired_decisions(case):
    lab = study(case, source_ip="192.168.239.11", source_mac="02:00:00:00:00:01",
                peer_mac="02:00:00:00:00:02")
    assert len(lab.records) == len(lab.truth) == 8
    partial = lab.results({0: False})
    assert "operator" not in partial["scores"]
    assert partial["records"][1]["operator"] is None
    result = lab.results({i: v.incident for i, v in enumerate(lab.truth)})
    scores = result["scores"]
    assert result["simulated"] and scores["operator"]["recall"] == 1
    assert scores["accept_all"]["fn"] == 3 and scores["accept_all"]["precision"] is None
    assert scores["either"]["tp"] == 3 and scores["either"]["fp"] == 2
    assert scores["both"]["fn"] == 2
    assert all(sum(row[k] for k in ("tp", "fn", "fp", "tn")) == 8 for row in scores.values())


def test_undefined_metrics():
    assert metrics([False], [True])["recall"] is None
    assert metrics([True], [False])["false_alarm_rate"] is None
    with pytest.raises(ValueError):
        metrics([True], [])
