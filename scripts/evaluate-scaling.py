"""Оценка одной серии L0. Планы классов не являются измерениями."""

import argparse
import json
from dataclasses import asdict
from pathlib import Path

from polmon.benchmarks.cli import analyze_series
from polmon.core.figures import interval_svg
from polmon.research.analysis import cliffs_delta, discrepancy, pareto, prediction_error
from polmon.research.fidelity import PlanRequest, plan
from polmon.research.prediction import fit_profile

SIZES = [10, 25, 50, 100, 250]


def allocation():
    # One mandatory native endpoint; native stacks elsewhere are optional.
    cases = {"L0": ["l0"] * 10, "L1": ["l1"] * 10, "L2": ["l2"] * 10,
             "automatic": [None] * 10}
    cases.update({f"manual-{i}": ["l1"] * i + ["l0"] * (10 - i) for i in range(1, 10)})
    points = {}
    results = {}
    budget = {"memory_mb": 8192, "cpu_millicores": 8000, "disk_mb": 65536}
    for label, assignment in cases.items():
        request = PlanRequest(
            nodes=[{"id": f"n{i}", "required": ["native_stack" if i == 0 else "icmp"],
                    "fixed": cls} for i, cls in enumerate(assignment)],
            method="heuristic" if label == "automatic" else "manual",
            available=["l0", "l1", "l2"], budget=budget,
        )
        result = plan(request)
        if result["status"] != "feasible":
            results[label] = {"status": "unsupported", "reason": result["reason"]}
            continue
        classes = [result["allocation"][f"n{i}"]["class"] for i in range(10)]
        points[label] = [result["objective"], classes.count("l0")]
        results[label] = {"classes": classes, "estimated": result["estimated"]}
    return {"budget": budget, "plans": results, "cost_and_non_native_count": points,
            "pareto": pareto(points), "planning_only": True}


def frontier_svg(result):
    points = result["cost_and_non_native_count"]
    # Equal assignments (manual-1 and automatic) have the same coordinates.
    frontier = sorted({tuple(points[name]) for name in result["pareto"]})
    scale = max(cost for cost, _ in frontier)
    lines = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="840" height="420" '
        'viewBox="0 0 840 420" font-family="sans-serif" fill="#162536">',
        '<rect width="840" height="420" fill="white"/>',
        '<text x="20" y="28" font-size="18">'
        'Граница Парето · 10 узлов · расчёт по нормативам</text>',
        '<text x="20" y="59">Узлы без стека ОС</text>',
        '<path d="M75 75 V350 H800" stroke="#162536" fill="none"/>',
    ]
    path = []
    for cost, count in frontier:
        x, y = 75 + 680 * cost / scale, 350 - 29 * count
        path.append(f"{x:.2f},{y}")
        lines += [
            f'<text x="49" y="{y + 5}">{count}</text>',
            f'<text x="{x:.2f}" y="375" text-anchor="middle">{cost:.3f}</text>',
            f'<circle cx="{x:.2f}" cy="{y}" r="5" fill="#006d77"/>',
        ]
    lines += [
        f'<polyline points="{" ".join(path)}" stroke="#006d77" fill="none" stroke-width="2"/>',
        '<text x="420" y="406" text-anchor="middle">Сумма долей бюджета</text></svg>',
    ]
    return "\n".join(lines) + "\n"


def evaluate(rows, metric):
    train = [({"l0": r["endpoint_count"]}, r[metric]) for r in rows if r["endpoint_count"] <= 50]
    profile = fit_profile(metric, train)
    test = [r for r in rows if r["endpoint_count"] > 50]
    estimates = [profile.estimate({"l0": r["endpoint_count"]}) for r in test]
    measured = [r[metric] for r in test]
    return {"profile": asdict(profile), "train_sizes": SIZES[:3], "test_sizes": SIZES[3:],
            **{key: prediction_error([e[key] for e in estimates], measured)
               for key in ("predicted_bytes", "with_margin_bytes")}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    raw = args.source.read_bytes()
    summary = analyze_series(raw, seed=51001)
    manifest = summary["manifest"]
    if (not summary["complete"] or manifest["benchmark"] != "l0"
            or manifest["workload"]["endpoint_counts"] != SIZES
            or manifest["workload"]["repeats"] < 10):
        parser.error("requires a complete five-size L0 series with at least ten repeats")
    rows = json.loads(raw)["measurements"]
    metrics = ["incremental_memory_bytes", "python_heap_deployed_bytes", "creation_seconds"]
    result = {
        "sha256": summary["sha256"],
        "prediction": {k: evaluate(rows, k) for k in metrics[:2]},
        "cliffs_delta_250_vs_10": {
            k: cliffs_delta(*[[r[k] for r in rows if r["endpoint_count"] == n]
                              for n in (250, 10)]) for k in metrics
        },
        "allocation": allocation(),
        "protocol_oracle_not_native_reference": [
            {"size": r["endpoint_count"], "repeat": r["repeat"],
             "frames": discrepancy(r["traffic_frames"], 6 * (r["endpoint_count"] - 1),
                                   scale=6 * (r["endpoint_count"] - 1), tolerance=0),
             "loss": discrepancy(r["packet_loss_percent"], 0, scale=100, tolerance=0)}
            for r in rows
        ],
    }
    args.output.mkdir(parents=True, exist_ok=True)
    (args.output / "pareto.svg").write_text(frontier_svg(result["allocation"]), "utf-8")
    for metric in metrics:
        (args.output / f"{metric}.svg").write_text(interval_svg(summary, metric), "utf-8")
    for name, data in [("scaling", result), ("statistics", summary)]:
        (args.output / f"{name}.json").write_text(
            json.dumps(data, sort_keys=True, indent=2, allow_nan=False) + "\n", "utf-8"
        )


if __name__ == "__main__":
    main()
