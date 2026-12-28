import runpy

import pytest

from polmon.research.observations import read_exchange

study = runpy.run_path("scripts/compare-isolation.py")


def test_control_delivery_and_frame_order(tmp_path):
    topology = study["design"]()["l0"]
    answers = study["measure"]("l0", topology)
    assert {k: v["delivered"] for k, v in answers.items()} == study["EXPECTED"]
    rows = [{"block": 1, "arm": arm, "answers": answers} for arm in ("l0", "l1")]
    for key, example in study["examples"](rows, topology):
        path = tmp_path / f"{key}.json"
        path.write_text(example.model_dump_json())
        data = read_exchange(path).report()
        assert data["reference_match"]
        assert data["comparison"] == {"l0": "match", "l1": "match", "l2": "missing"}
        kinds = ["arp_request", "arp_reply", "echo_request", "echo_reply"]
        assert [f["kind"] for f in data["frames"]] == (kinds if data["expected"] else [])
        assert all(f["observed_at"] > 0 for f in data["frames"])


def test_incomplete_and_false_delivery():
    rows = []
    for block, arm in study["order"]():
        negative = "no_peer_in_segment" if arm == "l0" else "no_route"
        answers = {k: {"delivered": v, "reason": "echo_reply" if v else negative,
                       "observed_at": 1} for k, v in study["EXPECTED"].items()}
        rows.append({"block": block, "arm": arm, "answers": answers, "cleanup": True})
    with pytest.raises(ValueError):
        study["analyze"](rows[1:])
    first = next(r for r in rows if r["arm"] == "manual")
    result = first["answers"]["node-003"]
    result.update(delivered=True, reason="echo_reply")
    summary = study["analyze"](rows)["manual"]["node-003"]
    assert summary == {"delivered": 1, "different_from_l1": 1, "unexpected": 1}
    result.update(delivered=False, reason="unsupported")
    with pytest.raises(ValueError):
        study["analyze"](rows)
