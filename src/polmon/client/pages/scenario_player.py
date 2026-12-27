"""Воспроизведение модельных событий на копии схемы без подключения к стенду."""

import json
from dataclasses import asdict

from PySide6.QtCore import QAbstractAnimation, QSignalBlocker, Qt, QTimer, QVariantAnimation
from PySide6.QtGui import QColor, QPen
from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QSlider,
    QSpinBox,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from polmon.client.i18n import tr
from polmon.client.pages.live_lab import LiveLab
from polmon.client.widgets import accessible, button, fill_table, label, make_table, primary_button
from polmon.scenarios.replay import MODEL, Replay
from polmon.scenarios.timeline import Experiment, simulate

KINDS = {
    Experiment.AVAILABILITY: "player.availability",
    Experiment.HTTP: "player.http",
    Experiment.THROUGHPUT: "player.throughput",
    Experiment.LOSS: "player.loss",
    Experiment.SLOW_HTTP: "player.slow_http",
    Experiment.DNS: "player.dns",
}
PHASES = {"normal": "player.normal", "impact": "player.impact", "recovery": "player.recovery"}
OUTCOMES = {
    "reply": "player.reply", "timeout": "player.timeout",
    "ok": "player.ok", "refused": "player.refused",
    "limited": "player.limited", "full": "player.full",
    "lost": "player.lost", "slow": "player.slow", "fast": "player.fast",
    "match": "player.match", "mismatch": "player.mismatch",
}
COLORS = {"normal": "#54baff", "impact": "#ff9559", "recovery": "#41dbad"}


