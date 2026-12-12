"""Write independent reference evidence. Exit nonzero after retaining any negative results."""

import argparse
import json
from pathlib import Path

from polmon.scenarios.references import run_references


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    target = parser.parse_args().directory
    result = run_references()
    target.mkdir(parents=True, exist_ok=True)
    (target / "runs.json").write_text(
        json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    lines = [
        "# Эталонные опыты POLMON", "",
        "Воспроизведение: `.venv/bin/python scripts/evaluate-references.py <каталог>`.",
        "Исходные данные и время каждого прогона: [runs.json](runs.json).", "",
        "Каждый опыт L0 начинается с двух новых узлов n1 и n2, пустых очередей и кэша."
        " Сегмент a общий, кроме опыта сегментации. Узлы удаляются после каждого опыта.",
        "Трассы — заданные массивы наблюдений, а не измерения действующей сети."
        " Результат положителен при точном совпадении всех показателей и успешной очистке.",
        "Эти опыты не подтверждают работу гостевых ОС или средств защиты.", "",
    ]
    for row in result["runs"]:
        origin = "модель L0" if row["source"] == "l0" else "синтетическая трасса"
        lines += [
            f"## {row['id']} · {origin}", "", row["theory"]["ru"], "", row["theory"]["en"], "",
            f"`{row['diagram']}`", "",
            f"- Начальные условия: `{json.dumps(row['inputs'])}`",
            f"- Ожидание: `{json.dumps(row['expected'])}`",
            f"- Наблюдение: `{json.dumps(row['observed'])}`",
            f"- Итог: **{row['status']}**", "",
        ]
    (target / "README.md").write_text("\n".join(lines), encoding="utf-8")
    print(result["passed"], "/", len(result["runs"]))
    return int(result["passed"] != len(result["runs"]))


if __name__ == "__main__":
    raise SystemExit(main())
