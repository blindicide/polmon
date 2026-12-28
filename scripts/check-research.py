"""Reproduce the headless research analyses in scratch storage without rerunning lab workloads."""

import csv
import hashlib
import json
import runpy
import shutil
import statistics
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


def verify_csv(raw):
    document = load(raw)
    with raw.with_suffix(".csv").open(encoding="utf-8", newline="") as stream:
        csv_rows = list(csv.DictReader(stream))
    for item, row in zip(document["measurements"], csv_rows, strict=True):
        check({k: str(v) if v is not None else "" for k, v in item.items()} == row,
              "inconsistent CSV and JSON measurements")
    return document


def verify_scaling(scratch, root=EVIDENCE):
    source = root / "l0-repeated"
    raw, = source.glob("l0-*.json")
    verify_csv(raw)
    run("evaluate-scaling.py", raw, scratch)
    compare_files(source, scratch, [
        "statistics.json", "scaling.json", "pareto.svg", "incremental_memory_bytes.svg",
        "python_heap_deployed_bytes.svg", "creation_seconds.svg",
    ])
    source = root / "l0-factorial"
    shutil.copyfile(source / "measurements.jsonl", scratch / "measurements.jsonl")
    run("calibrate-l0.py", scratch, "--reanalyze")
    run("plot-calibration.py", scratch)
    compare_files(source, scratch, ["evaluation.json", "predictions.svg"])
    source = root / "idle-memory"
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
    runner = EVIDENCE / "l1-runner-49668510280"
    remote = ET.parse(runner / "l1.xml").findall(".//testcase")
    check(sorted(c.attrib["name"] for c in remote) == sorted(c.attrib["name"] for c in cases)
          and all(c.find(tag) is None for c in remote for tag in ("skipped", "failure", "error"))
          and "host network unchanged; no platform lab resources or processes remain"
          in (runner / "l1.txt").read_text("utf-8"), "incomplete L1 runner evidence")
    print("PASS: all six L1 lifecycle cases on runner, including console recovery")


def verify_packages():
    verify_package_pair(
        EVIDENCE / "linux-runner-49668218349", "83e7c78bc3102b6116ec57e85babb9a54de23f78",
        EVIDENCE / "windows-runner-49668773775", "97e30bd451425f1f193cf5fec4732e2bb1181472",
    )
    root = EVIDENCE / "qualification-427a724"
    revision = "427a724f841f06c52ccefc966fe91842ae73a3b7"
    verify_package_pair(root / "linux", revision, root / "windows", revision)
    manifest = load(root / "linux/package-manifest.json")
    sums = (root / "package-sha256.txt").read_text().splitlines()
    check(len(sums) == 5 and len(manifest["packages"]) == 2 and all(
        f"{pkg['sha256']}  linux/{pkg['name']}" in sums for pkg in manifest["packages"]
    ), "native package checksum mismatch")


def verify_package_pair(linux, linux_revision, windows, windows_revision):
    original = load(windows / "original-crlf.json")
    check(set(original) == {p.name for p in windows.glob("windows-*.json")},
          "incomplete Windows checksum list")
    for name, digest in original.items():
        raw = (windows / name).read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
        check(hashlib.sha256(raw).hexdigest() == digest, f"changed Windows evidence: {name}")
    for folder, system, report, revision, killed in (
        (linux, "linux", "linux-restart.json", linux_revision, -9),
        (windows, "windows", "windows-portable-restart.json", windows_revision, 1),
    ):
        workflow = load(folder / "run.json")
        jobs = workflow["jobs"]
        check(workflow["headSha"] == revision and workflow["conclusion"] == "success"
              and sorted(j["name"] for j in jobs) == [
                  f"build-{system}", f"verify-{system}-artifact"]
              and all(j["conclusion"] == "success" for j in jobs), f"invalid {system} workflow")
        restart = load(folder / report)
        check(restart["exit_codes"] == [killed, 0, 0] and restart["status"] == "passed"
              and restart["recovered_status"] == "interrupted"
              and restart["stale_deployment"] is False
              and restart["fidelity"] == "L0" and set(restart["protocols"]) == {"ARP", "ICMP"}
              and all(p["reference"] == p["candidate"] == 2 and p["status"] == "compatible"
                      for p in restart["protocols"].values()), f"invalid {system} restart")
    check("PASS platform=xcb visible=True exposed=True" in (linux / "linux-smoke.txt").read_text()
          and "self-test: PASS" in (linux / "linux-client-selftest.txt").read_text(),
          "missing Linux smoke evidence")
    for form, label in (("client", "onefile"), ("portable", "portable")):
        probe = load(windows / f"windows-{label}-gui-probe.json")
        data = load(windows / f"windows-{form}-measurements.json")
        runs = data["runs"]
        check(probe["connected"]["l0_only"] is True
              and probe["backend_refusal"]["http_status"] == 422
              and probe["backend_killed"]["ui_key"] == "problem.local_stopped"
              and len(runs) == 3 and all(r["exit_code"] == 0 and r["platform"] == "windows"
                                         and "visible=True exposed=True" in r["summary"]
                                         for r in runs),
              f"invalid Windows probe: {form}")
        for key in ("cold_start_seconds", "idle_rss_mib"):
            values = [r[key] for r in runs]
            check(min(values) > 0 and data[key] == {
                "min": min(values), "max": max(values), "median": statistics.median(values)
            }, f"invalid Windows statistics: {form}/{key}")
    print("PASS: packaged Linux and Windows restart, GUI and startup evidence")


