import json
from dataclasses import asdict
from pathlib import Path

import pytest

from polmon.scenarios.replay import MODEL, read_replay
from polmon.scenarios.timeline import Experiment, simulate
from polmon.topology import load_topology


def document(kind=Experiment.AVAILABILITY):
    lab = load_topology(Path("examples/topologies/l2-guests.yml"))
    return {
        "model": MODEL, "simulated": True,
        "topology": lab.model_dump(mode="json", by_alias=True),
        "scenario": kind, "source": "alpha", "target": "bravo", "network": "lab",
        "start_s": 1, "duration_s": 2,
        "limit_mbps": 4 if kind == Experiment.THROUGHPUT else None,
        "events": [asdict(event) for event in simulate(kind, 1, 2, 4)],
    }


@pytest.mark.parametrize("kind", list(Experiment))
def test_replay_roundtrip(tmp_path, kind):
    path = tmp_path / "trace.json"
    original = document(kind)
    path.write_text(json.dumps(original))
    assert read_replay(path).model_dump(mode="json", by_alias=True) == original


@pytest.mark.parametrize("change", [
    {"model": "future"}, {"simulated": False}, {"simulated": 1}, {"source": "bravo"},
    {"target": "unknown"}, {"network": "other"}, {"duration_s": 0}, {"start_s": True},
    {"limit_mbps": 5}, {"scenario": "throughput"}, {"events": []}, {"topology": {}},
])
def test_invalid_replay(tmp_path, change):
    path = tmp_path / "trace.json"
    path.write_text(json.dumps({**document(), **change}))
    with pytest.raises(ValueError):
        read_replay(path)


def test_replay_requires_exact_events_and_unique_keys(tmp_path):
    path = tmp_path / "trace.json"
    original = document()
    path.write_text('{"simulated":false,' + json.dumps(original)[1:])
    with pytest.raises(ValueError, match="Повтор"):
        read_replay(path)
    original["events"][0]["reachable"] = 1
    path.write_text(json.dumps(original))
    with pytest.raises(ValueError, match="События"):
        read_replay(path)
