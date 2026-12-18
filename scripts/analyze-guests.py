"""Пересчитать ресурсы L2, ошибки прогноза и графики по архиву измерений."""

import argparse
import hashlib
import json
import runpy
from pathlib import Path

from polmon.api.vm import MANIFEST
from polmon.core.figures import interval_svg
from polmon.research.guests import METRICS, analyze_guests
from polmon.topology.io import dump_topology


def verify_inputs(result, lab):
    config = result["configuration"]
    encoded = json.dumps(config, sort_keys=True, separators=(",", ":")).encode()
    sample = result["sample"]
    limits = config["limits"]
    if (hashlib.sha256(encoded).hexdigest() != result["configuration_sha256"]
            or config["topology"] != lab.model_dump(mode="json", by_alias=True)
            or config["mode"] != "userns" or config["hold_seconds"] != 0
            or config["legacy_vm_nodes"] or limits["checkpoint"] or limits["display"]
            or limits["memory_mb"] != 256 or limits["vcpus"] != 1 or limits["disk_mb"] != 1536
            or sample["guest_memory_mb_each"] != limits["memory_mb"]
            or sample["topology_id"] != lab.id or config["image_sha256"] != MANIFEST["sha256"]
            or sample["image"]["sha256"] != config["image_sha256"]
            or {k: v["uuid"] for k, v in sample["nodes"].items()}
            != {n.id: str(n.uuid) for n in lab.nodes}):
        raise ValueError(f"{lab.id}: изменена конфигурация или состав измеренных ВМ")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    raw = (args.directory / "study.json").read_bytes()
    study = json.loads(raw)
    result = analyze_guests(study)
    result["sha256"] = hashlib.sha256(raw).hexdigest()
    generate = runpy.run_path(str(Path(__file__).with_name("evaluate-guests.py")))
    if study["seed"] != generate["SEED"]:
        parser.error("Изменено начальное значение генератора")
    for group in study["groups"]:
        lab = generate["topology"](group["guests"])
        definition = args.directory / f"l2-{group['guests']}.yml"
        if definition.read_text("utf-8") != dump_topology(lab):
            parser.error(f"Расхождение с планом: {definition.name}")
        for row in group["runs"]:
            path = args.directory / f"run-{group['guests']}-{row['repeat']}.json"
            if json.loads(path.read_bytes()) != row:
                parser.error(f"Расхождение с исходным измерением: {path.name}")
            if row["status"] == "passed":
                verify_inputs(row["result"], lab)
    args.output.mkdir()
    (args.output / "summary.json").write_text(json.dumps(result, indent=2, allow_nan=False) + "\n")
    for key in METRICS:
        if any(g["metrics"][key]["statistics"] for g in result["groups"]):
            (args.output / f"{key}.svg").write_text(interval_svg(result, key), "utf-8")


if __name__ == "__main__":
    main()
