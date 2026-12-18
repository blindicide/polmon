"""Сравнение L1 и смешанного стенда в изолированных пространствах имён Linux."""

import argparse
import hashlib
import json
import random
import runpy
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

from polmon import __version__
from polmon.benchmarks.common import hardware, source_revision
from polmon.core.figures import bars
from polmon.research.analysis import discrepancy, summarize
from polmon.topology.io import dump_topology
from polmon.topology.models import Topology

STUDY = runpy.run_path(str(Path(__file__).with_name("compare-classes.py")))
SEED = 51005
COUNT = 5
ARMS = ("l1", "manual")


def design():
    base, _ = STUDY["design"]()
    result = {}
    for arm in ARMS:
        data = base[arm].model_dump(mode="json", by_alias=True)
        data["nodes"][1]["services"] = [
            {"id": "web", "protocol": "tcp", "port": 8080, "implementation": "static_http"}
        ]
        result[arm] = Topology.model_validate(data)
    return result


def order():
    rng = random.Random(SEED)
    return [(i, arm) for i in range(1, 11) for arm in rng.sample(ARMS, 2)]


def measure(lab, arm):
    from polmon.backends.hybrid.backend import HybridBackend
    from polmon.backends.namespace.backend import NamespaceBackend
    from polmon.orchestration import Orchestrator

    backend = NamespaceBackend() if arm == "l1" else HybridBackend()
    control = Orchestrator(lab, backend)
    started = datetime.now(UTC).isoformat()
    try:
        control.validate()
        control.create()
        control.start()
        ns = backend if arm == "l1" else backend.namespace
        client, server, target, _ = lab.nodes
        ping = ns.ping_statistics(client.id, str(target.interfaces[0].ipv4), count=COUNT)
        http = ns.probe_tcp(client.id, str(server.interfaces[0].ipv4), 8080)
    finally:
        control.destroy()
    return {"started": started, "ping": ping, "http": http,
            "cleanup": not control.inspect().owned_resources}


def analyze(rows):
    if [(r["block"], r["arm"]) for r in rows] != order():
        raise ValueError("Нарушена структура пар")
    values = {}
    for row in rows:
        ping = row["ping"]
        received = ping["received"]
        if (row["cleanup"] is not True or type(row["http"]) is not bool
                or ping["transmitted"] != COUNT or type(received) is not int
                or not 0 <= received <= COUNT
                or ping["loss_percent"] != (COUNT - received) / COUNT * 100
                or (not received and ping["rtt_avg_ms"] is not None)):
            raise ValueError("Некорректное наблюдение")
        values[row["block"], row["arm"]] = {
            "reachable": bool(received), "http": row["http"], "received": received,
            "loss_percent": ping["loss_percent"], "rtt_avg_ms": ping["rtt_avg_ms"],
        }
    scales = {"reachable": 1, "http": 1, "received": COUNT, "loss_percent": 100, "rtt_avg_ms": 1}
    result = {}
    for key, scale in scales.items():
        pairs, deltas = [], []
        for block in range(1, 11):
            reference, candidate = [values[block, arm][key] for arm in ARMS]
            comparison = discrepancy(candidate, reference, scale=scale,
                                     tolerance=0.1 if key == "rtt_avg_ms" else 0)
            pairs.append({"block": block, "reference": reference, "candidate": candidate,
                          **comparison})
            if key == "rtt_avg_ms" and comparison["status"] != "unavailable":
                deltas.append(candidate - reference)
        result[key] = {"pairs": pairs, "counts": dict(Counter(p["status"] for p in pairs))}
        if deltas:
            result[key]["paired_delta_ms"] = summarize(deltas, seed=SEED)
    return result


def verify(folder):
    raw = (folder / "raw.jsonl").read_bytes()
    report = json.loads((folder / "summary.json").read_bytes())
    for arm, lab in design().items():
        if (folder / f"{arm}.yml").read_text("utf-8") != dump_topology(lab):
            raise ValueError("Изменена топология")
    if (report["seed"] != SEED or report["sha256"] != hashlib.sha256(raw).hexdigest()
            or report["metrics"] != analyze([json.loads(line) for line in raw.splitlines()])):
        raise ValueError("Расхождение при пересчёте")
    return report["metrics"]


def timing_plot(metrics):
    pairs = metrics["rtt_avg_ms"]["pairs"]
    values = [(f"Блок {p['block']} · {label}", round(1000 * p[key]))
              for p in pairs for key, label in (("reference", "L1"), ("candidate", "L1 + L0"))
              if p[key] is not None]
    return bars(values, "Средний RTT, мкс · пропуски не заменяются нулём")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--isolated-lab", action="store_true")
    parser.add_argument("--svg", type=Path)
    args = parser.parse_args()
    folder = args.directory
    if args.isolated_lab:
        labs = design()
        report = {"version": __version__, "seed": SEED, "host": hardware(),
                  "source": source_revision()}
        folder.mkdir(exist_ok=False)
        for arm, lab in labs.items():
            (folder / f"{arm}.yml").write_text(dump_topology(lab), "utf-8")
        path = folder / "raw.jsonl"
        rows = []
        with path.open("x", encoding="utf-8") as stream:
            for block, arm in order():
                row = {"block": block, "arm": arm, **measure(labs[arm], arm)}
                print(json.dumps(row, allow_nan=False), file=stream, flush=True)
                if not row["cleanup"]:
                    raise RuntimeError("Остались ресурсы стенда")
                rows.append(row)
        report.update(metrics=analyze(rows), sha256=hashlib.sha256(path.read_bytes()).hexdigest())
        (folder / "summary.json").write_text(json.dumps(report, indent=2, allow_nan=False) + "\n")
    metrics = verify(folder)
    if args.svg:
        args.svg.write_text(timing_plot(metrics), "utf-8")
    for key, metric in metrics.items():
        print(key, metric["counts"])


if __name__ == "__main__":
    main()
