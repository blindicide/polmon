"""Generate the L2 size matrix. Only --execute starts admitted, userns-only KVM runs."""

import argparse
import json
import os
import random
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

from polmon.api.vm import IMAGE_NAME
from polmon.benchmarks.common import hardware, source_revision
from polmon.research.analysis import summarize
from polmon.topology.io import dump_topology, load_topology
from polmon.topology.models import Topology

ROOT = Path(__file__).resolve().parents[1]
SIZES = (1, 2, 4, 8, 12)
SEED = 51001


def topology(count):
    template = load_topology(ROOT / "examples/topologies/l2-guests.yml")
    document = template.model_dump(mode="json", by_alias=True)
    document.update(id=f"study-l2-{count}", nodes=[])
    rng = random.Random(SEED)
    for i in range(1, count + 1):
        node = template.nodes[0].model_dump(mode="json", by_alias=True)
        node.update(id=f"guest-{i}", name=f"guest-{i}",
                    uuid=str(UUID(int=rng.getrandbits(128), version=4)))
        node["interfaces"][0].update(mac=f"02:50:4f:06:00:{i:02x}", ipv4=f"192.168.240.{10+i}")
        document["nodes"].append(node)
    return Topology.model_validate(document)


def invoke(action, options, timeout):
    command = [sys.executable, "-m", "polmon_l1_vm.cli", action, *map(str, options)]
    with subprocess.Popen(
        command, cwd=ROOT, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
        stderr=subprocess.PIPE, text=True,
        env={**os.environ, "PYTHONPATH": str(ROOT / "addons/l1-vm/src")},
    ) as process:
        try:
            stdout, stderr = process.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            process.terminate()
            try:
                process.communicate(timeout=60)
            except subprocess.TimeoutExpired:
                process.kill()
                process.communicate()
            return {"error_code": "timeout"}
        try:
            return json.loads((stdout if not process.returncode or action == "readiness"
                               else stderr).strip().splitlines()[-1])
        except (ValueError, IndexError):
            return {"error_code": "no_result", "exit_code": process.returncode}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--repeats", type=int, default=10, choices=range(1, 31))
    parser.add_argument("--image", type=Path, default=ROOT / "packaging/vm-image" / IMAGE_NAME)
    args = parser.parse_args()
    if args.execute and (sys.platform != "linux" or os.geteuid() == 0):
        parser.error("requires an unprivileged Linux operator")
    out = args.output.absolute()
    out.mkdir(mode=0o700, parents=True, exist_ok=False)
    readiness = invoke("readiness", [], 30)
    ready = readiness.get("ready") and readiness.get("modes", {}).get("userns")
    study = {
        "started_at": datetime.now(UTC).isoformat(), "hardware": hardware(),
        "source": source_revision(), "seed": SEED, "repeats": args.repeats,
        "readiness": readiness, "execution_requested": args.execute,
        "workload": "Fresh process and overlays, no warm-up; one HTTP identity check per guest "
                    "after readiness. No hold, display or checkpoint.",
        "groups": [],
    }
    stop = False
    for size in SIZES:
        definition = out / f"l2-{size}.yml"
        definition.write_text(dump_topology(topology(size)), "utf-8")
        options = ["--topology", definition, "--study-capacity", size, "--disk-mb", 1536,
                   "--image", args.image.absolute(), "--manifest",
                   ROOT / "examples/vm/alpine-3.24.1-manifest.json"]
        plan = invoke("plan", [*options, "--directory", out / "plan"], 30)
        group = {"guests": size, "plan": plan, "runs": [], "status": "not_run"}
        study["groups"].append(group)
        if not plan.get("planning_only"):
            group["reason"] = plan.get("error_code", "invalid_plan")
            if group["reason"] not in ("vm.host_cpu_limit", "vm.host_memory", "vm.host_disk"):
                group["status"] = "failed"
                stop = True
        elif not ready:
            group["reason"] = "userns_kvm_unavailable"
        elif not args.execute:
            group["reason"] = "planning_only"
        elif stop:
            group["reason"] = "previous_failure"
        else:
            for repeat in range(1, args.repeats + 1):
                directory = out / f"run-{size}-{repeat}"
                started = time.monotonic()
                result = invoke("run", [*options, "--directory", directory], 900)
                elapsed = time.monotonic() - started
                clean = not directory.exists() or not any(directory.iterdir())
                nodes = result.get("sample", {}).get("nodes", {})
                ok = (clean and len(nodes) == size and set(nodes) == set(plan["vm_nodes"])
                      and all(result.get("probes", {}).get(n) == [True] for n in nodes)
                      and all(entry.get("pid") for entry in nodes.values()))
                row = {"repeat": repeat, "elapsed_seconds": elapsed, "result": result,
                       "directory_empty": clean, "status": "passed" if ok else "failed"}
                group["runs"].append(row)
                (out / f"run-{size}-{repeat}.json").write_text(json.dumps(row, indent=2), "utf-8")
                if not ok:
                    stop = True
                    break
            group["status"] = "failed" if stop else "complete"
            times = [r["result"]["ready_seconds"] for r in group["runs"] if r["status"] == "passed"]
            if times:
                group["ready_seconds"] = summarize(times, seed=SEED)
        print(size, group["status"], group.get("reason", ""))
    (out / "study.json").write_text(json.dumps(study, indent=2, allow_nan=False) + "\n", "utf-8")
    if stop:
        return 1
    return 2 if args.execute and any(g["status"] != "complete" for g in study["groups"]) else 0


if __name__ == "__main__":
    raise SystemExit(main())
