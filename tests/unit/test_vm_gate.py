"""Gate classification must distinguish real passes from skipped/unavailable runs."""

import importlib.util
from pathlib import Path

import pytest

SPEC = importlib.util.spec_from_file_location(
    "vm_gate", Path(__file__).parents[2] / "scripts/vm-gate.py"
)
gate = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(gate)


@pytest.mark.parametrize("prefix", ["", "tests/integration/test_vm_guest.py "])
def test_evidence_is_retained_with_pytest_progress_prefix(prefix):
    log = prefix + 'REAL-VM-EVIDENCE {"mode": "userns", "sample": {"nodes": {}}}\n.\n'
    assert gate.evidence_lines(log) == [{"mode": "userns", "sample": {"nodes": {}}}]


@pytest.mark.parametrize(
    ("junit", "code", "expected"),
    [
        ('<testsuite tests="1"/>', 0, "PASS"),
        ('<testsuites><testsuite tests="1"/></testsuites>', 0, "PASS"),
        ('<testsuite tests="1" skipped="1"/>', 0, "NOT_RUN"),
        ('<testsuite tests="0"/>', 5, "NOT_RUN"),
        (None, 2, "NOT_RUN"),
        (None, 0, "FAIL"),
        ('<testsuite tests="1" failures="1"/>', 1, "FAIL"),
        ('<testsuite tests="1" errors="1"/>', 1, "FAIL"),
        ('<testsuite tests="1"/>', 1, "FAIL"),
        ('<testsuites><testsuite tests="1"/><testsuite tests="2" errors="1"/></testsuites>',
         0, "FAIL"),
        ('<testsuites><testsuite tests="1"/><testsuite tests="2" skipped="1"/></testsuites>',
         0, "NOT_RUN"),
        ("<testsuites/>", 5, "NOT_RUN"),
        ("<testsuite", 0, "FAIL"),
    ],
)
def test_gate_classifies_results_without_waiving_failures(junit, code, expected):
    assert gate.classify(junit, code)[0] == expected


@pytest.mark.parametrize(
    ("statuses", "expected"),
    [
        (["PASS", "PASS"], "PASS"),
        (["PASS", "NOT_RUN"], "NOT_RUN"),
        (["FAIL", "NOT_RUN"], "FAIL"),
        ([], "NOT_RUN"),
    ],
)
def test_all_requested_modes_must_pass(statuses, expected):
    assert gate.overall(statuses) == expected


def test_passing_junit_does_not_replace_guest_measurements_and_state_rollback():
    cases = {name: {"case": name, "mode": "userns", "cleanup": True}
             for name in gate.REQUIRED_CASES}
    guest = {"rss_bytes": 1000, "fidelity": "l2"}
    cases["two_guests"]["sample"] = {"nodes": {"alpha": guest, "bravo": guest}}
    cases["mixed"]["sample"] = {
        "nodes": {"guest": guest},
        "mixed": {"peers": {"namespace": {"fidelity": "l1"}, "synthetic": {"fidelity": "l0"}}},
    }
    cases["checkpoint"].update(
        save_seconds=0.4, restore_seconds=0.3, frame_width=640, frame_height=480,
        guest_state={"alpha": {"status": "verified", "same_instance": True,
                               "first_after_save": 1, "first_after_restore": 1}},
    )
    rows = list(cases.values())
    counts = {"tests": len(rows)}
    assert gate.incomplete_evidence("userns", counts, rows) is None
    assert gate.incomplete_evidence("netns", counts, rows) == "invalid evidence mode"
    assert gate.incomplete_evidence("userns", counts, rows[:-1]).startswith("missing evidence")
    cases["checkpoint"]["guest_state"]["alpha"]["first_after_restore"] = 2
    assert gate.incomplete_evidence("userns", counts, rows).startswith("checkpoint")
    guest["rss_bytes"] = None
    assert gate.incomplete_evidence("userns", counts, rows).startswith("missing guest")
