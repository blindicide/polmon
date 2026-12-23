"""Локальная последовательная консоль без эха ввода на стороне клиента."""

import codecs
import json
import os
import re
import socket
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QFontDatabase, QTextCursor
from PySide6.QtWidgets import QPlainTextEdit

from polmon.client.i18n import tr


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
        self.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
        self.setMaximumBlockCount(2000)
        self.setAccessibleName(tr("vm.terminal"))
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
        text = re.sub(r"\x1b\[[0-9;?]*[a-zA-Z]", "", self.decoder.decode(data)).replace("\r", "")
        cursor = self.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        for i, part in enumerate(text.split("\b")):
            if i and cursor.positionInBlock():
                cursor.deletePreviousChar()
            cursor.insertText(part)
        self.setTextCursor(cursor)
        self.ensureCursorVisible()

    def keyPressEvent(self, event):  # noqa: N802
        keys = {
            Qt.Key.Key_Return: "\r", Qt.Key.Key_Enter: "\r", Qt.Key.Key_Backspace: "\x7f",
            Qt.Key.Key_Up: "\x1b[A", Qt.Key.Key_Down: "\x1b[B", Qt.Key.Key_Right: "\x1b[C",
            Qt.Key.Key_Left: "\x1b[D", Qt.Key.Key_Tab: "\t",
        }
        text = keys.get(event.key(), event.text())
        if not self.sock or not text:
            super().keyPressEvent(event)
            return
        try:
            self.sock.sendall(text.encode())
        except OSError:
            self.disconnected()
