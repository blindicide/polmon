"""Локальная последовательная консоль без эха ввода на стороне клиента."""

import codecs
import json
import os
import re
import socket
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QFontDatabase, QTextCursor
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QHBoxLayout,
    QPlainTextEdit,
    QVBoxLayout,
    QWidget,
)

from polmon.client.i18n import bind, tr
from polmon.client.widgets import button, label


def job_socket(directory: Path, job: str, node: str) -> Path | None:
    if not re.fullmatch("[0-9a-f]{12}", job) or not re.fullmatch("[a-z][a-z0-9-]{0,31}", node):
        return None
    try:
        state = json.loads((directory / "runs" / job / "state.json").read_bytes())
        folder = Path(state["socket_dir"])
        info = folder.lstat()
        if (state["display"] and node in state["processes"] and folder.name.startswith("pmvm-")
                and info.st_uid == os.getuid() and not info.st_mode & 0o077
                and [info.st_dev, info.st_ino] == state["socket_identity"]):
            return folder / f"{node}.tty"
    except (OSError, KeyError, TypeError, ValueError):
        return None
    return None


class SerialConsole(QPlainTextEdit):
    def __init__(self):
        super().__init__()
        self.setReadOnly(True)
        self.setObjectName("serialTerminal")
        self.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByKeyboard
            | Qt.TextInteractionFlag.TextSelectableByMouse
        )
        bind(self, "setPlaceholderText", "vm.terminal.wait")
        self.setUndoRedoEnabled(False)
        self.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
        self.setMaximumBlockCount(2000)
        bind(self, "setAccessibleName", "vm.terminal")
        self.sock = None
        self.path = None
        self.timer = QTimer(self)
        self.timer.setInterval(35)
        self.timer.timeout.connect(self.receive)

    def attach(self, path: Path | None):
        if self.path == path:
            return
        self.timer.stop()
        if self.sock:
            self.sock.close()
        self.sock = self.path = None
        self.clear()
        if not path:
            return
        self.decoder = codecs.getincrementaldecoder("utf-8")("replace")
        self.escape = ""
        self.transient = False
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.setblocking(False)
        self.path = path
        try:
            self.sock.connect(str(path))
        except OSError:
            self.disconnected()
            return
        self.timer.start()
        self.setFocus()

    def disconnected(self):
        self.attach(None)
        self.setPlainText(tr("vm.terminal.closed"))

    def receive(self):
        try:
            data = self.sock.recv(16384)
        except BlockingIOError:
            return
        except OSError:
            data = b""
        if not data:
            self.disconnected()
            return
        text = self.escape + self.decoder.decode(data)
        partial = re.search(r"\x1b(?:\[[0-9;?]*)?\Z", text)
        self.escape = partial.group() if partial else ""
        if partial:
            text = text[:partial.start()]
        # apk перерисовывает индикатор между сохранением и возвратом курсора.
        # Не копируем каждое обновление прогресса в историю команд.
        chunks = []
        for segment in re.split(r"(\x1b[78])", text):
            if segment in ("\x1b7", "\x1b8"):
                self.transient = segment == "\x1b7"
            elif not self.transient:
                chunks.append(segment)
            elif "\n" in segment:
                self.transient = False
                chunks.append(segment)
        text = re.sub(r"\x1b\[[0-9;?]*[a-zA-Z]", "", "".join(chunks)).replace("\r", "")
        follow = self.verticalScrollBar().value() == self.verticalScrollBar().maximum()
        cursor = self.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        for i, part in enumerate(text.split("\b")):
            if i and cursor.positionInBlock():
                cursor.deletePreviousChar()
            cursor.insertText(part)
        if follow and not self.textCursor().hasSelection():
            self.setTextCursor(cursor)
            self.ensureCursorVisible()

    def send(self, text):
        if self.sock and text:
            try:
                self.sock.sendall(text.encode())
            except OSError:
                self.disconnected()
        self.setFocus()

    def paste_line(self):
        text = QApplication.clipboard().text().rstrip("\r\n")
        if text and text.isprintable() and len(text.encode()) <= 4096:
            self.send(text)
        else:
            from PySide6.QtWidgets import QToolTip

            QToolTip.showText(self.mapToGlobal(self.rect().center()), tr("vm.paste.hint"), self)

    def focusNextPrevChild(self, next_):  # noqa: N802
        if self.sock and next_:
            return False
        return super().focusNextPrevChild(next_)

    def keyPressEvent(self, event):  # noqa: N802
        if (self.sock and event.modifiers() == Qt.KeyboardModifier.ControlModifier
                and Qt.Key.Key_A <= event.key() <= Qt.Key.Key_Z):
            self.send(chr(event.key() - Qt.Key.Key_A + 1))
            return
        if event.modifiers() == (Qt.KeyboardModifier.ControlModifier
                                 | Qt.KeyboardModifier.ShiftModifier):
            if event.key() == Qt.Key.Key_C:
                self.copy()
                return
            if event.key() == Qt.Key.Key_V:
                self.paste_line()
                return
        keys = {
            Qt.Key.Key_Return: "\r", Qt.Key.Key_Enter: "\r", Qt.Key.Key_Backspace: "\x7f",
            Qt.Key.Key_Up: "\x1b[A", Qt.Key.Key_Down: "\x1b[B", Qt.Key.Key_Right: "\x1b[C",
            Qt.Key.Key_Left: "\x1b[D", Qt.Key.Key_Tab: "\t",
            Qt.Key.Key_Home: "\x01", Qt.Key.Key_End: "\x05", Qt.Key.Key_Delete: "\x1b[3~",
        }
        text = keys.get(event.key(), event.text())
        if not self.sock or not text:
            super().keyPressEvent(event)
            return
        self.send(text)


class ConsolePanel(QWidget):
    def __init__(self):
        super().__init__()
        layout = QVBoxLayout(self)
        bar = QHBoxLayout()
        self.terminal = SerialConsole()
        bar.addWidget(label("vm.terminal", wrap=True), 1)
        for key, handler in (
            ("vm.enter", lambda: self.terminal.send("\r")),
            ("vm.copy", self.terminal.copy),
            ("vm.paste", self.terminal.paste_line),
            ("console.clear", self.terminal.clear),
        ):
            control = button(key, "quiet")
            control.setAutoDefault(False)
            control.clicked.connect(handler)
            bar.addWidget(control)
            if key == "vm.copy":
                control.setEnabled(False)
                self.terminal.copyAvailable.connect(control.setEnabled)
        layout.addLayout(bar)
        layout.addWidget(self.terminal, 1)
        layout.addWidget(label("vm.terminal.keys", name="muted", wrap=True))


class ConsoleWindow(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowFlag(Qt.WindowType.WindowMaximizeButtonHint)
        self.resize(960, 600)
        panel = ConsolePanel()
        self.terminal = panel.terminal
        QVBoxLayout(self).addWidget(panel)
        self.finished.connect(lambda: self.terminal.attach(None))

    def connect_guest(self, row):
        self.setWindowTitle(f"{row['name']} · {row['ip']} · {tr('page.console.title')}")
        self.show()
        self.raise_()
        self.activateWindow()
        self.terminal.attach(Path(row["tty"]))
        self.terminal.setFocus()
