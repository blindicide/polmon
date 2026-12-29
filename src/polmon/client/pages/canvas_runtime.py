"""Связь открытой схемы с конкретным экземпляром стенда."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHBoxLayout, QLabel, QWidget

from polmon.client.i18n import Msg, tr
from polmon.client.widgets import button, confirm, danger_button


def _without_nulls(value):
    if isinstance(value, dict):
        return {k: _without_nulls(v) for k, v in value.items() if v is not None}
    if isinstance(value, list):
        return [_without_nulls(item) for item in value]
    return value


class CanvasRuntime(QWidget):
    def __init__(self, page, dialog, vm) -> None:
        super().__init__(dialog)
        self.page, self.dialog, self.vm = page, dialog, vm
        self.session, self.context = page.session, page.context
        self.studio = dialog.studio
        self.status = QLabel()
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        self.start = button("canvas.start", name="canvasStart")
        self.stop = danger_button("vm.stop", name="canvasStop")
        self.console = button("console.open", name="canvasConsole")
        row = QHBoxLayout(self)
        row.setContentsMargins(10, 0, 10, 0)
        row.addWidget(self.status, 1)
        for control in (self.start, self.stop, self.console):
            row.addWidget(control)
        self.start.clicked.connect(self._start)
        self.stop.clicked.connect(self._stop)
        self.console.clicked.connect(self._console)
        self.session.deployments_changed.connect(page._canvas_actions)
        self.session.connection_changed.connect(self._connected)
        self.studio.scene.selectionChanged.connect(page._canvas_actions)
        self.studio.model.changed.connect(self.refresh)
        if vm:
            vm.job_changed.connect(page._canvas_actions)
        self.instance = None
        self.job = None
        self.node = None
        self.pending = False
        self.error = None

    def _connected(self) -> None:
        if self.dialog.isVisible() and self.session.connected:
            self.opened()
        else:
            self.refresh()

    def opened(self) -> None:
        self.error = None
        self.refresh()
        if self.session.connected and self.studio.model.document["nodes"]:
            self.page.validate(quiet=True)
            if self._has_guests() and self.vm and not self.vm.job_id:
                self.vm.refresh()

    def _has_guests(self):
        return any(n["class"] == "l2" for n in self.studio.model.document["nodes"])

    def refresh(self) -> None:
        doc = self.studio.model.document
        session = self.session
        current = self.page.validated_source == self.page.source()
        result = self.page.result if current else None
        deployment = session.deployments.get(str(doc.get("id")))
        guests = self._has_guests()
        job = self.vm.current_job if guests and self.vm else {}
        live = job.get("live") or {}
        selected = self.studio.name.property("topologyNode")
        self.node = next((node for node in doc["nodes"] if node["id"] == selected), None)
        self.instance = self.job = None
        self.start.setVisible(not guests and not deployment)
        self.start.setEnabled(False)
        self.stop.setEnabled(False)
        self.console.setEnabled(False)
        self.console.setVisible(bool(self.node and self.node["class"] != "l0"))
        self.console.setToolTip(tr("canvas.no_console"))
        active = False
        if not session.connected:
            text = tr("common.offline")
        elif self.pending:
            text = tr("canvas.pending")
        elif not doc["nodes"]:
            text = tr("studio.start")
        elif not current:
            text = tr("canvas.checking")
        elif not result:
            text = tr("status.invalid")
        elif result.get("diagram_only"):
            text = tr("studio.diagram")
        elif session.l0_only and any(n["class"] != "l0" for n in doc["nodes"]):
            text = tr("canvas.linux")
        elif guests and live:
            if (not result.get("topology")
                    or _without_nulls(live.get("topology")) != result["topology"]
                    or not job.get("job_id") or job["job_id"] != self.vm.job_id):
                text = tr("canvas.different")
            else:
                self.job = job["job_id"]
                active = True
                text = tr("vm.remaining", seconds=live.get("remaining", 0))
                self.stop.setEnabled(self.vm.cancel_button.isEnabled())
                if self.node and self.node["class"] == "l2":
                    enabled = bool(live.get("remaining") and selected not in live.get("stopped", [])
                                   and selected in live.get("sample", {}).get("nodes", {}))
                    self.console.setEnabled(enabled)
                    if enabled:
                        self.console.setToolTip(tr("vm.live.console"))
        elif guests:
            text = tr("vm.wait" if self.vm and self.vm.job_id else "canvas.vm_review")
        elif deployment:
            if (not deployment.get("instance") or not result.get("topology_key")
                    or result["topology_key"] != deployment.get("topology_key")):
                text = tr("canvas.different")
            else:
                self.instance = deployment["instance"]
                active = deployment.get("state") == "running"
                text = tr("canvas.running" if active else "status.stopped")
                self.stop.setEnabled(not self.context.busy)
                if active and self.node and self.node["class"] == "l1" and any(
                    service.get("implementation") == "ssh" for service in self.node["services"]
                ):
                    self.console.setEnabled(True)
                    self.console.setToolTip(tr("console.open"))
        elif not result.get("topology_key"):
            text = tr("canvas.review")
        else:
            text = tr("canvas.ready")
            self.start.setEnabled(not self.context.busy)
        self.status.setText(str(self.error) if self.error and session.connected else text)
        self.stop.setVisible(bool(self.job or self.instance))
        for node in doc["nodes"]:
            item = self.studio.items.get(("node", node["id"]))
            if item:
                state = ""
                if active:
                    stopped = node["id"] in live.get("stopped", [])
                    state = tr("status.stopped" if stopped else "canvas.active")
                item.show_state(state)

    def _start(self) -> None:
        self.refresh()
        if not self.start.isEnabled() or self._has_guests():
            return
        key = self.studio.model.document["id"]
        self.page.ensure_canvas_ids()
        source = self.page.source()
        client = self.session.client()
        self._operate(Msg("operation.deploy", topology=key),
                      lambda *_: client.start_canvas(key, source))

    def _stop(self) -> None:
        self.refresh()
        key = self.studio.model.document["id"]
        instance, job = self.instance, self.job
        if not self.stop.isEnabled() or not confirm(
            self.dialog, "vm.stop", Msg("canvas.confirm", topology=key), "vm.stop"
        ):
            return
        self.refresh()
        if not self.stop.isEnabled() or (instance, job) != (self.instance, self.job):
            return
        if job:
            self.vm.stop_canvas_job(job)
        elif instance:
            client = self.session.client()
            self._operate(Msg("operation.destroy", topology=key),
                          lambda *_: client.stop_canvas(key, instance))

    def _operate(self, name, work) -> None:
        self.pending = True
        self.error = None
        self.refresh()

        def finish(result=None, *, error=None):
            self.pending = False
            self.error = self.context.problem(error) if error else None
            if result and self.session.connected:
                deployments = self.session.deployments.copy()
                key = result["topology_id"]
                if result.get("state") == "destroyed":
                    deployments.pop(key, None)
                else:
                    deployments[key] = result
                self.session.set_deployments(deployments)
            self.refresh()
            self.context.navigate("refresh")

        self.context.run(name, work, on_success=finish, on_failure=lambda exc: finish(error=exc),
                         operation=True, cancellable=False, kind="canvas")

    def _console(self) -> None:
        self.refresh()
        if not self.node or not self.console.isEnabled():
            return
        node_id = self.node["id"]
        self.dialog.accept()
        if self.job:
            self.vm.show_canvas_guest(self.job, node_id)
        elif self.instance:
            self.context.navigate("console", {
                "topology_id": self.studio.model.document["id"], "canvas_node": node_id,
                "topology": self.page.result["topology"],
            })
