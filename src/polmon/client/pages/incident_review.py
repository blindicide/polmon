"""Автономный разбор синтетических записей и сравнение правил."""

import json

from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtWidgets import QComboBox, QDialog, QDoubleSpinBox, QHBoxLayout, QVBoxLayout

from polmon.client.i18n import tr
from polmon.client.widgets import accessible, button, fill_table, label, make_table, primary_button
from polmon.scenarios.incidents import Case, study

CASES = {Case.MAIL: "review.mail", Case.ARP: "review.arp", Case.DHCP: "review.dhcp"}
FIELDS = {Case.MAIL: ("review.sender", "review.reply"),
          Case.ARP: ("review.ip", "review.mac"), Case.DHCP: ("review.server", "review.gateway")}
TOPICS = {"schedule": "review.schedule", "maintenance": "review.maintenance",
          "report": "review.report"}
BODY = {"schedule": "review.schedule_text", "maintenance": "review.maintenance_text",
        "report": "review.report_text"}
REASONS = {
    "normal": "review.normal", "sender": "review.false_sender", "archive": "review.archive",
    "forged": "review.forged", "reply": "review.redirect", "partner": "review.partner",
    "conflict": "review.conflict", "alias": "review.alias", "unknown_pair": "review.unknown_pair",
    "replacement": "review.replacement", "wrong_ip": "review.wrong_ip",
    "wrong_gateway": "review.wrong_gateway", "standby": "review.standby",
    "rogue": "review.rogue", "unauthorized": "review.unauthorized", "migration": "review.migration",
}
RULES = {"accept_all": "review.all", "identity": "review.identity", "either": "review.either",
         "both": "review.both", "operator": "review.operator"}


def _percent(value):
    return "—" if value is None else f"{value:.1%}"


