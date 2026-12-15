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
    source = EVIDENCE / "idle-memory"
    study = load(source / "study.json")
    design = load(source / "manifest.json")["design"]
    raw = (source / "raw.jsonl").read_text("utf-8").splitlines()
    check(len(raw) == 50, "incomplete idle memory study")
    for pair, line, trial in zip(design, raw, study["trials"], strict=True):
        row = json.loads(line)
        size, monitor = pair
        check(row["run"] == trial["run"] and [row["l0"], row["monitor"]] == pair
              and trial["split"] == ("train" if size in (10, 50, 100) else "test")
              and trial["features"] == {
                  "l0": size, "l1": 0, "l2": 0, "guest_ram_mb": 0, "networks": 1,
                  "interfaces": size, "services": 0, "monitor": monitor,
                  "capture_bytes": row["cap"],
              }
              and max(0, row["after"] - row["before"]) == trial["incremental_memory_bytes"],
              "inconsistent idle memory measurement")
    run("calibrate-memory.py", source / "study.json", scratch / "idle")
    compare_files(source / "analysis", scratch / "idle",
                  ["evaluation.json", "profile.json", "errors.svg"])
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


def verify_namespace():
    directory = EVIDENCE / "l1-laptop"
    cases = ET.parse(directory / "junit.xml").findall(".//testcase")
    skipped = [c.attrib["name"] for c in cases if c.find("skipped") is not None]
    check(len(cases) == 6 and len(skipped) == 1 and "l1-console.yml" in skipped[0]
          and all(c.find("failure") is None and c.find("error") is None for c in cases)
          and load(directory / "run.json")["returncode"] == 0
          and "host network unchanged" in (directory / "stderr.txt").read_text("utf-8"),
          "inconsistent L1 qualification record")
    topology = load_topology(ROOT / "examples/topologies/l1-two-node.yml")
    samples = load(directory / "history.json")["samples"]
    check(len(samples) == 2, "missing L1 readings")
    # В YAML заданы только имена: UUID присваиваются при первом чтении.
    expected = {n["node_id"]: n["node_uuid"] for n in samples[0]["nodes"]
                if n["deployment"] == topology.id}
    check(set(expected) == {n.id for n in topology.nodes} and len(set(expected.values())) == 2,
          "inconsistent L1 identities")
    for sample in samples:
        nodes = {n["node_id"]: n for n in sample["nodes"] if n["deployment"] == topology.id}
        check({k: n["node_uuid"] for k, n in nodes.items()} == expected
              and nodes["server"]["rss_bytes"] > 0 and nodes["server"]["process_count"] >= 1
              and nodes["client"]["rss_bytes"] is None, "incorrect L1 attribution")
        deployment, = [d for d in sample["deployments"] if d["deployment"] == topology.id]
        check(deployment["complete"] is False
              and deployment["rss_bytes"] == nodes["server"]["rss_bytes"],
              "inconsistent partial L1 aggregate")
    print("PASS: L1 archive, 5 passed and 1 skipped; partial RSS retained")


def verify_desktop_guests():
    gate = runpy.run_path(str(ROOT / "scripts/vm-gate.py"))
    archive = EVIDENCE / "vm-gate-laptop"
    for mode in ("userns", "netns"):
        summary = load(archive / f"{mode}.json")
        record, = summary["modes"]
        xml = (archive / f"junit-{mode}.xml").read_text("utf-8")
        status, counts = gate["classify"](xml, 0)
        check(status == summary["status"] == record["status"] == "PASS"
              and record["counts"] == counts and record["mode"] == mode,
              f"inconsistent KVM evidence: {mode}")
        check(not gate["incomplete_evidence"](mode, counts, record["evidence"]),
              f"incomplete KVM evidence: {mode}")
    print("PASS: KVM userns and netns archives, JUnit and named cases (no guest rerun)")
    directory = EVIDENCE / "gui-kvm-laptop"
    jobs = load(directory / "jobs.json")["jobs"]
    check(len(jobs) == 2 and len({j["job_id"] for j in jobs}) == 2, "expected two distinct jobs")
    topology = load_topology(ROOT / "examples/topologies/three-classes.yml")
    expected = topology.model_dump(mode="json", by_alias=True)
    check(jobs[0]["result"]["configuration"] == jobs[1]["result"]["configuration"],
          "desktop recreation changed configuration")
    for job in jobs:
        result = job["result"]
        config = result["configuration"]
        encoded = json.dumps(config, sort_keys=True, separators=(",", ":")).encode()
        check(hashlib.sha256(encoded).hexdigest() == result["configuration_sha256"]
              and config["topology"] == expected, "guest inputs changed")
        witness = result["checkpoint"]["guest_state"]["guest"]
        check(job["state"] == "succeeded" and job["archived"] is True
              and witness["status"] == "verified" and witness["same_instance"] is True
              and witness["first_after_save"] == witness["first_after_restore"] == 1
              and result["probes"]["namespace"] == result["probes"]["guest"] == [True],
              "incomplete mixed desktop evidence")
        for sample in [result["sample"], *result["observations"], result["restored_sample"]]:
            check(sample["nodes"]["guest"]["rss_bytes"] > 0
                  and set(sample["mixed"]["peers"]) == {"namespace", "synthetic"},
                  "missing desktop telemetry")
    print("PASS: two archived Qt/KVM jobs, same inputs, guest rollback and mixed measurements")


def verify_plans(scratch):
    paired = EVIDENCE / "paired-classes"
    study = runpy.run_path(str(ROOT / "scripts/compare-classes.py"))
    summary = study["verify"](paired)
    check(summary["l0"]["measured"] == summary["l0"]["all_reachable"] == 10,
          "incomplete L0 reachability evidence")
    check(all(not entry["measured"] for arm, entry in summary.items() if arm != "l0"),
          "unexpected non-L0 measurements")
    print("PASS: paired design, 10 L0 runs; no native or guest comparison inferred")
    laptop = EVIDENCE / "paired-laptop"
    run("analyze-paired.py", laptop, scratch / "paired")
    compare_files(laptop / "analysis", scratch / "paired",
                  ["summary.json", "saved_seconds.svg", "reduction_percent.svg"])
    results = load(laptop / "study.json")["summary"]
    check(all(results[arm]["measured"] == results[arm]["all_reachable"] == 10
              for arm in study["ARMS"]), "incomplete laptop comparison")
    print("PASS: 50 laptop runs, paired effects and figures")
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
        verify_namespace()
        verify_desktop_guests()
        verify_plans(scratch)
