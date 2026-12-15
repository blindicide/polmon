"""Контроль дерева процессов одного испытания Linux, включая осиротевших потомков."""

import ctypes
import os
import subprocess
import sys
import time
from pathlib import Path

PR_SET_CHILD_SUBREAPER = 36


def supervise(command: list[str], grace: float = 5) -> int:
    # После выхода родителя его потомки переходят к этому процессу, а не к PID 1.
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(PR_SET_CHILD_SUBREAPER, 1, 0, 0, 0) != 0:
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code))
    with subprocess.Popen(command) as process:
        while process.returncode is None:
            pid, status = os.waitpid(-1, 0)
            if pid == process.pid:
                process.returncode = os.waitstatus_to_exitcode(status)
        code = process.returncode
    deadline = time.monotonic() + grace
    while True:
        try:
            pid, _ = os.waitpid(-1, os.WNOHANG)
        except ChildProcessError:
            return code if code >= 0 else 128 - code
        if pid:
            continue
        if time.monotonic() >= deadline:
            children = Path(f"/proc/self/task/{os.getpid()}/children").read_text().strip()
            print(f"FAIL: после испытания остались дочерние процессы: {children}", file=sys.stderr)
            return 1
        time.sleep(0.05)


if __name__ == "__main__":
    raise SystemExit(supervise(sys.argv[1:]))
