"""Verify L0 continuity across real process exits, using only the supplied packaged backend."""

import argparse
import hashlib
import json
import os
import secrets
import socket
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

FIXTURES = Path(__file__).resolve().parents[1] / "docs/evidence/demo-l0"
WAIT = """id: restart-wait
required_topology: diploma-l0
initial_conditions: [topology_deployed]
permitted_actions: [wait]
sequence:
  - {id: pause, kind: wait, seconds: 30}
timeout_seconds: 45
success_conditions:
  - {action: pause, field: success, equals: true}
cleanup_policy: always
"""

SOAK = """id: repeated-local-echo
required_topology: diploma-l0
initial_conditions: [topology_deployed]
permitted_actions: [icmp_probe, wait]
sequence:
  - {id: first, kind: icmp_probe, source: client, target: server}
  - {id: idle, kind: wait, seconds: 1}
  - {id: repeat, kind: icmp_probe, source: client, target: server}
timeout_seconds: 10
success_conditions:
  - {action: first, field: success, equals: true}
  - {action: repeat, field: success, equals: true}
cleanup_policy: always
"""


def require(condition, detail):
    if not condition:
        raise RuntimeError(detail)


@contextmanager
def backend(path, root):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    token = secrets.token_hex(32)
    auth = root / "operator"
    auth.write_text(token, "ascii")
    auth.chmod(0o600)
    command = [str(path)]
    if path.name in {"polmon-client", "polmon-client.exe"}:
        command.append("--polmon-run-embedded-backend")
    command += [
        "--local-l0-only", "--exit-with-stdin", "--host", "127.0.0.1",
        "--port", str(port), "--data-dir", str(root / "storage"), "--api-token-file", str(auth),
    ]
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def request(method, route, payload=None):
        body = json.dumps(payload).encode() if payload is not None else None
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/v1/{route}", method=method, data=body,
            headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"},
        )
        with opener.open(req, timeout=10) as response:
            return json.load(response)

    environment = {"PATH": os.defpath, "HOME": str(root), "LANG": "C.UTF-8"}
    if os.name == "nt":
        environment.update(SYSTEMROOT=os.environ["SYSTEMROOT"], USERPROFILE=str(root),
                           TEMP=str(root), TMP=str(root), LOCALAPPDATA=str(root))
    with (root / "console.log").open("ab") as log, subprocess.Popen(
        command, cwd=root, stdin=subprocess.PIPE, stdout=log, stderr=subprocess.STDOUT,
        env=environment,
    ) as process:
        try:
            deadline = time.monotonic() + 30
            while process.poll() is None and time.monotonic() < deadline:
                try:
                    health = request("GET", "health")
                except urllib.error.URLError:
                    time.sleep(0.1)
                    continue
                require(health["capabilities"]["fidelity"] == "l0_only", "unexpected backend")
                break
            else:
                raise RuntimeError("local backend failed to start")
            yield process, request
        finally:
            process.stdin.close()
            try:
                process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
                raise


def run(request, name, topology, scenario):
    request("POST", "topologies/import", {"yaml": topology})
    deployment = request("POST", "deployments/diploma-l0")
    require(deployment["backend"] == "synthetic", "unexpected runtime")
    result = request("POST", "experiments", {
        "experiment_id": name, "topology_id": "diploma-l0", "scenario_yaml": scenario,
    })
    require(result["status"] == "succeeded", "L0 run failed")
    sample = request("GET", "resources")["snapshot"]
    require(sample["active_endpoints"] == sample["active_namespaces"] == 0, "cleanup failed")
    return request("GET", f"experiments/{name}/report")