def verify_native():
    root = EVIDENCE / "native-50374758773"
    native = runpy.run_path(str(ROOT / "scripts/compare-native.py"))
    metrics = native["verify"](root / "native-study")
    source = load(root / "native-study/summary.json")["source"]
    check(source["dirty"] is False
          and source["commit"] == "e225dd7161fca798b8b85c28aa0f7b7fd3743920"
          and "host network unchanged; no platform lab resources or processes remain"
          in (root / "native-study.txt").read_text("utf-8"), "native provenance or cleanup")
    cases = ET.parse(root / "l1.xml").findall(".//testcase")
    check(len(cases) == 6 and all(c.find(tag) is None for c in cases
                                 for tag in ("error", "failure", "skipped")),
          "incomplete native validation")
    check(native["timing_plot"](metrics) == (root / "rtt.svg").read_text("utf-8"),
          "native timing figure mismatch")
    print("PASS: native pairs, ICMP, HTTP, loss and RTT:", metrics["rtt_avg_ms"]["counts"])


def verify_candidate():
    verify_revision("0d942570ff68be2cc26eafc8c179b6768b11156a", 626)
    verify_revision("427a724f841f06c52ccefc966fe91842ae73a3b7", 628)
    verify_endurance(EVIDENCE / "endurance-50375647791",
                     "81350f1aff3e36c890fc1fee6d05ed8c1fc5d55c")
    verify_endurance(EVIDENCE / "qualification-427a724/kvm",
                     "427a724f841f06c52ccefc966fe91842ae73a3b7")


def verify_endurance(root, revision):
    gate = load(root / "summary.json")
    workflow = load(root / "run.json")
    check(workflow["headSha"] == gate["host"]["git_commit"] == revision
          and workflow["conclusion"] == "success" and gate["status"] == "PASS"
          and gate["host"]["git_dirty"] is False, "unexpected endurance revision")
    verify_gate(root, gate["modes"])
    check((root / "endurance-cleanup.txt").read_text().strip()
          == "host network unchanged; no platform lab resources or processes remain",
          "missing endurance cleanup")
    result = runpy.run_path(str(ROOT / "scripts/verify-endurance.py"))["verify"](
        load(root / "endurance.json"))
    print("PASS:", revision[:7], "KVM endurance", result)


