"""Два сегмента: время планирования и развёртывания до готовности."""

import argparse
import json
import random
import time
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

from polmon.benchmarks.common import hardware, source_revision
from polmon.benchmarks.synthetic import build_topology
from polmon.research.analysis import summarize
from polmon.research.fidelity import PlanRequest, plan
from polmon.topology.io import load_topology

SEED = 51006
ARMS = ("manual", "heuristic")


def request(method):
    base = build_topology(8).model_dump(mode="json", by_alias=True)
    base["id"] = "two-segments"
    base["networks"].append({"id": "second", "ipv4_subnet": "192.168.238.0/24"})
    rng = random.Random(SEED)
    nodes = []
    for i, node in enumerate(base["nodes"]):
        node["uuid"] = str(UUID(int=rng.getrandbits(128), version=4))
        if i >= 4:
            node["interfaces"][0].update(network="second", ipv4=f"192.168.238.{i-3}")
        demand = {"id": node["id"], "required": ["icmp"]}
        if i % 4 == 0:
            demand["required"].append("native_stack")
        if method == "manual":
            demand["fixed"] = "l1" if i % 4 < 2 else "l0"
        nodes.append(demand)
    return PlanRequest.model_validate({
        "method": method, "nodes": nodes, "topology": base, "available": ["l0", "l1"],
        "budget": {"memory_mb": 1024, "cpu_millicores": 2000, "disk_mb": 1024},
    })


def order():
    rng = random.Random(SEED)
    return [(b, arm) for b in range(1, 11) for arm in rng.sample(ARMS, 2)]


def measure(folder, arm):
    from polmon.backends.hybrid.backend import HybridBackend
    from polmon.orchestration import Orchestrator

    inputs = request(arm)
    started = datetime.now(UTC).isoformat()
    before = time.perf_counter_ns()
    proposal = plan(inputs)
    planning = time.perf_counter_ns() - before
    path = folder / f"{arm}.yml"
    if proposal["topology_yaml"] != path.read_text("utf-8"):
        raise ValueError("Размещение изменилось")
    begin = time.perf_counter_ns()
    lab = load_topology(path)
    backend = HybridBackend()
    control = Orchestrator(lab, backend)
    try:
        control.validate()
        control.create()
        control.start()
        deployment = time.perf_counter_ns() - begin
        answers = {}
        for start in (0, 4):
            source = lab.nodes[start].id
            for peer in lab.nodes[start + 1:start + 4]:
                stats = backend.namespace.ping_statistics(source, str(peer.interfaces[0].ipv4),
                                                          count=1)
                if stats["transmitted"] != 1:
                    raise ValueError("Не подтверждена отправка запроса")
                answers[peer.id] = stats["received"] == 1
    finally:
        control.destroy()
    return {"started": started, "planning_ns": planning, "deployment_ns": deployment,
            "answers": answers, "cleanup": not control.inspect().owned_resources}


def analyze(folder):
    plans = {arm: plan(request(arm)) for arm in (*ARMS, "exact")}
    if plans["exact"]["objective"] != plans["heuristic"]["objective"]:
        raise ValueError("Эвристика не достигла точного минимума")
    for arm in ARMS:
        if (folder / f"{arm}.yml").read_text("utf-8") != plans[arm]["topology_yaml"]:
            raise ValueError("Изменено размещение")
    rows = [json.loads(line) for line in (folder / "raw.jsonl").read_bytes().splitlines()]
    if [(r["block"], r["arm"]) for r in rows] != order():
        raise ValueError("Нарушена структура пар")
    peers = {f"node-{i:03d}" for i in (1, 2, 3, 5, 6, 7)}
    for row in rows:
        if (set(row["answers"]) != peers or row["cleanup"] is not True
                or any(type(v) is not bool for v in row["answers"].values())
                or any(type(row[k]) is not int or row[k] <= 0
                       for k in ("planning_ns", "deployment_ns"))):
            raise ValueError("Неполный результат")
    groups = {}
    totals = {}
    for arm in ARMS:
        selected = [r for r in rows if r["arm"] == arm]
        totals[arm] = [r["planning_ns"] + r["deployment_ns"] for r in selected]
        groups[arm] = {
            "objective": plans[arm]["objective"], "estimated": plans[arm]["estimated"],
            "received": sum(sum(r["answers"].values()) for r in selected),
            "planning_ms": summarize([r["planning_ns"] / 1e6 for r in selected], seed=SEED),
            "total_ms": summarize([x / 1e6 for x in totals[arm]], seed=SEED),
        }
    pairs = zip(totals["manual"], totals["heuristic"], strict=True)
    effects = [100 * (m - h) / m for m, h in pairs]
    return {"groups": groups, "reduction_percent": summarize(effects, seed=SEED),
            "paired_percent": effects, "exact_objective": plans["exact"]["objective"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--isolated-lab", action="store_true")
    args = parser.parse_args()
    folder = args.folder
    if args.isolated_lab:
        folder.mkdir(exist_ok=False)
        manifest = {"host": hardware(), "source": source_revision(), "seed": SEED}
        (folder / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
        for arm in ARMS:
            (folder / f"{arm}.yml").write_text(plan(request(arm))["topology_yaml"], "utf-8")
        with (folder / "raw.jsonl").open("x", encoding="utf-8") as stream:
            for block, arm in order():
                row = {"block": block, "arm": arm, **measure(folder, arm)}
                print(json.dumps(row), file=stream, flush=True)
                if not row["cleanup"]:
                    raise RuntimeError("Остались ресурсы стенда")
        (folder / "summary.json").write_text(json.dumps(analyze(folder), indent=2) + "\n")
    result = analyze(folder)
    if json.loads((folder / "summary.json").read_bytes()) != result:
        raise ValueError("Расхождение при пересчёте")
    print(result["reduction_percent"])


if __name__ == "__main__":
    main()
