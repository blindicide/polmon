"""Проверки ввода через настоящее локальное соединение без загрузки ВМ."""

import socket

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from polmon.client.pages.serial_console import ConsoleWindow


@pytest.mark.skipif(not hasattr(socket, "AF_UNIX"), reason="Требуется локальный сокет")
def test_console_keyboard_and_paste(qtbot, tmp_path):
    path = tmp_path / "vm.tty"
    with socket.socket(socket.AF_UNIX) as server:
        server.bind(str(path))
        server.listen()
        server.settimeout(2)
        window = ConsoleWindow(None)
        qtbot.addWidget(window)
        window.connect_guest({"name": "alpha", "ip": "192.168.239.11", "tty": str(path)})
        with server.accept()[0] as guest:
            guest.settimeout(2)
            terminal = window.terminal
            guest.sendall(b"alpha:~# \x1b[")
            qtbot.waitUntil(lambda: "alpha" in terminal.toPlainText())
            guest.sendall(b"6nhello\r\n")
            qtbot.waitUntil(lambda: "hello" in terminal.toPlainText())
            assert terminal.toPlainText() == "alpha:~# hello\n"
            ctrl = Qt.KeyboardModifier.ControlModifier
            shift = Qt.KeyboardModifier.ShiftModifier
            QApplication.clipboard().setText("apk add tree\n")
            qtbot.keyClick(terminal, Qt.Key.Key_V, ctrl | shift)
            qtbot.keyClick(terminal, Qt.Key.Key_Tab)
            qtbot.keyClick(terminal, Qt.Key.Key_C, ctrl)
            qtbot.keyClick(terminal, Qt.Key.Key_Return)
            assert guest.recv(128) == b"apk add tree\t\x03\r"
            assert "apk" not in terminal.toPlainText()
            window.close()
            assert guest.recv(1) == b""
