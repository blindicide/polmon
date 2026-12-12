"""Reproduce the headless research analyses in scratch storage without rerunning lab workloads."""

import csv
import hashlib
import json
import runpy
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

from polmon.research.analysis import discrepancy
from polmon.topology.io import load_topology

ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = ROOT / "docs/evidence"


def check(ok, message):
    if not ok:
        raise ValueError(message)


def load(path):
    return json.loads(path.read_bytes())


def run(name, *args):
    subprocess.run([sys.executable, ROOT / "scripts" / name, *args], cwd=ROOT, check=True,
                   timeout=120)


def compare_files(first, second, names):
    for name in names:
        left, right = first / name, second / name
        if left.suffix == ".json":
            check(load(left) == load(right), f"analysis mismatch: {left}")
        else:
            check(left.read_text("utf-8") == right.read_text("utf-8"), f"file mismatch: {left}")


def verify_scaling(scratch):
    source = EVIDENCE / "l0-repeated"
    raw, = source.glob("l0-*.json")
    document = load(raw)
    with raw.with_suffix(".csv").open(encoding="utf-8", newline="") as stream:
        csv_rows = list(csv.DictReader(stream))
    for item, row in zip(document["measurements"], csv_rows, strict=True):
        check({k: str(v) if v is not None else "" for k, v in item.items()} == row,
              "inconsistent CSV and JSON measurements")
    run("evaluate-scaling.py", raw, scratch)
    compare_files(source, scratch, [
        "statistics.json", "scaling.json", "pareto.svg", "incremental_memory_bytes.svg",
        "python_heap_deployed_bytes.svg", "creation_seconds.svg",
    ])
    source = EVIDENCE / "l0-factorial"
    shutil.copyfile(source / "measurements.jsonl", scratch / "measurements.jsonl")
    run("calibrate-l0.py", scratch, "--reanalyze")
    run("plot-calibration.py", scratch)
    compare_files(source, scratch, ["evaluation.json", "predictions.svg"])
    print("PASS: L0 raw tables, scaling, held-out predictions, frontier and figures")


def verify_references(scratch):
    run("evaluate-research.py", scratch)
    compare_files(EVIDENCE / "research-baseline", scratch, ["summary.json"])
    run("evaluate-references.py", scratch)
    saved = load(EVIDENCE / "reference-suite/runs.json")
    current = load(scratch / "runs.json")
    check(current["definitions_sha256"] == saved["definitions_sha256"], "reference inputs changed")
    check(len(saved["runs"]) == saved["passed"] == 12, "incomplete reference suite")
    fields = ("id", "source", "inputs", "expected", "observed", "cleanup_complete", "status")
    for actual, expected in zip(current["runs"], saved["runs"], strict=True):
        for field in fields:
            check(actual[field] == expected[field], f"reference {expected['id']}: {field}")
    run("demo-l0.py", "--output", scratch)
    compare_files(EVIDENCE / "demo-l0", scratch, ["evidence.json", "topology.yml", "scenario.yml"])
    print("PASS: exact/heuristic baseline, twelve references and two-run HTTP contract")


def verify_external():
    archived = load(EVIDENCE / "archived-interoperability/analysis.json")["runs"]
    analyze = runpy.run_path(str(ROOT / "scripts/evaluate-interoperability.py"))["analyze"]
    inputs = sorted((ROOT / "docs/demo").glob("*.json"))
    check(inputs and [ROOT / item["source"] for item in archived] == inputs, "archive coverage")
    for item in archived:
        path = ROOT / item["source"]
        check(path.resolve().parent == ROOT / "docs/demo", "invalid archived path")
        check(analyze(path) == item, f"archived analysis mismatch: {path.name}")
    observations = load(EVIDENCE / "ns3-echo/observations.json")
    for filename, digest in observations["script_sha256"].items():
        path = ROOT / "scripts" / filename
        check(path.resolve().parent == ROOT / "scripts", "invalid comparison script path")
        check(hashlib.sha256(path.read_bytes()).hexdigest() == digest, f"changed: {filename}")
    runs = observations["runs"]
    events = load(EVIDENCE / "ns3-echo/ping-events.json")
    received = {r["repeat"]: sum(e == "Receive" for _, e in r["simulated_seconds_and_event"])
                for r in events}
    check(len(events) == len(received) == 10, "missing diagnostic repeats")
    expected = {(case, i) for case in ("shared", "split") for i in range(1, 11)}
    check(len(runs) == 20 and {(r["case"], r["repeat"]) for r in runs} == expected,
          "incomplete ns-3 pairs")
    for row in runs:
        left, right = row["l0"], row["ns3"]
        if row["case"] == "shared":
            check(received[row["repeat"]] == right["replies"], "ns-3 Receive log mismatch")
        for observation in (left, right):
            frames = observation["frames"]
            check(observation["attempts"] == 2, "unexpected echo count")
            check(observation["arp_frames"] == sum(":arp_" in f for f in frames), "ARP count")
            check(observation["ipv4_frames"] == sum(f.endswith(":ipv4") for f in frames),
                  "IPv4 count")
        for key in ("replies", "arp_frames", "ipv4_frames"):
            score = discrepancy(left[key], right[key], scale=max(1, right[key]), tolerance=0)
            check(score == row["comparison"][key], f"discrepancy mismatch: {key}")
        reachable = discrepancy(left["replies"] > 0, right["replies"] > 0, scale=1, tolerance=0)
        check(reachable == row["comparison"]["reachable"], "reachability mismatch")
    print(f"PASS: {len(archived)} archive analyses and {len(runs)} retained ns-3 pairs (no rerun)")


def verify_plans():
    paired = EVIDENCE / "paired-classes"
    study = runpy.run_path(str(ROOT / "scripts/compare-classes.py"))
    summary = study["verify"](paired)
    check(summary["l0"]["measured"] == summary["l0"]["all_reachable"] == 10,
          "incomplete L0 reachability evidence")
    check(all(not entry["measured"] for arm, entry in summary.items() if arm != "l0"),
          "unexpected non-L0 measurements")
    print("PASS: paired design, 10 L0 runs; no native or guest comparison inferred")
    directory = EVIDENCE / "guest-matrix"
    groups = load(directory / "study.json")["groups"]
    check([g["guests"] for g in groups] == [1, 2, 4, 8, 12], "incomplete guest matrix")
    for group in groups:
        topology = load_topology(directory / f"l2-{group['guests']}.yml")
        check(topology.estimate_resources().l2_virtual_machines == group["guests"], "guest count")
        check(group["status"] == "not_run" and not group["runs"], "unexpected guest measurements")
    diagrams = list((ROOT / "docs/diploma/diagrams").glob("*.svg"))
    check(len(diagrams) == 12, "missing diagram export")
    for diagram in diagrams:
        check(ET.parse(diagram).getroot().tag == "{http://www.w3.org/2000/svg}svg", diagram.name)
    print("PASS: 12 SVG diagrams and 5 L2 definitions; archived guest execution: NOT RUN")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="polmon-reanalysis-") as directory:
        scratch = Path(directory)
        verify_scaling(scratch)
        verify_references(scratch)
        verify_external()
        verify_plans()
