"""Задания виртуальных машин за HTTP API: поддельная команда дополнения вместо настоящих гостей."""

import hashlib
import json
import os
import sys
import time
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from polmon.api import vm as vm_module
from polmon.api.control import ControlPlane
from polmon.api.vm import MANIFEST, TOPOLOGY, VMJob, VMJobs, VMRequest
from polmon.backend import create_app
from polmon.core.errors import ConfigurationError
from polmon.topology import load_topology

ROOT = Path(__file__).parents[2]
FAKE = """
import json, os, signal, sys, time
signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
action = sys.argv[1]
args = dict(zip(sys.argv[2::2], sys.argv[3::2]))
behavior = os.environ.get("FAKE", "ok")
if action == "readiness":
    print(json.dumps({"ready": True, "modes": {"userns": True, "netns": False}, "missing": [],
                      "version": "0.8.0", "integration_verified": False, "extra": 1}))
elif action == "acquire-image":
    open(args["--image"], "w").write("image")
    print(json.dumps({"bytes": 5}))
elif action == "verify-image":
    print(json.dumps({"sha256": "abc"}))
elif action == "run":
    open(os.path.join(args["--directory"], "alpha.qcow2"), "w").write("overlay")
    if behavior == "fail":
        print(json.dumps({"error_code": "vm.host_memory"}), file=sys.stderr)
        sys.exit(2)
    if behavior == "hang":
        time.sleep(60)
    print(json.dumps({"ready_seconds": 1.5, "probes": {"alpha": [True]}, "sample": {}}))
elif action == "recover":
    for name in ("alpha.qcow2", "state.json"):
        path = os.path.join(args["--directory"], name)
        if os.path.isfile(path):
            os.unlink(path)
    print(json.dumps({"recovered": True}))
"""


@pytest.fixture
def fake(tmp_path):
    script = tmp_path / "fake_addon.py"
    script.write_text(FAKE, encoding="utf-8")
    state = {"FAKE": "ok"}

    def make(**options) -> VMJobs:
        return VMJobs(
            tmp_path / "vm",
            command=lambda *arguments: [sys.executable, str(script), *arguments],
            environment=lambda: {**os.environ, **state},
            available=lambda: True,
            bundled=lambda: tmp_path / "no-bundled-image",
            **options,
        )

    make.state = state
    return make


def finished(jobs: VMJobs, job_id: str, timeout: float = 15) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        job = jobs.job(job_id)
        if job["state"] != "running":
            return job
        time.sleep(0.05)
    raise AssertionError("the job did not finish")


def with_image(jobs: VMJobs) -> None:
    jobs.image_path.parent.mkdir(parents=True)
    jobs.image_path.write_text("image")


def test_pinned_data_matches_the_shipped_examples(tmp_path):
    manifest = json.loads((ROOT / "examples/vm/alpine-3.24.1-manifest.json").read_text())
    assert manifest == MANIFEST
    shipped = yaml.safe_load((ROOT / "examples/topologies/l2-guests.yml").read_text())
    assert yaml.safe_load(TOPOLOGY) == shipped
    assert {node["class"] for node in shipped["nodes"]} == {"l2"}
    (tmp_path / "topology.yml").write_text(TOPOLOGY)
    assert load_topology(tmp_path / "topology.yml").id == "vm-clones"
    assert vm_module.IMAGE_NAME.endswith(".qcow2") and "/" not in vm_module.IMAGE_NAME


def test_tools_image_is_bound_to_original(tmp_path):
    path = tmp_path / "tools.json"
    record = {"source_sha256": MANIFEST["sha256"], "sha256": "a" * 64}
    path.write_text(json.dumps(record))
    assert vm_module.tools_manifest(path)["sha256"] == "a" * 64
    for bad in ({"source_sha256": "b" * 64}, {"sha256": "z" * 64}, {"sha256": ""}):
        path.write_text(json.dumps({**record, **bad}))
        with pytest.raises(ValueError):
            vm_module.tools_manifest(path)


def test_status_reports_the_missing_image_and_what_will_be_downloaded(fake):
    status = fake().status()
    assert status["available"] and status["running"] is None
    image = status["image"]
    assert image["present"] is False and image["sha256"] == MANIFEST["sha256"]
    assert image["source_url"].startswith("https://")


