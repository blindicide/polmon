"""Проверка двух независимых машин через тот же канал, что использует Qt."""

import json
import os
import socket
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager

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


@contextmanager
def library_session(tmp_path):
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
            yield request
        finally:
            proc.stdin.close()
            proc.wait(timeout=10)
        assert proc.returncode == 0


def _wait_for_network(peer, ping, start):
    while time.monotonic() - start < 90:
        if b"1 packets received" in exchange(peer, ping, b":~#"):
            return time.monotonic() - start
        time.sleep(.5)
    raise TimeoutError("Не получен ответ ICMP после повторного запуска")


def _short_transfer(first, second):
    exchange(first, b"iperf3 -s -1 -B 192.168.239.11", b"Server listening")
    output = exchange(second, b"iperf3 -c 192.168.239.11 -t 5 -b 1M", b":~#")
    assert b"receiver" in output and b"error" not in output, output
    assert b"receiver" in exchange(first, b"", b":~#")


@pytest.mark.skipif(os.getenv("POLMON_GUI_KVM") != "1", reason="Требуется KVM")
@pytest.mark.parametrize("shutdown", ["poweroff", "stop"])
@pytest.mark.parametrize("transfer", [
    False, pytest.param(True, marks=pytest.mark.skipif(
        os.getenv("POLMON_GUI_TOOLS") != "1", reason="Требуется образ Alpine Tools"
    )),
], ids=["idle", "iperf3"])
def test_console_after_power_cycle(tmp_path, shutdown, transfer):
    log = tmp_path / "alpha" / "boot.log"
    with library_session(tmp_path) as request:
        for name in ("alpha", "bravo"):
            request("create", name, memory_mb=256, vcpus=1, disk_mb=1536)
            rows = request("start", name)
        with login(rows[0]) as first, login(rows[1]) as second:
            exchange(first, b"echo saved >/root/marker; sync", b":~#")
            ping = b"ping -c 1 -W 1 192.168.239.11"
            assert b"1 packets received" in exchange(second, ping, b":~#")
            if transfer:
                _short_transfer(first, second)
            if shutdown == "poweroff":
                first.sendall(b"poweroff\r")
                deadline = time.monotonic() + 60
                while request("list")[0]["tty"]:
                    assert time.monotonic() < deadline, "Не завершилось выключение гостя"
                    time.sleep(.5)
            else:
                request("stop", "alpha")
            (tmp_path / "first-boot.log").write_bytes(log.read_bytes())
            assert b"100% packet loss" in exchange(second, ping, b":~#")
            start = time.monotonic()
            restarted, peer = request("start", "alpha")
            assert peer["tty"] == rows[1]["tty"] and restarted["uuid"] == rows[0]["uuid"]
            print(shutdown, "ttyS1", time.monotonic() - start)
            with ThreadPoolExecutor(max_workers=1) as pool:
                network = pool.submit(_wait_for_network, second, ping, start)
                try:
                    with login(restarted) as again:
                        print(shutdown, "login", time.monotonic() - start)
                        assert b"saved" in exchange(again, b"cat /root/marker", b":~#")
                except (TimeoutError, ConnectionError, AssertionError):
                    print(log.read_text(errors="replace")[-1500:])
                    if network.done() and network.exception() is None:
                        print(shutdown, "ICMP", network.result())
                    raise
                else:
                    print(shutdown, "ICMP", network.result())
    assert all(not os.path.exists(row["tty"]) for row in rows)


