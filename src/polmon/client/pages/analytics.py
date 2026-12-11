"""Просмотр сохранённых измерений и расчёт гипотетического размещения."""

import json
from datetime import datetime
from html import escape

from PySide6.QtCore import QByteArray, QRectF, QTimer
from PySide6.QtGui import QPainter
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QPlainTextEdit, QSplitter, QWidget

from polmon.client.formatting import format_bytes, format_datetime
from polmon.client.i18n import Msg, tr
from polmon.client.pages import Context, Page, write_document
from polmon.client.widgets import accessible, button, fill_table, label, make_table, primary_button


def graph(samples: list, identity: tuple, title: str) -> str:
    """Шкала UTC пропорциональна времени; между пропусками линию не проводим."""
    points = []
    for sample in samples:
        timestamp = datetime.fromisoformat(sample["timestamp"])
        value = next(
            (n["rss_bytes"] for n in sample["nodes"]
             if (n["deployment"], n["node_uuid"]) == identity), None
        )
        points.append((timestamp, value, sample["sampling_gap"]))
    values = [value for _, value, _ in points if value is not None]
    if not values:
        return ""
    first, last = min(p[0] for p in points), max(p[0] for p in points)
    span = (last - first).total_seconds() or 1
    peak = max(values) or 1
    parts = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="1000" height="240" viewBox="0 0 1000 240">',
        '<rect width="1000" height="240" fill="white"/>',
        '<g font-family="sans-serif" font-size="15" fill="#162536">',
        f'<text x="90" y="23">{escape(title)}</text>',
        f'<text x="8" y="50">{peak / 2**20:.2f}</text>',
        '<text x="64" y="201">0</text>',
        f'<text x="90" y="227">{first:%Y-%m-%d %H:%M:%S} UTC</text>',
        f'<text x="975" y="227" text-anchor="end">{last:%Y-%m-%d %H:%M:%S} UTC</text>',
        '</g><path d="M90 45 V197 H975" stroke="#607080" fill="none"/>',
    ]
    previous = None
    for stamp, value, gap in points:
        if value is None:
            previous = None
            continue
        x = 90 + 885 * (stamp - first).total_seconds() / span
        y = 197 - 152 * value / peak
        if previous and not gap and previous[0] < x:
            parts.append(
                f'<line x1="{previous[0]}" y1="{previous[1]}" x2="{x}" y2="{y}" '
                'stroke="#126bb0" stroke-width="2"/>'
            )
        parts.append(f'<circle cx="{x}" cy="{y}" r="3" fill="#126bb0"/>')
        previous = x, y
    return "".join(parts) + "</svg>"


class Plot(QWidget):
    svg = ""

    def paintEvent(self, event) -> None:  # noqa: N802
        if self.svg:
            painter = QPainter(self)
            QSvgRenderer(QByteArray(self.svg.encode())).render(painter, QRectF(self.rect()))
            painter.end()


