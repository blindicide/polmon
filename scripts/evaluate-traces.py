"""Воспроизведение парных синтетических серий D01–D03."""

import argparse
import json
from itertools import pairwise
from math import ceil
from pathlib import Path
from random import Random
from statistics import mean, median

REFERENCE = {i: 100 + i for i in range(10)}
PHASES = ["normal"] * 20 + ["changed"] * 20 + ["recovery"] * 20


def generate(number):
    rng = Random(f"polmon:D01:{number}")
    normal = [rng.randint(80, 120) + 45 * (rng.random() < 0.05) for _ in PHASES]
    changed = normal.copy()
    for i in range(20, 40):
        changed[i] += rng.randint(25, 85)

    rng = Random(f"polmon:D02:{number}")
    groups = ["match"] * 20 + ["mismatch"] * 15 + ["unknown"] * 5
    rng.shuffle(groups)
    records = []
    for group in groups:
        key = rng.randrange(10)
        value = 100 + key
        if group == "unknown":
            key += 10
        elif group == "mismatch":
            value = 100 + (key + rng.randint(1, 9)) % 10
        records.append([key, value])

    rng = Random(f"polmon:D03:{number}")
    base = [rng.randint(8, 12) for _ in PHASES]
    service = base.copy()
    for i in range(20, 40):
        service[i] = None if rng.random() < 0.2 else base[i] + rng.randint(10, 40)
    for i in range(40, 40 + rng.randint(0, 5)):
        service[i] += 8
    return (
        {"D01": {"normal": normal, "changed": changed}, "D02": records,
         "D03": {"base": base, "service": service}},
        {"D01": {"normal": [False] * 60, "changed": [p == "changed" for p in PHASES]},
         "D02": groups, "D03": PHASES},
    )


def decide(data):
    return {
        "D01": {key: {"constant": [False] * len(row), "rule": [v > 140 for v in row]}
                for key, row in data["D01"].items()},
        "D02": {"constant": [False] * len(data["D02"]),
                "rule": [REFERENCE.get(k) != v for k, v in data["D02"]]},
    }


def confusion(labels, decisions):
    counts = dict.fromkeys(("TP", "FP", "TN", "FN"), 0)
    examples = {}
    for i, (truth, predicted) in enumerate(zip(labels, decisions, strict=True)):
        if truth is None:
            continue
        counts[("T" if truth == predicted else "F") + ("P" if predicted else "N")] += 1
        examples.setdefault("correct" if truth == predicted else "error", i)
    positives = counts["TP"] + counts["FN"]
    negatives = counts["TN"] + counts["FP"]
    return {**counts, "recall": counts["TP"] / positives if positives else None,
            "false_alarm_rate": counts["FP"] / negatives if negatives else None,
            "examples": examples}


def intensity(row, labels, decisions):
    result = {"peak_ratio": max(row) / median(row[:20])}
    for name, alarms in decisions.items():
        delay = next((i - labels.index(True) for i, alarm in enumerate(alarms)
                      if alarm and labels[i]), None)
        result[name] = {**confusion(labels, alarms), "delay_s": delay}
    return result


def identities(groups, decisions):
    labels = [None if g == "unknown" else g == "mismatch" for g in groups]
    result = {"mismatches": groups.count("mismatch")}
    for name, denied in decisions.items():
        result[name] = confusion(labels, denied)
        for group in ("match", "mismatch", "unknown"):
            subset = [d for g, d in zip(groups, denied, strict=True) if g == group]
            result[name][group] = {
                "denied": sum(subset), "allowed": len(subset) - sum(subset),
                "accuracy": None if group == "unknown" or not subset else
                mean(d == (group == "mismatch") for d in subset),
            }
    return result


def latency(row):
    values = sorted(x for x in row if x is not None)
    diffs = [abs(a - b) for a, b in pairwise(row) if a is not None and b is not None]
    return {
        "availability": len(values) / len(row) if row else None,
        "median_ms": median(values) if values else None,
        "p95_ms": values[ceil(0.95 * len(values)) - 1] if values else None,
        "jitter_ms": mean(diffs) if diffs else None,
    }


def service(rows, phases):
    result = {}
    for phase in dict.fromkeys(phases):
        stats = {}
        for name, row in rows.items():
            samples = [v for v, p in zip(row, phases, strict=True) if p == phase]
            stats[name] = latency(samples)
            if phase == "recovery":
                stats[name]["return_s"] = next((
                    i for i in range(len(samples) - 2)
                    if all(v is not None and 8 <= v <= 12 for v in samples[i:i + 3])
                ), None)
        base, actual = stats["base"]["median_ms"], stats["service"]["median_ms"]
        stats["slowdown"] = actual / base if base and actual is not None else None
        result[phase] = stats
    return result


def evaluate(data, labels, predictions):
    return {
        "D01": {key: intensity(row, labels["D01"][key], predictions["D01"][key])
                for key, row in data["D01"].items()},
        "D02": identities(labels["D02"], predictions["D02"]),
        "D03": service(data["D03"], labels["D03"]),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    target = parser.parse_args().directory
    target.mkdir(parents=True, exist_ok=True)

    def save(name, rows):
        text = json.dumps(rows, separators=(",", ":"), allow_nan=False)
        (target / f"{name}.json").write_text(text + "\n", encoding="utf-8")

    inputs, labels = zip(*(generate(i) for i in range(1, 11)), strict=True)
    save("inputs", inputs)
    save("labels", labels)
    predictions = [decide(row) for row in inputs]
    save("decisions", predictions)
    save("metrics", [evaluate(*case) for case in zip(inputs, labels, predictions, strict=True)])


if __name__ == "__main__":
    main()
