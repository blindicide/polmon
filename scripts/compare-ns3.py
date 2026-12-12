"""Two isolated simulators; no host traffic, physical interfaces or external targets."""

import argparse
import hashlib
import json
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

from polmon.backends.synthetic.engine import SyntheticEngine, SyntheticEngineError
from polmon.backends.synthetic.protocols import SyntheticProtocolNetwork
from polmon.benchmarks.common import hardware, source_revision
from polmon.networking.arp import ARP_REQUEST, ArpPacket
from polmon.networking.ethernet import EthernetFrame
from polmon.research.analysis import discrepancy


def l0(case):
    engine = SyntheticEngine(max_endpoints=2)
    network = SyntheticProtocolNetwork(engine)
    sources = {}
    try:
        for i in (1, 2):
            mac = f"02:00:00:00:00:0{i}"
            sources[mac] = f"n{i}"
            engine.create_endpoint(
                f"n{i}", network="a" if case == "shared" or i == 1 else "b",
                mac=mac, ipv4=f"192.168.239.{i}",
            )
        replies = 0
        errors = []
        for _ in range(2):
            try:
                network.ping("n1", "192.168.239.2", payload=bytes(56))
                replies += 1
            except SyntheticEngineError as error:
                if error.message_code != "synthetic.no_endpoint_for_ipv4":
                    raise
                errors.append(error.message_code)
        frames = []
        for raw in network.capture:
            frame = EthernetFrame.from_bytes(raw)
            kind = "other"
            if frame.ethertype == 0x0806:
                request = ArpPacket.from_bytes(frame.payload).operation == ARP_REQUEST
                kind = "arp_request" if request else "arp_reply"
            elif frame.ethertype == 0x0800:
                kind = "ipv4"
            frames.append(f"{sources[frame.source]}:{kind}")
        return {
            "attempts": 2, "replies": replies, "errors": errors, "frames": frames,
            "arp_frames": sum(":arp_" in f for f in frames),
            "ipv4_frames": sum(f.endswith(":ipv4") for f in frames),
        }
    finally:
        engine.destroy_all()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--ns3-version", required=True)
    args = parser.parse_args()
    rows = []
    document = {
        "started_at": datetime.now(UTC).isoformat(), "hardware": hardware(),
        "source": source_revision(), "ns3_version": args.ns3_version,
        "binary_sha256": hashlib.sha256(args.binary.read_bytes()).hexdigest(),
        "script_sha256": {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                          for p in (Path(__file__), Path(__file__).with_name("ns3-echo.cc"))},
        "ns3_seed": 51001, "runs": rows,
        "workload": {"nodes": 2, "echo_attempts": 2, "payload_bytes": 56,
                     "addresses": ["192.168.239.1", "192.168.239.2"], "prefix": 24,
                     "initial_cache": "empty", "warmup": "none"},
        "independently_validated_reference": False,
    }
    args.output.mkdir(mode=0o700, parents=True, exist_ok=False)
    for case in ("shared", "split"):
        for repeat in range(1, 11):
            row = {"case": case, "repeat": repeat}
            rows.append(row)
            for name, argv in (
                ("ns3", [str(args.binary.resolve()), case, str(repeat)]),
                ("l0", [sys.executable, __file__, "--worker", case]),
            ):
                try:
                    row[name] = json.loads(subprocess.check_output(argv, timeout=15, text=True))
                except (ValueError, OSError, subprocess.SubprocessError) as error:
                    row[name] = {"failure": str(error)}
            if any("failure" in row[k] for k in ("ns3", "l0")):
                continue
            left, right = row["l0"], row["ns3"]
            row["comparison"] = {
                key: discrepancy(left[key], right[key], scale=max(1, right[key]), tolerance=0)
                for key in ("replies", "arp_frames", "ipv4_frames")
            }
            row["comparison"]["reachable"] = discrepancy(
                left["replies"] > 0, right["replies"] > 0, scale=1, tolerance=0
            )
    (args.output / "observations.json").write_text(json.dumps(document, indent=2) + "\n", "utf-8")
    completed = sum("comparison" in row for row in rows)
    print(f"{completed}/{len(rows)} paired observations collected")
    return int(completed != len(rows))


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--worker" and sys.argv[2] in ("shared", "split"):
        print(json.dumps(l0(sys.argv[2])))
    else:
        raise SystemExit(main())
