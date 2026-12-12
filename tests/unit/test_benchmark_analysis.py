import hashlib
import json
from xml.etree import ElementTree

import pytest

from polmon.benchmarks import cli


def series(rows, status="complete"):
    return {
        "benchmark": "l0",
        "workload": {"endpoint_counts": [25, 10], "repeats": 10},
        "measurements": rows,
        "status": status,
    }


def run(size, index, seconds, cleaned=True):
    return dict(endpoint_count=size, repeat=index, creation_seconds=seconds,
                cleanup_complete=cleaned)


def test_analyze_plots_each_size_independently(tmp_path):
    raw = tmp_path / "input.json"
    data = series([run(n, i, i * n) for n in (10, 25) for i in range(1, 11)])
    raw.write_text(json.dumps(data))
    svg = tmp_path / "figure.svg"
    output = tmp_path / "analysis.json"
    assert cli.main(["analyze", str(raw), "--output", str(output), "--seed", "42",
                     "--plot", "creation_seconds", "--svg", str(svg)]) == 0
    result = json.loads(output.read_bytes())
    assert result["complete"]
    assert result["sha256"] == hashlib.sha256(raw.read_bytes()).hexdigest()
    a, b = [g["metrics"]["creation_seconds"]["statistics"] for g in result["groups"]]
    assert a["mean"] == 55 and b["mean"] == 137.5
    assert a["bootstrap_seed"] == 42
    assert a["bootstrap_mean_ci95"][0] < 55 < a["bootstrap_mean_ci95"][1]
    root = ElementTree.parse(svg).getroot()
    assert len(root.findall("{*}circle")) == 2
    assert result["sha256"] in "".join(root.itertext())


def test_aborted_keeps_missing_excluded_and_unrecorded_separate(tmp_path, capsys):
    raw = tmp_path / "input.json"
    data = series([run(25, 1, None), run(25, 2, 0), run(25, 3, 10, False)], "aborted")
    data["error"] = {"message": "cleanup incomplete"}
    raw.write_text(json.dumps(data))
    assert cli.main(["analyze", str(raw)]) == 0
    result = json.loads(capsys.readouterr().out)
    assert not result["complete"] and result["manifest"]["error"] == data["error"]
    empty, partial = result["groups"]
    assert empty["unrecorded"] == 10
    assert empty["metrics"]["creation_seconds"]["statistics"] is None
    assert partial["unrecorded"] == 7 and partial["excluded_cleanup_repeats"] == [3]
    metric = partial["metrics"]["creation_seconds"]
    assert metric["missing"] == 1
    assert metric["statistics"]["n"] == 1 and metric["statistics"]["mean"] == 0


@pytest.mark.parametrize("extra", [
    run(10, 1, 2), run(50, 2, 3), run(10, 11, 0), run(25, 1, True), run(10, 2, float("nan")),
])
def test_invalid_measurements_never_produce_statistics(tmp_path, extra):
    raw = tmp_path / "input.json"
    raw.write_text(json.dumps(series([run(10, 1, 0), extra])))
    output = tmp_path / "out.json"
    assert cli.main(["analyze", str(raw), "--output", str(output)]) == cli.EXIT_ABORTED
    assert not output.exists()


def test_analyze_cannot_overwrite_input(tmp_path):
    raw = tmp_path / "input.json"
    before = json.dumps(series([], "not_run"))
    raw.write_text(before)
    alias = tmp_path / "other.json"
    alias.hardlink_to(raw)
    assert cli.main(["analyze", str(raw), "--output", str(alias)]) == cli.EXIT_ABORTED
    assert raw.read_text() == before