def test_readiness_passes_only_known_fields_and_is_refused_for_root(fake, monkeypatch):
    jobs = fake()
    report = jobs.readiness()
    assert report["ready"] and report["modes"] == {"userns": True, "netns": False}
    assert "extra" not in report
    monkeypatch.setattr(os, "geteuid", lambda: 0, raising=False)
    root = jobs.readiness()
    assert not root["ready"] and "vm.running_as_root" in root["missing"]
    assert root["modes"] == {"userns": False, "netns": False}
    with pytest.raises(ConfigurationError) as error:
        jobs.start(VMRequest(action="acquire"))
    assert error.value.message_code == "vm.running_as_root"


def test_missing_addon_is_reported_and_refuses_every_job(fake):
    jobs = VMJobs(Path("/nonexistent/vm"), available=lambda: False)
    assert jobs.readiness()["missing"] == ["vm.addon_missing"]
    assert jobs.status()["available"] is False
    with pytest.raises(ConfigurationError) as error:
        jobs.start(VMRequest(action="acquire"))
    assert error.value.message_code == "vm.addon_missing"


def test_acquire_then_verify_then_run_succeeds_and_leaves_no_run_directory(fake):
    jobs = fake()
    with pytest.raises(ConfigurationError) as error:
        jobs.start(VMRequest(action="run"))
    assert error.value.message_code == "vm.image_missing"
    acquired = finished(jobs, str(jobs.start(VMRequest(action="acquire"))["job_id"]))
    assert acquired["state"] == "succeeded" and jobs.status()["image"]["present"]
    with pytest.raises(ConfigurationError) as error:
        jobs.start(VMRequest(action="acquire"))
    assert error.value.message_code == "vm.image_exists"
    verified = finished(jobs, str(jobs.start(VMRequest(action="verify"))["job_id"]))
    assert verified["result"] == {"sha256": "abc"}
    ran = finished(jobs, str(jobs.start(VMRequest(action="run"))["job_id"]))
    assert ran["state"] == "succeeded" and ran["result"]["probes"] == {"alpha": [True]}
    assert list((jobs.directory / "runs").iterdir()) == []
    assert [item["action"] for item in jobs.jobs()] == ["run", "verify", "acquire"]
    assert ran["archived"]
    restarted = fake()
    assert restarted.jobs() == [ran]
    assert restarted.job(ran["job_id"])["result"] == ran["result"]
    assert restarted.running() is None


def test_failed_job_carries_the_addon_error_code(fake):
    jobs = fake()
    with_image(jobs)
    fake.state["FAKE"] = "fail"
    job = finished(jobs, str(jobs.start(VMRequest(action="run"))["job_id"]))
    assert job["state"] == "failed" and job["message_code"] == "vm.host_memory"
    assert job["exit_code"] == 2
    recovered = fake().job(job["job_id"])
    assert recovered["state"] == "failed" and recovered["stderr_tail"] == []
    assert recovered["message_code"] == "vm.host_memory"
    assert list((jobs.directory / "runs").iterdir()) == []


@pytest.mark.parametrize("host_ready", [True, False])
def test_unavailable_mode_is_refused_before_anything_starts(fake, monkeypatch, host_ready):
    jobs = fake()
    with_image(jobs)
    if not host_ready:
        monkeypatch.setattr(jobs, "readiness", lambda: {"ready": False, "modes": {"netns": True}})
    with pytest.raises(ConfigurationError) as error:
        jobs.start(VMRequest(action="run", mode="netns"))
    assert error.value.message_code == "vm.mode_unavailable"
    assert error.value.params == {"mode": "netns"}
    assert jobs.jobs() == []


def test_one_job_at_a_time_and_cancel_cleans_up(fake):
    jobs = fake()
    with_image(jobs)
    fake.state["FAKE"] = "hang"
    first = jobs.start(VMRequest(action="run"))
    with pytest.raises(ConfigurationError) as error:
        jobs.start(VMRequest(action="verify"))
    assert error.value.message_code == "vm.job_running"
    with pytest.raises(ConfigurationError):
        jobs.recover()
    deadline = time.monotonic() + 10
    while not any((jobs.directory / "runs").glob("*/alpha.qcow2")) and time.monotonic() < deadline:
        time.sleep(0.05)
    jobs.cancel(str(first["job_id"]))
    done = finished(jobs, str(first["job_id"]))
    assert done["state"] == "cancelled" and done["message_code"] == "vm.cancelled"
    assert list((jobs.directory / "runs").iterdir()) == []
    with pytest.raises(ConfigurationError) as error:
        jobs.cancel(str(first["job_id"]))
    assert error.value.message_code == "vm.job_not_running"
    with pytest.raises(ConfigurationError) as error:
        jobs.job("0" * 12)
    assert error.value.message_code == "vm.unknown_job"


