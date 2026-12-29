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
RAM_DESIGN = list(product((25,), (1,), (1, 2), (256, 288, 320)))


def topology(size, *, service=True):
    a, b, c = size[:3]
    data = build_topology(a + b + c).model_dump(mode="json", by_alias=True)
    data["id"] = f"mixed-{a}-{b}-{c}"
    if len(size) == 4:
        data["id"] += f"-ram-{size[3]}"
    rng = random.Random(SEED)
    for i, node in enumerate(data["nodes"]):
        node["uuid"] = str(UUID(int=rng.getrandbits(128), version=4))
        node["class"] = "l2" if i < c else "l1" if i < b + c else "l0"
    data["nodes"][0]["services"] = [
        {"id": "web", "protocol": "tcp", "port": 8080, "implementation": "static_http"}
    ] if service else []
    return Topology.model_validate(data)


def snapshot():
    pids, complete = process_tree((os.getpid(),))
    samples = [process_sample(pid) for pid in pids]
    if not complete or not all(samples) or process_tree((os.getpid(),)) != (pids, True):
        raise RuntimeError("Неполное или изменившееся дерево процессов")
    return samples


def backend(size, directory, lab, image):
    from polmon_l1_vm.backend import VMLimits, readiness
    from polmon_l1_vm.images import ImageManifest
    from polmon_l1_vm.mixed import MixedBackend

    status = readiness()
    if not status["ready"] or not status["modes"]["userns"]:
        raise RuntimeError("NOT RUN: userns/KVM")
    manifest = ROOT / "examples/vm/alpine-3.24.1-manifest.json"
    guests = [node.id for node in lab.nodes if node.node_class == "l2"]
    return MixedBackend(
        vm_nodes=guests, directory=directory, mode="userns",
        base=image,
        manifest=ImageManifest.model_validate_json(manifest.read_bytes()),
        limits=VMLimits(memory_mb=size[3] if len(size) == 4 else 256,
                        disk_mb=1536, memory_reserve_mb=1024, disk_reserve_mb=1024),
    )


def measure(size, directory, *, observe=False, lab=None, image=None, experiment=None):
    lab = lab or topology(size)
    vm = backend(size, directory, lab, image or ROOT / "packaging/vm-image" / IMAGE_NAME)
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
        if experiment is not None:
            vm.lab.verify_isolated()
            result.update(experiment(vm, lab))
            vm.lab.verify_isolated()
        if observe:
            samples = []
            started = time.monotonic()
            for _ in range(10):
                time.sleep(1)
                sample = vm.sample()
                tree = snapshot()
                samples.append({"seconds": time.monotonic() - started,
                                "sample": sample, "after": tree})
            result["monitoring"] = samples
    finally:
        vm.destroy()
    if vm.resources() or any(directory.iterdir()):
        raise RuntimeError("Ресурсы стенда не освобождены")
    return result


def prepare(rows):
    trials = []
    for row in rows:
        a, b, c = row["size"][:3]
        variable = len(row["size"]) == 4
        ram = row["size"][3] if variable else 256
        held_out = ram == 288 if variable else a == 25
        before, after = [sum(p["rss_bytes"] for p in row[k]) for k in ("before", "after")]
        trials.append({
            "run": row["run"], "split": "test" if held_out else "train",
            "features": {"l0": a, "l1": b, "l2": c, "guest_ram_mb": ram * c, "networks": 1,
                         "interfaces": a + b + c, "services": 1, "monitor": 0, "capture_bytes": 0},
            "incremental_memory_bytes": max(0, after - before),
        })
    return trials


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--repeats", type=int, choices=range(1, 11), default=3)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--vary-ram", action="store_true",
                        help="Обучение на 256 и 320 МиБ, проверка на 288 МиБ на гостя")
    modes.add_argument("--observe", action="store_true",
                       help="Десять отсчётов мониторинга после готовности без переобучения")
    parser.add_argument("--worker", type=int, choices=range(len(DESIGN)), help=argparse.SUPPRESS)
    args = parser.parse_args()
    if sys.platform != "linux" or os.geteuid() == 0:
        parser.error("Требуется обычный пользователь Linux")
    out = args.directory.resolve()
    design = RAM_DESIGN if args.vary_ram else DESIGN
    if args.observe:
        design = [(25, 1, 1), (25, 1, 2)]
    if args.worker is not None:
        if args.worker >= len(design):
            parser.error("Нет такой конфигурации в плане")
        print(json.dumps(measure(design[args.worker], out, observe=args.observe)))
        return
    out.mkdir(mode=0o700)
    order = list(range(len(design))) * args.repeats
    random.Random(SEED).shuffle(order)
    info = {"started_at": datetime.now(UTC).isoformat(), "hardware": hardware(),
            "source": source_revision(), "seed": SEED, "order": order, "design": design}
    if args.vary_ram:
        info["vary_ram"] = True
    if args.observe:
        info["monitoring"] = {"samples": 10, "pause_seconds": 1}
    (out / "manifest.json").write_text(json.dumps(info, indent=2) + "\n")
    for size in design:
        lab = topology(size)
        (out / f"{lab.id}.yml").write_text(dump_topology(lab), "utf-8")
    rows = []
    with (out / "raw.jsonl").open("x") as stream:
        for i, index in enumerate(order):
            run = f"run-{i}"
            done = subprocess.run(
                [sys.executable, __file__, out / run, "--worker", str(index),
                 *(["--vary-ram"] if args.vary_ram else []),
                 *(["--observe"] if args.observe else [])],
                env={**os.environ, "PYTHONPATH": str(ROOT / "addons/l1-vm/src")},
                text=True, capture_output=True, check=False,
            )
            if done.returncode:
                failure = {"run": run, "size": design[index], "failure": done.stderr[-2000:]}
                print(json.dumps(failure), file=stream)
                raise SystemExit(done.stderr[-2000:])
            rows.append({"run": run, "size": design[index], **json.loads(done.stdout)})
            print(json.dumps(rows[-1]), file=stream, flush=True)
    if args.observe:
        return
    data = {
        "environment": info["hardware"]["platform"],
        "measurement": "Прирост суммы RSS дерева процессов до готовности, без экспорта PCAP",
        "trials": prepare(rows),
    }
    (out / "study.json").write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n")


if __name__ == "__main__":
    main()
