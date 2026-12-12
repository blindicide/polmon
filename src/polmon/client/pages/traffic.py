"""Metadata-only inspection of a completed experiment's bounded capture."""

from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLineEdit, QSplitter

from polmon.client.i18n import Msg, bind, tr
from polmon.client.pages import Context, Page, write_document
from polmon.client.pages.analytics import Plot
from polmon.client.widgets import accessible, button, fill_table, label, make_table, primary_button
from polmon.core.figures import bars


class TrafficPage(Page):
    key = "traffic"

    def __init__(self, context: Context, parent=None):
        super().__init__(context, parent)
        self.data = {}
        self.experiment = QComboBox()
        self.experiment.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        accessible(self.experiment, "column.experiment")
        self.experiment.currentIndexChanged.connect(self.clear)
        self.protocol = QComboBox()
        accessible(self.protocol, "traffic.protocol")
        self.protocol.addItems(["—", "ARP", "ICMP", "TCP", "UDP", "IPv4", "Ethernet", "unknown"])
        self.protocol.currentIndexChanged.connect(self.clear)
        filters = QHBoxLayout()
        filters.addWidget(self.experiment, 2)
        filters.addWidget(self.protocol)
        self.fields = {}
        for key, title in (("node", "column.node"), ("start_us", "traffic.from"),
                           ("end_us", "traffic.to")):
            edit = QLineEdit()
            accessible(edit, title)
            bind(edit, "setPlaceholderText", title)
            edit.setMaxLength(32)
            edit.textChanged.connect(self.clear)
            self.fields[key] = edit
            filters.addWidget(edit, 1)
        self.inspect = primary_button("traffic.inspect")
        self.inspect.clicked.connect(self.refresh)
        filters.addWidget(self.inspect)
        self.root.addLayout(filters)
        self.save = button("analytics.export")
        self.save.clicked.connect(self.export)
        self.header_actions.addWidget(self.save)
        self.note = label(name="muted", wrap=True)
        self.root.addWidget(self.note)
        self.plot = Plot()
        self.plot.setMinimumHeight(115)
        self.root.addWidget(self.plot, 1)
        split = QSplitter()
        self.packets = make_table(
            ("column.number", "traffic.elapsed", "column.source_target", "traffic.protocol",
             "traffic.bytes"), name="trafficPackets", stretch=2,
        )
        self.flows = make_table(
            ("column.source_target", "traffic.protocol", "capture.frames", "traffic.bytes"),
            name="trafficFlows", stretch=0,
        )
        split.addWidget(self.packets)
        split.addWidget(self.flows)
        self.root.addWidget(split, 2)
        self.session.experiments_changed.connect(self.populate)
        self.session.connection_changed.connect(self.clear)
        self.populate()
        self.clear()

    def populate(self):
        selected = self.experiment.currentText()
        self.experiment.blockSignals(True)
        self.experiment.clear()
        self.experiment.addItems([str(item["experiment_id"]) for item in self.session.experiments])
        self.experiment.setCurrentText(selected)
        self.experiment.blockSignals(False)
        if self.experiment.currentText() != selected:
            self.clear()
        self.refresh_actions()

    def activated(self, argument=None):
        if self.session.connected:
            client = self.session.client()
            self.context.run(
                Msg("operation.list_experiments"), lambda *_: client.experiments(),
                on_success=self.session.set_experiments, banner=self.banner, quiet=True,
            )

    def clear(self):
        self.data = {}
        self.packets.setRowCount(0)
        self.flows.setRowCount(0)
        self.retranslate()
        self.refresh_actions()

    def refresh_actions(self):
        self.inspect.setEnabled(
            self.session.connected and not self.context.busy and self.experiment.count() > 0
        )
        self.save.setEnabled(bool(self.plot.svg))

    def selection(self):
        values = {key: edit.text().strip() or None for key, edit in self.fields.items()}
        values["protocol"] = self.protocol.currentText() if self.protocol.currentIndex() else None
        return self.experiment.currentText(), values

    @staticmethod
    def pair(row):
        return f"{row['source'] or '—'} → {row['target'] or '—'}"

    def refresh(self):
        identifier, filters = self.selection()
        if not identifier or not self.session.connected:
            return
        client = self.session.client()
        self.clear()

        def display(result):
            if self.selection() != (identifier, filters):
                return
            self.data = result
            fill_table(self.packets, [
                (r["number"], r["elapsed_us"], self.pair(r), r["protocol"], r["bytes"])
                for r in result["packets"]
            ])
            fill_table(self.flows, [
                (self.pair(r), r["protocol"], r["frames"], r["bytes"]) for r in result["flows"]
            ])
            self.retranslate()
            self.refresh_actions()

        self.context.run(
            Msg("traffic.inspect"), lambda *_: client.traffic(identifier, **filters),
            on_success=display, banner=self.banner, operation=True,
        )

    def retranslate(self):
        flows = sorted(self.data.get("flows", []), key=lambda r: -r["bytes"])
        self.plot.svg = bars(
            [(f"{self.pair(r)} · {r['protocol']}", r["bytes"]) for r in flows[:8]],
            tr("traffic.top"),
        )
        self.plot.update()
        text = tr("traffic.help")
        if self.data:
            text = tr("traffic.summary", frames=len(self.data["packets"]), flows=len(flows),
                      dropped=self.data["dropped"], truncated=self.data["truncated"])
            if self.data["limited"]:
                text += " " + tr("traffic.limited")
            if self.data["time_source"] == "unknown":
                text += " " + tr("traffic.clock")
        self.note.setText(text)

    def export(self):
        path = self.context.ask_save(self, "analytics.export", "traffic-flows.svg", "svg")
        if path:
            write_document(self, path, self.plot.svg, "report")
