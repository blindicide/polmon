"""Import a reviewed Alpine cloud image into a local content-addressed library."""

import argparse
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "addons/l1-vm/src"))

from polmon_l1_vm.images import ImageManifest, VMError, acquire_image, verify_image  # noqa: E402

from polmon.backends.namespace.runner import CommandRunner  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("library", type=Path)
    args = parser.parse_args()
    if args.source.is_symlink() or not args.source.is_file():
        parser.error("expected a regular local qcow2 file")
    if args.manifest.stat().st_size > 16384:
        parser.error("manifest too large")
    manifest = ImageManifest.model_validate_json(args.manifest.read_bytes())
    library = args.library.resolve()
    library.mkdir(mode=0o700, parents=True, exist_ok=True)
    target = library / manifest.sha256
    if target.exists() or target.is_symlink():
        parser.error("library entry already exists")
    with tempfile.TemporaryDirectory(dir=library) as staging:
        base = Path(staging) / "base.qcow2"
        acquire_image(base, manifest, opener=lambda _: args.source.open("rb"))
        info = verify_image(base, manifest, CommandRunner())
        record = Path(staging) / "manifest.json"
        record.write_text(manifest.model_dump_json(indent=2) + "\n", "utf-8")
        record.chmod(0o444)
        Path(staging).rename(target)
    print(json.dumps({"directory": str(target), "image": info, "boot_verified": False}))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, VMError) as error:
        raise SystemExit(str(error)) from None
