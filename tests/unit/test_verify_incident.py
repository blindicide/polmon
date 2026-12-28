import json
import subprocess
import sys

import pytest

from polmon.scenarios.incidents import Case, Study, study
from polmon.scenarios.verify_incident import MAX_BYTES, verify_file


@pytest.fixture
def report():
    def port(n):
        return {"network": "lan", "id": "eth0", "ipv4": f"192.168.239.{n}",
                "mac": f"02:00:00:00:00:0{n}"}

    src, dst = port(1), port(2)
    sample = study(Case.MAIL, source_ip=src["ipv4"], source_mac=src["mac"], peer_mac=dst["mac"])
    data = sample.results({i: i in (0, 1, 3) for i in range(8)})
    data["context"] = {"topology": "demo", "network": "lan", "source": "a", "target": "b",
                       "source_port": src, "target_port": dst}
    data["assumed_cost"] = {"fp": 1, "fn": 5.0}
    for score in data["scores"].values():
        score["cost"] = score["fp"] + 5.0 * score["fn"]
    return data


def test_independent_recount_by_id(report, tmp_path, monkeypatch):
    report["records"].reverse()
    path = tmp_path / "report.json"
    path.write_text(json.dumps(report))
    for method in ("results", "decisions"):
        monkeypatch.setattr(Study, method, None)
    monkeypatch.setattr("polmon.scenarios.incidents.metrics", None)
    scores = verify_file(path)
    assert scores["operator"].model_dump() == {
        "tp": 2, "fp": 1, "tn": 4, "fn": 1, "precision": 2 / 3, "recall": 2 / 3,
        "false_alarm_rate": 0.2, "cost": 6,
    }
    assert scores["accept_all"].precision is None
    assert scores["both"].cost == 11


@pytest.mark.parametrize(("field", "value"), [
    ("model", "other"), ("simulated", False), ("case", "arp"),
    ("context.network", "other"), ("reference.identity", "other"),
    ("records.0.id", 2), ("records.0.id", True), ("records.0.id", 9),
    ("records.0.operator", None), ("records.0.operator", False),
    ("records.0.expected.incident", 0), ("records.0.expected.reason", "sender"),
    ("records.0.observed.topic", "report"), ("records.0.decisions.identity", True),
    ("records.0.decisions.either", 0), ("assumed_cost.fp", 2),
    ("assumed_cost.fn", 5.000000001), ("assumed_cost.fn", 0.5), ("assumed_cost.fn", True),
    ("scores.accept_all.precision", 0), ("scores.operator.cost", 7),
    ("scores.operator.fp", True), ("scores.identity.tp", 3), ("scores.either.tn", 4),
    ("scores.both.fn", 1), ("scores.operator.precision", 0.67),
    ("scores.identity.recall", 1), ("scores.either.false_alarm_rate", 0),
])
def test_invalid_report(report, tmp_path, field, value):
    *parents, key = field.split(".")
    obj = report
    for name in parents:
        obj = obj[int(name) if name.isdigit() else name]
    obj[key] = value
    path = tmp_path / "invalid.json"
    path.write_text(json.dumps(report))
    with pytest.raises(ValueError):
        verify_file(path)


def test_cli(report, tmp_path):
    path = tmp_path / "report.json"
    command = [sys.executable, "-m", "polmon.scenarios.verify_incident", str(path)]
    path.write_text(json.dumps(report))
    result = subprocess.run(command, capture_output=True, check=True)
    assert json.loads(result.stdout)["operator"]["cost"] == 6
    report["scores"]["operator"]["cost"] = 0
    path.write_text(json.dumps(report))
    result = subprocess.run(command, capture_output=True)
    assert result.returncode == 2 and b"scores.operator.cost" in result.stderr
    assert not result.stdout


def test_duplicate_keys_and_size(report, tmp_path):
    path = tmp_path / "report.json"
    path.write_text(json.dumps(report).replace('"id": 1,', '"id": 1, "id": 1,', 1))
    with pytest.raises(ValueError, match="JSON"):
        verify_file(path)
    path.write_text(json.dumps(report) + " " * MAX_BYTES)
    with pytest.raises(ValueError, match="большой"):
        verify_file(path)
