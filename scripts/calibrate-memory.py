"""Оценить профиль памяти по серии измерений и сохранить контрольные ошибки."""

import argparse
import hashlib
import json
from pathlib import Path

from polmon.research.calibration import Study


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("study", type=Path, help="Серия измерений JSON")
    parser.add_argument("output", type=Path, help="Новый каталог результатов")
    args = parser.parse_args()
    try:
        raw = args.study.read_bytes()
        result = Study.model_validate_json(raw).evaluate()
        result["input_sha256"] = hashlib.sha256(raw).hexdigest()
        args.output.mkdir()
        for name, data in [("evaluation", result), ("profile", result["profile"])]:
            (args.output / f"{name}.json").write_text(
                json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n", "utf-8"
            )
    except (OSError, ValueError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
