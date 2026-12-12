"""Pair saved experiments and recover their original inputs."""

import json

from PySide6.QtWidgets import QComboBox, QHBoxLayout

from polmon.client.formatting import format_number
from polmon.client.i18n import Msg, tr
from polmon.client.pages import Context, Page, write_document
from polmon.client.pages.analytics import Plot
from polmon.client.widgets import (
    accessible,
    button,
    cell_text,
    fill_table,
    label,
    make_table,
    primary_button,
)
from polmon.core.figures import bars


class ComparisonPage(Page):
    key = "comparison"

    def __init__(self, context: Context, parent=None):
        super().__init__(context, parent)
        self.result = {}
        self.reference = QComboBox()
        self.candidate = QComboBox()
        self.compare = primary_button("compare.run")
        self.compare.clicked.connect(self.calculate)
        self.save = button("reports.save_json")
        self.save.clicked.connect(self.export)
        self.header_actions.addWidget(self.save)
        self.refresh_button = button("common.refresh")
        self.refresh_button.clicked.connect(self.refresh)
        self.header_actions.addWidget(self.refresh_button)
        selectors = QHBoxLayout()
        for key, combo in (("compare.reference", self.reference),
                           ("compare.candidate", self.candidate)):
            accessible(combo, key)
            combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            combo.currentIndexChanged.connect(self.invalidate)
            selectors.addWidget(label(key))
            selectors.addWidget(combo, 1)
        selectors.addWidget(self.compare)
        self.root.addLayout(selectors)
        recovery = QHBoxLayout()
        self.inputs = {}
        for kind, key in (("topology", "compare.topology"), ("scenario", "compare.scenario")):
            control = button(key)
            control.clicked.connect(lambda _, k=kind: self.recover(k))
            self.inputs[kind] = control
            recovery.addWidget(control)
        recovery.addStretch(1)
        self.save_plot = button("analytics.export")
        self.save_plot.clicked.connect(self.export_plot)
        recovery.addWidget(self.save_plot)
        self.root.addLayout(recovery)
        self.note = label(name="muted", wrap=True)
        self.root.addWidget(self.note)
        self.metrics = make_table(
            ("column.statistic", "compare.reference", "compare.candidate", "compare.delta"),
            stretch=0, name="pairedMetrics",
        )
        self.actions = make_table(
            ("column.action", "compare.reference", "compare.candidate", "column.status",
             "compare.elapsed_delta"),
            stretch=0, name="pairedActions",
        )
        self.root.addWidget(self.metrics, 1)
        self.root.addWidget(self.actions, 1)
        self.plot = Plot()
        self.plot.setMinimumHeight(125)
        self.root.addWidget(self.plot, 1)
        self.session.experiments_changed.connect(self.populate)
        self.session.connection_changed.connect(self.invalidate)
        self.populate()

    def populate(self):
        ids = [str(item["experiment_id"]) for item in self.session.experiments]
        for index, combo in enumerate((self.reference, self.candidate)):
            selected = combo.currentText()
            combo.blockSignals(True)
            combo.clear()
            combo.addItems(ids)
            position = ids.index(selected) if selected in ids else min(index, len(ids) - 1)
            combo.setCurrentIndex(position)
            combo.blockSignals(False)
        self.invalidate()

    def invalidate(self):
        self.result = {}
        self.retranslate()
        self.refresh_actions()

    def refresh_actions(self):
        active = self.session.connected and not self.context.busy
        left, right = self.pair()
        self.compare.setEnabled(bool(active and left and right and left != right))
        self.refresh_button.setEnabled(active)
        for control in self.inputs.values():
            control.setEnabled(bool(active and left))
        self.save.setEnabled(bool(self.result))
        self.save_plot.setEnabled(bool(self.plot.svg))

    def pair(self):
        return self.reference.currentText(), self.candidate.currentText()

    def activated(self, argument=None):
        self.refresh()

    def refresh(self):
        if self.session.connected:
            client = self.session.client()
            self.context.run(
                Msg("operation.list_experiments"), lambda *_: client.experiments(),
                on_success=self.session.set_experiments, banner=self.banner, quiet=True,
            )

    def calculate(self):
        pair = self.pair()
        client = self.session.client()
        self.invalidate()

        def display(result):
            if self.pair() == pair:
                self.result = result
                self.retranslate()
                self.refresh_actions()

        self.context.run(
            Msg("compare.run"), lambda *_: client.compare_experiments(*pair),
            on_success=display, banner=self.banner, operation=True,
        )

    def retranslate(self):
        state = self.result.get("status", "empty")
        note = tr(f"compare.{state}")
        if self.result and not self.result.get("same_environment"):
            note += " " + tr("compare.environment")
        protocols = self.result.get("protocols", {})
        if state in ("compared", "partial") and not protocols:
            note += " " + tr("compare.no_protocols")
        self.note.setText(note)
        metrics = []
        for name, row in self.result.get("metrics", {}).items():
            values = [row[k] for k in ("reference", "candidate", "difference")]
            if name == "duration_seconds":
                values = [format_number(v, 6) if v is not None else "—" for v in values]
            metrics.append((tr(f"compare.{name}"), *values))
        fill_table(self.metrics, metrics)
        rows = []
        for row in self.result.get("observations", []):
            elapsed = row.get("elapsed_difference_seconds")
            status = row["status"]
            values = []
            for side, path in zip(("reference", "candidate"), row.get("paths", [None, None]),
                                  strict=True):
                value = cell_text(row[side])
                if path:
                    value += " · " + path.upper().replace("->", "→")
                values.append(value)
            rows.append((
                row["action"], *values,
                tr("status.unsupported" if status == "unsupported" else f"compare.{status}"),
                format_number(elapsed * 1000, 3) if elapsed is not None else "—",
            ))
        fill_table(self.actions, rows)
        self.plot.svg = bars(
            [(f"{protocol} · {tr(f'compare.{side}')} · {self.result[side]}", counts[side])
             for protocol, counts in protocols.items() for side in ("reference", "candidate")],
            tr("compare.protocols"),
        )
        self.plot.setVisible(bool(self.plot.svg))
        self.plot.update()

    def export_plot(self):
        if not self.plot.svg:
            return
        path = self.context.ask_save(self, "analytics.export", "comparison.svg", "svg")
        if path:
            write_document(self, path, self.plot.svg, "report")

    def recover(self, kind):
        identifier = self.reference.currentText()
        client = self.session.client()
        title = f"compare.{kind}"
        path = self.context.ask_save(self, title, f"{identifier}-{kind}.yml", "yaml")
        if path:
            self.context.run(
                Msg(title), lambda *_: client.experiment_inputs(identifier),
                on_success=lambda doc: write_document(self, path, doc[f"{kind}_yaml"], kind),
                banner=self.banner, operation=True,
            )

    def export(self):
        path = self.context.ask_save(self, "page.comparison.title", "comparison.json", "json")
        if path:
            write_document(self, path, json.dumps(self.result, indent=2), "report")
