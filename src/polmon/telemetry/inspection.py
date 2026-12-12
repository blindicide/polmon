"""Read only POLMON's classic little-endian Ethernet PCAP and return metadata."""

import struct
from collections import Counter
from pathlib import Path

from polmon.networking.ethernet import EthernetFrame

MAX_RECORDS = 4096
MAX_BYTES = 8 * 1024 * 1024


def protocol_counts(path: Path, report: dict) -> dict:
    """Report only complete observations. A dropped capture is not network loss."""
    capture = report["capture"]
    if capture["dropped_frames"] or capture["truncated_frames"]:
        return {"status": "incomplete"}
    try:
        data = inspect_capture(path, report)
    except (OSError, ValueError):
        return {"status": "unavailable"}
    packets = data["packets"]
    if (data["limited"] or len(packets) != capture["frame_count"]
            or any(packet["truncated"] for packet in packets)):
        return {"status": "incomplete"}
    return {
        "status": "complete",
        "counts": dict(Counter(packet["protocol"] for packet in packets)),
        "frame_bytes": sum(packet["bytes"] for packet in packets),
    }


def _protocol(frame: EthernetFrame) -> str:
    if frame.ethertype == 0x0806:
        return "ARP"
    if frame.ethertype != 0x0800:
        return "Ethernet"
    ip = frame.payload
    if len(ip) < 20 or ip[0] >> 4 != 4 or not 20 <= (ip[0] & 15) * 4 <= len(ip):
        return "IPv4"
    return {1: "ICMP", 6: "TCP", 17: "UDP"}.get(ip[9], "IPv4")


def inspect_capture(
    path: Path, report: dict, *, node: str | None = None, protocol: str | None = None,
    start_us: int = 0, end_us: int | None = None,
) -> dict:
    if end_us is not None and end_us < start_us:
        raise ValueError("invalid interval")
    owners = {
        interface["mac"]: item["id"]
        for item in report["topology"]["nodes"] for interface in item["interfaces"]
    }
    packets = []
    flows = {}
    origin = None
    limited = False
    with path.open("rb") as stream:
        header = stream.read(24)
        if len(header) != 24:
            raise ValueError("short header")
        magic, major, minor, _, _, snap, link = struct.unpack("<IHHIIII", header)
        if (magic, major, minor, link) != (0xA1B2C3D4, 2, 4, 1) or not 1 <= snap <= 65535:
            raise ValueError("unsupported capture format")
        for number in range(1, MAX_RECORDS + 2):
            record = stream.read(16)
            if not record:
                break
            if len(record) != 16:
                raise ValueError("short record")
            seconds, micros, length, original = struct.unpack("<IIII", record)
            if length > min(snap, original) or micros >= 1_000_000:
                raise ValueError("invalid record")
            if number > MAX_RECORDS or stream.tell() + length > MAX_BYTES:
                limited = True
                break
            raw = stream.read(length)
            if len(raw) != length:
                raise ValueError("truncated capture")
            timestamp = seconds * 1_000_000 + micros
            if origin is None:
                origin = timestamp
            elapsed = timestamp - origin
            if elapsed < start_us or (end_us is not None and elapsed > end_us):
                continue
            if length < 14:
                source = target = None
                kind = "unknown"
            else:
                frame = EthernetFrame.from_bytes(raw)
                source = owners.get(frame.source, frame.source)
                target = owners.get(frame.destination, frame.destination)
                kind = _protocol(frame)
            if (node and node not in (source, target)) or (protocol and protocol != kind):
                continue
            key = source, target, kind
            identity = {"source": source, "target": target, "protocol": kind}
            packets.append({
                **identity, "number": number, "elapsed_us": elapsed, "bytes": length,
                "truncated": length < original,
            })
            flow = flows.setdefault(key, {**identity, "frames": 0, "bytes": 0})
            flow["frames"] += 1
            flow["bytes"] += length
    capture = report["capture"]
    return {
        "experiment_id": report["experiment_id"], "origin_unix_us": origin,
        "packets": packets, "flows": list(flows.values()), "limited": limited,
        "dropped": capture["dropped_frames"], "truncated": capture["truncated_frames"],
        "time_source": report.get("reproducibility", {}).get("measurement", {}).get(
            "capture_clock", "unknown"
        ),
    }
