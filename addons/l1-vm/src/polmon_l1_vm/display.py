"""Read-only, local inspection of the current run. No remote monitor or input."""

import base64
import os
import re
import tempfile
from pathlib import Path

from polmon_l1_vm import qmp
from polmon_l1_vm.host import alive
from polmon_l1_vm.images import VMError
from polmon_l1_vm.recovery import _socket_dir, read_state


def _frame(path: Path) -> dict:
    """Read QEMU's fixed binary PPM format and limit the wire image to 800×600."""
    with path.open("rb") as stream:
        if stream.readline(4) != b"P6\n":
            raise ValueError("format")
        dimensions = re.fullmatch(rb"([0-9]{1,4}) ([0-9]{1,4})\n", stream.readline(12))
        if not dimensions or stream.readline(5) != b"255\n":
            raise ValueError("header")
        width, height = map(int, dimensions.groups())
        if not 0 < width <= 4096 or not 0 < height <= 2160:
            raise ValueError("dimensions")
        step = max((width + 799) // 800, (height + 599) // 600)
        pixels = bytearray()
        for y in range(height):
            row = stream.read(width * 3)
            if len(row) != width * 3:
                raise ValueError("truncated")
            if y % step == 0:
                if step == 1:
                    pixels.extend(row)
                else:
                    for x in range(0, len(row), step * 3):
                        pixels.extend(row[x:x + 3])
        if stream.read(1):
            raise ValueError("trailing data")
    return {
        "width": (width + step - 1) // step,
        "height": (height + step - 1) // step,
        "rgb": base64.b64encode(pixels).decode("ascii"),
    }


def inspect_displays(directory: Path) -> dict:
    state = read_state(directory)
    if not state or not state.get("display"):
        return {"guests": {}}
    sockets = _socket_dir(state)
    guests = {}
    for node, identity in state["processes"].items():
        if not re.fullmatch(r"[a-z][a-z0-9-]{0,31}", node) or not alive(identity):
            continue
        log = directory / f"{node}-qemu.log"
        if log.name not in state["files"] or log.is_symlink() or not log.is_file():
            continue
        with log.open("rb") as stream:
            stream.seek(max(0, os.fstat(stream.fileno()).st_size - 16384))
            text = stream.read(16384).decode("utf-8", "replace")
        view = {"serial": "".join(c for c in text if c.isprintable() or c in "\n\t")}
        guests[node] = view
        if not sockets or not state.get("ready"):
            continue
        try:
            # В Windows кадр должен открываться по имени до выхода из контекста.
            with tempfile.NamedTemporaryFile(
                dir=sockets, suffix=".ppm", delete_on_close=False,
            ) as target:
                qmp.command(
                    str(sockets / f"{node}.qmp"), "screendump", timeout=2,
                    arguments={"filename": target.name},
                )
                view["frame"] = _frame(Path(target.name))
        except (VMError, OSError, ValueError):
            view["frame"] = None
    return {"guests": guests}
