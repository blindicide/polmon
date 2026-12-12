"""Observed vs predicted RSS on withheld L0 sizes; no refitting."""

import argparse
import hashlib
import json
import math
from pathlib import Path


def chart(root: Path) -> str:
    data = json.loads((root / "evaluation.json").read_text())
    raw = (root / "measurements.jsonl").read_bytes()
    if hashlib.sha256(raw).hexdigest() != data["sha256"]:
        raise ValueError("evaluation does not match the measurement table")
    runs = [json.loads(line) for line in raw.splitlines()]
    panels = []
    maximum = 0
    for split, label in (("interpolation", "Интерполяция"), ("extrapolation", "Экстраполяция")):
        for key, title in (("endpoints_only", "только узлы"), ("joint", "четыре признака")):
            result = data["evaluation"][split][key]
            model = result["model"]
            points = []
            for index in result["test_indices"]:
                row = runs[index]
                if row["features"]["l0"] in result["training_sizes"]:
                    raise ValueError("training size in test records")
                x = row["incremental_memory_bytes"] / 1024
                y = (model["fixed"] + sum(
                    row["features"][k] * b for k, b in model["coefficients"].items()
                )) / 1024
                points.append((x, y))
                maximum = max(maximum, x, y)
            panels.append((f"{label}: {title}", points))
    bound = max(1, math.ceil(maximum / 256)) * 256
    parts = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="920" height="960" '
        'viewBox="0 0 920 960" fill="#162536" font-family="sans-serif" font-size="14">',
        '<rect width="920" height="960" fill="white"/>',
        '<text x="30" y="32" font-size="20">'
        'Прирост RSS · проверка на отложенных размерах L0</text>',
        '<text x="30" y="58">По горизонтали — измерение, по вертикали — прогноз без запаса '
        '(КиБ). Диагональ — точное совпадение.</text>',
    ]
    for i, (name, points) in enumerate(panels):
        x0, y0 = 85 + (i % 2) * 440, 450 + (i // 2) * 425
        parts += [
            f'<text x="{x0}" y="{y0-350}" font-size="16">{name} · n={len(points)}</text>',
            f'<path d="M{x0} {y0-330}v330h330" stroke="#162536" fill="none"/>',
            f'<path d="M{x0} {y0}l330 -330" stroke="#65788c" stroke-dasharray="6 4"/>',
        ]
        for tick in range(5):
            position, value = 330 * tick / 4, round(bound * tick / 4)
            parts += [
                f'<text x="{x0+position}" y="{y0+22}" text-anchor="middle">{value}</text>',
                f'<text x="{x0-10}" y="{y0-position+4}" text-anchor="end">{value}</text>',
            ]
        for x, y in points:
            parts.append(
                f'<circle cx="{x0+330*x/bound:.3f}" cy="{y0-330*y/bound:.3f}" '
                'r="3.5" fill="#006d77" fill-opacity="0.45"/>'
            )
    parts.append(f'<text x="30" y="939" font-size="13">SHA-256: {data["sha256"]}</text></svg>')
    return "\n".join(parts) + "\n"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    directory = parser.parse_args().directory
    (directory / "predictions.svg").write_text(chart(directory), "utf-8")
