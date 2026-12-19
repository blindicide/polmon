"""Сравнение суммы RSS при готовности и во время наблюдения за тем же стендом."""

import argparse
import json
import math
import random
import runpy
from pathlib import Path

from polmon.core.figures import bars
from polmon.research.analysis import summarize
from polmon.research.prediction import admission_profile
from polmon.topology.io import dump_topology

VERIFY = runpy.run_path(str(Path(__file__).with_name("verify-mixed-memory.py")))
RUNNER = VERIFY["RUNNER"]


def rss(tree):
    return sum(p["rss_bytes"] for p in tree)


def identities(tree):
    return {(p["pid"], p["start_ticks"]) for p in tree}


def compare(row, lab, profile):
    VERIFY["verify_run"](row, lab)
    if len(row["monitoring"]) != 10:
        raise ValueError("Неполная серия наблюдений")
    baseline = rss(row["before"])
    ready = rss(row["after"]) - baseline
    observed = []
    elapsed = 0
    for point in row["monitoring"]:
        if set(point) != {"sample", "seconds", "after"}:
            raise ValueError("Неверные поля отсчёта")
        VERIFY["verify_run"](row | point, lab)
        sample = point["sample"]
        if (not math.isfinite(point["seconds"]) or point["seconds"] - elapsed < 0.999
                or identities(point["after"]) != identities(row["after"])
                or sample["mixed"]["l0"]["running"] is not True
                or sample["mixed"]["namespace_pids"] != row["sample"]["mixed"]["namespace_pids"]
                or any(n["pid"] != row["sample"]["nodes"][k]["pid"]
                       for k, n in sample["nodes"].items())):
            raise ValueError(f"{row['run']}: нарушена последовательность или сменились процессы")
        observed.append(rss(point["after"]) - baseline)
        elapsed = point["seconds"]
    idle = profile.topology_estimate(lab, monitor=False, capture_bytes=0)
    monitored = profile.topology_estimate(lab, monitor=True, capture_bytes=0)
    if (idle["status"] != "estimated"
            or monitored != {"status": "unsupported", "outside_scope": ["monitor"]}):
        raise ValueError("Изменилась область исходной модели")
    return {
        "run": row["run"], "guests": row["size"][2], "elapsed_seconds": elapsed,
        "ready_bytes": ready, "observed_bytes": observed, "maximum_bytes": max(observed),
        "change_bytes": max(observed) - ready, "last_change_bytes": observed[-1] - ready,
        "ready_with_margin_bytes": idle["with_margin_bytes"], "monitored": monitored,
    }


def analyze(directory, profile_path):
    manifest = json.loads((directory / "manifest.json").read_bytes())
    design = [[25, 1, 1], [25, 1, 2]]
    order = [0, 1] * 3
    random.Random(RUNNER["SEED"]).shuffle(order)
    if (manifest["design"] != design or manifest["seed"] != RUNNER["SEED"]
            or manifest["order"] != order
            or manifest["monitoring"] != {"samples": 10, "pause_seconds": 1}):
        raise ValueError("Неверный план наблюдений")
    profile = admission_profile(json.loads(profile_path.read_bytes()))
    runs = []
    lines = (directory / "raw.jsonl").read_bytes().splitlines()
    for i, (line, index) in enumerate(zip(lines, order, strict=True)):
        row = json.loads(line)
        lab = RUNNER["topology"](design[index])
        if (row["run"] != f"run-{i}" or row["size"] != design[index]
                or (directory / f"{lab.id}.yml").read_text("utf-8") != dump_topology(lab)):
            raise ValueError("Порядок или состав стендов изменён")
        runs.append(compare(row, lab, profile))
    groups = {}
    figure = []
    for guests in (1, 2):
        group = [r for r in runs if r["guests"] == guests]
        groups[str(guests)] = {
            key.removesuffix("_bytes"): summarize([r[key] / 2**20 for r in group])
            for key in ("ready_bytes", "maximum_bytes", "change_bytes", "last_change_bytes")
        }
        for r in group:
            name = f"{guests} L2 · {r['run']}"
            figure.append((f"{name} · готовность", round(r["ready_bytes"] / 1024)))
            figure.append((f"{name} · максимум наблюдений", round(r["maximum_bytes"] / 1024)))
    return {"runs": runs, "statistics_mib": groups}, bars(
        figure, "Прирост суммы RSS дерева процессов относительно исходного состояния, КиБ"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("profile", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    report, svg = analyze(args.directory, args.profile)
    args.output.mkdir()
    (args.output / "summary.json").write_text(json.dumps(report, indent=2, allow_nan=False) + "\n")
    (args.output / "rss.svg").write_text(svg + "\n", "utf-8")