def test_a_job_over_its_time_limit_is_stopped(fake, monkeypatch):
    jobs = fake()
    with_image(jobs)
    fake.state["FAKE"] = "hang"
    monkeypatch.setitem(vm_module.JOB_SECONDS, "run", 0.5)
    job = finished(jobs, str(jobs.start(VMRequest(action="run"))["job_id"]))
    assert job["state"] == "failed" and job["message_code"] == "vm.timeout"


def test_recover_removes_leftover_run_directories(fake):
    jobs = fake()
    leftover = jobs.directory / "runs" / "abc"
    leftover.mkdir(parents=True)
    (leftover / "state.json").write_text("{}")
    assert jobs.recover() == {"directories": 1, "recovered": 1, "failed": 0}
    assert not leftover.exists()
    leftover.mkdir()
    jobs.recover_at_startup()
    assert not leftover.exists()


def test_http_contract_and_capability(tmp_path, monkeypatch):
    monkeypatch.setattr(vm_module, "addon_available", lambda: False)
    plane = ControlPlane(tmp_path, l0_only=True)
    try:
        # Windows has no effective uid; unavailable VM endpoints must still answer normally.
        monkeypatch.delattr(os, "geteuid", raising=False)
        client = TestClient(create_app(plane))
        capabilities = client.get("/v1/resources").json()["capabilities"]
        assert capabilities["fidelity"] == "l0_only" and capabilities["vm"] is False
        status = client.get("/v1/vm/status").json()
        assert status["available"] is False and status["as_root"] is False
        assert client.get("/v1/vm/readiness").json()["missing"] == ["vm.addon_missing"]
        refused = client.post("/v1/vm/jobs", json={"action": "acquire"})
        assert refused.status_code == 422
        assert refused.json()["error"]["message_code"] == "vm.addon_missing"
        assert client.post("/v1/vm/jobs", json={"action": "format"}).status_code == 422
        assert client.post("/v1/vm/jobs", json={"action": "run", "url": "x"}).status_code == 422
        assert client.get("/v1/vm/jobs").json() == []
        missing = client.get("/v1/vm/jobs/000000000000")
        assert missing.json()["error"]["message_code"] == "vm.unknown_job"
        assert client.get("/v1/vm/jobs/not-an-id").status_code == 422
    finally:
        plane.close()


def test_cleanup_failure_is_reported_as_failed_and_preserves_run(fake, monkeypatch):
    jobs = fake()
    with_image(jobs)
    monkeypatch.setattr(jobs, "_cleanup", lambda _: False)
    result = finished(jobs, str(jobs.start(VMRequest(action="run"))["job_id"]))
    assert result["state"] == "failed" and result["message_params"]["left_behind"]
    assert any((jobs.directory / "runs").glob("*/alpha.qcow2"))


def test_recovery_preserves_unjournaled_files(fake):
    jobs = fake()
    leftover = jobs.directory / "runs" / "abc"
    leftover.mkdir(parents=True)
    foreign = leftover / "operator.txt"
    foreign.write_text("keep")
    assert jobs.recover() == {"directories": 1, "recovered": 0, "failed": 1}
    assert foreign.read_text() == "keep"


@pytest.mark.parametrize("options", [
    {"hold_seconds": -1}, {"hold_seconds": 601},
    {"vm_nodes": ["--help"]}, {"vm_nodes": ["alpha", "alpha"]},
    {"memory_mb": 513}, {"vcpus": 0}, {"disk_mb": 4097}, {"checkpoint": "true"},
])
def test_run_request_rejects_unbounded_or_invalid_options(options):
    with pytest.raises(ValueError):
        VMRequest(action="run", **options)


def test_non_run_actions_reject_run_only_options():
    with pytest.raises(ValueError):
        VMRequest(action="plan", hold_seconds=1)
    with pytest.raises(ValueError):
        VMRequest(action="verify", hold_seconds=1)
    with pytest.raises(ValueError):
        VMRequest(action="acquire", vm_nodes=["alpha"])


@pytest.mark.parametrize("action", ["plan", "run"])
def test_vm_jobs_require_unambiguous_guest_selection(action):
    legacy = load_topology(ROOT / "examples/topologies/l1-vm-mixed.yml")
    explicit = load_topology(ROOT / "examples/topologies/three-classes.yml")
    for topology, selection in (
        (None, ["alpha"]), (legacy, []), (legacy, ["synthetic"]),
        (legacy, ["absent"]), (explicit, ["guest"]),
    ):
        with pytest.raises(ValueError):
            VMRequest(action=action, topology=topology, vm_nodes=selection)


