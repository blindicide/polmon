"""Автономная проверка десятиминутного наблюдения и отката гостя."""

import argparse
import hashlib
import json
from itertools import pairwise
from pathlib import Path

from polmon.api.vm import MANIFEST
from polmon.topology.io import load_topology

ROOT = Path(__file__).resolve().parents[1]


def verify(result):
    config = result["configuration"]
    digest = hashlib.sha256(json.dumps(config, sort_keys=True, separators=(",", ":")).encode())
    topology = load_topology(ROOT / "examples/topologies/three-classes.yml")
    if (digest.hexdigest() != result["configuration_sha256"]
            or config["topology"] != topology.model_dump(mode="json", by_alias=True)
            or config["hold_seconds"] != 600 or config["image_sha256"] != MANIFEST["sha256"]
            or config["mode"] != "userns" or len(result["observations"]) != 12
            or result["probes"] != {"guest": [True], "namespace": [True], "synthetic": []}):
        raise ValueError("Нарушен план наблюдений")
    history = [result["sample"], *result["observations"], result["restored_sample"]]
    times = [s["uptime_seconds"] for s in history]
    if any(b <= a for a, b in pairwise(times)) or times[-2] - times[0] < 600:
        raise ValueError("Недостаточная длительность или нарушен порядок измерений")
    identities = set()
    expected = {n.id: (str(n.uuid), n.node_class.value) for n in topology.nodes}
    for sample in history:
        mixed = sample["mixed"]
        guest = sample["nodes"]["guest"]
        pids = guest["pid"], mixed["namespace_pids"]["namespace"]
        identities.add(pids)
        actual = {k: (v["uuid"], v["fidelity"])
                  for k, v in (sample["nodes"] | mixed["peers"]).items()}
        if (expected != actual or mixed["l0"]["running"] is not True
                or not all(type(p) is int and p > 0 for p in pids)
                or pids[0] == pids[1] or not guest["rss_bytes"] or len(identities) != 1):
            raise ValueError("Изменены узлы или процессы стенда")
    checkpoint = result["checkpoint"]
    if (checkpoint["scope"] != "l2_guests_only"
            or checkpoint["guest_state"]["guest"] != {
                "status": "verified", "same_instance": True,
                "first_after_save": 1, "first_after_restore": 1,
            }):
        raise ValueError("Не подтверждён откат счётчика в том же экземпляре ВМ")
    return {"seconds_before_restore": times[-2] - times[0], "samples": len(history),
            "peak_sampled_qemu_rss_bytes": max(s["nodes"]["guest"]["rss_bytes"] for s in history)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    print(json.dumps(verify(json.loads(parser.parse_args().report.read_bytes()))))
