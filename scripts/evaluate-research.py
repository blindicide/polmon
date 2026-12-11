"""Повторяемая оценка методов без запуска сети или изменения исходных измерений."""

import argparse
import hashlib
import json
import platform
import random
from collections import Counter
from dataclasses import asdict
from pathlib import Path

from polmon.research.analysis import prediction_error, summarize
from polmon.research.fidelity import PlanRequest, plan
from polmon.research.prediction import fit_l0_heap

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "benchmarks/results/l0-20260926T135041Z.json"


def prediction():
    raw = SOURCE.read_bytes()
    document = json.loads(raw)
    if document["status"] != "complete":
        raise ValueError("incomplete benchmark")
    pairs = [
        (row["endpoint_count"], row["python_heap_deployed_bytes"])
        for row in document["measurements"]
    ]
    profile = fit_l0_heap([(x, y) for x, y in pairs if x <= 50])
    test = [(x, y) for x, y in pairs if x > 50]
    estimates = [profile.estimate({"l0": n}) for n, _ in test]
    measured = [y for _, y in test]
    rows = [
        {"endpoints": x, "measured": y, "prediction": p["predicted_bytes"],
         "with_margin": p["with_margin_bytes"]}
        for (x, y), p in zip(test, estimates, strict=True)
    ]
    return {
        "source": str(SOURCE.relative_to(ROOT)), "sha256": hashlib.sha256(raw).hexdigest(),
        "source_version": document["polmon_version"], "profile": asdict(profile),
        "train_sizes": [10, 25, 50], "test": rows,
        "errors": prediction_error([r["prediction"] for r in rows], measured),
        "errors_with_margin": prediction_error([r["with_margin"] for r in rows], measured),
    }


def allocations(seed):
    rng = random.Random(seed)
    cases = []
    gaps = []
    outcomes = Counter()
    for index in range(100):
        nodes = []
        for i in range(rng.randint(3, 7)):
            nodes.append({
                "id": f"n{i}",
                "required": [rng.choice(["icmp", "arp", "native_stack", "independent_kernel"])],
                "costs": {
                    cls: {"memory_mb": rng.randint(1, 50), "cpu_millicores": rng.randint(1, 100),
                          "disk_mb": rng.randint(0, 50)}
                    for cls in ("l0", "l1", "l2")
                },
            })
        request = PlanRequest(
            nodes=nodes, available=["l0", "l1", "l2"],
            budget={"memory_mb": 150, "cpu_millicores": 320, "disk_mb": 150},
            capacities={"l2": 3},
        )
        heuristic = plan(request)
        exact = plan(request.model_copy(update={"method": "exact"}))
        pair = f"{exact['status']}/{heuristic['status']}"
        outcomes[pair] += 1
        if heuristic["status"] == "feasible":
            if exact["status"] != "feasible" or exact["objective"] > heuristic["objective"]:
                raise RuntimeError("inconsistent optimum")
            gaps.append(heuristic["objective"] / exact["objective"] - 1)
        config = request.model_dump(mode="json")
        config["available"].sort()
        cases.append({
            "id": index, "input": config,
            "exact": exact["status"], "heuristic": heuristic["status"],
            "exact_cost": exact.get("objective"), "heuristic_cost": heuristic.get("objective"),
        })
    return {
        "seed": seed, "inputs": "synthetic costs, not host measurements",
        "exact/heuristic": dict(outcomes), "relative_excess": summarize(gaps, seed=seed),
        "cases": cases,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--seed", type=int, default=51001)
    args = parser.parse_args()
    result = {
        "python": platform.python_version(),
        "prediction": prediction(), "allocation": allocations(args.seed),
    }
    args.output.mkdir(parents=True, exist_ok=True)
    (args.output / "research.json").write_text(
        json.dumps(result, sort_keys=True, ensure_ascii=False, allow_nan=False) + "\n", "utf-8"
    )
    summary = {
        "prediction": result["prediction"],
        "allocation": {k: v for k, v in result["allocation"].items() if k != "cases"},
    }
    (args.output / "summary.json").write_text(
        json.dumps(summary, indent=2, sort_keys=True, ensure_ascii=False) + "\n", "utf-8"
    )
    print(summary["allocation"])
    print(summary["prediction"]["errors"])


if __name__ == "__main__":
    main()
