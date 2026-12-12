"""Repeated lifecycle stress in one unprivileged process; no host networking."""

import argparse
import json
import time
from datetime import UTC, datetime
from pathlib import Path

from polmon.backends.synthetic.backend import SyntheticBackend
from polmon.backends.synthetic.protocols import SyntheticProtocolNetwork
from polmon.benchmarks.common import hardware, process_memory_status, source_revision
from polmon.benchmarks.synthetic import build_topology
from polmon.orchestration import Orchestrator


def cycle(backend, topology):
    control = Orchestrator(topology, backend)
    control.validate()
    control.create()
    try:
        control.start()
        network = SyntheticProtocolNetwork(backend.engine, capture_limit=64)
        for cold in (True, False):
            for node in topology.nodes[1:]:
                result = network.ping(topology.nodes[0].id, node.interfaces[0].ipv4)
                if result.arp_resolved != cold or result.payload != b"polmon":
                    raise RuntimeError("unexpected echo or cache state")
        dropped, retained = network.capture.snapshot()
        if len(retained) != 64 or dropped != 6 * (len(topology.nodes) - 1) - 64:
            raise RuntimeError("unexpected capture-window accounting")
    finally:
        control.destroy()
    stats = backend.engine.stats()
    if (control.inspect().owned_resources or backend.running or stats.endpoint_count
            or stats.network_count or stats.queued_packet_count or stats.scheduled_event_count):
        raise RuntimeError("resources remained after destroy")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--cycles", type=int, default=10_000)
    args = parser.parse_args()
    if not 1 <= args.cycles <= 100_000:
        parser.error("cycles outside 1..100000")
    topology = build_topology(50)
    backend = SyntheticBackend(max_endpoints=50)
    args.output.mkdir(mode=0o700, parents=True, exist_ok=False)
    document = {
        "started_at": datetime.now(UTC).isoformat(), "hardware": hardware(),
        "revision": source_revision(), "topology": topology.model_dump(mode="json", by_alias=True),
        "requested": args.cycles, "completed": 0, "capture_limit": 64,
        "echoes_per_cycle": 98, "status": "incomplete",
    }
    started = time.monotonic()
    baseline = process_memory_status().get("VmRSS")
    with (args.output / "samples.jsonl").open("x", encoding="utf-8") as stream:
        try:
            for i in range(args.cycles + 1):
                if i:
                    cycle(backend, topology)
                    document["completed"] = i
                if i % 100 == 0 or i == args.cycles:
                    sample = {"cycle": i, "elapsed": time.monotonic() - started,
                              **process_memory_status()}
                    stream.write(json.dumps(sample, allow_nan=False) + "\n")
                    stream.flush()
                    if baseline and sample.get("VmRSS", 0) > baseline + 128 * 2**20:
                        raise RuntimeError("RSS growth exceeds 128 MiB")
            document["status"] = "passed"
        except Exception as error:
            document.update(status="failed", failure=str(error))
            raise
        finally:
            document["elapsed_seconds"] = time.monotonic() - started
            (args.output / "run.json").write_text(json.dumps(document, indent=2) + "\n", "utf-8")
    print(document["status"], document["completed"], document["elapsed_seconds"])


if __name__ == "__main__":
    main()
