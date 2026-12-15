"""Оценка ресурсов независимых ВМ по сохранённой серии, без повторного запуска."""

import math
from dataclasses import asdict

from polmon.research.analysis import prediction_error, summarize
from polmon.research.prediction import fit_profile

METRICS = ("ready_seconds", "elapsed_seconds", "rss_bytes", "cpu_seconds",
           "overlay_allocated_bytes")


def _number(value, *, positive=False):
    return (type(value) in (int, float) and math.isfinite(value)
            and (value > 0 if positive else value >= 0))


def guest_metrics(row, expected):
    """Сумма по процессам определена только при полном наборе отсчётов."""
    result = row["result"]
    nodes = result.get("sample", {}).get("nodes", {})
    if (row["directory_empty"] is not True or not expected or set(nodes) != set(expected)
            or any(result.get("probes", {}).get(name) != [True]
                   or result["probes"][name][0] is not True for name in nodes)
            or any(node.get("fidelity") != "l2" or type(node.get("pid")) is not int
                   or node["pid"] <= 0 for node in nodes.values())
            or len({node["pid"] for node in nodes.values()}) != len(expected)):
        raise ValueError("guest.invalid_run")
    values = {"ready_seconds": result["ready_seconds"], "elapsed_seconds": row["elapsed_seconds"]}
    if not all(_number(v, positive=True) for v in values.values()):
        raise ValueError("guest.invalid_duration")
    for metric in METRICS[2:]:
        samples = [node.get(metric) for node in nodes.values()]
        values[metric] = (sum(samples) if all(_number(x, positive=metric == "rss_bytes")
                                             for x in samples) else None)
    return values


def analyze_guests(study):
    groups, observations = [], {}
    repeats = study["repeats"]
    if (type(repeats) is not int or not 1 <= repeats <= 30
            or [g["guests"] for g in study["groups"]] != [1, 2, 4, 8, 12]):
        raise ValueError("guest.invalid_matrix")
    for group in study["groups"]:
        size = group["guests"]
        rows = group["runs"]
        expected = group["plan"].get("vm_nodes", [])
        status = group["status"]
        if (len(rows) > repeats or (rows and len(expected) != size)
                or [r["repeat"] for r in rows] != list(range(1, len(rows) + 1))
                or any(r["status"] not in ("passed", "failed") for r in rows)):
            raise ValueError("guest.invalid_repeats")
        passed = [guest_metrics(r, expected) for r in rows if r["status"] == "passed"]
        failed = len(rows) - len(passed)
        valid = {
            "complete": len(passed) == repeats,
            "not_run": not rows and bool(group.get("reason")),
            "failed": bool(failed) or (not rows and bool(group.get("reason"))),
        }
        if not valid.get(status):
            raise ValueError("guest.invalid_status")
        metrics = {}
        for key in METRICS:
            samples = [r[key] for r in passed if r[key] is not None]
            metrics[key] = {
                "statistics": summarize(samples, seed=study["seed"]) if samples else None,
                "missing": len(passed) - len(samples),
            }
            if key == "rss_bytes" and len(samples) == repeats:
                observations[size] = samples
        groups.append({"size": {"guest_count": size}, "status": status, "metrics": metrics,
                       "failed": failed, "not_run": repeats - len(rows),
                       "reason": group.get("reason")})
    folds = []
    if len(observations) >= 3:
        for held, measured in observations.items():
            training = [({"l2": n}, y) for n, values in observations.items()
                        if n != held for y in values]
            model = fit_profile("qemu_rss_bytes", training)
            estimate = model.estimate({"l2": held})
            folds.append({
                "held_out": held, "model": asdict(model), "estimate": estimate,
                **{k: prediction_error([estimate[k]] * len(measured), measured)
                   for k in ("predicted_bytes", "with_margin_bytes")},
            })
    return {"groups": groups, "complete": all(g["status"] == "complete" for g in groups),
            "manifest": {"benchmark": "L2", "repeats": repeats, "seed": study["seed"]},
            "rss_leave_one_size_out": folds}