def verify_revision(revision, unit_count):
    root = EVIDENCE / f"qualification-{revision[:7]}"
    for platform, count in (("ci", 6), ("kvm", 1), ("linux", 2), ("windows", 2)):
        run_info = load(root / platform / "run.json")
        check(run_info["headSha"] == revision and run_info["conclusion"] == "success"
              and len(run_info["jobs"]) == count
              and all(job["conclusion"] == "success" for job in run_info["jobs"]),
              f"invalid candidate workflow: {platform}")
    gate = load(root / "kvm/summary.json")
    check(gate["host"]["git_commit"] == revision and gate["host"]["git_dirty"] is False
          and gate["status"] == "PASS", "invalid candidate KVM host")
    verify_gate(root / "kvm", gate["modes"])
    expected = {"l1": (6, 0), "ubuntu-results-perf": (1, 0)}
    for platform, unit, gui in (("ubuntu", 15, 1), ("windows", 37, 3)):
        expected[f"{platform}-results-unit"] = (unit_count, unit)
        for suffix in ("gui", "gui-en"):
            expected[f"{platform}-results-{suffix}"] = (84, gui)
    for name, counts in expected.items():
        cases = ET.parse(root / f"ci/{name}.xml").findall(".//testcase")
        check((len(cases), sum(c.find("skipped") is not None for c in cases)) == counts
              and all(c.find("failure") is None and c.find("error") is None for c in cases),
              f"candidate JUnit mismatch: {name}")
    baseline = load(EVIDENCE / "reference-suite/runs.json")
    upgrade = (root / "windows/upgrade.txt").read_text("utf-8")
    for kind in ("exe", "zip"):
        check(all(f"{kind} : polmon {v}" in upgrade for v in ("0.7.2", "1.0.0rc1")),
              f"missing upgrade: {kind}")
    reports = [
        "linux/linux-local-backend.txt", "linux/local-backend-self-test.txt",
        "linux/deb-upgrade.txt", "linux/rpm-upgrade.txt",
        "windows/windows-onefile-local-backend.txt", "windows/windows-portable-local-backend.txt",
    ]
    for file in reports:
        text = (root / file).read_text("utf-8-sig")
        if file.endswith("-upgrade.txt"):
            check(text.startswith(f"{Path(file).stem[:3].upper()}: 0.7.2 -> 1.0.0rc1"),
                  f"missing upgrade: {file}")
        report, end = json.JSONDecoder().raw_decode(text, text.index('{\n  "backend"'))
        refs = report["references"]
        check(text[end:].strip() == "local-backend self-test: PASS"
              and report["experiment_status"] == "succeeded"
              and refs["definitions_sha256"] == baseline["definitions_sha256"]
              and refs["polmon_version"] == "1.0.0rc1" and refs["passed"] == 12,
              f"invalid packaged self-test: {file}")
        for row, original in zip(refs["runs"], baseline["runs"], strict=True):
            check(row["cleanup_complete"] is True and row["error"] is None
                  and row["status"] == "passed" and row["expected"] == row["observed"]
                  and all(row[k] == original[k] for k in ("id", "source", "expected", "inputs")),
                  f"invalid packaged reference: {file}/{row['id']}")
    print(f"PASS: {revision[:7]}, CI and KVM JUnit, four upgrades, 12 references in five packages")


def verify_mixed_memory(scratch):
    source = EVIDENCE / "mixed-memory-repeat"
    groups = runpy.run_path(str(ROOT / "scripts/verify-mixed-memory.py"))["verify"](source)
    check(groups["estimated"]["n"] == 12 and len(load(source / "study.json")["trials"]) == 36,
          "incomplete mixed study")
    run("calibrate-memory.py", source / "study.json", scratch / "mixed")
    compare_files(source / "analysis", scratch / "mixed",
                  ["evaluation.json", "profile.json", "errors.svg"])
    print("PASS: mixed process-tree RSS, 36 runs, 12 held out, recalculated figure")
    variable = EVIDENCE / "mixed-variable-ram"
    compare = runpy.run_path(str(ROOT / "scripts/compare-guest-ram.py"))["compare"]
    check(compare(source, variable) == load(variable / "transfer.json"),
          "guest RAM transfer analysis mismatch")
    run("calibrate-memory.py", variable / "study.json", scratch / "variable")
    compare_files(variable / "analysis", scratch / "variable",
                  ["evaluation.json", "profile.json", "errors.svg"])
    print("PASS: 18 mixed runs, original scope and held-out 288 MiB guest RAM")
    monitored = EVIDENCE / "mixed-monitoring"
    run("analyze-mixed-monitoring.py", monitored, source / "analysis/profile.json",
        scratch / "monitored")
    compare_files(monitored / "analysis", scratch / "monitored", ["summary.json", "rss.svg"])
    print("PASS: six mixed deployments, 60 monitoring samples, idle profile rejected")


