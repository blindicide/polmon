"""Сверка пяти скачанных пакетов POLMON с архивом конкретной ревизии."""

import argparse
import hashlib
import json
import tarfile
import zipfile
from pathlib import Path

from polmon.api.vm import IMAGE_NAME, MANIFEST


def verify(directory, archive):
    files = {}
    for line in (archive / "package-sha256.txt").read_text("utf-8").splitlines():
        expected, name = line.split("  ", 1)
        path = Path(name)
        suffix = ".tar.gz" if name.endswith(".tar.gz") else path.suffix
        platform = "windows" if suffix in {".zip", ".exe"} else "linux"
        if path.parent != Path(platform) or suffix in files:
            raise ValueError(f"Недопустимая запись: {name}")
        with (directory / path).open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != expected:
                raise ValueError(f"Контрольная сумма не совпадает: {name}")
        files[suffix] = directory / path
    if files.keys() != {".deb", ".rpm", ".tar.gz", ".exe", ".zip"}:
        raise ValueError("Требуются пять форм поставки")
    with zipfile.ZipFile(files[".zip"]) as package:
        if package.testzip() is not None or not any(n.endswith(".exe") for n in package.namelist()):
            raise ValueError("Ошибка проверки ZIP")
        print(f"ZIP: проверено записей: {len(package.infolist())}")
    with tarfile.open(files[".tar.gz"]) as package:
        image, = [m for m in package if m.name.endswith(f"/_internal/vm/{IMAGE_NAME}")]
        if not image.isfile() or image.mode & 0o222:
            raise ValueError("Требуется обычный файл диска только для чтения")
        with package.extractfile(image) as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != MANIFEST["sha256"]:
                raise ValueError("Изменён вложенный образ Alpine")
        binary, = [m for m in package if m.name.endswith("/polmon-client")]
        manifest = json.loads((archive / "client-limit/manifest.json").read_bytes())
        with package.extractfile(binary) as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != manifest["binary_sha256"]:
                raise ValueError("Измерения относятся к другому исполняемому файлу")
    print("Сверены пять файлов поставки и образ Alpine внутри архива Linux")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("archive", type=Path)
    args = parser.parse_args()
    verify(args.directory, args.archive)