class ScenarioPlayer(QWidget):
    def __init__(self):
        super().__init__()
        self.timer = QTimer(self)
        self.timer.setInterval(1000)
        self.timer.timeout.connect(self.advance)
        self.motion = QVariantAnimation(self)
        self.motion.setStartValue(0.0)
        self.motion.setEndValue(1.0)
        self.motion.setDuration(880)
        self.motion.valueChanged.connect(self._move)
        self.dot = None
        self.events = []
        self.index = -1
        self.network = None
        layout = QVBoxLayout(self)
        layout.addWidget(label("player.hint", wrap=True))
        self.origin = label("player.snapshot", wrap=True)
        self.origin.hide()
        layout.addWidget(self.origin)
        setup = QHBoxLayout()
        layout.addLayout(setup)
        self.kind = QComboBox()
        for kind, key in KINDS.items():
            self.kind.addItem(tr(key), kind.value)
        self.source = QComboBox()
        self.target = QComboBox()
        self.segment = QComboBox()
        for box, key in ((self.kind, "player.kind"), (self.source, "scenarios.step.source"),
                         (self.target, "scenarios.step.target"), (self.segment, "column.network")):
            accessible(box, key)
            box.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            setup.addWidget(label(key))
            setup.addWidget(box, 2 if box is self.kind else 1)
        params = QHBoxLayout()
        layout.addLayout(params)
        self.start, self.duration, self.limit = QSpinBox(), QSpinBox(), QSpinBox()
        self.options = {}
        for field, key, value, low, high, kind, param in (
            (self.start, "player.start", 3, 1, 30, None, None),
            (self.duration, "player.duration", 4, 1, 30, None, None),
            (self.limit, "player.limit", 2, 1, 9, Experiment.THROUGHPUT, "limit_mbps"),
            (QSpinBox(), "player.period", 2, 2, 10, Experiment.LOSS, "loss_every"),
            (QSpinBox(), "player.delay", 250, 11, 999, Experiment.SLOW_HTTP, "response_ms"),
            (QSpinBox(), "player.octet", 99, 2, 254, Experiment.DNS, "dns_octet"),
        ):
            field.setRange(low, high)
            field.setValue(value)
            accessible(field, key)
            caption = label(key)
            if kind:
                self.options[kind] = (param, field, caption)
                field.hide()
                caption.hide()
            params.addWidget(caption)
            params.addWidget(field)
            field.valueChanged.connect(self.reset)
        params.addStretch()
        self.load = button("player.load", name="loadSimulation")
        params.addWidget(self.load)
        self.export = button("player.export")
        params.addWidget(self.export)
        self.lab = LiveLab()
        self.lab.layout().setContentsMargins(0, 0, 0, 0)
        self.lab.tabs.hide()
        self.lab.selected.connect(self.target.setCurrentText)
        self.table = make_table(("player.second", "player.phase", "column.result"),
                                stretch=2, sortable=False, name="scenarioTimeline")
        self.table.setColumnWidth(0, 85)
        self.table.setColumnWidth(1, 135)
        self.table.currentCellChanged.connect(self._select)
        split = QSplitter()
        split.addWidget(self.lab)
        split.addWidget(self.table)
        split.setSizes([530, 380])
        split.setChildrenCollapsible(False)
        split.splitterMoved.connect(self.lab.fit)
        layout.addWidget(split, 1)
        self.details = label(wrap=True)
        self.details.setTextFormat(Qt.TextFormat.PlainText)
        self.details.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.details.setMinimumHeight(52)
        layout.addWidget(self.details)
        self.summary = label(name="muted", wrap=True)
        layout.addWidget(self.summary)
        controls = QHBoxLayout()
        layout.addLayout(controls)
        self.rewind = button("player.reset")
        self.play = primary_button("vm.model.play")
        self.pause = button("player.pause")
        self.step = button("vm.model.step")
        self.slider = QSlider(Qt.Orientation.Horizontal)
        accessible(self.slider, "player.second")
        self.position = label()
        for widget in (self.rewind, self.play, self.pause, self.step, self.slider, self.position):
            controls.addWidget(widget)
        self.rewind.clicked.connect(self.reset)
        self.play.clicked.connect(self._play)
        self.pause.clicked.connect(self.stop)
        self.step.clicked.connect(self.advance)
        self.slider.valueChanged.connect(self.seek)
        self.source.currentIndexChanged.connect(self._segments)
        self.target.currentIndexChanged.connect(self._segments)
        self.segment.currentIndexChanged.connect(self.reset)
        self.kind.currentIndexChanged.connect(self.reset)

    def build(self, document):
        self.stop()
        self.origin.hide()
        self.motion.stop()
        self.dot = None
        self.lab.build(document)
        self.dot = self.lab.scene.addEllipse(-6, -6, 12, 12, QPen(QColor("white"), 2),
                                             QColor(COLORS["normal"]))
        self.dot.setZValue(5)
        self.dot.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
        self.dot.hide()
        pair = next((list(dict.fromkeys(members))[:2] for members in self.lab.segments.values()
                     if len(set(members)) >= 2), list(self.lab.devices)[:2])
        for i, box in enumerate((self.source, self.target)):
            with QSignalBlocker(box):
                box.clear()
                box.addItems(list(self.lab.devices))
                if i < len(pair):
                    box.setCurrentText(pair[i])
        self._segments()
        QTimer.singleShot(0, self.lab, self.lab.fit)

    def restore(self, replay: Replay):
        self.build(replay.topology.model_dump(mode="json", by_alias=True, exclude_none=True))
        self.origin.show()
        with (QSignalBlocker(self.source), QSignalBlocker(self.target),
              QSignalBlocker(self.kind), QSignalBlocker(self.start),
              QSignalBlocker(self.duration), QSignalBlocker(self.limit)):
            self.source.setCurrentText(replay.source)
            self.target.setCurrentText(replay.target)
            self.kind.setCurrentIndex(self.kind.findData(replay.scenario.value))
            self.start.setValue(replay.start_s)
            self.duration.setValue(replay.duration_s)
            if replay.scenario in self.options:
                param, field, _ = self.options[replay.scenario]
                with QSignalBlocker(field):
                    field.setValue(getattr(replay, param))
        self._segments()
        self.segment.setCurrentText(replay.network)

    def _segments(self):
        a, b = self.source.currentText(), self.target.currentText()
        with QSignalBlocker(self.segment):
            self.segment.clear()
            self.segment.addItems([net for net, members in self.lab.segments.items()
                                   if a != b and a in members and b in members])
        self.reset()

    def _interfaces(self):
        self.endpoints = {}
        for node in self.lab.topology["nodes"]:
            name = node["id"]
            ports = node["interfaces"]
            port = next((p for p in ports if p["network"] == self.network), None)
            if port:
                self.endpoints[name] = f"{name} · {port['id']} · {port['ipv4']}"
            address = (port or ports[0])["ipv4"] if ports else "—"
            self.lab.devices[name].caption.setText(f"{node['class'].upper()} · {address}")

    def _result(self, event):
        return tr(OUTCOMES[event.outcome], rate=event.delivered_mbps,
                  delay=getattr(event, "response_ms", None),
                  address=getattr(event, "answer_ipv4", None))

    def _parameters(self):
        return {param: field.value() for kind, (param, field, _) in self.options.items()
                if self.kind.currentData() == kind and kind != Experiment.THROUGHPUT}

    def reset(self):
        self.timer.stop()
        self.motion.stop()
        self.index = -1
        self.network = self.segment.currentText()
        self._interfaces()
        kind = Experiment(self.kind.currentData())
        for mode, (_, field, caption) in self.options.items():
            field.setVisible(kind == mode)
            caption.setVisible(kind == mode)
        self.events = simulate(kind, self.start.value(), self.duration.value(),
                               self.limit.value(), **self._parameters()) if self.network else []
        with QSignalBlocker(self.table):
            self.table.clearSelection()
            self.table.setCurrentCell(-1, -1)
            fill_table(self.table, [(e.second, tr(PHASES[e.phase]), self._result(e))
                                    for e in self.events])
            self.table.scrollToTop()
        with QSignalBlocker(self.slider):
            self.slider.setRange(0, len(self.events))
            self.slider.setValue(0)
        self._draw()

    def _select(self, row, *_):
        if row >= 0:
            self.seek(row + 1)

    def seek(self, position):
        self.timer.stop()
        self.motion.stop()
        self.index = position - 1
        self._draw()

    def stop(self):
        self.timer.stop()
        if self.motion.state() == QAbstractAnimation.State.Running:
            self.motion.pause()
        self._controls()

    def _play(self):
        if self.index == len(self.events) - 1:
            self.index = -1
        self.timer.start()
        if self.index < 0:
            self.advance()
        elif self.motion.state() == QAbstractAnimation.State.Paused:
            self.motion.resume()
        self._controls()

    def advance(self):
        self.motion.stop()
        if self.index + 1 < len(self.events):
            self.index += 1
        if self.index + 1 >= len(self.events):
            self.timer.stop()
        self._draw()
        if self.timer.isActive():
            self.motion.start()

    def _move(self, fraction):
        if self.dot is None or self.index < 0:
            return
        # Один маркер обозначает направление обмена, а не число реальных пакетов.
        first = self.lab.devices[self.source.currentText()].pos()
        hub = self.lab.hubs[self.network].pos()
        last = self.lab.devices[self.target.currentText()].pos()
        if not self.events[self.index].reachable or self.events[self.index].outcome == "lost":
            last = hub
        elif self.kind.currentData() != Experiment.THROUGHPUT:
            fraction = 1 - abs(2 * fraction - 1)
        if fraction <= .5:
            start, end, t = first, hub, fraction * 2
        else:
            start, end, t = hub, last, fraction * 2 - 1
        self.dot.setPos(start + (end - start) * t)

    def _controls(self):
        running = self.timer.isActive()
        self.play.setEnabled(bool(self.events) and not running)
        self.pause.setEnabled(running)
        self.step.setEnabled(not running and self.index + 1 < len(self.events))
        self.rewind.setEnabled(self.index >= 0)
        self.export.setEnabled(bool(self.events))
        self.slider.setEnabled(bool(self.events))
        self.position.setText(f"{self.index + 1} / {len(self.events)}")

    def _draw(self):
        self._controls()
        with QSignalBlocker(self.slider), QSignalBlocker(self.table):
            self.slider.setValue(self.index + 1)
            if self.index >= 0:
                self.table.selectRow(self.index)
                self.table.scrollToItem(self.table.item(self.index, 0))
            else:
                self.table.setCurrentCell(-1, -1)
                self.table.clearSelection()
        a, b = self.source.currentText(), self.target.currentText()
        event = self.events[self.index] if self.index >= 0 else None
        color = COLORS[event.phase] if event else COLORS["normal"]
        if self.dot is not None:
            self.dot.setVisible(event is not None)
            self.dot.setBrush(QColor(color))
            self._move(0.0 if self.timer.isActive() else 0.5)
        for name, item in self.lab.devices.items():
            active = bool(self.network) and name in (a, b)
            item.setPen(QPen(QColor(color if active else item.border), 4 if active else 2))
            state = self.lab.states[name]
            state.setParentItem(item)
            state.setPos(-75, -49)
            state.setBrush(QColor(color))
            state.setText(tr(PHASES[event.phase]) if event and name == b else "")
        for (name, _), edge in self.lab.links.items():
            active = edge.key[0] == self.network and name in (a, b)
            pen = QPen(QColor(color if active else "#8ba0ad"), 4 if active else 2)
            if active and name == b and event and (not event.reachable or event.outcome == "lost"):
                pen.setStyle(Qt.PenStyle.DashLine)
            edge.setPen(pen)
        if not self.events:
            self.details.setText(tr("vm.model.unreachable"))
            self.summary.clear()
            return
        path = f"{self.endpoints[a]} → {self.network} → {self.endpoints[b]}"
        if event:
            text = tr("player.inspect", second=event.second, phase=tr(PHASES[event.phase]),
                      result=self._result(event))
        else:
            text = tr("player.ready")
        self.details.setText(f"{path}\n{text}")
        seen = self.events[:self.index + 1]
        if not seen:
            self.summary.setText(tr("player.plan", start=self.start.value(),
                                    end=self.start.value() + self.duration.value()))
        elif self.kind.currentData() == Experiment.THROUGHPUT:
            total = sum(e.delivered_mbps for e in seen)
            self.summary.setText(tr("player.volume", total=total, offered=10 * len(seen)))
        elif self.kind.currentData() == Experiment.SLOW_HTTP:
            self.summary.setText(tr("player.timing", peak=max(e.response_ms for e in seen),
                                    count=sum(e.outcome == "slow" for e in seen)))
        elif self.kind.currentData() == Experiment.DNS:
            self.summary.setText(tr("player.answers", domain=event.domain,
                                    expected=event.expected_ipv4, actual=event.answer_ipv4,
                                    count=sum(e.outcome == "mismatch" for e in seen)))
        elif self.kind.currentData() == Experiment.LOSS:
            lost = sum(e.outcome == "lost" for e in seen)
            self.summary.setText(tr("player.loss_total", lost=lost, count=len(seen),
                                    percent=round(100 * lost / len(seen), 1)))
        else:
            success = sum(e.outcome in ("reply", "ok") for e in seen)
            self.summary.setText(tr("player.success", success=success, count=len(seen),
                                    failed=len(seen) - success))

    def retranslate(self):
        for index, key in enumerate(KINDS.values()):
            self.kind.setItemText(index, tr(key))
        if self.events or self.lab.topology is not None:
            index = self.index
            self.reset()
            self.seek(index + 1)

    def report(self):
        self.stop()
        return json.dumps({
            "model": MODEL, "simulated": True,
            "topology": self.lab.topology, "scenario": self.kind.currentData(),
            "source": self.source.currentText(), "target": self.target.currentText(),
            "network": self.network, "start_s": self.start.value(),
            "duration_s": self.duration.value(),
            "limit_mbps": self.limit.value() if self.kind.currentData() == "throughput" else None,
            **self._parameters(),
            "events": [asdict(event) for event in self.events],
        }, ensure_ascii=False, indent=2)
