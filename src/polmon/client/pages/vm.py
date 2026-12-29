"""Экспериментальные прогоны KVM с явным выбором топологии L2."""

from __future__ import annotations

import base64
import contextlib
import json
from datetime import UTC, datetime

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QSpinBox,
    QSplitter,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from polmon.client import theme
from polmon.client.api import ApiClientError
from polmon.client.errors import backend_message
from polmon.client.formatting import (
    duration,
    format_bytes,
    format_datetime,
    format_duration,
    mebibytes,
    size,
)
from polmon.client.i18n import Joined, Msg, bind_fn, bind_text, status_msg, tr
from polmon.client.pages import Context, Page, write_document
from polmon.client.pages.live_lab import LiveLab
from polmon.client.pages.serial_console import ConsolePanel, job_socket
from polmon.client.pages.vm_library import LibraryDialog
from polmon.client.tasks import Cancelled, CancelToken, ProgressUpdate
from polmon.client.widgets import (
    Card,
    StateView,
    StatusBadge,
    accessible,
    button,
    confirm,
    fill_table,
    label,
    make_table,
    primary_button,
)

MODES = ("userns", "netns")
ACTIONS = ("acquire", "verify", "plan", "run")
TERMINAL = {"succeeded", "failed", "cancelled"}
POLL_SECONDS = 1.0
LOST_POLLS = 12
EMPTY = "—"


def _interface_total(interfaces: object, key: str) -> int | None:
    if not isinstance(interfaces, dict) or not interfaces:
        return None
    total = 0
    for counters in interfaces.values():
        value = counters.get(key) if isinstance(counters, dict) else None
        if not isinstance(value, int) or value < 0:
            return None
        total += value
    return total


def _traffic(entry):
    received = _interface_total(entry.get("interfaces"), "rx_bytes")
    sent = _interface_total(entry.get("interfaces"), "tx_bytes")
    if entry.get("interface_perspective") == "host_tap":
        return sent, received
    return received, sent


def job_history(job: dict) -> dict:
    """История одного запуска; после отката не соединяем точки и не считаем разность ЦП."""
    result = job["result"]
    samples = []
    previous = {}
    restored = result.get("restored_sample")
    for sample in [result["sample"], *result.get("observations", []), restored]:
        if not sample or not isinstance(sample.get("sampled_at"), float | int):
            continue
        stamp = sample["sampled_at"]
        nodes = []
        entries = {**sample["nodes"], **sample.get("mixed", {}).get("peers", {})}
        for name, entry in entries.items():
            cpu = entry.get("cpu_seconds")
            identity = entry.get("uuid") or name
            last, used = previous.get(identity, (stamp, None))
            percent = None
            if (sample is not restored and stamp > last and used is not None
                    and cpu is not None and cpu >= used):
                percent = 100 * (cpu - used) / (stamp - last)
            previous[identity] = (stamp, cpu)
            rx, tx = _traffic(entry)
            nodes.append({
                "deployment": sample["topology_id"], "node_uuid": identity, "node_id": name,
                "fidelity": entry.get("fidelity"), "attribution": entry.get("attribution"),
                "rss_bytes": entry.get("rss_bytes"), "cpu_percent": percent, "cpu_seconds": cpu,
                "overlay_allocated_bytes": entry.get("overlay_allocated_bytes"),
                "network": {"rx_bytes": rx, "tx_bytes": tx},
            })
        samples.append({"timestamp": datetime.fromtimestamp(stamp, UTC).isoformat(),
                        "nodes": nodes, "sampling_gap": sample is restored})
    return {"job_id": job["job_id"], "samples": samples,
            "configuration_sha256": result.get("configuration_sha256")}


def _guest_rows(job: dict[str, object] | None) -> list[list[object]]:
    """Строки таблицы гостей из результата удачного запуска: проба, ЦП, память, диск, трафик."""
    result = job.get("result") if isinstance(job, dict) else None
    if not isinstance(result, dict):
        return []
    sample = result.get("sample")
    if not isinstance(sample, dict):
        return []
    nodes = sample.get("nodes")
    mixed = sample.get("mixed")
    peers = mixed.get("peers") if isinstance(mixed, dict) else None
    entries = dict(nodes) if isinstance(nodes, dict) else {}
    if isinstance(peers, dict):
        entries.update(peers)
    probes = result.get("probes")
    rows: list[list[object]] = []
    for node_id, entry in entries.items():
        entry = entry if isinstance(entry, dict) else {}
        checks = probes.get(node_id) if isinstance(probes, dict) else None
        if isinstance(checks, list) and checks:
            probe = "ok" if all(item is True for item in checks) else "failed"
        else:
            probe = "unknown"
        received, sent = _traffic(entry)
        rows.append(
            [
                f"{str(entry.get('fidelity', 'l2')).upper()} · {node_id}",
                probe,
                format_duration(entry.get("cpu_seconds")),
                format_bytes(entry.get("rss_bytes")),
                format_bytes(entry.get("overlay_allocated_bytes")),
                format_bytes(received),
                format_bytes(sent),
            ]
        )
    return rows


