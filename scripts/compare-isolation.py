"""F04: две доступные цели и одна без маршрута на фиксированном стенде."""

import argparse
import hashlib
import json
import random
import runpy
import subprocess
import sys
import time
from pathlib import Path

from polmon.backends.hybrid.backend import HybridBackend
from polmon.backends.namespace.backend import NamespaceBackend
from polmon.backends.synthetic.backend import SyntheticBackend
from polmon.backends.synthetic.engine import SyntheticEngineError
from polmon.backends.synthetic.protocols import SyntheticProtocolNetwork
from polmon.benchmarks.common import hardware, source_revision
from polmon.orchestration import Orchestrator
from polmon.research.observations import Exchange
from polmon.topology.io import dump_topology
from polmon.topology.models import Topology

SEED = 51022
ARMS = ("l0", "l1", "manual", "optimized")
EXPECTED = {"node-001": True, "node-002": True, "node-003": False}


def design():
    original, _ = runpy.run_path(str(Path(__file__).with_name("compare-classes.py")))["design"]()
    result = {}
    for arm in ARMS:
        doc = original[arm].model_dump(mode="json", by_alias=True)
        doc["id"] = "isolated-echo"
        doc["networks"].append({"id": "separate", "ipv4_subnet": "192.168.238.0/24"})
        doc["nodes"][-1]["interfaces"][0].update(network="separate", ipv4="192.168.238.4")
        result[arm] = Topology.model_validate(doc)
    return result


