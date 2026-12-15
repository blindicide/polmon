"""Контрольный опыт L0/L1/L2: прирост суммы RSS дерева процессов в userns."""

import argparse
import json
import os
import random
import subprocess
import sys
import time
from datetime import UTC, datetime
from itertools import product
from pathlib import Path
from uuid import UUID

from polmon.api.vm import IMAGE_NAME
from polmon.benchmarks.common import hardware, source_revision
from polmon.benchmarks.synthetic import build_topology
from polmon.resources.analytics import process_sample, process_tree
from polmon.topology.io import dump_topology
from polmon.topology.models import Topology

ROOT = Path(__file__).resolve().parents[1]
SEED = 51004
DESIGN = list(product((1, 25, 50), (1, 2), (1, 2)))


def topology(size):
    a, b, c = size
    data = build_topology(a + b + c).model_dump(mode="json", by_alias=True)
    data["id"] = f"mixed-{a}-{b}-{c}"
    rng = random.Random(SEED)
    for i, node in enumerate(data["nodes"]):
        node["uuid"] = str(UUID(int=rng.getrandbits(128), version=4))
        node["class"] = "l2" if i < c else "l1" if i < b + c else "l0"
    data["nodes"][0]["services"] = [
        {"id": "web", "protocol": "tcp", "port": 8080, "implementation": "static_http"}
    ]
    return Topology.model_validate(data)


def snapshot():
    pids, complete = process_tree((os.getpid(),))
    samples = [process_sample(pid) for pid in pids]
    if not complete or not all(samples) or process_tree((os.getpid(),)) != (pids, True):
        raise RuntimeError("Неполное или изменившееся дерево процессов")
    return samples


def measure(size, directory):
    from polmon_l1_vm.backend import VMLimits, readiness
    from polmon_l1_vm.images import ImageManifest
    from polmon_l1_vm.mixed import MixedBackend

    status = readiness()
    if not status["ready"] or not status["modes"]["userns"]:
        raise RuntimeError("NOT RUN: userns/KVM")
    manifest = ROOT / "examples/vm/alpine-3.24.1-manifest.json"
    lab = topology(size)
    guests = [node.id for node in lab.nodes if node.node_class == "l2"]
    vm = MixedBackend(
        vm_nodes=guests, directory=directory, mode="userns",
        base=ROOT / "packaging/vm-image" / IMAGE_NAME,
        manifest=ImageManifest.model_validate_json(manifest.read_bytes()),
        limits=VMLimits(disk_mb=1536, memory_reserve_mb=1024, disk_reserve_mb=1024),
    )
    before = snapshot()
    start = time.monotonic()
    try:
        vm.create(lab)
        vm.start()
        vm.wait_ready()
        elapsed = time.monotonic() - start
        after = snapshot()
        pids = {r["pid"] for r in after}
        if any(pid not in pids for pid, _ in [*vm.identities.values(), *vm.holders.values()]):
            raise RuntimeError("Нет отсчёта для гостя или процесса пространства имён")
        result = {"before": before, "after": after, "ready_seconds": elapsed,
                  "sample": vm.sample()}
    finally:
        vm.destroy()
    if vm.resources() or any(directory.iterdir()):
        raise RuntimeError("Ресурсы стенда не освобождены")
    return result


def prepare(rows):
    trials = []
    for row in rows:
        a, b, c = row["size"]
        before, after = [sum(p["rss_bytes"] for p in row[k]) for k in ("before", "after")]
        trials.append({
            "run": row["run"], "split": "test" if a == 25 else "train",
            "features": {"l0": a, "l1": b, "l2": c, "guest_ram_mb": 256 * c, "networks": 1,
                         "interfaces": a + b + c, "services": 1, "monitor": 0, "capture_bytes": 0},
            "incremental_memory_bytes": max(0, after - before),
        })
    return trials


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--repeats", type=int, choices=range(1, 11), default=3)
    parser.add_argument("--worker", type=int, choices=range(len(DESIGN)), help=argparse.SUPPRESS)
    args = parser.parse_args()
    if sys.platform != "linux" or os.geteuid() == 0:
        parser.error("Требуется обычный пользователь Linux")
    out = args.directory.resolve()
    if args.worker is not None:
        print(json.dumps(measure(DESIGN[args.worker], out)))
        return
    out.mkdir(mode=0o700)
    order = list(range(len(DESIGN))) * args.repeats
    random.Random(SEED).shuffle(order)
    info = {"started_at": datetime.now(UTC).isoformat(), "hardware": hardware(),
            "source": source_revision(), "seed": SEED, "order": order, "design": DESIGN}
    (out / "manifest.json").write_text(json.dumps(info, indent=2) + "\n")
    for size in DESIGN:
        lab = topology(size)
        (out / f"{lab.id}.yml").write_text(dump_topology(lab), "utf-8")
    rows = []
    with (out / "raw.jsonl").open("x") as stream:
        for i, index in enumerate(order):
            run = f"run-{i}"
            done = subprocess.run(
                [sys.executable, __file__, out / run, "--worker", str(index)],
                env={**os.environ, "PYTHONPATH": str(ROOT / "addons/l1-vm/src")},
                text=True, capture_output=True, check=False,
            )
            if done.returncode:
                failure = {"run": run, "size": DESIGN[index], "failure": done.stderr[-2000:]}
                print(json.dumps(failure), file=stream)
                raise SystemExit(done.stderr[-2000:])
            rows.append({"run": run, "size": DESIGN[index], **json.loads(done.stdout)})
            print(json.dumps(rows[-1]), file=stream, flush=True)
    data = {
        "environment": info["hardware"]["platform"],
        "measurement": "Прирост суммы RSS дерева процессов до готовности, без экспорта PCAP",
        "trials": prepare(rows),
    }
    (out / "study.json").write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n")


if __name__ == "__main__":
    main()
