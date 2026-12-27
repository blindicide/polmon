"""Подготовка автономной копии Alpine в одноразовой ВМ KVM."""

import argparse
import hashlib
import json
import subprocess
import tempfile
from pathlib import Path

import yaml

from polmon.api.vm import MANIFEST, bundled_image

PACKAGES = (
    "iproute2 iputils-tracepath bind-tools curl wget ethtool iperf3 "
    "bash nano less tree jq htop procps-ng coreutils findutils file unzip tar"
)


def run(*args, **kwargs):
    subprocess.run(args, check=True, **kwargs)


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def build(folder, target):
    source = bundled_image()
    if source.is_symlink() or sha(source) != MANIFEST["sha256"]:
        raise ValueError("Не совпадает контрольная сумма исходного образа")
    disk = folder / "target.raw"
    run("qemu-img", "convert", "-f", "qcow2", "-O", "raw", source, disk)
    with disk.open("r+b") as stream:
        stream.truncate(256 * 2**20)
    run("e2fsck", "-pf", disk)
    run("resize2fs", disk)
    # Исключаем выбор второго диска загрузчиком по UUID или метке корня.
    uuid = subprocess.check_output(["blkid", "-p", "-s", "UUID", "-o", "value", disk],
                                   text=True).strip()
    run("tune2fs", "-U", "random", "-L", "polmon-build", disk)
    boot = folder / "boot.qcow2"
    run("qemu-img", "create", "-q", "-f", "qcow2", "-F", "qcow2", "-b", source, boot, "768M")
    seed = folder / "seed"
    seed.mkdir()
    (seed / "meta-data").write_text("instance-id: polmon-builder\n")
    (seed / "network-config").write_text(
        "version: 1\nconfig:\n- type: physical\n  name: eth0\n  subnets: [{type: dhcp4}]\n"
    )
    script = f"""
set -eu
exec >/dev/ttyS1 2>&1
trap 'sync; poweroff' EXIT
mount /dev/vdb /mnt
test "$(stat -c %d /)" != "$(stat -c %d /mnt)"
test -f /mnt/etc/alpine-release
df -h / /mnt
apk --root /mnt --no-progress --no-cache add {PACKAGES}
df -h /mnt
umount /mnt
echo POLMON_TOOLS_OK
"""
    config = {"ssh_pwauth": False, "runcmd": [["sh", "-c", script]]}
    (seed / "user-data").write_text("#cloud-config\n" + yaml.safe_dump(config))
    iso = folder / "seed.iso"
    run("genisoimage", "-quiet", "-output", iso, "-volid", "cidata", "-joliet", "-rock", seed)
    with (target / "build.log").open("w+") as log:
        run("qemu-system-x86_64", "-machine", "pc,accel=kvm", "-cpu", "host",
            "-m", "512", "-nodefaults", "-no-user-config", "-display", "none",
            "-serial", f"file:{folder}/boot.log", "-serial", "stdio", "-no-reboot",
            "-drive", f"file={boot},if=virtio,format=qcow2",
            "-drive", f"file={disk},if=virtio,format=raw",
            "-drive", f"file={iso},if=virtio,format=raw,readonly=on",
            "-netdev", "user,id=nat,net=10.180.128.0/17,ipv6=off",
            "-device", "virtio-net-pci,netdev=nat",
            "-sandbox", "on,obsolete=deny,elevateprivileges=deny,spawn=deny,resourcecontrol=deny",
            stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, timeout=300)
        log.seek(0)
        output = log.read()
        if "POLMON_TOOLS_OK" not in output.splitlines():
            raise RuntimeError(output[-1800:])
    run("e2fsck", "-pf", disk)
    run("tune2fs", "-U", uuid, "-L", "/", disk)
    run("e2fsck", "-fn", disk)
    image = target / "alpine-tools.qcow2"
    run("qemu-img", "convert", "-f", "raw", "-O", "qcow2", disk, image)
    run("qemu-img", "check", image)
    image.chmod(0o444)
    record = {"source_sha256": MANIFEST["sha256"], "sha256": sha(image),
              "packages": PACKAGES.split()}
    (target / "tools.json").write_text(json.dumps(record, indent=2) + "\n")
    print(record)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", type=Path)
    destination = parser.parse_args().target.resolve()
    destination.mkdir(mode=0o700)
    with tempfile.TemporaryDirectory(dir=destination) as tmp:
        build(Path(tmp), destination)
