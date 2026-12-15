"""Оценить профиль памяти по серии измерений и сохранить контрольные ошибки."""

import argparse
import hashlib
import json
from html import escape
from pathlib import Path

from polmon.research.calibration import Study


def residuals(result):
    """Парные ошибки по контрольным запускам; отрицательные значения — недооценка."""
    rows = result["test"]
    keys = ("predicted_bytes", "with_margin_bytes")
    errors = [abs(row[k] - row["measured_bytes"]) for row in rows
              if row["status"] != "unsupported" for k in keys]
    bound = max(1, max(errors, default=0))
    divisor, unit = (2**20, "МиБ") if bound >= 2**20 else (1024, "КиБ")
    height = 172 + 29 * len(rows)
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="960" height="{height}" '
        f'viewBox="0 0 960 {height}" font-family="sans-serif" font-size="14" fill="#162536">',
        '<rect width="100%" height="100%" fill="white"/>',
        f'<text x="20" y="28" font-size="19">Прогноз минус измерение, {unit} · '
        'контрольные запуски</text>',
        '<circle cx="26" cy="54" r="5" fill="#126bb0"/><text x="40" y="59">Без запаса</text>',
        '<rect x="163" y="49" width="10" height="10" fill="#ae4816"/>'
        '<text x="181" y="59">С запасом</text>',
        '<text x="320" y="59">Слева от нуля — недооценка · * вне диапазона обучения</text>',
    ]
    for tick in range(-2, 3):
        x = 575 + tick * 165
        color = "#162536" if tick == 0 else "#cbd5df"
        parts.append(f'<path d="M{x} 95 V{height-61}" stroke="{color}"/>')
        parts.append(f'<text x="{x}" y="84" text-anchor="middle">{tick*bound/divisor/2:.4g}</text>')
    for i, row in enumerate(rows):
        y = 110 + i * 29
        name = escape(row["run"]) + (" *" if row["status"] == "extrapolated" else "")
        parts.append(f'<text x="20" y="{y+5}">{name}</text>')
        if row["status"] == "unsupported":
            parts.append(f'<text x="250" y="{y+5}">Условия не поддержаны</text>')
            continue
        a, b = [575 + 330 * (row[k] - row["measured_bytes"]) / bound for k in keys]
        parts.extend([
            f'<path d="M{a:.3f} {y} H{b:.3f}" stroke="#607080"/>',
            f'<circle cx="{a:.3f}" cy="{y}" r="6" fill="#126bb0"/>',
            f'<rect x="{b-4:.3f}" y="{y-4}" width="8" height="8" fill="#ae4816"/>',
        ])
    parts.append(f'<text x="20" y="{height-23}">SHA-256: {result["input_sha256"]}</text></svg>')
    return "\n".join(parts) + "\n"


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
        (args.output / "errors.svg").write_text(residuals(result), "utf-8")
        for name, data in [("evaluation", result), ("profile", result["profile"])]:
            (args.output / f"{name}.json").write_text(
                json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n", "utf-8"
            )
    except (OSError, ValueError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