class IncidentReview(QDialog):
    export_requested = Signal()

    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowFlag(Qt.WindowType.WindowMaximizeButtonHint)
        self.resize(990, 680)
        self.answers = {}
        self.context = None
        layout = QVBoxLayout(self)
        bar = QHBoxLayout()
        layout.addLayout(bar)
        self.kind = QComboBox()
        accessible(self.kind, "review.open")
        for case, key in CASES.items():
            self.kind.addItem(tr(key), case.value)
        bar.addWidget(self.kind)
        self.route = label(wrap=True)
        self.route.setTextFormat(Qt.TextFormat.PlainText)
        bar.addWidget(self.route, 1)
        self.progress = label()
        bar.addWidget(self.progress)
        layout.addWidget(label("review.hint", wrap=True))
        main = QHBoxLayout()
        layout.addLayout(main, 1)
        self.records = make_table(("review.number", "review.record", "review.decision"),
                                  stretch=1, sortable=False)
        self.records.setColumnWidth(0, 52)
        self.records.setColumnWidth(2, 130)
        main.addWidget(self.records, 4)
        card = QVBoxLayout()
        main.addLayout(card, 5)
        self.reference = label(name="muted", wrap=True)
        self.message = label(wrap=True)
        self.message.setTextFormat(Qt.TextFormat.PlainText)
        self.feedback = label(wrap=True)
        card.addWidget(self.reference)
        card.addWidget(self.message, 1)
        choices = QHBoxLayout()
        card.addLayout(choices)
        self.allow = button("review.allow")
        self.flag = primary_button("review.flag")
        self.next = button("review.next")
        for control in (self.allow, self.flag, self.next):
            choices.addWidget(control)
        card.addWidget(self.feedback)
        costs = QHBoxLayout()
        layout.addLayout(costs)
        costs.addWidget(label("review.weight"))
        self.weight = QDoubleSpinBox()
        self.weight.setDecimals(1)
        self.weight.setRange(0.1, 100)
        self.weight.setSingleStep(0.1)
        self.weight.setValue(5)
        accessible(self.weight, "review.weight")
        costs.addWidget(self.weight)
        costs.addWidget(label("review.cost_hint", wrap=True), 1)
        self.scores = make_table(("review.rule", "review.tp", "review.fp", "review.tn",
                                  "review.fn", "review.precision", "review.recall", "review.fpr",
                                  "review.cost"),
                                 stretch=0, sortable=False)
        for i, width in enumerate((0, 55, 55, 55, 55, 105, 105, 135, 85)):
            if i:
                self.scores.setColumnWidth(i, width)
        self.scores.setFixedHeight(169)
        layout.addWidget(self.scores)
        layout.addWidget(label("review.legend", wrap=True))
        bottom = QHBoxLayout()
        layout.addLayout(bottom)
        self.reset = button("review.reset")
        self.export = button("review.export")
        close = button("common.close")
        bottom.addWidget(self.reset)
        bottom.addStretch()
        bottom.addWidget(self.export)
        bottom.addWidget(close)
        self.kind.currentIndexChanged.connect(lambda _: self._refresh())
        self.weight.valueChanged.connect(lambda _: self._refresh(self.records.currentRow()))
        self.records.currentCellChanged.connect(self._inspect)
        self.allow.clicked.connect(lambda: self._answer(False))
        self.flag.clicked.connect(lambda: self._answer(True))
        self.next.clicked.connect(self._next)
        self.reset.clicked.connect(self._reset)
        self.export.clicked.connect(self.export_requested.emit)
        close.clicked.connect(self.accept)
        self.retranslate()

    def begin(self, player):
        player.stop()
        network = player.network
        source, target = player.source.currentText(), player.target.currentText()
        ports = {n["id"]: p for n in player.lab.topology["nodes"]
                 for p in n["interfaces"] if p["network"] == network}
        context = {"topology": player.lab.topology["id"], "network": network,
                   "source": source, "target": target, "source_port": ports[source],
                   "target_port": ports[target]}
        if self.context != context:
            self.answers.clear()
            self.context = context
        self.route.setText(f"{source} → {network} → {target}")
        self._refresh()
        self.open()

    def retranslate(self):
        self.setWindowTitle(tr("review.open"))
        for i, key in enumerate(CASES.values()):
            self.kind.setItemText(i, tr(key))
        if self.context:
            self._refresh(self.records.currentRow())

    def _refresh(self, row=0):
        case = Case(self.kind.currentData())
        origin = self.context["source_port"]
        self.study = study(case, source_ip=origin["ipv4"], source_mac=origin["mac"],
                           peer_mac=self.context["target_port"]["mac"])
        self.current = self.answers.setdefault(case, {})
        self.fields = [tr(key) for key in FIELDS[case]]
        ref = self.study.reference
        self.reference.setText(tr("review.reference", first=self.fields[0], second=self.fields[1],
                                  identity=ref.identity, attribute=ref.attribute))
        rows = []
        for i, record in enumerate(self.study.records):
            title = tr(TOPICS[record.topic]) if record.topic else record.identity
            choice = tr("review.flag" if self.current[i] else "review.allow") \
                if i in self.current else "—"
            rows.append((i + 1, title, choice))
        with QSignalBlocker(self.records):
            fill_table(self.records, rows)
            self.records.selectRow(max(0, row))
        self.progress.setText(tr("review.count", done=len(self.current), total=len(rows)))
        complete = len(rows) == len(self.current)
        self.export.setEnabled(complete)
        self.scores.setVisible(complete)
        self.reset.setEnabled(bool(self.current))
        if complete:
            results = self._results()["scores"]
            fill_table(self.scores, [
                (tr(RULES[key]), s["tp"], s["fp"], s["tn"], s["fn"], _percent(s["precision"]),
                 _percent(s["recall"]), _percent(s["false_alarm_rate"]), s["cost"])
                for key, s in results.items()
            ])
        self._inspect()

    def _inspect(self):
        i = self.records.currentRow()
        if i < 0:
            return
        record = self.study.records[i]
        text = f"{self.fields[0]}: {record.identity}\n{self.fields[1]}: {record.attribute}"
        if record.topic:
            text = f"{tr(TOPICS[record.topic])}\n{text}\n\n{tr(BODY[record.topic])}"
        self.message.setText(text)
        answered = i in self.current
        self.allow.setEnabled(not answered)
        self.flag.setEnabled(not answered)
        self.next.setEnabled(answered and len(self.current) < len(self.study.records))
        if answered:
            verdict = self.study.truth[i]
            answer = tr("review.correct" if verdict.incident == self.current[i]
                        else "review.incorrect")
            self.feedback.setText(f"{answer} · {tr(REASONS[verdict.reason])}")
        else:
            self.feedback.setText(tr("review.choose"))

    def _answer(self, flag):
        row = self.records.currentRow()
        if row >= 0 and row not in self.current:
            self.current[row] = flag
            self._refresh(row)

    def _next(self):
        for i in range(len(self.study.records)):
            if i not in self.current:
                self.records.selectRow(i)
                return

    def _reset(self):
        self.current.clear()
        self._refresh()

    def _results(self):
        result = self.study.results(self.current)
        result["context"] = self.context
        result["assumed_cost"] = {"fp": 1, "fn": self.weight.value()}
        for score in result["scores"].values():
            score["cost"] = round(score["fp"] + self.weight.value() * score["fn"], 1)
        return result

    def report(self):
        return json.dumps(self._results(), ensure_ascii=False, indent=2)
