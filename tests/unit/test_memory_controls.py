"""Контроль планов M07–M08 и пересчёта по сохранённым данным без KVM."""

import json
import runpy
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
CONTROL = runpy.run_path(str(ROOT / "scripts/memory-controls.py"))
ARCHIVE = ROOT / "docs/evidence/mixed-memory-repeat/raw.jsonl"


@pytest.mark.parametrize(("study", "count"), [("M07", 40), ("M08", 30)])
def test_block_design(study, count):
    rows = CONTROL["plan"](study, CONTROL["BLOCKS"][study])
    assert len(rows) == count
    assert [r["run"] for r in rows] == [f"run-{i}" for i in range(count)]
    for block in range(CONTROL["BLOCKS"][study]):
        group = [r for r in rows if r["block"] == block]
        assert len({(*r["size"], r["variant"]) for r in group}) == len(group)
        assert all(r["size"][0] == 25 for r in group)
    if study == "M08":
        nodes = [CONTROL["topology"](row).nodes[0] for row in rows[:3]]
        assert len({n.uuid for n in nodes}) == 1
        assert [len(n.services) for n in nodes] == [0, 1, 1]
    with pytest.raises(ValueError):
        CONTROL["plan"](study, 0)


def fixture(directory, study):
    # Искусственные контроли поверх реальных снимков дерева; это не серия измерений.
    archive = [json.loads(line) for line in ARCHIVE.read_bytes().splitlines()]
    order = CONTROL["plan"](study, 1)
    info = {"study": study, "blocks": 1, "order": order, "seed": 51022}
    (directory / "manifest.json").write_text(json.dumps(info))
    records = []
    for row in order:
        lab = CONTROL["topology"](row)
        (directory / f"{row['run']}.yml").write_text(CONTROL["dump_topology"](lab), "utf-8")
        data = next(r for r in archive if r["size"] == row["size"])
        change = {"monitor": 1024, "load": -256}.get(row["variant"], 0)
        final = [p.copy() for p in data["after"]]
        final[0]["rss_bytes"] += change
        guest = lab.nodes[0]
        records.append(data | row | {
            "cleanup": True, "seconds": 10, "initial": data["after"], "final": final,
            "points": [{"seconds": i, "sample": data["sample"]} for i in range(10)]
            if row["variant"] == "monitor" else [],
            "responses": [[200, f"POLMON {guest.id} {guest.uuid}\n"]] * 9 + [None]
            if row["variant"] == "load" else [],
        })
    save(directory, records)
    return records


def save(directory, records):
    (directory / "raw.jsonl").write_text("".join(json.dumps(r) + "\n" for r in records))


def test_monitoring_pair(tmp_path):
    records = fixture(tmp_path, "M07")
    report = CONTROL["analyze"](tmp_path)
    assert report["pilot"]
    output = tmp_path / "analysis"
    CONTROL["export"](tmp_path, report, output)
    assert json.loads((output / "summary.json").read_bytes()) == report
    for metric in ("rss_change_bytes", "ready_seconds", "cpu_seconds"):
        figure = ET.parse(output / f"{metric}.svg")
        assert "неполная серия" in "".join(figure.getroot().itertext())
    for guests in (1, 2):
        effect = report["paired_effects"][f"{guests}:monitor-idle"]
        assert effect["rss_change_bytes"]["mean"] == 1024
        assert effect["telemetry_json_bytes"]["mean"] > 0
    row = next(r for r in records if r["variant"] == "monitor")
    row["points"][4]["seconds"] = 2
    save(tmp_path, records)
    with pytest.raises(ValueError, match="мониторинга"):
        CONTROL["analyze"](tmp_path)


def test_service_cost_and_incorrect_response(tmp_path):
    records = fixture(tmp_path, "M08")
    report = CONTROL["analyze"](tmp_path)
    assert report["correct"] == 9 and report["expected"] == 10
    assert report["paired_effects"]["1:load-idle"]["rss_change_bytes"]["mean"] == -256
    assert report["paired_effects"]["1:idle-bare"]["rss_change_bytes"]["mean"] == 0
    records[0]["final"][0]["start_ticks"] += 1
    save(tmp_path, records)
    with pytest.raises(ValueError, match="процессы"):
        CONTROL["analyze"](tmp_path)


@pytest.mark.parametrize("study", ["M07", "M08"])
def test_native_pilot_replay(tmp_path, study):
    source = ROOT / "docs/evidence/memory-controls-pilot" / study
    result = CONTROL["analyze"](source)
    assert result["pilot"] is True
    output = tmp_path / "replay"
    CONTROL["export"](source, result, output)
    for path in (source / "analysis").iterdir():
        assert path.read_text("utf-8") == (output / path.name).read_text("utf-8")


def test_pairs_do_not_cross_block_boundaries():
    rows = CONTROL["plan"]("M07", 10)
    for row in rows:
        value = row["block"] * 1000 + (row["variant"] == "monitor") * row["size"][2]
        row["metrics"] = dict.fromkeys(("ready_rss_bytes", "ready_seconds", "rss_change_bytes",
                                        "cpu_seconds", "telemetry_json_bytes"), value)
    stats = CONTROL["effects"]("M07", rows)
    for n in (1, 2):
        effect = stats[f"{n}:monitor-idle"]["rss_change_bytes"]
        assert effect["n"] == 10 and effect["stdev"] == 0
        assert effect["bootstrap_mean_ci95"] == [n, n]


@pytest.mark.parametrize("args", [["--study", "M09"], ["--study", "M07", "--second-host"]])
def test_excluded_options_rejected_before_deployment(tmp_path, monkeypatch, args):
    dest = tmp_path / "results"
    monkeypatch.setattr(sys, "argv", ["memory-controls.py", "run", str(dest), *args])
    with pytest.raises(SystemExit) as exc:
        CONTROL["main"]()
    assert exc.value.code == 2 and not dest.exists()


def test_failed_worker_preserves_first_failure(tmp_path, monkeypatch):
    import subprocess
    from argparse import Namespace

    dest = tmp_path / "results"
    args = Namespace(directory=dest, study="M08", blocks=1, image=tmp_path / "image")
    monkeypatch.setitem(CONTROL["collect"].__globals__, "source_revision", lambda: {})
    monkeypatch.setitem(CONTROL["collect"].__globals__, "hardware", lambda: {})
    monkeypatch.setattr("shutil.which", lambda _: None)
    monkeypatch.setattr("os.getloadavg", lambda: (0, 0, 0), raising=False)

    def fail(cmd, **kwargs):
        raise subprocess.CalledProcessError(1, cmd, stderr="Ошибка допуска")

    monkeypatch.setattr(subprocess, "run", fail)
    with pytest.raises(SystemExit, match="Ошибка допуска"):
        CONTROL["collect"](args, CONTROL["plan"]("M08", 1))
    record = json.loads((dest / "raw.jsonl").read_bytes())
    assert record["run"] == "run-0" and record["failure"] == "Ошибка допуска"
    assert not (dest / "analysis").exists()


@pytest.mark.parametrize("change", ["order", "missing", "failure", "cleanup", "yaml"])
def test_reject_incomplete_or_modified_series(tmp_path, change):
    records = fixture(tmp_path, "M08")
    if change == "order":
        records.reverse()
    elif change == "missing":
        records.pop()
    elif change == "failure":
        records[-1]["failure"] = "Ошибка запуска"
    elif change == "cleanup":
        records[-1]["cleanup"] = False
    else:
        (tmp_path / "run-0.yml").write_text("")
    save(tmp_path, records)
    with pytest.raises(ValueError):
        CONTROL["analyze"](tmp_path)