def verify_gate(directory, records):
    gate = runpy.run_path(str(ROOT / "scripts/vm-gate.py"))
    check(sorted(r["mode"] for r in records) == ["netns", "userns"], "incorrect mode set")
    for record in records:
        mode = record["mode"]
        xml = (directory / f"junit-{mode}.xml").read_text("utf-8")
        status, counts = gate["classify"](xml, 0)
        check(status == record["status"] == "PASS" and record["counts"] == counts,
              f"inconsistent KVM evidence: {mode}")
        check(not gate["incomplete_evidence"](mode, counts, record["evidence"]),
              f"incomplete KVM evidence: {mode}")


def verify_desktop_guests():
    archive = EVIDENCE / "vm-gate-laptop"
    records = []
    for mode in ("userns", "netns"):
        summary = load(archive / f"{mode}.json")
        record, = summary["modes"]
        check(summary["status"] == "PASS" and record["mode"] == mode, "invalid laptop gate")
        records.append(record)
    verify_gate(archive, records)
    runner = EVIDENCE / "kvm-runner-49668218260"
    summary = load(runner / "summary.json")
    host = summary["host"]
    check(summary["status"] == "PASS" and host["git_dirty"] is False
          and host["git_commit"] == "83e7c78bc3102b6116ec57e85babb9a54de23f78",
          "unexpected KVM runner revision")
    verify_gate(runner, summary["modes"])
    print("PASS: two KVM hosts, JUnit and named cases in both modes (no guest rerun)")
    verify_desktop(load(EVIDENCE / "gui-kvm-laptop/jobs.json")["jobs"])
    root = EVIDENCE / "qualification-427a724"
    for kind in ("source", "packaged"):
        case, = ET.parse(root / f"linux/{kind}-gui.xml").findall(".//testcase")
        check(case.get("name") == "test_real_mixed_desktop_recreation"
              and all(case.find(k) is None for k in ("failure", "error", "skipped")),
              f"incomplete Qt/KVM test: {kind}")
    packaged = load(root / "linux/packaged-jobs.json")
    verify_desktop(packaged["jobs"])
    limits = root / "client-limit"
    check(load(limits / "manifest.json")["binary_sha256"] == packaged["backend_binary_sha256"],
          "different Linux binaries for desktop and memory tests")
    verify = runpy.run_path(str(ROOT / "scripts/measure-client-limit.py"))["verify"]
    check(verify(limits) == {"passed_mib": [512, 384, 256, 192, 160],
                             "lower_mib": 128, "lower_passes": 0},
          "unexpected client memory-limit results")
    print("PASS: 15 client lifecycle tests, three confirmed cgroup OOM stops at 128 MiB")


def verify_desktop(jobs):
    from polmon.research.prediction import admission_profile

    profile = admission_profile(load(EVIDENCE / "mixed-memory-repeat/analysis/profile.json"))
    check(len(jobs) == 2 and len({j["job_id"] for j in jobs}) == 2, "expected two distinct jobs")
    topology = load_topology(ROOT / "examples/topologies/three-classes.yml")
    expected = topology.model_dump(mode="json", by_alias=True)
    check(jobs[0]["result"]["configuration"] == jobs[1]["result"]["configuration"],
          "desktop recreation changed configuration")
    identities = {n.id: (str(n.uuid), n.node_class.value) for n in topology.nodes}
    previous_pids = set()
    for job in jobs:
        result = job["result"]
        config = result["configuration"]
        encoded = json.dumps(config, sort_keys=True, separators=(",", ":")).encode()
        check(hashlib.sha256(encoded).hexdigest() == result["configuration_sha256"]
              and config["topology"] == expected, "guest inputs changed")
        estimate = profile.topology_estimate(
            topology, monitor=bool(result["observations"]), capture_bytes=0,
            guest_ram_mb=config["limits"]["memory_mb"],
        )
        check(estimate == {"status": "unsupported", "outside_scope": ["monitor", "services"]},
              "unexpected transfer of idle model to monitored two-service desktop job")
        witness = result["checkpoint"]["guest_state"]["guest"]
        check(job["state"] == "succeeded" and job["archived"] is True
              and witness["status"] == "verified" and witness["same_instance"] is True
              and witness["first_after_save"] == witness["first_after_restore"] == 1
              and result["probes"]["namespace"] == result["probes"]["guest"] == [True],
              "incomplete mixed desktop evidence")
        initial = result["sample"]
        stats = initial["mixed"]["l0"]["stats"]
        check(stats["endpoint_count"] == stats["network_count"] == 1
              and stats["scheduled_event_count"] == stats["queued_packet_count"] == 0,
              "unexpected synthetic state at first observation")
        pids = {initial["nodes"]["guest"]["pid"], initial["mixed"]["namespace_pids"]["namespace"]}
        check(len(pids) == 2 and pids.isdisjoint(previous_pids), "repeated desktop process IDs")
        previous_pids = pids
        for sample in [initial, *result["observations"], result["restored_sample"]]:
            mixed = sample["mixed"]
            nodes = sample["nodes"] | mixed["peers"]
            check({k: (v["uuid"], v["fidelity"]) for k, v in nodes.items()} == identities
                  and mixed["l0"]["running"] is True
                  and nodes["guest"]["rss_bytes"] > 0
                  and nodes["guest"]["pid"] == initial["nodes"]["guest"]["pid"]
                  and mixed["namespace_pids"] == initial["mixed"]["namespace_pids"],
                  "missing or inconsistent desktop telemetry")
    print("PASS: two archived Qt/KVM jobs, same inputs, guest rollback and mixed measurements")


