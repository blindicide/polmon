"""Headless desktop evidence: two local L0 runs and a mixed plan, never VM execution."""

import argparse
import json
import tempfile
from pathlib import Path

from PySide6.QtCore import QSettings
from ui_support import ROOT, BackendProcess, settle, wait_until

from polmon.client.api import ApiClient
from polmon.client.app import create_application
from polmon.client.mainwindow import MainWindow
from polmon.version import __version__


def drive(app, window, backend, output):
    api = ApiClient(backend.url, token=backend.token)
    definitions = ROOT / "docs/evidence/demo-l0"
    api.load_topology((definitions / "topology.yml").read_text())
    for name in ("original", "repeat"):
        api.deploy("diploma-l0")
        result = api.run_experiment(name, "diploma-l0", (definitions / "scenario.yml").read_text())
        if result["status"] != "succeeded":
            raise RuntimeError(f"L0 failed: {name}")
    api.load_topology((ROOT / "examples/topologies/three-classes.yml").read_text())
    window.bar.mode.setCurrentIndex(window.bar.mode.findData("remote"))
    window.bar.url.setText(backend.url)
    window.bar.token.setText(backend.token)
    window.bar.connect_button.click()
    wait_until(app, lambda: window.session.connected and window.session.resources, "connection")

    def capture(page):
        for language in ("en", "ru"):
            window.set_language(language)
            settle(app, 0.25)
            if window.current_page.key != page or window.width() > 1440 or window.height() > 900:
                raise RuntimeError(f"unexpected layout: {page}/{language}")
            if not window.grab().save(str(output / f"{page}-{language}.png")):
                raise RuntimeError("screenshot write failed")

    window.navigate("comparison")
    pair = window.current_page
    wait_until(app, pair.compare.isEnabled, "experiment selection")
    pair.reference.setCurrentText("original")
    pair.candidate.setCurrentText("repeat")
    pair.compare.click()
    wait_until(app, lambda: pair.plot.svg and not window.context.busy, "comparison chart")
    if pair.result != api.compare_experiments("original", "repeat"):
        raise RuntimeError("displayed comparison differs from persisted report pair")
    capture("comparison")
    (output / "protocols.svg").write_text(pair.plot.svg, encoding="utf-8")

    window.navigate("traffic")
    traffic = window.current_page
    traffic.experiment.setCurrentText("original")
    traffic.protocol.setCurrentText("ICMP")
    traffic.inspect.click()
    wait_until(app, lambda: traffic.packets.rowCount() == 2, "ICMP request and response")
    capture("traffic")

    window.navigate("optimizer")
    optimizer = window.current_page
    optimizer.topology.setCurrentText("three-classes")
    optimizer.load.click()
    wait_until(app, lambda: "three-classes" in optimizer.source.toPlainText()
               and optimizer.calculate.isEnabled(), "load requirements")
    optimizer.calculate.click()
    wait_until(app, optimizer.review.isEnabled, "feasible allocation")
    allocation = json.loads(optimizer.output.toPlainText())
    if allocation["execution_path"] != "vm_job":
        raise RuntimeError("mixed plan did not select the VM execution path")
    optimizer.review.click()
    deployment = window.pages["deployment"]
    wait_until(
        app, lambda: window.current_page is deployment and deployment.deploy_button.isEnabled(),
        "review deployment",
    )
    # Only proceed through the VM handoff. Never invoke an ordinary deployment of this draft.
    if not deployment._vm_review(deployment.editor_estimate):
        raise RuntimeError("Linux VM planning addon required")
    deployment.deploy_button.click()
    vm = window.pages["vm"]
    wait_until(app, lambda: window.current_page is vm and vm.plan_button.isEnabled(), "VM review")
    vm.plan_button.click()
    wait_until(app, lambda: vm.jobs.rowCount() == 1 and not window.context.busy, "VM plan")
    job, = api.vm_jobs()
    if job["action"] != "plan" or job["state"] != "succeeded" or not job["result"]["planning_only"]:
        raise RuntimeError(f"unexpected VM job: {job['state']}")
    if any(item["deployed"] for item in api.topologies()):
        raise RuntimeError("unexpected deployment")
    capture("vm")
    return {
        "version": __version__, "platform": app.platformName(),
        "comparison": pair.result, "icmp_frames": len(traffic.data["packets"]),
        "allocation": allocation, "plan": job["result"], "live_deployments": 0,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    app = create_application(["polmon-research"], theme_preference="light")
    with tempfile.TemporaryDirectory(prefix="polmon-research-") as workdir:
        root = Path(workdir)
        backend = BackendProcess(root / "backend")
        window = MainWindow(QSettings(str(root / "preferences.ini"), QSettings.Format.IniFormat))
        window.resize(1440, 900)
        try:
            backend.start()
            window.show()
            record = drive(app, window, backend, args.output)
        finally:
            window.shutdown(wait_ms=5000)
            backend.stop()
    (args.output / "record.json").write_text(json.dumps(record, indent=2) + "\n", "utf-8")


if __name__ == "__main__":
    main()