class AnalyticsPage(Page):
    key = "analytics"

    def __init__(self, context: Context, parent=None):
        super().__init__(context, parent)
        self.data = {}
        self.loading = False
        self.generation = 0
        self.refresh_button = button("common.refresh")
        self.refresh_button.clicked.connect(self.refresh)
        self.header_actions.addWidget(self.refresh_button)
        self.save = button("reports.save_json")
        self.save.clicked.connect(lambda: self.export("json"))
        self.header_actions.addWidget(self.save)
        self.save_graph = button("analytics.export")
        self.save_graph.clicked.connect(lambda: self.export("svg"))
        self.header_actions.addWidget(self.save_graph)
        self.node = QComboBox()
        accessible(self.node, "column.node")
        self.node.currentIndexChanged.connect(self.render_chart)
        self.root.addWidget(self.node)
        self.note = label(name="muted")
        self.root.addWidget(self.note)
        self.plot = Plot()
        self.plot.setMinimumHeight(140)
        self.root.addWidget(self.plot, 1)
        self.table = make_table(
            ("column.time", "column.topology", "column.node", "column.class",
             "analytics.cpu", "vm.column.rss", "vm.column.rx", "vm.column.tx"),
            name="resourceNodes", stretch=None,
        )
        self.root.addWidget(self.table, 1)
        self.timer = QTimer(self)
        self.timer.setInterval(3000)
        self.timer.timeout.connect(self.refresh)
        self.session.connection_changed.connect(self.connection)
        self.connection()

    def connection(self):
        if not self.session.connected:
            self.generation += 1
            self.loading = False
            self.show_history({})
        self.refresh_actions()

    def refresh_actions(self):
        self.refresh_button.setEnabled(self.session.connected and not self.loading)
        self.save.setEnabled(bool(self.data))
        self.save_graph.setEnabled(bool(self.plot.svg))

    def showEvent(self, event):  # noqa: N802
        super().showEvent(event)
        self.timer.start()
        self.refresh()

    def hideEvent(self, event):  # noqa: N802
        self.timer.stop()
        super().hideEvent(event)

    def refresh(self):
        if self.loading or not self.session.connected:
            return
        self.loading = True
        self.refresh_actions()
        client = self.session.client()
        generation = self.generation

        def finish(data):
            if self.generation == generation:
                self.loading = False
                self.show_history(data)

        self.context.run(
            Msg("page.analytics.title"), lambda *_: client.resource_history(),
            on_success=finish, on_failure=lambda _: finish({}), quiet=True, banner=self.banner,
        )

    def show_history(self, data):
        self.data = data
        samples = data.get("samples", [])
        selected = self.node.currentData()
        subjects = {}
        for sample in samples:
            for n in sample["nodes"]:
                subjects[(n["deployment"], n["node_uuid"])] = n["node_id"]
        self.node.blockSignals(True)
        self.node.clear()
        for key, name in subjects.items():
            title = (
                tr("analytics.shared") if key[0] == "_control" else f"{key[0]} / {name} · {key[1]}"
            )
            self.node.addItem(title, key)
            if selected == key:
                self.node.setCurrentIndex(self.node.count() - 1)
        self.node.blockSignals(False)
        rows = []
        if samples:
            for n in samples[-1]["nodes"]:
                net = n["network"] or {}
                shared = n["deployment"] == "_control"
                rows.append((
                    format_datetime(samples[-1]["timestamp"]), "—" if shared else n["deployment"],
                    tr("analytics.shared") if shared else n["node_id"],
                    "—" if shared else n["fidelity"],
                    "—" if n["cpu_percent"] is None else f'{n["cpu_percent"]:.2f}',
                    format_bytes(n["rss_bytes"]), format_bytes(net.get("rx_bytes")),
                    format_bytes(net.get("tx_bytes")),
                ))
        fill_table(self.table, rows)
        self.render_chart()

    def retranslate(self):
        self.show_history(self.data)

    def render_chart(self):
        self.plot.svg = graph(
            self.data.get("samples", []), self.node.currentData(),
            f'{tr("vm.column.rss")} ({tr("unit.mib")}) · {self.node.currentText()}',
        )
        self.plot.update()
        message = "analytics.history" if self.plot.svg else "analytics.unavailable"
        self.note.setText(tr("analytics.error" if self.data.get("sample_error") else message))
        self.refresh_actions()

    def export(self, kind):
        path = self.context.ask_save(self, "page.analytics.title", f"history.{kind}", kind)
        if path:
            text = self.plot.svg if kind == "svg" else json.dumps(self.data, indent=2)
            write_document(self, path, text, "report")


class OptimizerPage(Page):
    key = "optimizer"

    def __init__(self, context: Context, parent=None):
        super().__init__(context, parent)
        self.calculate = primary_button("optimizer.plan")
        self.calculate.clicked.connect(self.plan)
        self.header_actions.addWidget(self.calculate)
        self.method = QComboBox()
        accessible(self.method, "optimizer.method")
        for value in ("heuristic", "exact", "manual"):
            self.method.addItem("", value)
        row = QHBoxLayout()
        row.addWidget(label("optimizer.method"))
        row.addWidget(self.method, 1)
        self.root.addLayout(row)
        split = QSplitter()
        self.source = QPlainTextEdit()
        self.output = QPlainTextEdit()
        accessible(self.source, "optimizer.input")
        accessible(self.output, "optimizer.output")
        self.output.setReadOnly(True)
        self.source.setPlainText(json.dumps({
            "nodes": [{"id": "a", "required": ["icmp"]},
                      {"id": "b", "required": ["native_stack"]},
                      {"id": "c", "required": ["independent_kernel"]}],
            "budget": {"memory_mb": 1024, "cpu_millicores": 2000, "disk_mb": 8192},
            "available": ["l0", "l1", "l2"],
        }, indent=2))
        self.source.textChanged.connect(self.output.clear)
        self.method.currentIndexChanged.connect(self.output.clear)
        split.addWidget(self.source)
        split.addWidget(self.output)
        self.root.addWidget(split, 1)
        self.retranslate()
        self.refresh_actions()

    def retranslate(self):
        for index, key in enumerate(("optimizer.heuristic", "optimizer.exact", "optimizer.manual")):
            self.method.setItemText(index, tr(key))

    def refresh_actions(self):
        self.calculate.setEnabled(self.session.connected and not self.context.busy)

    def plan(self):
        source = self.source.toPlainText()
        method = self.method.currentData()
        client = self.session.client()

        def work(*_):
            document = json.loads(source)
            if not isinstance(document, dict):
                raise ValueError("JSON")
            return client.fidelity_plan({**document, "method": method})

        def display(result):
            if source == self.source.toPlainText() and method == self.method.currentData():
                self.output.setPlainText(json.dumps(result, indent=2, ensure_ascii=False))

        self.output.clear()
        self.context.run(
            Msg("optimizer.plan"), work, on_success=display, banner=self.banner, operation=True
        )
