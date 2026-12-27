"""Состав проверенного штатного диска Alpine без запуска и монтирования гостя."""

import argparse
import hashlib
import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "addons/l1-vm/src"))

from polmon_l1_vm.images import ImageManifest, verify_image  # noqa: E402

from polmon.api.vm import IMAGE_NAME, MANIFEST, TOOLS_IMAGE, tools_manifest  # noqa: E402
from polmon.backends.namespace.runner import CommandRunner  # noqa: E402


def inventory(tools=None):
    base = ROOT / "packaging/vm-image" / IMAGE_NAME
    manifest = MANIFEST
    if tools is not None:
        base = tools / TOOLS_IMAGE
        manifest = tools_manifest(tools / "tools.json")
    info = verify_image(base, ImageManifest.model_validate(manifest), CommandRunner())
    with tempfile.TemporaryDirectory() as work:
        disk = Path(work) / "disk.raw"
        subprocess.run(["qemu-img", "convert", "-f", "qcow2", "-O", "raw", base, disk],
                       check=True, timeout=120)
        if disk.stat().st_size != info["virtual_bytes"]:
            raise ValueError("Размер диска не совпадает с манифестом")
        raw = subprocess.check_output(
            ["debugfs", "-R", "cat /lib/apk/db/installed", disk], timeout=30
        )
    packages = {}
    for record in raw.decode("utf-8").strip().split("\n\n"):
        fields = {line[0]: line[2:] for line in record.splitlines()
                  if line.startswith(("P:", "V:", "A:", "L:"))}
        name = fields["P"]
        if name in packages:
            raise ValueError(f"Повтор имени пакета: {name}")
        packages[name] = {"version": fields["V"], "architecture": fields["A"],
                          "license": fields.get("L")}
    if not {"alpine-base", "linux-virt", "cloud-init", "python3"} <= packages.keys():
        raise ValueError("В составе образа нет обязательных компонентов")
    return {"image": base.name, "sha256": info["sha256"],
            "apk_database_sha256": hashlib.sha256(raw).hexdigest(),
            "count": len(packages), "packages": packages}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--tools", type=Path)
    args = parser.parse_args()
    result = inventory(args.tools)
    with args.output.open("x", encoding="utf-8") as stream:
        print(json.dumps(result, indent=2, sort_keys=True, ensure_ascii=False), file=stream)
    print(result["count"], result["apk_database_sha256"])
