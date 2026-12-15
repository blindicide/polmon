"""Randomized, blocked four-endpoint reachability study. Only L0 runs by default."""

import argparse
import hashlib
import json
import os
import random
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

from polmon import __version__
from polmon.benchmarks.common import hardware, source_revision
from polmon.benchmarks.synthetic import build_topology
from polmon.core.diagnostics import resource_snapshot
from polmon.research.analysis import summarize
from polmon.research.fidelity import PlanRequest, plan
from polmon.topology.io import dump_topology
from polmon.topology.models import NodeClass, Topology

ROOT = Path(__file__).resolve().parents[1]
SEED = 51002
ARMS = ("l0", "l1", "l2", "manual", "optimized")
NATIVE = {"l1", "manual", "optimized"}
PEERS = ("node-001", "node-002", "node-003")


def design():
    base = build_topology(4).model_dump(mode="json", by_alias=True)
    base["id"] = "paired-echo"
    rng = random.Random(SEED)
    for node in base["nodes"]:
        node["uuid"] = str(UUID(int=rng.getrandbits(128), version=4))
    request = PlanRequest.model_validate({
        "topology": base, "available": ["l0", "l1"],
        "budget": {"memory_mb": 1024, "cpu_millicores": 2000, "disk_mb": 1024},
        "nodes": [{"id": n["id"], "required": ["icmp"] + ([] if i else ["native_stack"])}
                  for i, n in enumerate(base["nodes"])],
    })
    proposal = plan(request)
    if proposal["status"] != "feasible":
        raise ValueError(proposal)
    assignments = {arm: [arm] * 4 for arm in ("l0", "l1", "l2")}
    assignments["manual"] = ["l1", "l1", "l0", "l0"]
    assignments["optimized"] = [proposal["allocation"][n["id"]]["class"] for n in base["nodes"]]
    definitions = {}
    for arm, classes in assignments.items():
        doc = Topology.model_validate(base).model_dump(mode="json", by_alias=True)
        for node, cls in zip(doc["nodes"], classes, strict=True):
            node["class"] = cls
        if arm == "l2":
            # Instrumentation only: collect the isolated source guest's own ICMP report.
            doc["nodes"][0]["services"] = [
                {"id": "report", "protocol": "tcp", "port": 8080, "implementation": "static_http"}
            ]
        definitions[arm] = Topology.model_validate(doc)
    inputs = request.model_dump(mode="json", by_alias=True)
    inputs["available"].sort()
    for demand in inputs["nodes"]:
        demand["required"].sort()
    return definitions, {"request": inputs, "proposal": proposal}


def ordinary(topology):
    from polmon.backends.hybrid.backend import HybridBackend
    from polmon.backends.namespace.backend import NamespaceBackend
    from polmon.backends.synthetic.backend import SyntheticBackend
    from polmon.backends.synthetic.protocols import SyntheticProtocolNetwork
    from polmon.orchestration import Orchestrator

    classes = {n.node_class for n in topology.nodes}
    if classes == {NodeClass.L0}:
        backend = SyntheticBackend()
    elif classes == {NodeClass.L1}:
        backend = NamespaceBackend()
    else:
        backend = HybridBackend()
    control = Orchestrator(topology, backend)
    baseline = resource_snapshot().process_rss_bytes
    start = time.monotonic()
    try:
        control.validate()
        control.create()
        control.start()
        ready = time.monotonic() - start
        if isinstance(backend, SyntheticBackend):
            network = SyntheticProtocolNetwork(backend.engine)

            def ping(source, address):
                return network.ping(source, address, payload=bytes(56)) is not None
        else:
            namespace = backend.namespace if isinstance(backend, HybridBackend) else backend

            def ping(source, address):
                stats = namespace.ping_statistics(source, address, count=1)
                if stats["transmitted"] != 1:
                    raise ValueError("no transmitted echo")
                return stats["received"] == 1
        answers = {n.id: ping(topology.nodes[0].id, str(n.interfaces[0].ipv4))
                   for n in topology.nodes[1:]}
        delta = resource_snapshot().process_rss_bytes - baseline
    finally:
        control.destroy()
    return {"answers": answers, "ready_seconds": ready, "controller_rss_delta_bytes": delta,
            "cleanup": not control.inspect().owned_resources}


