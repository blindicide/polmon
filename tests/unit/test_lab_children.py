import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="Linux child subreaper")
SCRIPT = Path(__file__).parents[2] / "scripts/check-lab-children.py"


def test_guard_distinguishes_orphaned_grandchild_from_unrelated_process():
    unrelated = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(20)"])
    try:
        clean = subprocess.run([sys.executable, SCRIPT, sys.executable, "-c", "exit(2)"])
        assert clean.returncode == 2 and unrelated.poll() is None
        command = (
            "import subprocess,sys;"
            "subprocess.Popen([sys.executable,'-c','import time; time.sleep(0.5)'],"
            "start_new_session=True)"
        )
        wrapper = (
            "import runpy,sys;"
            "exit(runpy.run_path(sys.argv[1])['supervise'](sys.argv[2:], grace=0.05))"
        )
        leak = subprocess.run(
            [sys.executable, "-c", wrapper, SCRIPT, sys.executable, "-c", command],
            capture_output=True, timeout=5,
        )
        assert leak.returncode == 1 and b"FAIL:" in leak.stderr
        assert unrelated.poll() is None
    finally:
        unrelated.terminate()
        unrelated.wait()
