"""Проверка состава смешанных запусков и пересчёт модели без доступа к KVM."""

import argparse
import hashlib
import json
import random
import runpy
from pathlib import Path

from polmon.api.vm import MANIFEST
from polmon.research.calibration import Study
from polmon.topology.io import dump_topology

RUNNER = runpy.run_path(str(Path(__file__).with_name("measure-mixed-memory.py")))


def verify_run(row, lab, ram=256):
    sample = row["sample"]
    mixed = sample["mixed"]
    guests = sample["nodes"]
    peers = mixed["peers"]
    expected = {node.id: (str(node.uuid), node.node_class.value) for node in lab.nodes}
    actual = {k: (v["uuid"], v["fidelity"]) for k, v in (guests | peers).items()}
    if (expected != actual or set(guests) != {k for k, (_, c) in expected.items() if c == "l2"}
            or set(peers) != expected.keys() - guests.keys()
            or set(mixed["namespace_pids"]) != {k for k, (_, c) in expected.items() if c == "l1"}
            or sample["guest_memory_mb_each"] != ram
            or sample["image"]["sha256"] != MANIFEST["sha256"]
            or not row["ready_seconds"] > 0):
        raise ValueError(f"{row['run']}: состав стенда не соответствует плану")
    before, = row["before"]
    tree = {p["pid"]: p for p in row["after"]}
    required = [before["pid"], *mixed["namespace_pids"].values(),
                *(g["pid"] for g in guests.values())]
    if (len(tree) != len(row["after"]) or len(set(required)) != len(required)
            or not set(required) <= tree.keys()
            or tree[before["pid"]]["start_ticks"] != before["start_ticks"]
            or any(type(p["rss_bytes"]) is not int or p["rss_bytes"] < 0
                   for p in [before, *tree.values()])):
        raise ValueError(f"{row['run']}: неверное дерево процессов")


def verify(directory):
    manifest = json.loads((directory / "manifest.json").read_bytes())
    variable = manifest.get("vary_ram") is True
    design = [list(size) for size in RUNNER["RAM_DESIGN" if variable else "DESIGN"]]
    repeats = len(manifest["order"]) // len(design)
    order = list(range(len(design))) * repeats
    random.Random(RUNNER["SEED"]).shuffle(order)
    if (not 1 <= repeats <= 10 or manifest["design"] != design
            or manifest["order"] != order or manifest["seed"] != RUNNER["SEED"]):
        raise ValueError("Нарушен план измерений")
    labs = [RUNNER["topology"](size) for size in design]
    for lab in labs:
        if (directory / f"{lab.id}.yml").read_text("utf-8") != dump_topology(lab):
            raise ValueError(f"Изменено описание {lab.id}")
    rows = [json.loads(line) for line in (directory / "raw.jsonl").read_bytes().splitlines()]
    for i, (row, index) in enumerate(zip(rows, order, strict=True)):
        if row["run"] != f"run-{i}" or row["size"] != design[index]:
            raise ValueError("Нарушен порядок запусков")
        verify_run(row, labs[index], design[index][3] if variable else 256)
    raw = (directory / "study.json").read_bytes()
    study = Study.model_validate_json(raw)
    if (study.environment != manifest["hardware"]["platform"]
            or study.model_dump()["trials"] != RUNNER["prepare"](rows)):
        raise ValueError("Измерения не соответствуют входам модели")
    result = study.evaluate()
    result["input_sha256"] = hashlib.sha256(raw).hexdigest()
    for name, value in (("evaluation", result), ("profile", result["profile"])):
        if json.loads((directory / "analysis" / f"{name}.json").read_bytes()) != value:
            raise ValueError(f"Расхождение при пересчёте: {name}")
    return result["groups"]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    print(verify(parser.parse_args().directory))
