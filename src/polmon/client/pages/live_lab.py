"""Схема стенда, измеренные счётчики и отдельная пошаговая модель доставки."""

from datetime import datetime

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPen
from PySide6.QtWidgets import (
    QComboBox,
    QGraphicsScene,
    QHBoxLayout,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from polmon.client.i18n import tr
from polmon.client.studio import DeviceItem, LinkItem, TopologyView
from polmon.client.widgets import accessible, button, fill_table, label, make_table


class LiveLab(QWidget):
    selected = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        layout = QVBoxLayout(self)
        self.scene = QGraphicsScene(self)
        self.graph = TopologyView()
        self.graph.setScene(self.scene)
        self.scene.selectionChanged.connect(self._select)
        self.devices = {}
        self.states = {}
        self.segments = {}
        self.links = {}
        self.topology = None
        self.last = {}
        self.events = []
        self.intervals = []
        self.sample_times = {}
        self.path = []
        self.marker = None
        self.timer = QTimer(self)
        self.timer.setInterval(650)
        self.timer.timeout.connect(self.step)
        layout.addWidget(self.graph, 3)
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs, 2)
        measured = QWidget()
        panel = QVBoxLayout(measured)
        panel.addWidget(label("vm.live.counters", wrap=True))
        self.ports = make_table(
            ("column.node_interface", "column.network", "vm.column.rx", "vm.column.tx"),
            stretch=0, name="liveGuestPorts",
        )
        panel.addWidget(self.ports)
        self.save_counters = button("reports.save_json")
        self.save_counters.setEnabled(False)
        panel.addWidget(self.save_counters)
        self.tabs.addTab(measured, tr("vm.live.packets"))
        self.history = make_table(
            ("column.time", "column.node_interface", "vm.column.rx", "vm.column.tx"),
            stretch=1, name="livePacketChanges",
        )
        self.tabs.addTab(self.history, tr("vm.changes"))
        simulation = QWidget()
        panel = QVBoxLayout(simulation)
        panel.addWidget(label("vm.model.hint", wrap=True))
        controls = QHBoxLayout()
        panel.addLayout(controls)
        self.source = QComboBox()
        self.target = QComboBox()
        for box, key in ((self.source, "scenarios.step.source"),
                         (self.target, "scenarios.step.target")):
            accessible(box, key)
            controls.addWidget(label(key))
            controls.addWidget(box, 1)
            box.currentIndexChanged.connect(self.reset)
        self.scenario = QComboBox()
        self.scenario.addItems([tr("vm.model.one"), tr("vm.model.reply")])
        self.scenario.currentIndexChanged.connect(self.reset)
        controls.addWidget(self.scenario)
        self.next = button("vm.model.step")
        self.play = button("vm.model.play")
        self.next.clicked.connect(self.step)
        self.play.clicked.connect(self.play_path)
        controls.addWidget(self.next)
        controls.addWidget(self.play)
        self.trace = label(wrap=True)
        self.trace.setTextFormat(Qt.TextFormat.PlainText)
        panel.addWidget(self.trace)
        panel.addStretch()
        self.tabs.addTab(simulation, tr("vm.model"))
        self.tabs.currentChanged.connect(self.reset)

    def _select(self) -> None:
        for item in self.scene.selectedItems():
            if isinstance(item, DeviceItem) and item.key[0] == "node":
                self.selected.emit(item.key[1])

    def reset(self) -> None:
        self.timer.stop()
        self.path = []
        self.trace.clear()
        if self.marker is not None:
            self.scene.removeItem(self.marker)
            self.marker = None

    def play_path(self) -> None:
        self.reset()
        self.step()
        if self.path:
            self.timer.start()

    def retranslate(self) -> None:
        self.tabs.setTabText(0, tr("vm.live.packets"))
        self.tabs.setTabText(1, tr("vm.changes"))
        self.tabs.setTabText(2, tr("vm.model"))
        self.scenario.setItemText(0, tr("vm.model.one"))
        self.scenario.setItemText(1, tr("vm.model.reply"))

    def step(self) -> None:
        if not self.path:
            self.reset()
            a, b = self.source.currentText(), self.target.currentText()
            net = next((n for n, members in self.segments.items()
                        if a != b and a in members and b in members), None)
            if not net:
                self.trace.setText(tr("vm.model.unreachable"))
                return
            self.path = [self.devices[a], self.hubs[net], self.devices[b]]
            if self.scenario.currentIndex():
                self.path.extend([self.hubs[net], self.devices[a]])
            self.marker = self.scene.addEllipse(-7, -7, 14, 14, QPen(QColor("#ffffff")),
                                                QColor("#ffba42"))
            self.marker.setZValue(5)
        item = self.path.pop(0)
        self.marker.setPos(item.pos().x() - 69, item.pos().y() - 27)
        self.trace.setText(" → ".join(filter(None, (self.trace.text(), item.key[1]))))
        if not self.path:
            self.timer.stop()

    def build(self, topology: dict) -> None:
        self.reset()
        self.scene.clear()
        self.topology = topology
        self.devices.clear()
        self.states.clear()
        self.links.clear()
        self.hubs = {}
        self.segments = {}
        self.last.clear()
        self.events.clear()
        self.intervals.clear()
        self.sample_times.clear()
        self.save_counters.setEnabled(False)
        fill_table(self.history, [])
        for i, node in enumerate(topology.get("nodes", [])):
            name = node["id"]
            ports = node["interfaces"]
            pos = node.get("layout") or {"x": i % 4 * 210, "y": i // 4 * 100}
            addr = ports[0]["ipv4"] if ports else "—"
            item = DeviceItem(("node", name), node.get("name") or name,
                              f'{node["class"].upper()} · {addr}', lambda: None)
            item.setPos(pos["x"], pos["y"])
            self.scene.addItem(item)
            self.devices[name] = item
            self.states[name] = self.scene.addSimpleText("")
        bottom = max((item.y() for item in self.devices.values()), default=0) + 115
        for i, network in enumerate(topology.get("networks", [])):
            net = network["id"]
            self.segments[net] = []
            pos = network.get("layout") or {"x": 100 + 210 * i, "y": bottom}
            hub = DeviceItem(("network", net), net, network["ipv4_subnet"], lambda: None)
            hub.setPos(pos["x"], pos["y"])
            self.scene.addItem(hub)
            self.hubs[net] = hub
        for node in topology.get("nodes", []):
            name = node["id"]
            for port in node["interfaces"]:
                net = port["network"]
                self.segments[net].append(name)
                edge = LinkItem((net, name), self.devices[name], self.hubs[net])
                self.scene.addItem(edge)
                self.links[name, port["id"]] = edge
        for combo in (self.source, self.target):
            combo.clear()
            combo.addItems(list(self.devices))
        if len(self.devices) > 1:
            self.target.setCurrentIndex(1)
        QTimer.singleShot(0, self, self.fit)

    def fit(self) -> None:
        if self.devices:
            bounds = self.scene.itemsBoundingRect().adjusted(-30, -30, 30, 30)
            self.graph.fitInView(bounds, Qt.AspectRatioMode.KeepAspectRatio)
            scale = self.graph.transform().m11()
            if scale > 1.4:
                self.graph.scale(1.4 / scale, 1.4 / scale)

    def update_sample(self, live: dict) -> None:
        topology = live.get("topology", {})
        if topology != self.topology:
            self.build(topology)
        sample = live.get("sample", {})
        guests = sample.get("nodes", {})
        rows = []
        present = set()
        for node in topology.get("nodes", []):
            name = node["id"]
            if name not in guests:
                continue
            off = name in live.get("stopped", [])
            color = "#a3acbe" if off else "#41dbad"
            item = self.devices[name]
            item.setPen(QPen(QColor(color), 3))
            item.setToolTip(f'{name} · {tr("status.stopped" if off else "status.running")}')
            state = self.states[name]
            state.setParentItem(item)
            state.setPos(-75, -49)
            state.setBrush(QColor(color))
            state.setText(tr("status.stopped" if off else "status.running"))
            for port in node["interfaces"]:
                key = (name, port["id"])
                stats = guests[name]["interfaces"].get(port["id"]) or {}
                # Передача через TAP хоста соответствует приёму в госте.
                totals = stats.get("tx_packets"), stats.get("rx_packets")
                title = f"{name} / {port['id']} · {port['ipv4']}"
                rows.append((title, port["network"], *totals))
                if None in totals:
                    self.links[key].setPen(QPen(QColor(color), 2))
                    continue
                present.add(key)
                old = self.last.get(key, totals)
                delta = tuple(a - b for a, b in zip(totals, old, strict=True))
                active = min(delta) >= 0 and any(delta)
                now = sample.get("sampled_at")
                if now is None:
                    present.discard(key)
                    continue
                if key in self.last and any(delta):
                    reset = min(delta) < 0
                    self.intervals.insert(0, {
                        "node": name, "interface": port["id"], "network": port["network"],
                        "start": self.sample_times[key], "end": now, "reset": reset,
                        "rx": None if reset else delta[0], "tx": None if reset else delta[1],
                    })
                self.sample_times[key] = now
                if active:
                    stamp = datetime.fromtimestamp(sample["sampled_at"]).strftime("%H:%M:%S")
                    self.events.insert(0, (stamp, title, *delta))
                self.last[key] = totals
                self.links[key].setPen(QPen(QColor("#ffba42" if active else color),
                                             4 if active else 2))
        del self.events[200:]
        del self.intervals[200:]
        for key in self.last.keys() - present:
            del self.last[key]
            del self.sample_times[key]
            self.links[key].setPen(QPen(QColor("#a3acbe"), 2))
        self.save_counters.setEnabled(bool(self.last or self.intervals))
        fill_table(self.history, self.events)
        fill_table(self.ports, rows)

    def counter_report(self):
        return {
            "model": "tap-intervals-v1", "level": "l2", "origin": "host_tap",
            "perspective": "guest", "individual_packets_available": False,
            "topology": self.topology["id"], "intervals": list(self.intervals),
            "totals": [{"node": key[0], "interface": key[1], "sampled_at": self.sample_times[key],
                        "rx": totals[0], "tx": totals[1]} for key, totals in self.last.items()],
        }
