"""Randomized, single-process-per-deployment L0 memory study and held-out evaluation."""

import argparse
import hashlib
import json
import random
import subprocess
import sys
from dataclasses import asdict
from datetime import UTC, datetime
from itertools import product
from pathlib import Path
from threading import Event

from polmon.backends.synthetic.backend import SyntheticBackend
from polmon.backends.synthetic.protocols import SyntheticProtocolNetwork
from polmon.benchmarks.common import hardware, process_memory_status, source_revision
from polmon.orchestration import Orchestrator
from polmon.research.analysis import prediction_error
from polmon.research.prediction import fit_profile
from polmon.resources.policy import AdmissionController, ResourceLimits, ResourceMonitor
from polmon.topology.models import Topology

SEED = 51001
FACTORS = ((10, 25, 50, 100, 250), (1, 4), (0, 1), (4, 514))
DESIGN = list(product(*FACTORS, range(1, 4)))
random.Random(SEED).shuffle(DESIGN)


def build(size, segments):
    return Topology.model_validate({
        "id": "l0-memory",
        "networks": [{"id": f"net-{i}", "ipv4_subnet": f"192.168.{230+i}.0/24"}
                     for i in range(segments)],
        "nodes": [
            {"id": f"n{i}", "class": "l0", "interfaces": [{
                "id": "eth0", "network": f"net-{i % segments}",
                "mac": f"02:00:00:00:00:{i:02x}",
                "ipv4": f"192.168.{230 + i % segments}.{1 + i // segments}",
            }]} for i in range(size)
        ],
    })


def measure(index):
    size, segments, monitoring, limit, repeat = DESIGN[index]
    limits = ResourceLimits(monitor_interval_seconds=0.25)
    baseline = process_memory_status()["VmRSS"]
    topology = build(size, segments)
    AdmissionController(limits).admit_topology(topology, [])
    backend = SyntheticBackend()
    control = Orchestrator(topology, backend)
    control.validate()
    control.create()
    sampled, stop = Event(), Event()
    monitor = None
    try:
        control.start()
        if monitoring:
            monitor = ResourceMonitor(
                limits, lambda *_: stop.set(), on_sample=lambda _: sampled.set()
            )
            monitor.start()
            if not sampled.wait(3):
                raise RuntimeError("no monitor reading")
        network = SyntheticProtocolNetwork(backend.engine, capture_limit=limit)
        target = topology.nodes[segments].interfaces[0].ipv4
        for _ in range(256):
            if stop.is_set():
                raise RuntimeError("memory reserve")
            network.ping("n0", target, bytes(1024))
        if len(network.capture) != limit:
            raise RuntimeError("capture limit not reached")
        rss = process_memory_status()["VmRSS"]
        row = {
            "index": index, "repeat": repeat, "capture_limit_frames": limit,
            "features": {"l0": size, "networks": segments, "monitor": monitoring,
                         "retained_frame_bytes": sum(map(len, network.capture))},
            "baseline_bytes": baseline, "rss_bytes": rss,
            "incremental_memory_bytes": max(0, rss - baseline),
        }
    finally:
        if monitor:
            monitor.stop()
        control.destroy()
    if control.inspect().owned_resources or backend.engine.endpoints:
        raise RuntimeError("cleanup incomplete")
    return row


def evaluate(rows, training, full):
    metric = "incremental_memory_bytes"

    def features(row):
        x = row["features"]
        return x if full else {"l0": x["l0"]}

    train = [(features(r), r[metric]) for r in rows if r["features"]["l0"] in training]
    test = [r for r in rows if r["features"]["l0"] not in training]
    model = fit_profile(metric, train)
    predictions = [model.estimate(features(r)) for r in test]
    return {
        "training_sizes": training, "training_count": len(train), "model": asdict(model),
        "test_indices": [r["index"] for r in test],
        **{key: prediction_error([p[key] for p in predictions], [r[metric] for r in test])
           for key in ("predicted_bytes", "with_margin_bytes")},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--reanalyze", action="store_true")
    args = parser.parse_args()
    raw = args.directory / "measurements.jsonl"
    if not args.reanalyze:
        args.directory.mkdir(parents=True, exist_ok=False)
        manifest = {
            "started_at": datetime.now(UTC).isoformat(), "hardware": hardware(),
            "script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
            "source": source_revision(), "seed": SEED, "design": DESIGN,
            "design_columns": ["l0", "networks", "monitor", "capture_limit_frames", "repeat"],
            "worker": "fresh process, no warmup, 256 ICMP echoes, 1024 payload bytes",
        }
        (args.directory / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
        with raw.open("x", encoding="utf-8") as output:
            for index in range(len(DESIGN)):
                command = [sys.executable, __file__, "--worker", str(index)]
                try:
                    row = json.loads(subprocess.check_output(command, timeout=30, text=True))
                except (ValueError, subprocess.SubprocessError) as error:
                    output.write(json.dumps({"index": index, "failure": str(error)}) + "\n")
                    raise
                output.write(json.dumps(row) + "\n")
                output.flush()
    rows = [json.loads(line) for line in raw.read_text().splitlines()]
    for i, (row, design) in enumerate(zip(rows, DESIGN, strict=True)):
        if "failure" in row or row["index"] != i:
            raise ValueError("incomplete series")
        x = row["features"]
        if (x["l0"], x["networks"], x["monitor"], row["capture_limit_frames"],
                row["repeat"]) != design:
            raise ValueError("unexpected workload")
    result = {
        "sha256": hashlib.sha256(raw.read_bytes()).hexdigest(),
        "runs": len(rows),
        "evaluation": {
            study: {name: evaluate(rows, sizes, full) for name, full in
                    (("endpoints_only", False), ("joint", True))}
            for study, sizes in (("interpolation", [10, 50, 250]), ("extrapolation", [10, 25, 50]))
        },
    }
    (args.directory / "evaluation.json").write_text(json.dumps(result, indent=2) + "\n")
    print(result["runs"], result["sha256"])


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--worker":
        print(json.dumps(measure(int(sys.argv[2]))))
    else:
        main()