class GuestViewer(QDialog):
    """Keep the live display separate from retained experiment records."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.resize(960, 680)
        self.setWindowFlag(Qt.WindowType.WindowMaximizeButtonHint)
        self.views = {}
        self.nodes = QComboBox()
        self.screen = QLabel()
        self.screen.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.console = QPlainTextEdit()
        self.console.setReadOnly(True)
        terminal_panel = ConsolePanel()
        self.terminal = terminal_panel.terminal
        self.directory = None
        layout = QVBoxLayout(self)
        toolbar = QHBoxLayout()
        self.remaining = label(name="muted")
        self.off = button("vm.off", name="powerOffGuest")
        self.off.setEnabled(False)
        self.stop_lab = button("vm.stop", name="stopLiveLab")
        toolbar.addWidget(self.remaining, 1)
        toolbar.addWidget(self.nodes)
        toolbar.addWidget(self.off)
        toolbar.addWidget(self.stop_lab)
        layout.addLayout(toolbar)
        self.tabs = QTabWidget()
        self.lab = LiveLab()
        self.lab.selected.connect(self.nodes.setCurrentText)
        output = QWidget()
        panel = QVBoxLayout(output)
        panel.addWidget(self.screen, 3)
        panel.addWidget(self.console, 1)
        self.tabs.addTab(self.lab, tr("vm.live"))
        self.tabs.addTab(terminal_panel, tr("page.console.title"))
        self.tabs.addTab(output, tr("vm.display"))
        self.tabs.setTabVisible(1, False)
        layout.addWidget(self.tabs)
        self.job = {}
        self.tabs.currentChanged.connect(self.render)
        self.nodes.currentIndexChanged.connect(self.render)
        self.timer = QTimer(self)
        self.timer.setInterval(4000)
        self.finished.connect(self.clear)
        accessible(self.nodes, "column.node")
        accessible(self.console, "vm.serial")
        accessible(self.screen, "vm.display")

    def clear(self) -> None:
        self.terminal.attach(None)
        self.timer.stop()
        self.views = {}
        self.nodes.clear()
        self.console.clear()
        self.screen.clear()
        self.update_job({})

    def update_job(self, job: dict) -> None:
        previous = self.job.get("live")
        if self.job.get("job_id") != job.get("job_id"):
            self.lab.build({})
            previous = None
        self.job = job
        live = job.get("live") or {}
        if live != previous:
            self.lab.update_sample(live)
        self.remaining.setText(tr("vm.remaining", seconds=live["remaining"]) if live
                               else tr("vm.wait"))
        self.render()

    def update_views(self, data: dict) -> None:
        current = self.nodes.currentText()
        self.views = data.get("guests") or {}
        guests = self.job.get("live", {}).get("sample", {}).get("nodes", {})
        names = list(guests or self.views)
        if names != [self.nodes.itemText(i) for i in range(self.nodes.count())]:
            self.nodes.blockSignals(True)
            self.nodes.clear()
            self.nodes.addItems(names)
            if current in names:
                self.nodes.setCurrentText(current)
            self.nodes.blockSignals(False)
        self.render()

    def render(self) -> None:
        live = self.job.get("live", {})
        node = self.nodes.currentText()
        local = self.directory is not None
        self.tabs.setTabVisible(1, local)
        path = None
        if (local and self.tabs.currentIndex() == 1 and live.get("remaining")
                and node not in live.get("stopped", [])):
            path = job_socket(self.directory, self.job.get("job_id", ""), node)
        self.terminal.attach(path)
        self.off.setEnabled(bool(
            live.get("remaining") and not self.job.get("checkpoint")
            and node in live["sample"]["nodes"] and node not in live["stopped"]
            and node not in self.job.get("stopping", [])
        ))
        self.off.setToolTip(tr("vm.off.checkpoint" if self.job.get("checkpoint") else "vm.off"))
        if node in live.get("stopped", []):
            self.screen.setText(tr("status.stopped"))
            self.console.clear()
            return
        view = self.views.get(node, {})
        self.console.setPlainText(str(view.get("serial", ""))[-16384:])
        scroll = self.console.verticalScrollBar()
        scroll.setValue(scroll.maximum())
        self.screen.setText(tr("vm.no_frame"))
        frame = view.get("frame")
        if not isinstance(frame, dict):
            return
        w, h, encoded = frame.get("width"), frame.get("height"), frame.get("rgb")
        if not (type(w) is int and type(h) is int and 0 < w <= 800 and 0 < h <= 600
                and isinstance(encoded, str) and len(encoded) <= 1_920_000):
            return
        with contextlib.suppress(ValueError):
            pixels = base64.b64decode(encoded, validate=True)
            if len(pixels) == 3 * w * h:
                image = QImage(pixels, w, h, 3 * w, QImage.Format.Format_RGB888)
                self.screen.setPixmap(QPixmap.fromImage(image.copy()))


class VMPage(Page):
    key = "vm"
    job_changed = Signal()

    def __init__(self, context: Context, parent: QWidget | None = None) -> None:
        super().__init__(context, parent)
        self.job_id: str | None = None
        self.job_line: Msg | str = Msg("vm.job.idle")
        # Последний ответ бэкенда: status, readiness и jobs; None, пока он не получен.
        self.snapshot: dict[str, object] | None = None
        self.viewer = GuestViewer(self)
        self.viewer.lab.save_counters.clicked.connect(self._save_counters)
        self.library = LibraryDialog(self)
        self.library.changed.connect(self.refresh_actions)
        self.library_button = primary_button("vm.library", name="vmLibrary")
        self.library_button.clicked.connect(self.open_library)
        self.header_actions.addWidget(self.library_button)
        self.viewer.timer.timeout.connect(self._display)
        self.viewer.tabs.currentChanged.connect(self._display)
        self.viewer.stop_lab.clicked.connect(self._request_cancel)
        self.viewer.off.clicked.connect(self._power_off)
        self.current_job: dict = {}
        self.watch = QTimer(self)
        self.watch.setInterval(1500)
        self.watch.timeout.connect(self._watch_job)
        self.watching = False
        self.links = []
        self.live_link(self, "vm.live")
        self.display_pending = False
        self.saved_inputs: dict | None = None
        self.draft: dict | None = None

        # Ряд карточек (готовность | образ | лаборатория), под ним результаты на всю ширину.
        content = QWidget()
        column = QVBoxLayout(content)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(theme.SPACE["sm"] + 2)
        top = QHBoxLayout()
        top.setSpacing(theme.SPACE["md"])

        host = Card("vm.host", hint="vm.host.hint", name="vmHost")
        self.host_badge = StatusBadge()
        host.add_action(self.host_badge)
        self.refresh_button = button(
            "common.refresh", "quiet", tip="vm.refresh.tip", name="refreshVM"
        )
        self.refresh_button.clicked.connect(self.refresh)
        host.body.addWidget(self.refresh_button, 0, Qt.AlignmentFlag.AlignLeft)
        self.host_detail = label(name="muted", wrap=True)
        self.host_detail.setObjectName("vmHostDetail")
        host.add(self.host_detail)
        host.body.addStretch(1)
        top.addWidget(host, 3)

        image = Card("vm.image", hint="vm.image.hint", name="vmImage")
        self.image_detail = label(name="muted", wrap=True)
        self.image_detail.setObjectName("vmImageDetail")
        self.image_detail.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        image.add(self.image_detail)
        settings = QFormLayout()
        self.memory = QSpinBox()
        self.memory.setRange(128, 512)
        self.memory.setValue(256)
        self.cores = QSpinBox()
        self.cores.setRange(1, 2)
        self.disk = QSpinBox()
        self.disk.setRange(255, 4096)
        self.disk.setValue(1536)
        self.hold = QSpinBox()
        self.hold.setRange(0, 600)
        self.hold.setValue(300)
        self.hold.valueChanged.connect(self.refresh_actions)
        bind_fn(self.disk, lambda box: box.setSpecialValueText(tr("vm.disk_base")))
        for field, title in (
            (self.memory, "vm.memory"), (self.cores, "vm.cores"), (self.disk, "vm.disk"),
            (self.hold, "vm.hold"),
        ):
            accessible(field, title)
            settings.addRow(label(title), field)
        image.body.addLayout(settings)
        self.checkpoint = QCheckBox()
        bind_text(self.checkpoint, "vm.checkpoint")
        image.add(self.checkpoint)
        image.body.addStretch(1)
        top.addWidget(image, 4)

        lab = Card("vm.lab", hint="vm.lab.hint", name="vmLab")
        self.job_badge = StatusBadge()
        lab.add_action(self.job_badge)
        self.lab_topology = QComboBox()
        self.lab_topology.setObjectName("vmTopology")
        self.lab_topology.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.lab_topology.setMinimumContentsLength(18)
        lab.add(self.lab_topology)
        self.session.topologies_changed.connect(self._topologies)
        self.mode = QComboBox()
        self.mode.setObjectName("vmMode")
        self.mode.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.mode.setMinimumContentsLength(22)
        for key in MODES:
            self.mode.addItem("", key)
        bind_fn(
            self.mode,
            lambda combo: [
                (
                    combo.setItemText(index, tr(f"vm.mode.{combo.itemData(index)}")),
                    combo.setItemData(
                        index,
                        tr(f"vm.mode.{combo.itemData(index)}.tip"),
                        Qt.ItemDataRole.ToolTipRole,
                    ),
                )
                for index in range(combo.count())
            ],
            tag="items",
        )
        bind_fn(self.mode, lambda combo: combo.setAccessibleName(tr("vm.mode")), tag="accessible")
        self.mode.currentIndexChanged.connect(lambda _=0: self.refresh_actions())
        mode_row = QHBoxLayout()
        mode_row.addWidget(label("vm.mode", name="fieldLabel"))
        mode_row.addWidget(self.mode, 1)
        lab.body.addLayout(mode_row)
        lab_buttons = QHBoxLayout()
        self.plan_button = button("vm.plan", tip="vm.plan.tip", name="planVM")
        self.plan_button.clicked.connect(lambda: self.start("plan"))
        self.run_button = primary_button("vm.run", tip="vm.run.tip", name="runVM")
        self.cancel_button = button("vm.stop", tip="vm.cancel.tip", name="cancelVM")
        self.recover_button = button("vm.recover", "quiet", tip="vm.recover.tip", name="recoverVM")
        self.run_button.clicked.connect(lambda: self.start("run"))
        self.cancel_button.clicked.connect(self._request_cancel)
        self.recover_button.clicked.connect(self.recover)
        lab_buttons.addWidget(self.run_button)
        lab_buttons.addWidget(self.cancel_button)
        lab_buttons.addStretch(1)
        lab.body.addLayout(lab_buttons)
        tools = QHBoxLayout()
        tools.addWidget(self.plan_button)
        tools.addWidget(self.recover_button)
        tools.addStretch(1)
        lab.body.addLayout(tools)
        self.job_detail = label(name="muted", wrap=True)
        self.job_detail.setObjectName("vmJobDetail")
        lab.add(self.job_detail)
        lab.body.addStretch(1)
        top.addWidget(lab, 3)

        column.addLayout(top)

        results = Card("vm.results", hint="vm.results.hint", name="vmResults")
        self.display_button = button("vm.display", "quiet", tip="vm.display.tip")
        self.display_button.clicked.connect(lambda: self._open_display(screen=True))
        results.add_action(self.display_button)
        self.history_button = button("page.analytics.title", "quiet")
        self.history_button.clicked.connect(self._open_history)
        results.add_action(self.history_button)
        self.export_job = button("reports.save_json", "quiet")
        self.export_job.setEnabled(False)
        self.export_job.clicked.connect(self._save_job)
        results.add_action(self.export_job)
        self.recreate = button("vm.recreate", "quiet", tip="vm.recreate.tip")
        self.recreate.clicked.connect(self._load_inputs)
        results.add_action(self.recreate)
        self.summary = label(name="muted", wrap=True)
        self.summary.setObjectName("vmSummary")
        results.add(self.summary)
        split = QSplitter()
        split.setChildrenCollapsible(False)
        self.guests = make_table(
            (
                "column.node",
                "vm.column.probe",
                "vm.column.cpu",
                "vm.column.rss",
                "vm.column.overlay",
                "vm.column.rx",
                "vm.column.tx",
            ),
            stretch=None,
            mono=(0,),
            name="vmGuests",
        )
        self.jobs = make_table(
            (
                "vm.column.job",
                "column.action",
                "vm.column.mode",
                "column.status",
                "column.started",
                "vm.column.elapsed",
            ),
            stretch=None,
            mono=(0,),
            name="vmJobs",
        )
        self.guests_state = StateView(self.guests)
        self.jobs.itemSelectionChanged.connect(self._select_job)
        self.jobs_state = StateView(self.jobs)
        split.addWidget(self.guests_state)
        split.addWidget(self.jobs_state)
        split.setSizes([620, 520])
        results.add(split, 1)
        column.addWidget(results, 1)

        self.view = StateView(content)
        self.root.addWidget(self.view, 1)
        self.session.connection_changed.connect(self._connection_changed)
        self.session.resources_changed.connect(self.retranslate)
        self.retranslate()
        self.refresh_actions()

    # -- состояние ----------------------------------------------------------------------------

    def _section(self, name: str) -> dict[str, object]:
        value = (self.snapshot or {}).get(name)
        return value if isinstance(value, dict) else {}

    @property
    def advertised(self) -> bool:
        return not self.session.l0_only and bool(self.session.capabilities.get("vm"))

    @property
    def usable(self) -> bool:
        """Дополнение есть и сервер не работает от root: задания принимаются."""
        status = self._section("status")
        return bool(status.get("available")) and not status.get("as_root")

    def _mode_ready(self, mode: object) -> bool:
        status = self._section("readiness")
        modes = status.get("modes")
        return bool(status.get("ready") and isinstance(modes, dict) and modes.get(str(mode)))

    def _image_present(self) -> bool:
        image = self._section("status").get("image")
        return isinstance(image, dict) and bool(image.get("present"))

    def _running_job(self) -> str | None:
        running = self._section("status").get("running")
        return str(running) if running else None

    def local_directory(self):
        manager = getattr(self.window(), "local_backend", None)
        if (manager and self.session.connection_kind == "lab" and self.session.connected
                and manager.running and manager.lab):
            return manager.data_directory / "var" / "vm"
        return None

    def open_library(self):
        directory = self.local_directory()
        if directory:
            self.library.open_library(directory / "library")

    def _connection_changed(self) -> None:
        if not self.session.connected:
            self.library.shutdown()
            self.watch.stop()
            self.current_job = {}
            self.viewer.close()
            self.saved_inputs = None
            self.draft = None
            self._topologies()
            self.snapshot = None
            self.job_id = None
            self.job_badge.set_status("")
            self.job_line = Msg("vm.job.idle")
        self.retranslate()
        self.refresh_actions()

    # -- отображение --------------------------------------------------------------------------

    def _topologies(self) -> None:
        selected = self.lab_topology.currentData()
        self.lab_topology.clear()
        self.lab_topology.addItem(tr("vm.demo"), None)
        for item in self.session.backend_topologies:
            resources = item.get("resources")
            if isinstance(resources, dict) and resources.get("l2_virtual_machines"):
                name = str(item["topology_id"])
                self.lab_topology.addItem(name, name)
        if self.saved_inputs:
            self.lab_topology.addItem(
                tr("vm.saved_inputs", job=self.saved_inputs["job_id"]), "@record"
            )
        if self.draft:
            self.lab_topology.addItem(tr("vm.draft", name=self.draft["id"]), "@draft")
        if selected is not None:
            self.lab_topology.setCurrentIndex(self.lab_topology.findData(selected))
        self.refresh_actions()

    def retranslate(self) -> None:
        self.viewer.setWindowTitle(tr("vm.live"))
        self.viewer.lab.retranslate()
        self.viewer.tabs.setTabText(0, tr("vm.live"))
        self.viewer.tabs.setTabText(1, tr("page.console.title"))
        self.viewer.tabs.setTabText(2, tr("vm.display"))
        self.lab_topology.setAccessibleName(tr("column.topology"))
        if not self.lab_topology.count():
            self._topologies()
            self.lab_topology.currentIndexChanged.connect(self.refresh_actions)
        self.lab_topology.setItemText(0, tr("vm.demo"))
        if self.draft:
            self.lab_topology.setItemText(
                self.lab_topology.findData("@draft"), tr("vm.draft", name=self.draft["id"])
            )
        if self.saved_inputs:
            self.lab_topology.setItemText(
                self.lab_topology.findData("@record"),
                tr("vm.saved_inputs", job=self.saved_inputs["job_id"]),
            )
        self.job_detail.setText(str(self.job_line))
        if not self.session.connected:
            self.view.show_empty(Msg("common.offline"), Msg("common.offline_hint"))
            return
        if not self.advertised:
            self.view.show_empty(Msg("vm.unavailable"), Msg("vm.unavailable_hint"))
            return
        if self.snapshot is None:
            self.view.show_loading(Msg("vm.loading"))
            return
        self.view.show_content()
        self._render_host()
        self._render_image()
        self._render_modes()
        self._render_results()

    def _render_host(self) -> None:
        readiness = self._section("readiness")
        self.host_badge.set_status("ok" if readiness.get("ready") else "failed")
        lines: list[object] = [
            Msg(
                f"vm.host.mode.{mode}",
                state=Msg("vm.state.available" if self._mode_ready(mode) else "vm.state.missing"),
            )
            for mode in MODES
        ]
        missing = [
            backend_message(code, None, str(code))
            for code in readiness.get("missing") or []
            if isinstance(code, str)
        ]
        if missing:
            lines.append(Msg("vm.host.missing", items=Joined(missing)))
        if readiness.get("version"):
            lines.append(Msg("vm.host.version", version=str(readiness["version"])))
        self.host_detail.setText("\n".join(str(line) for line in lines))

    def _render_image(self) -> None:
        image = self._section("status").get("image")
        image = image if isinstance(image, dict) else {}
        message = (
            Msg("vm.image.present", size=size(image.get("size_bytes")))
            if image.get("present")
            else Msg("vm.image.absent")
        )
        self.image_detail.setText(str(message))

    def _render_modes(self) -> None:
        """Режим через sudo выбирается, только если готовность хоста его подтвердила."""
        model = self.mode.model()
        for index in range(self.mode.count()):
            item = model.item(index)  # type: ignore[attr-defined]
            if item is not None:
                item.setEnabled(self._mode_ready(self.mode.itemData(index)) or index == 0)
        item = model.item(self.mode.currentIndex())  # type: ignore[attr-defined]
        if item is not None and not item.isEnabled():
            self.mode.setCurrentIndex(0)

    def _selected_record(self) -> dict | None:
        rows = self.jobs.selectionModel().selectedRows()
        if not rows or not self.snapshot:
            return None
        job_id = rows[0].data(Qt.ItemDataRole.UserRole)
        return next((job for job in self.snapshot.get("jobs", [])
                     if isinstance(job, dict) and job.get("job_id") == job_id), None)

    def _select_job(self) -> None:
        record = self._selected_record()
        self.export_job.setEnabled(bool(record and record.get("state") in TERMINAL))
        self.refresh_actions()
        if record and record.get("action") == "run":
            self._render_guests(record)

    def _open_history(self):
        record = self._selected_record()
        if record:
            self.context.navigate("analytics", job_history(record))

    def _load_inputs(self) -> None:
        record = self._selected_record()
        if not record:
            return
        job_id = record["job_id"]
        client = self.session.client()

        def loaded(data: object) -> None:
            if not isinstance(data, dict) or not self.session.connected or self.context.busy:
                return
            self.saved_inputs = {"job_id": job_id, "request": data}
            self._topologies()
            self.lab_topology.setCurrentIndex(self.lab_topology.findData("@record"))
            self.memory.setValue(data["memory_mb"])
            self.cores.setValue(data["vcpus"])
            self.disk.setValue(data["disk_mb"] or self.disk.minimum())
            self.hold.setValue(data["hold_seconds"])
            self.checkpoint.setChecked(data["checkpoint"])
            # Never elevate to a privileged network mode as a side effect of loading.
            self.job_line = Msg("vm.inputs_loaded", mode=Msg(f"vm.mode.short.{data['mode']}"))
            self.job_detail.setText(str(self.job_line))

        self.context.run(
            Msg("vm.recreate"), lambda *_: client.vm_inputs(job_id),
            on_success=loaded, banner=self.banner,
        )

    def _save_job(self) -> None:
        record = self._selected_record()
        if not record or record.get("state") not in TERMINAL:
            return
        filename = f"vm-{record['job_id']}.json"
        path = self.context.ask_save(self, "reports.save_json", filename, "json")
        if path:
            export = {k: v for k, v in record.items() if k != "stderr_tail"}
            write_document(self, path, json.dumps(export, indent=2, ensure_ascii=False), "report")

    def _render_results(self) -> None:
        jobs = [job for job in self.snapshot.get("jobs") or [] if isinstance(job, dict)]  # type: ignore[union-attr]
        rows = [
            (
                job.get("job_id"),
                tr(f"vm.action.{job.get('action')}"),
                tr(f"vm.mode.short.{job.get('mode')}"),
                job.get("state"),
                format_datetime(job.get("started_at")),
                format_duration(job.get("elapsed_seconds")),
            )
            for job in jobs
        ]
        fill_table(self.jobs, rows, colors={3: "status"}, data=[row[0] for row in rows])
        if rows:
            self.jobs_state.show_content()
        else:
            self.jobs_state.show_empty(Msg("vm.no_jobs"), Msg("vm.no_jobs_hint"))
        selected = self._selected_record()
        self.export_job.setEnabled(bool(selected and selected.get("state") in TERMINAL))
        last = selected if selected and selected.get("action") == "run" else next(
            (job for job in jobs if job.get("action") == "run" and job.get("state") == "succeeded"),
            None,
        )
        self._render_guests(last)

    def _render_guests(self, last: dict | None) -> None:
        guests = _guest_rows(last)
        fill_table(self.guests, guests, colors={1: "status"})
        if guests and last is not None:
            self.guests_state.show_content()
            result = last["result"]
            sample = result.get("sample") if isinstance(result, dict) else None  # type: ignore[index]
            sample = sample if isinstance(sample, dict) else {}
            self.summary.setText(
                str(
                    Msg(
                        "vm.summary",
                        job=Msg.raw(str(last.get("job_id"))),
                        ready=duration(result.get("ready_seconds")),  # type: ignore[union-attr]
                        uptime=duration(sample.get("uptime_seconds")),
                        memory=mebibytes(sample.get("guest_memory_mb_each")),
                    )
                )
            )
        else:
            self.guests_state.show_empty(Msg("vm.no_run"), Msg("vm.no_run_hint"))
            self.summary.setText(str(Msg("vm.summary.none")))

    # -- обновление и задания -----------------------------------------------------------------

    def refresh(self) -> None:
        if not self.session.connected or not self.advertised:
            return
        client = self.session.client()

        def work(token: CancelToken, report) -> dict[str, object]:  # noqa: ANN001
            return {
                "status": client.vm_status(),
                "readiness": client.vm_readiness(),
                "jobs": client.vm_jobs(),
            }

        self.context.run(
            Msg("operation.vm_refresh"),
            work,
            on_success=self._adopt,
            on_failure=lambda error: self.retranslate(),
            banner=self.banner,
            quiet=True,
        )

    def _adopt(self, snapshot: object) -> None:
        assert isinstance(snapshot, dict)
        self.snapshot = snapshot
        running = self._running_job()
        if running and self.job_id is None and self.context.operation_kind != "vm":
            self.job_id = running
            self.watch.start()
            self._watch_job()
        self.retranslate()
        self.refresh_actions()

    def _save_counters(self):
        report = self.viewer.lab.counter_report()
        path = self.context.ask_save(self.viewer, "reports.save_json", "tap.json", "json")
        if path:
            write_document(self, path, json.dumps(report, indent=2), "report")

    def live_link(self, page: Page, key: str) -> None:
        link = button(key)
        link.clicked.connect(lambda: self._open_display(
            console=page.key == "console", panel=2 if page.key == "scenarios" else 0
        ))
        link.hide()
        page.header_actions.addWidget(link)
        self.links.append(link)

    def _watch_job(self) -> None:
        job_id = self.job_id
        if self.watching or not job_id or not self.session.connected:
            return
        self.watching = True
        client = self.session.client()

        def finish(job):
            self.watching = False
            if self.job_id != job_id or not isinstance(job, dict):
                return
            if job["state"] in TERMINAL:
                self._finished(job)
            else:
                self._progress(ProgressUpdate(0, 0, "", payload=job))

        self.context.run(Msg("vm.live"), lambda *_: client.vm_job(job_id),
                         on_success=finish, on_failure=finish, quiet=True)

    def _power_off(self) -> None:
        job_id = self.job_id
        name = self.viewer.nodes.currentText()
        if not job_id or not name or not confirm(
            self.viewer, "vm.off", Msg("vm.off.ask", node=Msg.raw(name)), "vm.off"
        ) or job_id != self.job_id:
            return
        client = self.session.client()
        self.viewer.off.setEnabled(False)
        self.context.run(
            Msg("vm.off"), lambda *_: client.power_off_guest(job_id, name),
            on_success=lambda _: None, banner=self.banner,
        )

    def show_canvas_guest(self, job_id: str, node: str) -> None:
        if self.job_id != job_id or node not in self.current_job["live"]["sample"]["nodes"]:
            return
        self.viewer.update_job(self.current_job)
        self.viewer.update_views({"guests": self.viewer.views})
        self.viewer.nodes.setCurrentText(node)
        self._open_display()

    def stop_canvas_job(self, job_id: str) -> None:
        if self.job_id == job_id and self.cancel_button.isEnabled():
            self._request_cancel()

    def _open_display(self, *, console: bool = True, panel: int = 0, screen: bool = False) -> None:
        tab = 2 if screen or not self.viewer.directory else 1
        self.viewer.tabs.setCurrentIndex(tab if console else 0)
        self.viewer.lab.tabs.setCurrentIndex(panel)
        self.viewer.update_job(self.current_job)
        self.viewer.update_views({"guests": self.viewer.views})
        self.viewer.show()
        self.viewer.lab.fit()
        self.viewer.raise_()
        self.viewer.timer.start()
        self._display()

    def _display(self) -> None:
        job_id = self.job_id
        if (not job_id or self.display_pending or not self.viewer.isVisible()
                or self.viewer.tabs.currentIndex() != 2):
            return
        client = self.session.client()
        self.display_pending = True

        def finish(data: object) -> None:
            self.display_pending = False
            if job_id == self.job_id and self.viewer.isVisible():
                self.viewer.update_views(data if isinstance(data, dict) else {})

        handle = self.context.run(
            Msg("vm.display"), lambda *_: client.vm_display(job_id),
            on_success=finish, on_failure=finish, quiet=True,
        )
        if handle is None:
            self.display_pending = False

    def start(self, action: str) -> None:
        if action == "run" and self.library.active:
            return
        if action == "run":
            self.library.close()
        request: dict[str, object] = {"action": action, "mode": str(self.mode.currentData())}
        client = self.session.client()
        selected = self.lab_topology.currentData() if action in {"plan", "run"} else None
        if selected == "@draft":
            if not self.draft:
                return
            request["topology"] = self.draft
            selected = None
        if selected == "@record":
            if not self.saved_inputs:
                return
            inputs = self.saved_inputs["request"]
            request.update(topology=inputs["topology"], vm_nodes=inputs["vm_nodes"])
            selected = None
        if action == "run":
            request["hold_seconds"] = self.hold.value()
        if action in {"plan", "run"}:
            request.update(memory_mb=self.memory.value(), vcpus=self.cores.value(),
                           checkpoint=self.checkpoint.isChecked())
            if self.disk.value() > self.disk.minimum():
                request["disk_mb"] = self.disk.value()

        def work(token: CancelToken, report) -> dict[str, object]:  # noqa: ANN001
            if selected:
                topology = client.topology(selected)["topology"]
                if not any(n.get("class") == "l2" for n in topology["nodes"]):
                    raise ApiClientError(
                        "vm.mixed_unsupported", message_code="vm.mixed_unsupported"
                    )
                request["topology"] = topology
                token.raise_if_cancelled()
            job = client.start_vm_job(request)
            job_id = str(job["job_id"])
            report(ProgressUpdate(0, 0, Msg("vm.progress.starting"), payload=job))
            failures = 0
            while str(job.get("state")) not in TERMINAL:
                try:
                    token.sleep(POLL_SECONDS)
                except Cancelled:
                    # Отмена пришла до первого ответа с номером задания: останавливаем его здесь.
                    with contextlib.suppress(ApiClientError):
                        client.cancel_vm_job(job_id)
                    raise
                try:
                    job = client.vm_job(job_id)
                    failures = 0
                except ApiClientError as error:
                    failures += 1
                    if error.status is not None or failures >= LOST_POLLS:
                        raise
                    continue
                remaining = (job.get("live") or {}).get("remaining")
                total = int(job.get("hold_seconds") or 0) if remaining is not None else 0
                phase = None
                if total:
                    phase = Msg("vm.active" if remaining else "vm.cleaning")
                report(
                    ProgressUpdate(
                        total - remaining if total else 0,
                        total,
                        "" if total else Msg(f"vm.action.{action}"),
                        float(job.get("elapsed_seconds") or 0),  # type: ignore[arg-type]
                        remaining,
                        job,
                        phase,
                    )
                )
            return job

        self.job_badge.set_status("running")
        handle = self.context.run(
            Msg("operation.vm", action=Msg(f"vm.action.{action}")),
            work,
            on_success=self._finished,
            on_failure=self._failed,
            on_progress=self._progress,
            banner=self.banner,
            operation=True,
            on_cancel=self._request_cancel,
            kind="vm",
        )
        if handle is None:
            self.job_badge.set_status("")
        self.refresh_actions()

    def _failed(self, error: BaseException) -> None:
        self.watch.stop()
        self.current_job = {}
        self.viewer.close()
        self.job_id = None
        self.job_badge.set_status("cancelled" if isinstance(error, Cancelled) else "error")
        self.job_changed.emit()
        self.refresh()

    def _progress(self, update: ProgressUpdate) -> None:
        job = update.payload if isinstance(update.payload, dict) else {}
        self.job_id = str(job.get("job_id") or self.job_id or "")
        first_sample = bool(job.get("live") and not self.current_job.get("live"))
        self.current_job = job
        if self.job_badge.status != "cancelling":
            self.job_badge.set_status("running")
        if first_sample and self.isVisible() and not self.viewer.isVisible():
            self._open_display(console=False)
        if self.viewer.isVisible():
            self.viewer.update_job(job)
            self.viewer.update_views({"guests": self.viewer.views})
        self.refresh_actions()
        remaining = (job.get("live") or {}).get("remaining")
        action = Msg(f"vm.action.{job.get('action')}")
        if remaining is not None:
            action = Msg("vm.remaining", seconds=remaining) if remaining else Msg("vm.cleaning")
            if self.context.operation_kind == "vm":
                self.context.operation_name = Msg("vm.active" if remaining else "vm.cleaning")
        self.job_line = Msg(
            "vm.job.progress",
            job=Msg.raw(self.job_id),
            state=status_msg(job.get("state")),
            action=action,
            elapsed=duration(job.get("elapsed_seconds")),
        )
        self.job_detail.setText(str(self.job_line))
        self.job_changed.emit()

    def _request_cancel(self) -> None:
        job_id = self.job_id
        if not job_id:
            if self.context.operation is not None and self.context.operation_kind == "vm":
                self.context.operation.cancel()
            return
        client = self.session.client()
        self.job_badge.set_status("cancelling")
        self.job_changed.emit()
        self.refresh_actions()
        self.context.run(
            Msg("operation.vm_cancel", job=Msg.raw(job_id)),
            lambda token, report: client.cancel_vm_job(job_id),
            on_success=lambda result: None,
            on_failure=lambda _: self._cancel_failed(job_id),
            banner=self.banner,
        )

    def _cancel_failed(self, job_id: str) -> None:
        if self.job_id == job_id:
            self.job_badge.set_status("running")
            self.job_changed.emit()
            self.refresh_actions()

    def _finished(self, job: object) -> None:
        assert isinstance(job, dict)
        self.watch.stop()
        self.current_job = {}
        self.viewer.close()
        self.display_button.setEnabled(False)
        state = str(job.get("state"))
        self.job_id = None
        self.refresh_actions()
        self.job_badge.set_status(state)
        self.job_changed.emit()
        parts: list[object] = [
            Msg("vm.job.finished", job=Msg.raw(str(job.get("job_id"))), state=status_msg(state))
        ]
        result = job.get("result")
        if (
            job.get("action") == "plan" and state == "succeeded" and isinstance(result, dict)
            and result.get("planning_only") is True
        ):
            parts.append(
                Msg(
                    "vm.plan.summary",
                    topology=Msg.raw(str(result["topology_id"])),
                    l0=len(result["l0_nodes"]),
                    l1=len(result["namespace_nodes"]),
                    l2=len(result["vm_nodes"]),
                    cpu=result["guest_vcpus"],
                    memory=mebibytes(result["estimated_memory_mb"]),
                )
            )
        if isinstance(result, dict) and isinstance(result.get("checkpoint"), dict):
            parts.append(Msg(
                "vm.restored", elapsed=duration(result["checkpoint"].get("restore_seconds"))
            ))
            evidence = result["checkpoint"].get("guest_state", {})
            if evidence:
                parts.append(Msg(
                    "vm.witness", verified=sum(
                        row.get("status") == "verified" for row in evidence.values()
                    ), total=len(evidence),
                ))
        if job.get("message_code") or job.get("message"):
            parts.append(
                backend_message(
                    job.get("message_code"),
                    job.get("message_params"),
                    str(job.get("message") or ""),
                )
            )
        self.job_line = Joined(parts)
        self.job_detail.setText(str(self.job_line))
        self.session.log(
            Msg("log.vm_finished", job=Msg.raw(str(job.get("job_id"))), state=status_msg(state))
        )
        self.context.notify(
            Msg("notify.vm", job=Msg.raw(str(job.get("job_id"))), state=status_msg(state)),
            "success" if state == "succeeded" else "warning",
        )
        self.refresh()

    def recover(self) -> None:
        client = self.session.client()
        self.context.run(
            Msg("operation.vm_recover"),
            lambda token, report: client.recover_vm(),
            on_success=self._recovered,
            banner=self.banner,
        )

    def _recovered(self, result: object) -> None:
        values = result if isinstance(result, dict) else {}
        self.session.log(
            Msg(
                "log.vm_recovered",
                directories=values.get("directories", 0),
                recovered=values.get("recovered", 0),
                failed=values.get("failed", 0),
            )
        )
        self.context.notify(Msg("notify.vm_recovered"), "success")
        self.refresh()

    # -- доступность действий -----------------------------------------------------------------

    def refresh_actions(self) -> None:
        connected = self.session.connected and self.advertised
        idle = connected and not self.context.busy and not self.job_id and not self._running_job()
        self.viewer.directory = self.local_directory()
        self.library_button.setVisible(self.viewer.directory is not None)
        self.library_button.setEnabled(idle or self.library.active)
        running = self.context.busy and self.context.operation_kind == "vm"
        usable = self.usable
        present = self._image_present()
        self.refresh_button.setEnabled(connected)
        record = self._selected_record()
        self.history_button.setEnabled(bool(
            connected and record and record.get("action") == "run"
            and ((record.get("result") or {}).get("sample") or {}).get("sampled_at")
        ))
        self.recreate.setEnabled(bool(idle and record and record.get("action") == "run"
                                      and record.get("state") == "succeeded"
                                      and (record.get("result") or {}).get("configuration")))
        self.lab_topology.setEnabled(idle)
        for field in (self.memory, self.cores, self.disk, self.checkpoint, self.hold):
            field.setEnabled(idle)
        visible = bool(connected and self.job_id and self.current_job.get("action") == "run"
                       and self.current_job.get("hold_seconds", self.hold.value()))
        self.display_button.setEnabled(visible)
        for link in self.links:
            link.setVisible(visible)
        self.plan_button.setEnabled(idle and usable and self.lab_topology.currentIndex() >= 0)
        self.run_button.setEnabled(
            idle and not self.library.active and usable and present
            and self._mode_ready(self.mode.currentData())
            and self.lab_topology.currentIndex() >= 0
        )
        self.recover_button.setEnabled(idle and bool(self._section("status").get("available")))
        can_stop = bool(connected and (running or self.job_id)
                        and self.job_badge.status != "cancelling")
        self.cancel_button.setEnabled(can_stop)
        self.viewer.stop_lab.setEnabled(can_stop)

    def activated(self, argument: object = None) -> None:
        if self.session.connected and self.advertised:
            if isinstance(argument, dict) and isinstance(argument.get("draft"), dict):
                self.draft = argument["draft"]
                self._topologies()
                self.lab_topology.setCurrentIndex(self.lab_topology.findData("@draft"))
                self.job_line = Msg("vm.review_draft")
                self.job_detail.setText(str(self.job_line))
            self.refresh()
