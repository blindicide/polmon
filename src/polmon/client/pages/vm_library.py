"""Постоянные локальные ВМ; время жизни не связано с таймером эксперимента."""

import json

from PySide6.QtCore import QProcess, QProcessEnvironment, Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QSpinBox,
    QVBoxLayout,
)

from polmon.client.errors import backend_message
from polmon.client.i18n import Msg, bind_text, tr
from polmon.client.pages.serial_console import ConsoleWindow
from polmon.client.widgets import button, confirm, fill_table, label, make_table


class LibraryDialog(QDialog):
    changed = Signal()

    def __init__(self, parent):
        super().__init__(parent)
        self.resize(1100, 510)
        self.setWindowFlag(Qt.WindowType.WindowMaximizeButtonHint)
        self.consoles = {}
        self.rows = {}
        self.pending = ""
        self.queued = None
        self.target = ""
        self.process = QProcess(self)
        self.process.readyReadStandardOutput.connect(self.read)
        self.process.finished.connect(self.failed)
        self.process.errorOccurred.connect(self.failed)
        self.timer = QTimer(self)
        self.timer.setInterval(2000)
        self.timer.timeout.connect(lambda: self.send("list"))
        layout = QVBoxLayout(self)
        layout.addWidget(label("vm.library.hint", wrap=True))
        bar = QHBoxLayout()
        layout.addLayout(bar)
        self.buttons = {}
        for action, key in (
            ("create", "vm.create"), ("edit", "vm.edit"), ("start", "vm.start"),
            ("console", "page.console.title"),
            ("restart", "vm.restart"), ("stop", "vm.off"), ("delete", "vm.delete"),
        ):
            control = button(key)
            control.clicked.connect(lambda _, a=action: self.action(a))
            self.buttons[action] = control
            bar.addWidget(control)
        self.table = make_table(("column.node", "column.status", "vm.address", "vm.nat.address",
                                 "vm.memory", "vm.budget", "vm.disk", "vm.frames"), mono=(0, 2, 3))
        self.table.itemSelectionChanged.connect(self.render)
        self.table.cellDoubleClicked.connect(
            lambda *_: self.action("console" if self.selected().get("tty") else "edit")
        )
        layout.addWidget(self.table, 2)
        self.message = QLabel()
        self.message.setWordWrap(True)
        layout.addWidget(self.message)
        layout.addWidget(label("vm.library.console", name="muted", wrap=True))
        self.finished.connect(self.hide_console)
        self.render()

    @property
    def active(self):
        return (self.pending in ("start", "restart")
                or bool(self.queued and self.queued[0] == "start")
                or any(r["tty"] for r in self.rows.values()))

    def open_library(self, directory):
        from polmon.api.vm import addon_command, addon_environment

        self.setWindowTitle(tr("vm.library"))
        self.show()
        self.raise_()
        if self.process.state() == QProcess.ProcessState.NotRunning:
            command = addon_command("library", "--directory", str(directory))
            env = QProcessEnvironment()
            for key, value in addon_environment().items():
                env.insert(key, value)
            self.process.setProcessEnvironment(env)
            self.process.start(command[0], command[1:])
        self.send("list")
        self.timer.start()

    def hide_console(self):
        for console in list(self.consoles.values()):
            console.close()
        if not self.active:
            self.timer.stop()

    def shutdown(self):
        self.close()
        self.timer.stop()
        self.process.closeWriteChannel()
        if self.process.state() != QProcess.ProcessState.NotRunning:
            self.process.waitForFinished(6000)

    def failed(self):
        self.timer.stop()
        self.pending = ""
        self.queued = None
        self.rows = {}
        self.table.setRowCount(0)
        self.message.setText(tr("vm.library.failed"))
        self.render()
        self.changed.emit()

    def selected(self):
        item = self.table.item(self.table.currentRow(), 0)
        return self.rows.get(item.text(), {}) if item else {}

    def render(self):
        row = self.selected()
        running = bool(row.get("tty"))
        for action, control in self.buttons.items():
            available = action == "create" or bool(row) and (
                running == (action in ("restart", "stop", "console"))
            )
            control.setEnabled(available and not self.queued and self.pending in ("", "list")
                               and self.process.state() != QProcess.ProcessState.NotRunning)
        for name, console in list(self.consoles.items()):
            if not self.rows.get(name, {}).get("tty"):
                console.close()

    def open_console(self, row):
        if not row.get("tty"):
            return
        name = row["name"]
        if name not in self.consoles:
            window = ConsoleWindow(self)
            window.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
            window.finished.connect(lambda: self.consoles.pop(name, None))
            self.consoles[name] = window
        self.consoles[name].connect_guest(row)

    def send(self, action, name="", **settings):
        if self.pending:
            if self.pending == "list" and action != "list" and not self.queued:
                self.queued = (action, name, settings)
                self.render()
                self.changed.emit()
            return
        self.pending = action
        self.target = name
        if action != "list":
            self.message.setText(tr("vm.library.working"))
            self.changed.emit()
            self.render()
        payload = dict(action=action, name=name, **settings)
        self.process.write(json.dumps(payload).encode() + b"\n")

    def read(self):
        while self.process.canReadLine():
            result = json.loads(bytes(self.process.readLine()))
            if "machines" not in result:
                self.failed()
                return
            previous = self.selected().get("name")
            current = self.target or previous
            action, self.pending = self.pending, ""
            if result["error"]:
                self.message.setText(str(backend_message(result["error"], {})))
            elif action != "list":
                self.message.clear()
            rows = result["machines"]
            self.rows = {r["name"]: r for r in rows}
            self.table.blockSignals(True)
            fill_table(self.table, [
                (r["name"], tr("status.running" if r["tty"] else "status.stopped"),
                 r["ip"], r["nat_ip"] or "—", r["memory_mb"], r["cpu_millicores"], r["disk_mb"],
                 f"{r['tx']} / {r['rx']}")
                for r in rows
            ])
            for i in range(len(rows)):
                if self.table.item(i, 0).text() == current or i == 0:
                    self.table.selectRow(i)
            self.table.blockSignals(False)
            self.render()
            if self.isVisible() and action in ("start", "restart") and not result["error"]:
                self.open_console(self.rows[current])
            self.changed.emit()
            if self.queued:
                key, name, settings = self.queued
                self.queued = None
                self.send(key, name, **settings)
            if not self.isVisible() and not self.active:
                self.timer.stop()

    def action(self, action):
        row = self.selected()
        name = row.get("name", "")
        if action == "console":
            self.open_console(row)
            return
        if action in ("create", "edit"):
            self.configure(row if action == "edit" else {})
            return
        if action in ("delete", "stop", "restart"):
            key = {"delete": "vm.delete", "stop": "vm.off", "restart": "vm.restart"}[action]
            question = "vm.delete.ask" if action == "delete" else "vm.library.power"
            if not confirm(self, key, Msg(question, node=Msg.raw(name)), key):
                return
            if name in self.consoles:
                self.consoles[name].close()
        self.send(action, name)

    def configure(self, row):
        dialog = QDialog(self)
        dialog.setWindowTitle(tr("vm.edit" if row else "vm.create"))
        form = QFormLayout(dialog)
        name = QLineEdit(row.get("name", ""))
        name.setPlaceholderText(tr("vm.example"))
        name.setReadOnly(bool(row))
        form.addRow(label("column.node"), name)
        form.addRow(label("vm.name.hint"))
        fields = {}
        for field, key, minimum, maximum, step in (
            ("memory_mb", "vm.memory", 256, 2048, 128),
            ("disk_mb", "vm.disk", 1536, 4096, 256),
        ):
            box = QSpinBox()
            box.setRange(minimum, maximum)
            box.setSingleStep(step)
            box.setValue(row.get(field, minimum))
            box.setEnabled(not row or field != "disk_mb")
            form.addRow(label(key), box)
            fields[field] = box
        budget = QComboBox()
        budget.setObjectName("vmCpuBudget")
        for value in range(250, 4001, 250):
            budget.addItem(str(value), value)
        budget.setCurrentIndex(budget.findData(row.get("cpu_millicores", 1000)))
        form.addRow(label("vm.budget"), budget)
        form.addRow(label("vm.budget.hint", name="muted", wrap=True))
        nat = QCheckBox()
        nat.setObjectName("vmNat")
        bind_text(nat, "vm.nat")
        nat.setChecked(row.get("nat", False))
        form.addRow(nat)
        form.addRow(label("vm.nat.hint", name="muted", wrap=True))
        save = button("vm.apply" if row else "vm.create")
        save.clicked.connect(dialog.accept)
        form.addRow(save)
        if dialog.exec():
            cpu = budget.currentData()
            self.send("edit" if row else "create", name.text().strip(), nat=nat.isChecked(),
                      vcpus=(cpu + 999) // 1000, cpu_millicores=cpu,
                      **{k: box.value() for k, box in fields.items()})
        dialog.deleteLater()
