"""Измерить прирост RSS при развёртывании L0 без трафика в Linux."""

import argparse
import json
import random
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event

from polmon.api.control import ControlPlane
from polmon.benchmarks.common import hardware, process_memory_status, source_revision
from polmon.benchmarks.synthetic import build_topology
from polmon.resources import ResourceMonitor
from polmon.topology.io import dump_topology

SEED = 51003


def measure(size, monitoring):
    with TemporaryDirectory() as directory:
        control = ControlPlane(directory, l0_only=True)
        try:
            topology = build_topology(size)
            control.load_topology(dump_topology(topology))
            before = process_memory_status()["VmRSS"]
            control.deploy(topology.id)
            monitor = None
            try:
                if monitoring:
                    sampled, stopped = Event(), Event()
                    monitor = ResourceMonitor(control.limits, lambda *_: stopped.set(),
                                              on_sample=lambda _: sampled.set())
                    monitor.start()
                    if not sampled.wait(3) or stopped.is_set():
                        raise RuntimeError("Нет отсчёта монитора или исчерпан резерв памяти")
                after = process_memory_status()["VmRSS"]
            finally:
                if monitor:
                    monitor.stop()
                control.destroy(topology.id)
            return {"before": before, "after": after, "cap": control.limits.max_capture_bytes}
        finally:
            control.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    directory = parser.parse_args().directory
    directory.mkdir()
    design = [(n, m) for n in (10, 25, 50, 100, 250) for m in (0, 1)] * 5
    random.Random(SEED).shuffle(design)
    manifest = {"hardware": hardware(), "source": source_revision(), "seed": SEED,
                "started_at": datetime.now(UTC).isoformat(), "design": design}
    (directory / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    trials = []
    with (directory / "raw.jsonl").open("x") as raw:
        for i, (size, monitoring) in enumerate(design):
            run = f"idle-{i}"
            try:
                data = json.loads(subprocess.check_output(
                    [sys.executable, __file__, "--worker", str(size), str(monitoring)],
                    text=True, timeout=30
                ))
            except (ValueError, subprocess.SubprocessError) as error:
                raw.write(json.dumps({"run": run, "failure": str(error)}) + "\n")
                raise
            raw.write(json.dumps({"run": run, "l0": size, "monitor": monitoring, **data}) + "\n")
            raw.flush()
            trials.append({
                "run": run, "split": "train" if size in (10, 50, 100) else "test",
                "features": {"l0": size, "l1": 0, "l2": 0, "guest_ram_mb": 0,
                             "networks": 1, "interfaces": size, "services": 0,
                             "monitor": monitoring, "capture_bytes": data["cap"]},
                "incremental_memory_bytes": max(0, data["after"] - data["before"]),
            })
    study = {"environment": manifest["hardware"]["platform"],
             "measurement": "L0: max(0, RSS после deploy − RSS после load_topology), без трафика",
             "trials": trials}
    (directory / "study.json").write_text(json.dumps(study, ensure_ascii=False, indent=2) + "\n")


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "--worker":
        print(json.dumps(measure(int(sys.argv[2]), int(sys.argv[3]))))
    else:
        main()