@pytest.mark.skipif(os.getenv("POLMON_GUI_KVM") != "1", reason="Требуется KVM")
def test_independent_guests(tmp_path):
    with library_session(tmp_path) as request:
        for name in ("alpha", "bravo"):
            request("create", name, memory_mb=256, vcpus=1, disk_mb=1536)
            rows = request("start", name)
        with login(rows[0]) as first, login(rows[1]) as second:
            if os.getenv("POLMON_GUI_TOOLS") == "1":
                assert not rows[0]["nat"]
                assert b"default" not in exchange(first, b"ip -4 route", b":~#")
                for cmd in (b"ip ss tc tracepath dig host curl wget ethtool iperf3",
                            b"bash nano less tree jq htop ps find file unzip tar"):
                    output = exchange(first, b"for c in " + cmd +
                                      b"; do command -v $c || echo MISSING; done", b":~#")
                    assert b"\nMISSING" not in output
                    for item in cmd.split():
                        assert b"/" + item + b"\r" in output, output
                assert b"tree v" in exchange(first, b"tree --version", b":~#")
                assert b"curl " in exchange(first, b"curl --version", b":~#")
            exchange(first, b"echo persistent >/root/marker; sync", b":~#")
            exchange(second, b"ping -c 1 192.168.239.11", b"1 packets received")
            stopped = request("stop", "alpha")
            assert stopped[1]["tty"] == rows[1]["tty"] and stopped[1]["rx"]
            exchange(second, b"hostname", b"bravo")
            request("edit", "alpha", memory_mb=384, vcpus=1, disk_mb=1536, nat=True)
            updated = request("start", "alpha")[0]
            assert updated["uuid"] == rows[0]["uuid"] and updated["memory_mb"] == 384
            with login(updated) as again:
                assert b"persistent" in exchange(again, b"cat /root/marker", b":~#")
                routes = exchange(again, b"ip -4 route", b":~#")
                assert b"default via 10.180.128.2 dev eth1" in routes
                assert b"10.180.128.0/17" in routes and b"192.168.239.0/24" in routes
                assert updated["nat_ip"].encode() in routes
                ping = exchange(again, b"ping -c 1 192.168.239.12", b":~#")
                assert b"1 packets received" in ping
                if os.getenv("POLMON_GUI_APK") == "1":
                    output = exchange(again, b"apk add --no-cache figlet; sync", b":~#")
                    assert b"Installing figlet" in output and b"OK:" in output
            request("stop", "alpha")
            request("edit", "alpha", memory_mb=384, vcpus=1, disk_mb=1536, nat=False)
            offline = request("start", "alpha")[0]
            with login(offline) as isolated:
                routes = exchange(isolated, b"ip -4 route", b":~#")
                assert b"default" not in routes and b"eth1" not in routes
                assert b"192.168.239.0/24" in routes and not offline["nat_ip"]
                if os.getenv("POLMON_GUI_APK") == "1":
                    assert b"/figlet" in exchange(isolated, b"command -v figlet", b":~#")
    assert all(not os.path.exists(row["tty"]) for row in rows)


@pytest.mark.skipif(os.getenv("POLMON_GUI_KVM") != "1", reason="Требуется KVM")
def test_library_dialog(window, qtbot, tmp_path):
    from PySide6.QtCore import Qt, QTimer
    from PySide6.QtWidgets import QApplication, QCheckBox, QComboBox

    dialog = window.pages["vm"].library
    dialog.open_library(tmp_path)
    qtbot.waitUntil(lambda: not dialog.pending)
    dialog.send("create", "workstation", memory_mb=256, vcpus=1, disk_mb=1536)
    qtbot.waitUntil(dialog.buttons["start"].isEnabled, timeout=10000)
    assert not dialog.selected()["nat"]
    assert dialog.selected()["cpu_millicores"] == 1000
    budget = 250 if os.getenv("POLMON_GUI_QUOTA") == "1" else 1000

    def enable_nat():
        editor = QApplication.activeModalWidget()
        checkbox = editor.findChild(QCheckBox, "vmNat")
        checkbox.click()
        cpu = editor.findChild(QComboBox, "vmCpuBudget")
        assert cpu.currentData() == 1000 and cpu.itemData(0) == 250
        cpu.setCurrentIndex(cpu.findData(budget))
        editor.accept()

    QTimer.singleShot(0, enable_nat)
    dialog.buttons["edit"].click()
    qtbot.waitUntil(lambda: dialog.selected().get("nat") is True)
    assert dialog.selected()["cpu_millicores"] == budget
    dialog.buttons["start"].click()
    qtbot.waitUntil(lambda: "workstation" in dialog.consoles or bool(dialog.message.text())
                    and not dialog.pending, timeout=10000)
    assert "workstation" in dialog.consoles, dialog.message.text()
    console = dialog.consoles["workstation"]
    terminal = console.terminal
    assert console.isVisible() and terminal.sock is not None
    qtbot.waitUntil(lambda: "login:" in terminal.toPlainText(), timeout=180000)
    for text, expected in (("root", "Password:"), ("root", "workstation:~#")):
        qtbot.keyClicks(terminal, text)
        qtbot.keyClick(terminal, Qt.Key.Key_Return)
        qtbot.waitUntil(lambda e=expected: e in terminal.toPlainText(), timeout=10000)
    console.close()
    assert not dialog.consoles and dialog.active
    dialog.buttons["console"].click()
    assert dialog.consoles["workstation"].terminal.sock is not None
    dialog.close()
    assert dialog.active and not dialog.consoles
    dialog.shutdown()
    dialog.open_library(tmp_path)
    qtbot.waitUntil(dialog.buttons["edit"].isEnabled, timeout=10000)
    assert dialog.selected()["name"] == "workstation" and not dialog.active
    assert dialog.selected()["nat_ip"] == "10.180.128.11"
    assert dialog.selected()["cpu_millicores"] == budget
    dialog.send("delete", "workstation")
    qtbot.waitUntil(lambda: not dialog.rows)
    assert not (tmp_path / "workstation").exists()
