"""Проверка клиента и локального сервера в отдельной группе памяти cgroup v2."""

import argparse
import hashlib
import json
import os
import platform
import subprocess
import tempfile
from pathlib import Path

LIMITS = (512, 384, 256, 192, 160, 128, 96, 64)
REPEATS = 3
PROBE = r"""
set -eu
group=/sys/fs/cgroup$(sed -n 's/^0:://p' /proc/self/cgroup)
printf 'memory.max=%s memory.swap.max=%s\n' \
    "$(cat "$group/memory.max")" "$(cat "$group/memory.swap.max")"
exec "$@"
"""


def verify(directory):
    metadata = json.loads((directory / "manifest.json").read_bytes())
    if (metadata["limits_mib"] != list(LIMITS) or metadata["repeats"] != REPEATS
            or metadata["swap_max"] != 0):
        raise ValueError("Изменён план измерений")
    rows = [json.loads(line) for line in (directory / "raw.jsonl").read_text().splitlines()]
    passed = []
    for index, limit in enumerate(LIMITS):
        group = rows[index * REPEATS:(index + 1) * REPEATS]
        successes = 0
        for repeat, row in enumerate(group):
            if (row["limit_mib"], row["repeat"]) != (limit, repeat):
                raise ValueError("Нарушен порядок измерений")
            name = f"{limit}-{repeat}"
            log = (directory / f"{name}.txt").read_text()
            if f"memory.max={limit * 2**20} memory.swap.max=0" not in log.splitlines():
                raise ValueError(f"{name}: фактические ограничения не подтверждены")
            if row["exit_code"] != 0:
                if "Finished with result: oom-kill" not in log.splitlines():
                    raise ValueError(f"{name}: причина отказа не установлена")
                continue
            data = json.loads((directory / f"{name}.json").read_bytes())
            if ("Finished with result: success" not in log or "Memory swap peak: 0B" not in log
                    or "local-backend GUI probe: PASS" not in log
                    or data["connected"]["l0_only"] is not True
                    or data["backend_refusal"]["http_status"] != 422
                    or data["ui_refusal"]["key"] != "problem.l0_only"
                    or data["backend_killed"]["ui_key"] != "problem.local_stopped"
                    or data["disconnect"]["exit_code"] != 0
                    or data["window_closed"]["exit_code"] != 0):
                raise ValueError(f"{name}: не подтверждён цикл клиента")
            successes += 1
        if len(group) != REPEATS:
            raise ValueError("Неполная группа")
        if successes == REPEATS:
            passed.append(limit)
        else:
            if len(rows) != (index + 1) * REPEATS:
                raise ValueError("Лишние измерения после первого неполного успеха")
            return {"passed_mib": passed, "lower_mib": limit, "lower_passes": successes}
    if len(rows) != len(LIMITS) * REPEATS:
        raise ValueError("Неверное число измерений")
    return {"passed_mib": passed, "lower_mib": None, "lower_passes": None}


def measure(executable, directory):
    directory.mkdir(mode=0o700)
    with executable.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    metadata = {"binary_sha256": digest, "platform": platform.platform(),
                "limits_mib": LIMITS, "repeats": REPEATS, "swap_max": 0}
    (directory / "manifest.json").write_text(json.dumps(metadata, indent=2) + "\n")
    with (directory / "raw.jsonl").open("x") as stream:
        for limit in LIMITS:
            failed = False
            for repeat in range(REPEATS):
                name = f"{limit}-{repeat}"
                with tempfile.TemporaryDirectory() as home:
                    command = [
                        "systemd-run", "--user", "--wait", "--collect", "--pipe",
                        "-p", f"MemoryMax={limit}M", "-p", "MemorySwapMax=0",
                        "-p", "RuntimeMaxSec=120", "-p", "WorkingDirectory=" + home,
                        "/usr/bin/env", "-i", f"HOME={home}", "PATH=/usr/bin:/bin",
                        "LANG=C.UTF-8", "QT_QPA_PLATFORM=offscreen",
                        "/bin/sh", "-c", PROBE, "probe", str(executable),
                        "--local-backend-gui-probe", str(directory / f"{name}.json"),
                    ]
                    with (directory / f"{name}.txt").open("xb") as log:
                        result = subprocess.run(command, stdout=log, stderr=subprocess.STDOUT,
                                                env={**os.environ, "LC_ALL": "C"}, timeout=150)
                print(json.dumps({"limit_mib": limit, "repeat": repeat,
                                  "exit_code": result.returncode}), file=stream, flush=True)
                failed |= result.returncode != 0
            if failed:
                break


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--client", type=Path, help="Запустить измерение с указанным клиентом")
    args = parser.parse_args()
    if args.client:
        measure(args.client.resolve(strict=True), args.directory.resolve())
    print(json.dumps(verify(args.directory)))
