import json
from dataclasses import asdict
from pathlib import Path

import pytest

from polmon.scenarios.replay import MODEL, read_replay
from polmon.scenarios.timeline import Experiment, simulate
from polmon.topology import load_topology


def document(kind=Experiment.AVAILABILITY):
    lab = load_topology(Path("examples/topologies/l2-guests.yml"))
    params = {Experiment.LOSS: {"loss_every": 3}, Experiment.SLOW_HTTP: {"response_ms": 400},
              Experiment.DNS: {"dns_octet": 7}}.get(kind, {})
    return {
        "model": MODEL, "simulated": True,
        "topology": lab.model_dump(mode="json", by_alias=True),
        "scenario": kind, "source": "alpha", "target": "bravo", "network": "lab",
        "start_s": 1, "duration_s": 2,
        "limit_mbps": 4 if kind == Experiment.THROUGHPUT else None,
        **params, "events": [asdict(event) for event in simulate(kind, 1, 2, 4, **params)],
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
    {"scenario": "dns"}, {"response_ms": 100}, {"dns_octet": 1}, {"loss_every": 2},
])
def test_invalid_replay(tmp_path, change):
    path = tmp_path / "trace.json"
    path.write_text(json.dumps({**document(), **change}))
    with pytest.raises(ValueError):
        read_replay(path)


def test_distinct_disruptions_and_recovery():
    loss = simulate(Experiment.LOSS, 2, 5, loss_every=3)
    assert [e.second for e in loss if e.outcome == "lost"] == [2, 5]
    assert all(e.reachable for e in loss)
    http = simulate(Experiment.SLOW_HTTP, 1, 2, response_ms=321)
    assert [e.response_ms for e in http] == [10, 321, 321, 10, 10, 10]
    assert all(e.http_status == 200 for e in http)
    dns = simulate(Experiment.DNS, 1, 1, dns_octet=254)
    assert dns[1].answer_ipv4 == "192.0.2.254"
    assert [e.second for e in dns if e.answer_ipv4 != e.expected_ipv4] == [1]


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