def measure(arm, topology):
    backend = {"l0": SyntheticBackend, "l1": NamespaceBackend}.get(arm, HybridBackend)()
    control = Orchestrator(topology, backend)
    answers = {}
    source = topology.nodes[0].id
    try:
        control.validate()
        control.create()
        control.start()
        if arm == "l0":
            network = SyntheticProtocolNetwork(backend.engine)
        else:
            ns = backend if arm == "l1" else backend.namespace
        for node in topology.nodes[1:]:
            address = str(node.interfaces[0].ipv4)
            if arm == "l0":
                try:
                    network.ping(source, address, payload=bytes(56))
                    reason = "echo_reply"
                except SyntheticEngineError as exc:
                    if exc.message_code != "synthetic.no_endpoint_for_ipv4":
                        raise
                    reason = "no_peer_in_segment"
            else:
                # Отказ sudo, тайм-аут и любая другая ошибка не доказывают изоляцию.
                command = ns._as_owner(ns.names.namespaces[source], "ping", "-n", "-c", "1",
                                       "-W", "2", address)
                probe = ns.runner.run(command, privileged=True, check=False, timeout=5)
                if probe.returncode == 0:
                    reason = "echo_reply"
                elif probe.returncode == 2 and "Network is unreachable" in probe.stderr:
                    reason = "no_route"
                else:
                    raise ValueError(f"{node.id}: ping {probe.returncode}: {probe.stderr}")
            answers[node.id] = {"delivered": reason == "echo_reply", "reason": reason,
                                "observed_at": time.time_ns() // 1000}
    finally:
        control.destroy()
    if control.inspect().owned_resources:
        raise ValueError("Остались ресурсы стенда")
    return answers


def order():
    rng = random.Random(SEED)
    return [(b, arm) for b in range(1, 11) for arm in rng.sample(ARMS, len(ARMS))]


def analyze(rows):
    if [(r["block"], r["arm"]) for r in rows] != order():
        raise ValueError("Нарушен план блоков")
    results = {}
    for row in rows:
        answers = row["answers"]
        if answers.keys() != EXPECTED.keys() or row.get("cleanup") is not True:
            raise ValueError("Нет полного наблюдения")
        for answer in answers.values():
            negative = "no_peer_in_segment" if row["arm"] == "l0" else "no_route"
            if (answer["reason"] not in ("echo_reply", negative)
                    or answer["delivered"] is not (answer["reason"] == "echo_reply")
                    or type(answer["observed_at"]) is not int or answer["observed_at"] <= 0):
                raise ValueError("Некорректный результат пробы")
        results[row["block"], row["arm"]] = {k: a["delivered"] for k, a in answers.items()}
    return {arm: {peer: {
        "delivered": sum(results[b, arm][peer] for b in range(1, 11)),
        "different_from_l1": sum(results[b, arm][peer] != results[b, "l1"][peer]
                                 for b in range(1, 11)),
        "unexpected": sum(results[b, arm][peer] != expected for b in range(1, 11)),
    } for peer, expected in EXPECTED.items()} for arm in ARMS}


def examples(rows, topology):
    first = {r["arm"]: r["answers"] for r in rows if r["block"] == 1}
    source = topology.nodes[0]
    for target in topology.nodes[1:]:
        observations = {}
        for arm, origin in (("l0", "synthetic"), ("l1", "namespace")):
            a = first[arm][target.id]
            observations[arm] = {"origin": origin, "delivered": a["delivered"],
                                 "observed_at": a["observed_at"]}
        yield target.id, Exchange(source=source.id, target=target.id, block=1,
                                  source_port=source.interfaces[0],
                                  target_port=target.interfaces[0],
                                  observations=observations)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--isolated-lab", action="store_true")
    mode.add_argument("--verify", action="store_true")
    parser.add_argument("--worker", choices=ARMS, help=argparse.SUPPRESS)
    args = parser.parse_args()
    root = args.directory
    topologies = design()
    raw = root / "raw.jsonl"
    if args.worker:
        if not args.isolated_lab:
            parser.error("--isolated-lab")
        print(json.dumps(measure(args.worker, topologies[args.worker])))
        return 0
    if args.isolated_lab:
        root.mkdir(parents=True, exist_ok=False)
        manifest = {"seed": SEED, "source": source_revision(), "host": hardware(),
                    "script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                    "l2": "not_run", "order": order(), "expected": EXPECTED,
                    "initial_state": "fresh_process_and_lab"}
        (root / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
        for arm, topology in topologies.items():
            (root / f"{arm}.yml").write_text(dump_topology(topology))
        with raw.open("x") as stream:
            for block, arm in order():
                run = subprocess.run(
                    [sys.executable, __file__, str(root), "--isolated-lab", "--worker", arm],
                    capture_output=True, text=True,
                )
                if run.returncode:
                    (root / "failure.txt").write_text(f"{block} {arm}\n{run.stderr}")
                    raise RuntimeError(f"{block} {arm}: {run.stderr}")
                answers = json.loads(run.stdout)
                row = {"block": block, "arm": arm, "cleanup": True, "answers": answers}
                print(json.dumps(row), file=stream, flush=True)
                if answers["node-003"]["delivered"]:
                    raise RuntimeError("Нарушена изоляция")
    manifest = json.loads((root / "manifest.json").read_text())
    if (manifest["seed"] != SEED or manifest["expected"] != EXPECTED
            or manifest["order"] != [list(pair) for pair in order()]
            or manifest["initial_state"] != "fresh_process_and_lab"):
        raise ValueError("Нарушен план исследования")
    rows = [json.loads(line) for line in raw.read_text().splitlines()]
    summary = analyze(rows)
    for arm, topology in topologies.items():
        if (root / f"{arm}.yml").read_text() != dump_topology(topology):
            raise ValueError(f"{arm}: изменилась схема")
    outputs = {"summary": summary}
    for key, example in examples(rows, topologies["l0"]):
        outputs[key] = example.model_dump(mode="json")
    for name, data in outputs.items():
        path = root / f"{name}.json"
        if args.isolated_lab:
            path.write_text(json.dumps(data, indent=2) + "\n")
        elif json.loads(path.read_text()) != data:
            raise ValueError(f"{name}: расхождение при пересчёте")
    print(json.dumps(summary))
    return int(any(v["unexpected"] for arm in summary.values() for v in arm.values()))


if __name__ == "__main__":
    raise SystemExit(main())
