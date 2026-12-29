"""M07–M08: парный контроль мониторинга, службы и нагрузки на одном ПК."""

import argparse
import hashlib
import json
import math
import os
import platform
import random
import runpy
import shutil
import subprocess
import sys
import time
from datetime import UTC, datetime
from itertools import product
from pathlib import Path

from polmon.api.vm import IMAGE_NAME
from polmon.benchmarks.common import hardware, source_revision
from polmon.core.figures import interval_svg
from polmon.research.analysis import summarize
from polmon.topology.io import dump_topology

VERIFY = runpy.run_path(str(Path(__file__).with_name("verify-mixed-memory.py")))
RUNNER = VERIFY["RUNNER"]
ROOT = RUNNER["ROOT"]
SEED = 51022
BLOCKS = {"M07": 10, "M08": 10}


def plan(study, blocks):
    if study not in BLOCKS or type(blocks) is not int or not 1 <= blocks <= BLOCKS[study]:
        raise ValueError("Недопустимое число блоков")
    designs = {
        "M07": list(product([1], [1, 2], ["idle", "monitor"])),
        "M08": list(product([1], [1], ["bare", "idle", "load"])),
    }
    rng = random.Random(SEED)
    rows = []
    for block in range(blocks):
        order = designs[study].copy()
        rng.shuffle(order)
        for l1, l2, variant in order:
            rows.append({"run": f"run-{len(rows)}", "block": block,
                         "size": [25, l1, l2], "variant": variant})
    return rows


def topology(row):
    return RUNNER["topology"](row["size"], service=row["variant"] != "bare")


def observe(vm, lab, variant):
    guest = lab.nodes[0]
    initial = RUNNER["snapshot"]()
    start = time.monotonic()
    points, responses = [], []
    if variant == "load":
        for _ in range(10):
            responses.append(vm.fetch_http(str(guest.interfaces[0].ipv4), guest.services[0].port))
    if variant == "monitor":
        for index in range(10):
            time.sleep(max(0, start + index - time.monotonic()))
            points.append({"seconds": time.monotonic() - start, "sample": vm.sample()})
    time.sleep(max(0, start + 10 - time.monotonic()))
    elapsed = time.monotonic() - start
    final = RUNNER["snapshot"]()
    return {"initial": initial, "final": final, "seconds": elapsed,
            "points": points, "responses": responses}


def total(tree, key):
    return sum(p[key] for p in tree)


def check_tree(tree):
    ids = {(p["pid"], p["start_ticks"]) for p in tree}
    if len(ids) != len(tree) or any(
        type(p["rss_bytes"]) is not int or p["rss_bytes"] < 0
        or not math.isfinite(p["cpu_seconds"]) or p["cpu_seconds"] < 0 for p in tree
    ):
        raise ValueError("Неверные данные процессов")
    return ids


def metrics(row, lab):
    VERIFY["verify_run"](row, lab)
    if (row["cleanup"] is not True or not math.isfinite(row["ready_seconds"])
            or row["sample"]["mixed"]["l0"]["running"] is not True):
        raise ValueError("Нет подтверждения готовности или очистки")
    ready = total(row["after"], "rss_bytes") - total(row["before"], "rss_bytes")
    result = {"ready_rss_bytes": ready, "ready_seconds": row["ready_seconds"]}
    initial, final = row["initial"], row["final"]
    if (not check_tree(initial) == check_tree(final) == check_tree(row["after"])
            or not 10 <= row["seconds"] <= 10.5):
        raise ValueError("Изменились процессы или нарушено время наблюдения")
    points = row["points"]
    if len(points) != (10 if row["variant"] == "monitor" else 0):
        raise ValueError("Неверное число отсчётов")
    for i, point in enumerate(points):
        VERIFY["verify_run"](row | {"sample": point["sample"]}, lab)
        sample = point["sample"]
        if (not i <= point["seconds"] <= i + .5
                or sample["mixed"]["l0"]["running"] is not True
                or sample["mixed"]["namespace_pids"] != row["sample"]["mixed"]["namespace_pids"]
                or any(n["pid"] != row["sample"]["nodes"][k]["pid"]
                       for k, n in sample["nodes"].items())):
            raise ValueError("Изменились условия мониторинга")
    responses = row["responses"]
    if len(responses) != (10 if row["variant"] == "load" else 0):
        raise ValueError("Неверное число чтений")
    guest = lab.nodes[0]
    expected = [200, f"POLMON {guest.id} {guest.uuid}\n"]
    cpu = total(final, "cpu_seconds") - total(initial, "cpu_seconds")
    if cpu < 0:
        raise ValueError("Нарушена монотонность времени процессора")
    return result | {
        "rss_change_bytes": total(final, "rss_bytes") - total(initial, "rss_bytes"),
        "cpu_seconds": cpu, "correct": responses.count(expected),
        "telemetry_json_bytes": sum(len(json.dumps(p, separators=(",", ":")).encode())
                                    for p in points),
    }


def effects(study, runs):
    pairs = ([("idle", "monitor")] if study == "M07"
             else [("bare", "idle"), ("idle", "load")])
    groups = {}
    for row in runs:
        key = row["size"][2], row["block"]
        groups.setdefault(key, {})[row["variant"]] = row["metrics"]
    results = {}
    for guests in sorted({k[0] for k in groups}):
        for base, other in pairs:
            rows = [g for (n, _), g in groups.items() if guests == n]
            results[f"{guests}:{other}-{base}"] = {
                metric: summarize([g[other][metric] - g[base][metric] for g in rows], seed=SEED)
                for metric in ("ready_rss_bytes", "ready_seconds", "rss_change_bytes",
                               "cpu_seconds", "telemetry_json_bytes")
            }
    return results


