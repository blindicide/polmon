"""Сравнение автоматического размещения с альтернативами внутри одних и тех же блоков."""

import argparse
import hashlib
import json
import math
import runpy
import statistics
from pathlib import Path

from polmon.core.figures import interval_svg
from polmon.research.analysis import pareto, summarize
from polmon.research.fidelity import CAPABILITIES

STUDY = runpy.run_path(str(Path(__file__).with_name("compare-classes.py")))
METRIC = "reduction_percent"
PROFILES = {
    "Только ICMP": (0, False),
    "Источник": (1, False),
    "Первые два": (2, False),
    "Все четыре": (4, False),
    "Свои ядра": (4, True),
}


def frontiers(rows, repeats):
    """Сначала требуем полное совпадение с L2, затем минимизируем время и резервы."""
    measured = {(r["block"], r["arm"]): r for r in rows if r["status"] == "measured"}
    definitions, _ = STUDY["design"]()
    points = {}
    for arm, topology in definitions.items():
        pairs = [(measured[b, arm], measured[b, "l2"]) for b in range(1, repeats + 1)
                 if (b, arm) in measured and (b, "l2") in measured]
        costs = topology.estimate_resources()
        points[arm] = {
            "blocks": len(pairs),
            "different": sum(a["answers"][k] != b["answers"][k]
                             for a, b in pairs for k in STUDY["PEERS"]),
            "seconds": statistics.mean(a["ready_seconds"] for a, _ in pairs) if pairs else None,
            "estimated": costs.model_dump(),
        }
    profiles = {}
    for label, (count, independent) in PROFILES.items():
        eligible, excluded = {}, {}
        for arm, lab in definitions.items():
            point = points[arm]
            nodes = sorted(lab.nodes, key=lambda n: n.id)
            capabilities = [CAPABILITIES[n.node_class] for n in nodes]
            if (any("icmp" not in c for c in capabilities)
                    or any("native_stack" not in c for c in capabilities[:count])
                    or independent and any("independent_kernel" not in c for c in capabilities)):
                excluded[arm] = "unsupported"
            elif point["blocks"] != repeats:
                excluded[arm] = "incomplete"
            elif point["different"]:
                excluded[arm] = "incompatible"
            else:
                cost = point["estimated"]
                eligible[arm] = (point["seconds"], cost["memory_mb"], cost["cpu_millicores"],
                                 cost["disk_mb"])
        profiles[label] = {"excluded": excluded, "pareto": pareto(eligible) if eligible else []}
    return {"reference": "l2", "points": points, "profiles": profiles}


def curve(data):
    """Минимальное время на каждом фронте; пропуски разрывают линию."""
    svg = ['<svg xmlns="http://www.w3.org/2000/svg" width="900" height="420" '
           'font-family="sans-serif" font-size="15" fill="#192b3b">',
           '<rect width="100%" height="100%" fill="white"/>',
           '<text x="20" y="24">Среднее время готовности, с · логарифмическая шкала</text>']
    points = data["points"]
    times = [p["seconds"] for p in points.values() if p["seconds"] is not None]
    low = math.floor(math.log10(min(times, default=1)))
    high = max(low + 1, math.ceil(math.log10(max(times, default=10))))

    def y(power):
        return round(335 - 270 * (power - low) / (high - low), 2)

    for power in range(low, high + 1):
        level = y(power)
        svg.append(f'<path d="M90 {level}H880" stroke="#d3dde7"/>'
                   f'<text x="12" y="{level+5}">{10**power:g}</text>')
    previous = None
    names = {"optimized": "Авто", "manual": "Вручную", "l0": "L0", "l1": "L1", "l2": "L2"}
    for i, (label, profile) in enumerate(data["profiles"].items()):
        x = 155 + 160 * i
        svg.append(f'<text x="{x}" y="370" text-anchor="middle">{label}</text>')
        if not profile["pareto"]:
            previous = None
            continue
        arm = min(profile["pareto"], key=lambda k: points[k]["seconds"])
        value = points[arm]["seconds"]
        level = y(math.log10(value))
        if previous:
            svg.append(f'<path d="M{previous}L{x} {level}" stroke="#007566" stroke-width="2"/>')
        previous = f"{x} {level}"
        svg.append(f'<circle cx="{x}" cy="{level}" r="5" fill="#007566"/>'
                   f'<text x="{x}" y="{level-12}" text-anchor="middle">'
                   f'{names[arm]} · {value:.3g}</text>')
    svg.append('<text x="450" y="404" text-anchor="middle">Требования к нативному стеку '
               'и независимости ядер · четыре узла · совпадение ответов с L2</text></svg>')
    return "\n".join(svg)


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
    frontier = frontiers(study["rows"], study["repeats"])
    (args.output / "pareto.json").write_text(
        json.dumps(frontier, ensure_ascii=False, indent=2, allow_nan=False) + "\n", "utf-8"
    )
    (args.output / "pareto.svg").write_text(curve(frontier), "utf-8")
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