def verify_hybrid():
    from polmon.benchmarks.cli import analyze_series
    from polmon.core.figures import interval_svg

    target = EVIDENCE / "target-laptop"
    placement = EVIDENCE / "placement-laptop"
    for folder in (target, placement):
        check("host network unchanged; no platform lab resources or processes remain"
              in (folder / "guard.txt").read_text("utf-8"), f"cleanup not confirmed: {folder}")
    raw, = target.glob("target-*.json")
    document = verify_csv(raw)
    rows = document["measurements"]
    check(document["status"] == "complete" and len(rows) == 10, "target repetitions")
    for row in rows:
        check(row["l0_count"] == 50 and row["l1_count"] == row["l1_services_reachable"] == 2
              and row["l0_to_l0_successes"] == row["l0_to_l0_attempts"] == 49
              and row["l0_to_l1_successes"] == row["l0_to_l1_attempts"] == 50
              and row["l1_to_l1_received"] == row["l1_to_l1_transmitted"] == 5
              and row["cleanup_complete"] is True and not row["remaining_lab_resources"]
              and row["controller_incremental_rss_bytes"] + row["service_tree_rss_bytes"]
              == row["attributed_incremental_memory_bytes"] <= row["target_incremental_bytes"]
              == 2**30, "invalid target observation")
    stats = analyze_series(raw.read_bytes(), seed=51007)
    check(stats == load(target / "statistics.json")
          and interval_svg(stats, "attributed_incremental_memory_bytes")
          == (target / "rss.svg").read_text("utf-8"), "target analysis mismatch")
    study = placement / "study"
    result = runpy.run_path(str(ROOT / "scripts/compare-placement.py"))["analyze"](study)
    check(result == load(study / "summary.json")
          and all(group["received"] == 60 for group in result["groups"].values()),
          "two-segment comparison mismatch")
    print("PASS: 50 L0 + 2 L1 memory target, 10 paired two-segment deployments including planning")


def verify_guest_series(scratch):
    root = EVIDENCE / "guest-scaling-repeat"
    study = load(root / "study.json")
    check(study["execution_requested"] is True and study["repeats"] == 10
          and study["hardware"]["logical_cpu_count"] == 8, "unexpected guest study")
    run("analyze-guests.py", root, scratch / "guest-scaling")
    compare_files(root / "analysis", scratch / "guest-scaling", [
        "summary.json", "ready_seconds.svg", "elapsed_seconds.svg", "cpu_seconds.svg",
        "rss_bytes.svg", "overlay_allocated_bytes.svg",
    ])
    for group in study["groups"]:
        if group["guests"] == 12:
            check(group["status"] == "not_run" and not group["runs"]
                  and group["reason"] == group["plan"]["error_code"] == "vm.host_cpu_limit",
                  "unexpected 12-guest result")
        else:
            check(group["status"] == "complete"
                  and len({r["result"]["configuration_sha256"] for r in group["runs"]}) == 1,
                  "incomplete or inconsistent guest repeats")
    cases = ET.parse(root / "rootless.xml").findall(".//testcase")
    check(len(cases) == 712 and sum(c.find("skipped") is not None for c in cases) == 13
          and all(c.find("failure") is None and c.find("error") is None for c in cases),
          "unexpected laptop regression result")
    print("PASS: 40 KVM deployments, 150 guests, 12 concurrent guests rejected by CPU limit")


