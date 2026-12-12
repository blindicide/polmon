"""Минимальный клиент QMP: одна команда на соединение, с ограничениями по времени и объёму."""

from __future__ import annotations

import json
import socket
import time

from polmon_l1_vm.images import VMError

MAX_BYTES = 65_536


def _connect(path: str, timeout: float) -> socket.socket:
    family = getattr(socket, "AF_UNIX", None)
    if family is None:
        raise OSError("Unix sockets are unavailable")
    stream = socket.socket(family, socket.SOCK_STREAM)
    try:
        stream.settimeout(timeout)
        stream.connect(path)
    except OSError:
        stream.close()
        raise
    return stream


def command(
    path: str, name: str, *, timeout: float = 3.0, arguments: dict | None = None
) -> object:
    deadline = time.monotonic() + timeout
    received = 0
    try:
        with _connect(path, timeout) as stream:
            reader = stream.makefile("rb")

            def message() -> dict:
                nonlocal received
                while time.monotonic() < deadline:
                    stream.settimeout(max(0.001, deadline - time.monotonic()))
                    line = reader.readline(MAX_BYTES + 1)
                    received += len(line)
                    if not line or received > MAX_BYTES:
                        raise VMError("vm.qmp_failed")
                    result = json.loads(line)
                    if not isinstance(result, dict):
                        raise VMError("vm.qmp_failed")
                    return result
                raise VMError("vm.qmp_timeout")

            message()  # приветствие сервера
            stream.sendall(b'{"execute":"qmp_capabilities"}\n')
            while "return" not in (reply := message()):
                if "error" in reply:
                    raise VMError("vm.qmp_failed")
            request = {"execute": name}
            if arguments is not None:
                request["arguments"] = arguments
            stream.sendall(json.dumps(request).encode() + b"\n")
            while True:
                reply = message()
                if "return" in reply:
                    return reply["return"]
                if "error" in reply:
                    raise VMError("vm.qmp_failed")
    except (OSError, ValueError) as error:
        raise VMError("vm.qmp_failed") from error


def checkpoint(path: str, *, restore: bool) -> None:
    """Fixed internal QCOW2 checkpoint; monitor diagnostics can accompany QMP success."""
    action = "loadvm" if restore else "savevm"
    response = command(
        path, "human-monitor-command", timeout=45,
        arguments={"command-line": f"{action} polmon-initial"},
    )
    if not isinstance(response, str) or response.strip():
        raise VMError("vm.checkpoint_failed")