def guest(topology, directory):
    from polmon_l1_vm.backend import VMBackend, VMLimits, readiness
    from polmon_l1_vm.images import ImageManifest, VMError

    from polmon.api.vm import IMAGE_NAME

    status = readiness()
    if not status["ready"] or not status["modes"].get("userns"):
        return {"status": "not_run", "reason": "userns_kvm_unavailable", "readiness": status}
    base = ROOT / "packaging/vm-image" / IMAGE_NAME
    if not base.is_file():
        return {"status": "not_run", "reason": "image_unavailable"}
    manifest = ROOT / "examples/vm/alpine-3.24.1-manifest.json"
    vm = VMBackend(
        base=base, manifest=ImageManifest.model_validate_json(manifest.read_text()),
        directory=directory, mode="userns", peer_report=True,
        limits=VMLimits(max_vms=4, max_vcpus=4, max_total_memory_mb=1536,
                        max_total_disk_mb=8192, memory_reserve_mb=1024, disk_reserve_mb=1024,
                        disk_mb=1536, memory_mb=256, vcpus=1),
    )
    baseline = resource_snapshot().process_rss_bytes
    start = time.monotonic()
    try:
        vm.create(topology)
        vm.start()
        vm.wait_ready()
        ready = time.monotonic() - start
        address = str(topology.nodes[0].interfaces[0].ipv4)
        deadline = time.monotonic() + 170
        while True:
            code, body = vm.fetch_http(address, 8080, "/pings.txt") or (None, "")
            if code == 200 and body == "".join(f"{key} ok\n" for key in PEERS):
                break
            if time.monotonic() >= deadline:
                break
            time.sleep(2)
        answers = {}
        if code == 200:
            for key, line in zip(PEERS, body.splitlines(), strict=True):
                if line not in (f"{key} ok", f"{key} fail"):
                    raise ValueError("invalid guest observation")
                answers[key] = line == f"{key} ok"
        sample = vm.sample()
        delta = resource_snapshot().process_rss_bytes - baseline
    except VMError as error:
        if error.code not in {"vm.host_cpu_limit", "vm.host_disk", "vm.host_memory"}:
            raise
        return {"status": "not_run", "reason": error.code}
    finally:
        vm.destroy()
    return {"answers": answers, "ready_seconds": ready, "controller_rss_delta_bytes": delta,
            "guest_sample": sample, "image_sha256": vm.manifest.sha256,
            "cleanup": not vm.resources() and not any(directory.iterdir())}


def analyze(rows):
    result = {}
    reference = {r["block"]: r for r in rows if r["arm"] == "l1" and r["status"] == "measured"}
    for arm in ARMS:
        runs = [r for r in rows if r["arm"] == arm and r["status"] == "measured"]
        pairs = [(r, reference[r["block"]]) for r in runs
                 if r["block"] in reference and arm != "l1"]
        entry = {"measured": len(runs),
                 "all_reachable": sum(all(r["answers"].values()) for r in runs)}
        for metric in ("ready_seconds", "controller_rss_delta_bytes"):
            if runs:
                entry[metric] = summarize([r[metric] for r in runs], seed=SEED)
            if pairs:
                entry[f"paired_minus_l1_{metric}"] = summarize(
                    [r[metric] - ref[metric] for r, ref in pairs], seed=SEED)
        if pairs:
            entry["against_l1"] = {
                "observations": len(PEERS) * len(pairs),
                "different": sum(r["answers"][key] != ref["answers"][key]
                                 for r, ref in pairs for key in PEERS),
            }
            differences = [run["ready_seconds"] - ref["ready_seconds"] for run, ref in pairs]
            entry["paired_ready_effect"] = {
                "blocks": len(pairs),
                "faster": sum(d < 0 for d in differences),
                "slower": sum(d > 0 for d in differences),
                "ties": sum(d == 0 for d in differences),
                "net_faster_fraction": sum((d < 0) - (d > 0) for d in differences) / len(pairs),
            }
        result[arm] = entry
    return result


def verify(directory):
    """Reconstruct the blocked design and reject missing, repeated or unpaired observations."""
    report = json.loads((directory / "study.json").read_bytes())
    rows = [json.loads(line) for line in (directory / "raw.jsonl").read_bytes().splitlines()]
    definitions, optimizer = design()
    rng = random.Random(SEED)
    order = [(i, arm) for i in range(1, report["repeats"] + 1)
             for arm in rng.sample(ARMS, len(ARMS))]
    if report["seed"] != SEED or report["optimizer"] != json.loads(json.dumps(optimizer)):
        raise ValueError("study design mismatch")
    if rows != report["rows"] or [(r["block"], r["arm"]) for r in rows] != order:
        raise ValueError("incomplete or inconsistent block records")
    for arm, topology in definitions.items():
        if (directory / f"{arm}.yml").read_text("utf-8") != dump_topology(topology):
            raise ValueError(f"{arm}: different topology")
    for row in rows:
        if row["status"] in {"not_run", "failed"}:
            continue
        if (row["status"] != "measured" or row["arm"] not in report["enabled"]
                or row.get("cleanup") is not True or set(row["answers"]) != set(PEERS)
                or any(type(value) is not bool for value in row["answers"].values())):
            raise ValueError("invalid observation")
    if analyze(rows) != report["summary"]:
        raise ValueError("statistics mismatch")
    return report["summary"]


