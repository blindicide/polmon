import pytest

from polmon.networking.capture import CaptureWindow
from polmon.telemetry import inspection
from polmon.telemetry.pcap import BoundedPcapWriter


def test_window_counts_evictions_and_preserves_delivery_time(monkeypatch):
    stamps = iter([1.0, 3.0, 8.0])
    monkeypatch.setattr("polmon.networking.capture.time.time", lambda: next(stamps))
    window = CaptureWindow(2)
    for frame in (b"a", b"b", b"c"):
        window.append(frame)
    assert window.snapshot() == (1, [(3.0, b"b"), (8.0, b"c")])
    window.clear()
    assert window.snapshot() == (0, [])


def test_inspection_bounds_relative_time_and_short_reads(tmp_path, monkeypatch):
    report = {"experiment_id": "sample", "topology": {"nodes": []},
              "capture": {"dropped_frames": 0, "truncated_frames": 0}}
    path = tmp_path / "test.pcap"
    with BoundedPcapWriter("sample", path, max_bytes=1024) as writer:
        for i in range(3):
            writer.write(b"short", timestamp=100 + i)
    result = inspection.inspect_capture(path, report, start_us=1_000_000, end_us=1_000_000)
    assert [r["number"] for r in result["packets"]] == [2]
    with monkeypatch.context() as patch:
        patch.setattr(inspection, "MAX_RECORDS", 1)
        result = inspection.inspect_capture(path, report)
        assert result["limited"] and len(result["packets"]) == 1
    path.write_bytes(path.read_bytes()[:-1])
    with pytest.raises(ValueError):
        inspection.inspect_capture(path, report)


def test_missing_or_incomplete_capture_is_never_an_empty_protocol_sample(tmp_path):
    report = {"experiment_id": "sample", "topology": {"nodes": []},
              "capture": {"dropped_frames": 0, "truncated_frames": 0, "frame_count": 1}}
    path = tmp_path / "empty.pcap"
    assert inspection.protocol_counts(path, report)["status"] == "unavailable"
    with BoundedPcapWriter("sample", path, max_bytes=24):
        pass
    assert inspection.protocol_counts(path, report)["status"] == "incomplete"
    report["capture"]["frame_count"] = 0
    assert inspection.protocol_counts(path, report)["counts"] == {}
    report["capture"]["dropped_frames"] = 1
    assert inspection.protocol_counts(path, report)["status"] == "incomplete"
