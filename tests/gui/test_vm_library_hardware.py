"""Проверка двух независимых машин через тот же канал, что использует Qt."""

import json
import os
import socket
import subprocess

import pytest

from polmon.api.vm import addon_command, addon_environment


def exchange(sock, text, expected):
    sock.sendall(text + b"\r")
    data = b""
    while expected not in data:
        block = sock.recv(4096)
        assert block, data
        data += block
    return data


def login(row):
    sock = socket.socket(socket.AF_UNIX)
    sock.settimeout(90)
    sock.connect(row["tty"])
    exchange(sock, b"", b"login:")
    exchange(sock, b"root", b"Password:")
    exchange(sock, b"root", b":~#")
    return sock


@pytest.mark.skipif(os.getenv("POLMON_GUI_KVM") != "1", reason="Требуется KVM")
def test_independent_guests(tmp_path):
    command = addon_command("library", "--directory", str(tmp_path))
    if client := os.getenv("POLMON_LIBRARY_CLIENT"):
        command = [client, "--run-vm", "library", "--directory", str(tmp_path)]
    with subprocess.Popen(command, env=addon_environment(), stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, text=True) as proc:
        def request(action, name="", **kwargs):
            print(json.dumps(dict(action=action, name=name, **kwargs)), file=proc.stdin, flush=True)
            result = json.loads(proc.stdout.readline())
            assert not result["error"], (result, [p.read_text()[-500:]
                                                  for p in tmp_path.glob("*/boot.log")])
            return result["machines"]

        try:
            for name in ("alpha", "bravo"):
                request("create", name, memory_mb=256, vcpus=1, disk_mb=1536)
                rows = request("start", name)
            with login(rows[0]) as first, login(rows[1]) as second:
                exchange(first, b"echo persistent >/root/marker; sync", b":~#")
                exchange(second, b"ping -c 1 192.168.239.11", b"1 packets received")
                stopped = request("stop", "alpha")
                assert stopped[1]["tty"] == rows[1]["tty"] and stopped[1]["rx"]
                exchange(second, b"hostname", b"bravo")
                request("edit", "alpha", memory_mb=384, vcpus=1, disk_mb=1536)
                updated = request("start", "alpha")[0]
                assert updated["uuid"] == rows[0]["uuid"] and updated["memory_mb"] == 384
                with login(updated) as again:
                    exchange(again, b"cat /root/marker", b"persistent")
        finally:
            proc.stdin.close()
            proc.wait(timeout=10)
        assert proc.returncode == 0
        assert all(not os.path.exists(row["tty"]) for row in rows)


@pytest.mark.skipif(os.getenv("POLMON_GUI_KVM") != "1", reason="Требуется KVM")
def test_library_dialog(window, qtbot, tmp_path):
    from PySide6.QtCore import Qt

    dialog = window.pages["vm"].library
    dialog.open_library(tmp_path)
    qtbot.waitUntil(lambda: not dialog.pending)
    dialog.send("create", "workstation", memory_mb=256, vcpus=1, disk_mb=1536)
    qtbot.waitUntil(dialog.buttons["start"].isEnabled, timeout=10000)
    dialog.buttons["start"].click()
    qtbot.waitUntil(lambda: dialog.terminal.sock is not None, timeout=10000)
    qtbot.waitUntil(lambda: "login:" in dialog.terminal.toPlainText(), timeout=90000)
    for text, expected in (("root", "Password:"), ("root", "workstation:~#")):
        qtbot.keyClicks(dialog.terminal, text)
        qtbot.keyClick(dialog.terminal, Qt.Key.Key_Return)
        qtbot.waitUntil(lambda e=expected: e in dialog.terminal.toPlainText(), timeout=10000)
    dialog.close()
    assert dialog.active and dialog.terminal.sock is None
    dialog.shutdown()
    dialog.open_library(tmp_path)
    qtbot.waitUntil(dialog.buttons["edit"].isEnabled, timeout=10000)
    assert dialog.selected()["name"] == "workstation" and not dialog.active
    dialog.send("delete", "workstation")
    qtbot.waitUntil(lambda: not dialog.rows)
    assert not (tmp_path / "workstation").exists()