@pytest.mark.skipif(sys.platform != "linux", reason="Linux VM addon")
def test_real_mixed_planner_without_image_or_hypervisor(tmp_path):
    jobs = VMJobs(tmp_path / "vm", bundled=lambda: tmp_path / "absent")
    topology = load_topology(ROOT / "examples/topologies/three-classes.yml")
    started = jobs.start(VMRequest(
        action="plan", topology=topology, checkpoint=True, disk_mb=1536, memory_mb=320,
    ))
    job = finished(jobs, str(started["job_id"]))
    assert job["state"] == "succeeded", job
    result = job["result"]
    assert result["planning_only"] and not result["integration_verified"]
    assert result["topology_id"] == topology.id
    assert result["vm_nodes"] == ["guest"]
    assert result["namespace_nodes"] == ["namespace"]
    assert result["l0_nodes"] == ["synthetic"]
    assert result["guest_vcpus"] == 1 and result["estimated_memory_mb"] == 384
    assert result["checkpoint_requested"] and result["guest_disk_mb_each"] == 1536
    assert not jobs.image_path.exists() and not list((jobs.directory / "runs").iterdir())


def test_custom_topology_is_bounded_before_job_preparation():
    topology = load_topology(ROOT / "examples/topologies/l1-vm-addon.yml")
    network = topology.networks[0].model_dump(mode="json")
    topology.networks.extend([
        type(topology.networks[0]).model_validate({
            **network, "id": f"extra-{index}", "ipv4_subnet": f"192.168.{230 + index}.0/24"
        })
        for index in range(4)
    ])
    with pytest.raises(ValueError, match="bounded lab size"):
        VMRequest(action="run", topology=topology)


def test_archived_mixed_configuration_round_trip_without_starting_a_job(fake):
    jobs = fake()
    topology = load_topology(ROOT / "examples/topologies/three-classes.yml")
    request = VMRequest(action="run", topology=topology, mode="netns", checkpoint=True,
                        disk_mb=1536, memory_mb=320, hold_seconds=60)
    config = {
        "topology": topology.model_dump(mode="json", by_alias=True),
        "legacy_vm_nodes": [], "mode": "netns", "hold_seconds": 60,
        "image_sha256": MANIFEST["sha256"],
        "limits": {"disk_mb": 1536, "memory_mb": 320, "checkpoint": True, "vcpus": 1},
    }
    job = VMJob("123456789abc", request, None)
    job.state = "succeeded"
    raw = json.dumps(config, sort_keys=True, separators=(",", ":")).encode()
    job.result = {"configuration": config, "configuration_sha256": hashlib.sha256(raw).hexdigest()}
    jobs.directory.mkdir()
    jobs._archive(job)
    restarted = fake()
    assert restarted.recreate(job.job_id) == request
    assert restarted.running() is None and not (jobs.directory / "runs").exists()
    restarted._previous[job.job_id]["result"]["configuration"]["hold_seconds"] = 1
    with pytest.raises(ConfigurationError) as error:
        restarted.recreate(job.job_id)
    assert error.value.message_code == "vm.configuration_invalid"


def test_custom_topology_selection_hold_and_parent_identity_are_forwarded(fake):
    jobs = fake()
    topology = load_topology(ROOT / "examples/topologies/l1-vm-addon.yml")
    request = VMRequest(action="run", topology=topology, vm_nodes=["alpha"], hold_seconds=60)
    jobs._prepare(request)
    stored = load_topology(jobs.directory / "topology.yml")
    assert stored == topology
    arguments = jobs._arguments(VMJob("example", request, jobs.directory / "runs/example"))
    assert arguments[arguments.index("--vm-node") + 1] == "alpha"
    assert arguments[arguments.index("--hold-seconds") + 1] == "60"
    if vm_module.process_start_ticks(os.getpid()) is not None:
        assert arguments[arguments.index("--parent-pid") + 1] == str(os.getpid())
        assert arguments[arguments.index("--parent-start") + 1].isdigit()


def test_child_source_path_is_explicit_even_when_parent_imports_addon(tmp_path, monkeypatch):
    monkeypatch.setattr(vm_module, "addon_source", lambda: tmp_path)
    monkeypatch.setattr(vm_module, "addon_importable", lambda: True)
    assert vm_module.addon_environment()["PYTHONPATH"].split(os.pathsep)[0] == str(tmp_path)