def worker(arm, directory):
    command = [sys.executable, str(Path(__file__).resolve()), str(directory), "--worker", arm]
    if arm in NATIVE:
        command = [str(ROOT / "scripts/privileged-tests.sh"), "--", *command, "--isolated-lab"]
    if arm == "l2":
        command.append("--guests")
    proc = subprocess.run(command, cwd=ROOT, capture_output=True, text=True,
                          env={**os.environ, "PYTHONPATH": str(ROOT / "addons/l1-vm/src")})
    if proc.returncode:
        return {"status": "not_run" if proc.returncode == 2 and proc.stderr.startswith("NOT RUN")
                else "failed", "exit": proc.returncode, "reason": proc.stderr[-2000:]}
    try:
        row = json.loads(proc.stdout)
    except ValueError:
        return {"status": "failed", "reason": "invalid worker output"}
    if row.get("status") == "not_run":
        return row
    answers = row["answers"]
    ok = (row["cleanup"] and set(answers) == set(PEERS)
          and all(type(value) is bool for value in answers.values()))
    if arm == "l2":
        nodes = row["guest_sample"]["nodes"]
        ok = ok and set(nodes) == {"node-000", *PEERS} and all(
            n.get("rss_bytes") and n.get("fidelity") == "l2" for n in nodes.values())
    return {**row, "status": "measured" if ok else "failed"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--isolated-lab", action="store_true")
    parser.add_argument("--guests", action="store_true")
    parser.add_argument("--verify", action="store_true", help="reanalyze saved results only")
    parser.add_argument("--repeats", type=int, choices=range(1, 31), default=10)
    parser.add_argument("--worker", choices=ARMS, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if (args.guests or args.isolated_lab) and (sys.platform != "linux" or os.geteuid() == 0):
        parser.error("requires an unprivileged Linux operator")
    out = args.output.resolve()
    if args.verify:
        print({arm: entry["measured"] for arm, entry in verify(out).items()})
        return 0
    definitions, optimizer = design()
    enabled = {"l0"} | (NATIVE if args.isolated_lab else set()) | ({"l2"} if args.guests else set())
    if args.worker:
        if args.worker not in enabled:
            parser.error("arm requires explicit opt-in")
        topology = definitions[args.worker]
        row = guest(topology, out) if args.worker == "l2" else ordinary(topology)
        print(json.dumps(row, default=list))
        return 0
    out.mkdir(mode=0o700, parents=True, exist_ok=False)
    for arm, topology in definitions.items():
        (out / f"{arm}.yml").write_text(dump_topology(topology), "utf-8")
    rows = []
    report = {
        "started_at": datetime.now(UTC).isoformat(), "polmon_version": __version__,
        "source": source_revision(), "hardware": hardware(), "seed": SEED,
        "script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "repeats": args.repeats, "enabled": sorted(enabled), "optimizer": optimizer,
        "workload": "Cold lifecycle; node-000 -> node-001..003; binary ICMP reachability. "
                    "Guest report can retry during boot; no RTT or loss comparison.",
        "rows": rows,
    }
    rng = random.Random(SEED)
    failed = False
    for block in range(1, args.repeats + 1):
        for arm in rng.sample(ARMS, len(ARMS)):
            if arm not in enabled or failed:
                row = {"status": "not_run", "reason": "previous_failure" if failed else "disabled"}
            else:
                row = worker(arm, out / f"run-{block}-{arm}")
                failed = row["status"] == "failed"
            rows.append({"block": block, "arm": arm, **row})
            with (out / "raw.jsonl").open("a", encoding="utf-8") as stream:
                print(json.dumps(rows[-1]), file=stream)
    report["summary"] = analyze(rows)
    (out / "study.json").write_text(json.dumps(report, indent=2) + "\n", "utf-8")
    print({arm: entry["measured"] for arm, entry in report["summary"].items()})
    return 1 if failed else 2 if any(r["status"] == "not_run" and r["arm"] in enabled
                                    for r in rows) else 0


if __name__ == "__main__":
    sys.exit(main())
