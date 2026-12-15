"""Пересчитать ресурсы L2, ошибки прогноза и графики по архиву измерений."""

import argparse
import hashlib
import json
from pathlib import Path

from polmon.core.figures import interval_svg
from polmon.research.guests import METRICS, analyze_guests


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    raw = (args.directory / "study.json").read_bytes()
    study = json.loads(raw)
    result = analyze_guests(study)
    result["sha256"] = hashlib.sha256(raw).hexdigest()
    for group in study["groups"]:
        for row in group["runs"]:
            path = args.directory / f"run-{group['guests']}-{row['repeat']}.json"
            if json.loads(path.read_bytes()) != row:
                parser.error(f"Расхождение с исходным измерением: {path.name}")
    args.output.mkdir()
    (args.output / "summary.json").write_text(json.dumps(result, indent=2, allow_nan=False) + "\n")
    for key in METRICS:
        if any(g["metrics"][key]["statistics"] for g in result["groups"]):
            (args.output / f"{key}.svg").write_text(interval_svg(result, key), "utf-8")


if __name__ == "__main__":
    main()