def verify_linux(scratch):
    root = EVIDENCE / "linux-92f9b06"
    verify_scaling(scratch / "linux", root)
    for arm in ("l1", "target"):
        raw, = (root / arm).glob(f"{arm}-*.json")
        rows = verify_csv(raw)["measurements"]
        check(len(rows) == 10 and all(r["cleanup_complete"] for r in rows),
              f"incomplete Linux benchmark: {arm}")
    run("measure-client-limit.py", root / "client-limit")
    endurance = load(root / "endurance/run.json")
    check(endurance["completed"] == endurance["requested"] == 10_000
          and endurance["status"] == "passed", "incomplete L0 endurance test")
    manifest = load(root / "f04/manifest.json")
    check(manifest["source"]["commit"] == "92f9b0622742cf252334d93cec0291cbbd3b619f"
          and manifest["source"]["dirty"] is False and manifest["l2"] == "not_run",
          "unexpected isolation study provenance")
    run("compare-isolation.py", root / "f04", "--verify")
    run("compare-classes.py", root / "paired", "--verify")
    run("analyze-paired.py", root / "paired", scratch / "linux-paired")
    compare_files(root / "paired/analysis", scratch / "linux-paired",
                  ["summary.json", "saved_seconds.svg", "reduction_percent.svg",
                   "pareto.json", "pareto.svg"])
    run("compare-native.py", root / "native")
    run("compare-placement.py", root / "placement")
    check(load(root / "ns3.json")["runs"] == load(EVIDENCE / "ns3-echo/observations.json")["runs"],
          "ns-3 observations differ between repetitions")
    packages = load(root / "packages.json")
    references = load(EVIDENCE / "reference-suite/runs.json")
    suite = packages["identical_references"]
    check(suite["definitions_sha256"] == references["definitions_sha256"]
          and suite["passed"] == len(suite["runs"]) == 12, "invalid package references")
    for row, expected in zip(suite["runs"], references["runs"], strict=True):
        for field in ("id", "inputs", "expected", "observed", "cleanup_complete", "status"):
            check(row[field] == expected[field], f"Linux {row['id']}: {field}")
    checks = packages["checks"]
    check({key: len(rows) for key, rows in checks.items()} == {
        "local-backend.txt": 1, "deb-install-evidence.txt": 2, "rpm-install-evidence.txt": 2,
    } and all(row["experiment_status"] == row["report_status"] == "succeeded"
              and row["normal_stop_exit_code"] == 0 and row["reset"]["state"] == "reset"
              for rows in checks.values() for row in rows), "incomplete Linux installation checks")
    print("PASS: Linux comparisons, F04 isolation, repeated ns-3 pairs and package records")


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
                  ["summary.json", "saved_seconds.svg", "reduction_percent.svg",
                   "pareto.json", "pareto.svg"])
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
    print("PASS: 12 SVG diagrams and 5 VPS L2 definitions; VPS execution: NOT RUN")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="polmon-reanalysis-") as directory:
        scratch = Path(directory)
        verify_scaling(scratch)
        verify_references(scratch)
        run("evaluate-traces.py", scratch / "traces")
        compare_files(EVIDENCE / "trace-controls", scratch / "traces",
                      ["inputs.json", "labels.json", "decisions.json", "metrics.json"])
        print("PASS: D01–D03 synthetic paired controls")
        verify_external()
        verify_namespace()
        verify_linux(scratch)
        verify_packages()
        verify_candidate()
        verify_native()
        verify_mixed_memory(scratch)
        verify_desktop_guests()
        verify_plans(scratch)
        verify_guest_series(scratch)
        verify_hybrid()
