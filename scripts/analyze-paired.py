"""Сравнение автоматического размещения с альтернативами внутри одних и тех же блоков."""

import argparse
import hashlib
import json
import runpy
from pathlib import Path

from polmon.core.figures import interval_svg
from polmon.research.analysis import summarize

STUDY = runpy.run_path(str(Path(__file__).with_name("compare-classes.py")))
METRIC = "reduction_percent"


def compare(rows, repeats):
    measured = {(r["block"], r["arm"]): r for r in rows if r["status"] == "measured"}
    groups = []
    for arm in STUDY["ARMS"]:
        if arm == "optimized":
            continue
        effects, missing = [], []
        for block in range(1, repeats + 1):
            auto = measured.get((block, "optimized"))
            base = measured.get((block, arm))
            if not auto or not base:
                missing.append(block)
                continue
            a, b = auto["ready_seconds"], base["ready_seconds"]
            if a <= 0 or b <= 0:
                raise ValueError("Недопустимое время готовности")
            effects.append({
                "block": block, "saved_seconds": b - a, METRIC: 100 * (b - a) / b,
                "different_answers": sum(v != base["answers"][k]
                                         for k, v in auto["answers"].items()),
            })
        metrics = {}
        for key in ("saved_seconds", METRIC):
            values = [e[key] for e in effects]
            metrics[key] = {"statistics": summarize(values, seed=STUDY["SEED"]) if values else None}
        groups.append({
            "arm": arm, "native_source": arm != "l0", "effects": effects, "missing": missing,
            "metrics": metrics, "faster": sum(e["saved_seconds"] > 0 for e in effects),
            "different_answers": sum(e["different_answers"] for e in effects),
        })
    return groups


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    STUDY["verify"](args.directory)
    raw = (args.directory / "study.json").read_bytes()
    study = json.loads(raw)
    groups = compare(study["rows"], study["repeats"])
    result = {
        "sha256": hashlib.sha256(raw).hexdigest(),
        "manifest": {"benchmark": "Сокращение времени готовности", "seed": study["seed"]},
        "complete": not any(g["missing"] for g in groups), "groups": groups,
    }
    args.output.mkdir()
    (args.output / "summary.json").write_text(
        json.dumps(result, indent=2, allow_nan=False, ensure_ascii=False) + "\n", "utf-8"
    )
    labels = {"l1": "L1", "l2": "L2", "manual": "Ручной выбор"}
    result["groups"] = [dict(g, label=labels[g["arm"]]) for g in groups if g["native_source"]]
    for metric, title in (("saved_seconds", "с"), (METRIC, "%")):
        svg = interval_svg(
            result, metric, unit=title,
            caption="Среднее по парам и 95% бутстреп-интервал · только нативный стек источника",
        )
        (args.output / f"{metric}.svg").write_text(svg, "utf-8")


if __name__ == "__main__":
    main()
