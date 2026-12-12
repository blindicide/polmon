"""Reanalyse one retained series at a time; never pool machines or workloads."""

import hashlib
import json

from polmon.research.analysis import summarize

_DIMENSIONS = {
    "l0": ("endpoint_count",),
    "l1": ("namespace_count",),
    "target": ("l0_count", "l1_count"),
}


def _positive(value: object) -> int:
    if type(value) is not int or value < 1:
        raise ValueError("expected a positive integer count or repeat")
    return value


def analyze(raw: bytes, metrics: dict[str, list[str]], *, seed: int = 0) -> dict:
    source = json.loads(raw)
    if not isinstance(source, dict) or source.get("benchmark") not in tuple(_DIMENSIONS):
        raise ValueError("unsupported benchmark")
    kind = source["benchmark"]
    keys = _DIMENSIONS[kind]
    workload = source.get("workload")
    rows = source.get("measurements")
    if not isinstance(workload, dict) or not isinstance(rows, list):
        raise ValueError("invalid workload or measurements")
    repeats = _positive(workload.get("repeats"))
    if kind == "l0":
        counts = workload.get("endpoint_counts")
        if not isinstance(counts, list) or not counts:
            raise ValueError("missing endpoint_counts")
        sizes = [(_positive(n),) for n in counts]
    else:
        sizes = [tuple(_positive(workload.get(k)) for k in keys)]
    grouped = {size: {} for size in sizes}
    if len(grouped) != len(sizes):
        raise ValueError("duplicate workload size")
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("invalid measurement")
        size = tuple(_positive(row.get(k)) for k in keys)
        repeat = _positive(row.get("repeat"))
        if size not in grouped or repeat > repeats or repeat in grouped[size]:
            raise ValueError("unexpected or duplicate repeat")
        grouped[size][repeat] = row

    status = source.get("status")
    if status not in ("complete", "not_run", "aborted") or (status == "not_run" and rows):
        raise ValueError("invalid benchmark status")
    groups = []
    for size, runs in sorted(grouped.items()):
        excluded = sorted(i for i, row in runs.items() if row.get("cleanup_complete") is not True)
        valid = [row for row in runs.values() if row.get("cleanup_complete") is True]
        stats = {}
        for key in metrics[kind]:
            values = [row[key] for row in valid if row.get(key) is not None]
            stats[key] = {
                "missing": len(valid) - len(values),
                "statistics": summarize(values, seed=seed) if values else None,
            }
        groups.append({
            "size": dict(zip(keys, size, strict=True)),
            "unrecorded": repeats - len(runs),
            "excluded_cleanup_repeats": excluded,
            "included": len(valid),
            "metrics": stats,
        })
    return {
        "sha256": hashlib.sha256(raw).hexdigest(),
        "manifest": {k: v for k, v in source.items() if k != "measurements"},
        "complete": status == "complete" and all(g["included"] == repeats for g in groups),
        "groups": groups,
    }
