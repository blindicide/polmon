"""Сравнение на схеме редактора. Данные гостя и Linux поступают только из файла."""

import json
from datetime import UTC, datetime, timedelta

from PySide6.QtWidgets import QComboBox, QHBoxLayout, QVBoxLayout, QWidget

from polmon.client.i18n import tr
from polmon.client.widgets import accessible, button, fill_table, label, make_table
from polmon.core.errors import PolmonError
from polmon.research.observations import LEVELS, Exchange, read_exchange

KINDS = {"arp_request": "echo.arp_request", "arp_reply": "echo.arp_reply",
         "echo_request": "echo.request", "echo_reply": "echo.reply"}
STATUS = {"match": "echo.match", "different": "echo.different", "missing": "echo.missing"}
ORIGINS = {"synthetic": "echo.synthetic", "namespace": "echo.namespace", "guest": "echo.guest"}


def stamp(value):
    if value is None:
        return "—"
    return (datetime(1970, 1, 1, tzinfo=UTC) + timedelta(microseconds=value)).isoformat()


class EchoReview(QWidget):
    def __init__(self, view):
        super().__init__()
        self.view = view
        self.data = None
        layout = QVBoxLayout(self)
        controls = QHBoxLayout()
        layout.addLayout(controls)
        self.source, self.target = QComboBox(), QComboBox()
        for box, key in ((self.source, "scenarios.step.source"),
                         (self.target, "scenarios.step.target")):
            accessible(box, key)
            controls.addWidget(label(key))
            controls.addWidget(box, 1)
            box.currentIndexChanged.connect(self.clear)
        self.run = button("echo.run")
        self.load = button("echo.load")
        self.save = button("reports.save_json")
        for control in (self.run, self.load, self.save):
            controls.addWidget(control)
        self.run.clicked.connect(self.measure)
        self.note = label(wrap=True)
        layout.addWidget(self.note)
        self.table = make_table(("echo.level", "column.source_target", "echo.origin",
                                 "column.time", "column.result", "column.status"),
                                stretch=1, sortable=False)
        layout.addWidget(self.table)
        self.clear()

    def build(self):
        self.ports = [(node["id"], port) for node in self.view.topology.get("nodes", [])
                      for port in node["interfaces"]]
        for box in (self.source, self.target):
            box.clear()
            box.addItems([f"{name} / {p['id']}" for name, p in self.ports])
        if self.ports:
            self.target.setCurrentIndex(next((i for i, (n, _) in enumerate(self.ports)
                                              if n != self.ports[0][0]), 0))
        self.clear()

    def clear(self):
        self.data = None
        self.invalid = False
        self.save.setEnabled(False)
        self.run.setEnabled(self.source.count() > 1)
        self.view.scene.clearSelection()
        self.render()

    def pair(self, a, b):
        source, src = self.ports[a]
        target, dst = self.ports[b]
        return Exchange(source=source, source_port=src, target=target, target_port=dst,
                        block=1, observations={})

    def measure(self):
        self.clear()
        try:
            exchange = self.pair(self.source.currentIndex(), self.target.currentIndex())
            self.show_report(exchange.report(local=True))
        except (ValueError, PolmonError):
            self.invalid = True
            self.render()

    def restore(self, path):
        exchange = read_exchange(path)
        indices = []
        for name, port in ((exchange.source, exchange.source_port),
                           (exchange.target, exchange.target_port)):
            index = next((i for i, (n, p) in enumerate(self.ports)
                          if n == name and p["id"] == port.id), None)
            if index is None:
                raise ValueError("Нет интерфейса")
            indices.append(index)
        pair = self.pair(*indices)
        if (pair.source_port, pair.target_port) != (exchange.source_port, exchange.target_port):
            raise ValueError("Адреса или сети не совпадают")
        data = exchange.report()
        self.source.setCurrentIndex(indices[0])
        self.target.setCurrentIndex(indices[1])
        self.show_report(data)

    def show_report(self, data):
        self.data = data
        self.view.scene.clearSelection()
        for name in (data["source"], data["target"]):
            self.view.devices[name].setSelected(True)
        self.save.setEnabled(True)
        self.render()

    def report(self):
        return json.dumps(self.data, indent=2, ensure_ascii=False)

    def render(self):
        data = self.data
        if data is None:
            self.note.setText(tr("echo.invalid" if self.invalid else "echo.hint"))
            fill_table(self.table, [])
            return
        route = f"{data['source']} → {data['target']}"
        expected = tr("echo.yes" if data["expected"] else "echo.no")
        match = tr("echo.match" if data["reference_match"] else "echo.different")
        self.note.setText(tr("echo.summary", block=data["block"], expected=expected, match=match))
        rows = []
        for level in LEVELS:
            row = data["observations"].get(level)
            rows.append((level.upper(), route, tr(ORIGINS[row["origin"]]) if row else "—",
                         stamp(row["observed_at"]) if row else "—",
                         tr("echo.yes" if row["delivered"] else "echo.no") if row else "—",
                         tr(STATUS[data["comparison"][level]])))
        for frame in data["frames"]:
            rows.append(("L0", f"{frame['source']} → {frame['target']}", tr("echo.replay"),
                         stamp(frame["observed_at"]), tr(KINDS[frame["kind"]]), "—"))
        fill_table(self.table, rows)
        self.table.resizeColumnsToContents()