def soak(request, output):
    """Cross both 256 in-memory results and 120 retained two-second resource samples."""
    started = time.monotonic()
    initial = request("GET", "resources")["snapshot"]["process_rss_bytes"]
    topology = (FIXTURES / "topology.yml").read_text()
    with output.open("x", encoding="utf-8") as samples:
        for i in range(260):
            report = run(request, f"cycle-{i}", topology, SOAK)
            require(report["protocol_counts"].get("counts") == {"ARP": 2, "ICMP": 4},
                    f"cycle {i} packet mismatch")
            resources = request("GET", "resources")
            history = request("GET", "resources/history")
            require(not history.get("sample_error"), "analytics failed")
            require(len(history["samples"]) <= history["retention"]
                    and history["stored_bytes"] <= history["max_bytes"], "history over budget")
            rss = resources["snapshot"]["process_rss_bytes"]
            sample = {
                "id": report["experiment_id"], "timestamp": datetime.now(UTC).isoformat(),
                "seconds": time.monotonic() - started, "rss_bytes": rss,
                "storage_bytes": resources["data_directory_bytes"],
                "active_deployments": resources["active_deployments"],
                "active_experiments": resources["active_experiments"],
                "history_count": len(history["samples"]), "evictions": history["dropped_samples"],
                "history_bytes": history["stored_bytes"],
                "frames": report["capture"]["frame_count"],
                "status": report["status"],
            }
            samples.write(json.dumps(sample) + "\n")
            samples.flush()
            require(not sample["active_deployments"] and not sample["active_experiments"],
                    "unreleased resources")
            require(rss - initial < 128 * 2**20, "RSS growth exceeded 128 MiB")
    require(history["dropped_samples"] > 0, "history retention not exercised")
    require(request("GET", "experiments/cycle-0").get("persisted"), "SQLite fallback not reached")
    return {
        "cycles": 260, "elapsed_seconds": time.monotonic() - started,
        "initial_rss_bytes": initial, "last_sample": sample,
        "samples_sha256": hashlib.sha256(output.read_bytes()).hexdigest(),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("backend", type=Path, help="Linux launcher or extracted portable client")
    parser.add_argument("output", type=Path)
    parser.add_argument("--soak", type=Path, help="Record 260 additional one-second L0 cycles")
    args = parser.parse_args()
    launcher = args.backend.resolve(strict=True)
    if launcher.name not in {"polmon-backend", "polmon-client", "polmon-client.exe"}:
        parser.error("requires a one-folder build, not a one-file bootloader")
    with tempfile.TemporaryDirectory(prefix="polmon-restart-") as directory:
        root = Path(directory)
        with backend(launcher, root) as (first, request):
            report = run(request, "first", (FIXTURES / "topology.yml").read_text(),
                         (FIXTURES / "scenario.yml").read_text())
            request("POST", "deployments/diploma-l0")
            request("POST", "experiments", {
                "experiment_id": "interrupted", "topology_id": "diploma-l0",
                "scenario_yaml": WAIT, "wait": False,
            })
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                running = request("GET", "experiments/interrupted")
                if (running["status"] == "running"
                        and running["progress"]["current_action"] == "pause"):
                    break
                time.sleep(0.05)
            else:
                raise RuntimeError("wait action did not start")
            first.kill()
            first.wait(timeout=10)
        require(first.returncode != 0, "first process did not exit abnormally")
        with backend(launcher, root) as (second, request):
            interrupted = request("GET", "experiments/interrupted")
            require(interrupted["persisted"] and interrupted["status"] == "interrupted",
                    "unfinished experiment was misclassified")
            require(not request("GET", "topologies/diploma-l0")["deployed"], "stale deployment")
            restored = request("GET", "experiments/first")
            require(restored["persisted"], "missing persisted result")
            require(request("GET", "experiments/first/report") == report, "report changed")
            inputs = request("GET", "experiments/first/inputs")
            require(inputs["checksum_verified"], "configuration mismatch")
            run(request, "second", inputs["topology_yaml"], inputs["scenario_yaml"])
            comparison = request("GET", "experiments/first/compare/second")
            require(comparison["status"] == "compared", "wrong workload")
            for protocol in ("ARP", "ICMP"):
                pair = comparison["protocols"][protocol]
                require(pair["reference"] == pair["candidate"] == 2, "wrong protocol count")
            if args.soak:
                endurance = soak(request, args.soak)
        require(second.returncode == 0, "EOF shutdown failed")
        with backend(launcher, root) as (third, request):
            require(request("GET", "experiments/first/compare/second") == comparison,
                    "paired observations changed on restart")
            if args.soak:
                records = request("GET", "experiments?limit=1000")
                require(len(records) == 263, "unexpected experiment count after restart")
                for name in ("cycle-0", "cycle-259"):
                    require(request("GET", f"experiments/{name}/report")["status"] == "succeeded",
                            "missing persisted run")
        require(third.returncode == 0, "second EOF shutdown failed")
    client = launcher.with_name("polmon-client") if launcher.name == "polmon-backend" else launcher
    with client.open("rb") as binary:
        digest = hashlib.file_digest(binary, "sha256").hexdigest()
    evidence = {
        "client_sha256": digest,
        "version": report["polmon_version"], "transport": "HTTP loopback", "fidelity": "L0",
        "exit_codes": [first.returncode, second.returncode, third.returncode],
        "interruption": "during second deployment, active wait action",
        "recovered_status": interrupted["status"], "stale_deployment": False,
        "configuration_sha256": report["reproducibility"]["configuration_sha256"],
        "protocols": comparison["protocols"], "status": "passed",
    }
    if args.soak:
        evidence["endurance"] = endurance
    args.output.write_text(json.dumps(evidence, indent=2) + "\n", "utf-8")
    print("PASS: three packaged processes, interrupted wait, rerun, EOF and recovery")


if __name__ == "__main__":
    main()