def analyze(directory):
    info = json.loads((directory / "manifest.json").read_bytes())
    study = info["study"]
    order = plan(study, info["blocks"])
    if info["seed"] != SEED or info["order"] != order:
        raise ValueError("Изменён план опыта")
    runs = []
    lines = (directory / "raw.jsonl").read_bytes().splitlines()
    for expected, line in zip(order, lines, strict=True):
        row = json.loads(line)
        lab = topology(expected)
        if (any(row[k] != v for k, v in expected.items()) or "failure" in row
                or (directory / f"{expected['run']}.yml").read_text("utf-8") != dump_topology(lab)):
            raise ValueError(f"{expected['run']}: отказ, нарушение порядка или изменение схемы")
        runs.append(expected | {"metrics": metrics(row, lab)})
    report = {"study": study, "pilot": info["blocks"] < BLOCKS[study], "runs": runs}
    report["paired_effects"] = effects(study, runs)
    if study == "M08":
        report["correct"] = sum(r["metrics"]["correct"] for r in runs)
        report["expected"] = 10 * info["blocks"]
    return report


def export(directory, report, output):
    output.mkdir()
    (output / "summary.json").write_text(json.dumps(report, indent=2, allow_nan=False) + "\n")
    labels = {"idle": "покой", "monitor": "опрос", "bare": "без службы", "load": "чтения"}
    for metric, title in (("rss_change_bytes", "изменение RSS, байт"),
                          ("cpu_seconds", "время ЦП, с"), ("ready_seconds", "готовность, с")):
        groups = []
        for key, stats in report["paired_effects"].items():
            guests, contrast = key.split(":")
            other, base = contrast.split("-")
            groups.append({"label": f"{guests} ВМ: {labels[other]} − {labels[base]}",
                           "metrics": {metric: {"statistics": stats[metric]}}})
        figure = {"manifest": {"benchmark": report["study"]}, "groups": groups,
                  "complete": not report["pilot"],
                  "sha256": hashlib.sha256((directory / "raw.jsonl").read_bytes()).hexdigest()}
        svg = interval_svg(figure, metric, unit=title,
                           caption="Средняя парная разность; 95% ДИ от десяти блоков")
        (output / f"{metric}.svg").write_text(svg, "utf-8")


def collect(args, order):
    out = args.directory.resolve()
    out.mkdir(mode=0o700)
    info = {"study": args.study, "blocks": args.blocks, "seed": SEED, "order": order,
            "started_at": datetime.now(UTC).isoformat(), "hardware": hardware(),
            "source": source_revision(), "isolation": "userns", "load": os.getloadavg(),
            "disk_free_bytes": shutil.disk_usage(out).free,
            "runner_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
            "expected_image_sha256": VERIFY["MANIFEST"]["sha256"],
            "window_seconds": 10,
            "warmup": False, "guest_ram_mib": 256, "guest_disk_mib": 1536,
            "qemu": subprocess.run(["qemu-system-x86_64", "--version"], check=True,
                                   capture_output=True, text=True).stdout.splitlines()[0]
            if shutil.which("qemu-system-x86_64") else None}
    (out / "manifest.json").write_text(json.dumps(info, indent=2) + "\n")
    for row in order:
        (out / f"{row['run']}.yml").write_text(dump_topology(topology(row)), "utf-8")
    with (out / "raw.jsonl").open("x") as stream:
        for index, row in enumerate(order):
            cmd = [sys.executable, __file__, "run", out, "--study", args.study,
                   "--blocks", str(args.blocks), "--image", args.image, "--worker", str(index)]
            env = {**os.environ, "PYTHONPATH": str(ROOT / "addons/l1-vm/src")}
            try:
                done = subprocess.run(cmd, text=True, capture_output=True, check=True,
                                      env=env)
                record = row | json.loads(done.stdout)
                print(json.dumps(record, allow_nan=False), file=stream, flush=True)
                metrics(record, topology(row))
            except subprocess.CalledProcessError as exc:
                print(json.dumps(row | {"failure": exc.stderr[-2000:]}), file=stream, flush=True)
                raise SystemExit(f"{row['run']}: {exc.stderr[-2000:]}") from exc
            print(f"{index + 1}/{len(order)}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    run = commands.add_parser("run")
    run.add_argument("directory", type=Path)
    run.add_argument("--study", choices=BLOCKS, required=True)
    run.add_argument("--blocks", type=int, help="Сокращённая серия для проверки методики")
    run.add_argument("--image", type=Path, default=ROOT / "packaging/vm-image" / IMAGE_NAME)
    run.add_argument("--worker", type=int, help=argparse.SUPPRESS)
    replay = commands.add_parser("analyze")
    replay.add_argument("directory", type=Path)
    replay.add_argument("--output", type=Path, help="Новый каталог сводки и иллюстраций")
    args = parser.parse_args()
    if args.action == "run":
        if (sys.platform != "linux" or os.geteuid() == 0
                or "microsoft" in platform.release().lower() or "WSL_INTEROP" in os.environ):
            parser.error("Требуется обычный пользователь нативного Linux")
        if args.blocks is None:
            args.blocks = BLOCKS[args.study]
        order = plan(args.study, args.blocks)
        args.image = args.image.resolve()
        if args.worker is not None:
            row = order[args.worker]
            result = RUNNER["measure"](
                row["size"], args.directory / row["run"], image=args.image, lab=topology(row),
                experiment=lambda vm, lab: observe(vm, lab, row["variant"]),
            )
            print(json.dumps(result | {"cleanup": True}, allow_nan=False))
            return
        collect(args, order)
    report = analyze(args.directory)
    if args.action == "run":
        export(args.directory, report, args.directory / "analysis")
    elif args.output:
        export(args.directory, report, args.output)
    else:
        print(json.dumps(report, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
