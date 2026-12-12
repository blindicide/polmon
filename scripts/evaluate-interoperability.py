"""Reproduce categorical, within-archive ICMP agreement without running experiments."""

import hashlib
import json
from itertools import combinations
from pathlib import Path

from polmon.research.analysis import discrepancy

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "docs/evidence/archived-interoperability"
PATHS = ("l0->l0", "l0->l1", "l1->l0", "l1->l1")


def categorical(observed: bool | None, comparator: bool | None) -> dict:
    # Boolean equality is exact; numerical scale/tolerance are not used by this branch.
    return discrepancy(observed, comparator, scale=1.0, tolerance=0.0)


def analyze(source: Path) -> dict:
    raw = source.read_bytes()
    document = json.loads(raw)
    observations = []
    for index, row in enumerate(document["experiment"]["observations"]):
        if row.get("protocol") != "icmp":
            continue
        value = row.get("success")
        if value is not None and type(value) is not bool:
            raise ValueError(f"{source.name}: observation {index}: success must be bool/null")
        path = row["path"]
        if path not in PATHS:
            raise ValueError(f"{source.name}: unknown archived path {path!r}")
        observations.append({
            "pointer": f"/experiment/observations/{index}",
            "action": row["action"],
            "path": path,
            "success": value,
            "detail": row.get("detail"),
            "independent_reference_comparison": categorical(value, None),
        })
    pairs = []
    for first, second in combinations(observations, 2):
        if first["path"] == second["path"]:
            continue
        pairs.append({
            "first": first["pointer"],
            "first_path": first["path"],
            "second": second["pointer"],
            "second_path": second["path"],
            "comparison": categorical(first["success"], second["success"]),
        })
    counts = {
        status: sum(pair["comparison"]["status"] == status for pair in pairs)
        for status in ("compatible", "different", "unavailable")
    }
    return {
        "source": source.relative_to(ROOT).as_posix(),
        "source_sha256": hashlib.sha256(raw).hexdigest(),
        "experiment_id": document["experiment"]["id"],
        "polmon_version": document.get("polmon_version"),
        "backend_version": document.get("backend_version"),
        "archive_status": document.get("status"),
        "experiment_status": document["experiment"].get("status"),
        "topology_estimate": document.get("topology", {}).get("estimate"),
        "independently_validated_reference": {
            "status": "unavailable",
            "reason": "No independent validation or paired L2 reference in the archive.",
        },
        "path_coverage": {
            path: {
                "status": "recorded" if any(o["path"] == path for o in observations)
                else "unavailable",
                "observations": sum(o["path"] == path for o in observations),
            }
            for path in PATHS
        },
        "observations": observations,
        "cross_path_pairs": pairs,
        "within_archive_pair_counts": counts,
    }


def interpretation(runs: list[dict]) -> str:
    all_positive = all(
        run["observations"] and all(o["success"] is True for o in run["observations"])
        for run in runs
    )
    missing = [Path(run["source"]).name for run in runs
               if run["path_coverage"]["l1->l0"]["status"] == "unavailable"]
    lines = [
        "# Согласованность ICMP в архивных демонстрациях",
        "",
        "Частичное ретроспективное свидетельство к §7.3 `docs/SPECIFICATION.md`,"
        " не полноценная оценка fidelity.",
        "Источник: только `docs/demo/*.json`; результаты и SHA-256 каждого входа"
        " сохранены в [analysis.json](analysis.json).",
        "",
        "## Метод",
        "",
        "Единица анализа — одна архивная демонстрация. Из"
        " `experiment.observations` выбирается только `protocol == icmp`."
        " Сравнивается категориальное поле `success` каждой пары наблюдений разных"
        " записанных классов пути; пары одного класса исключены."
        " Повторная копия наблюдений из отчёта не учитывается.",
        "Используется `polmon.research.analysis.discrepancy`: два булевых значения"
        " совместимы ровно при равенстве, различны при неравенстве;"
        " пропуск даёт `unavailable`, а не `false`."
        " Параметры вызова `scale=1.0, tolerance=0.0` не участвуют в булевой ветви;"
        " нормированная численная ошибка здесь неприменима.",
        "",
        "Пути `l0->l0`, `l0->l1`, `l1->l0`, `l1->l1` — исторические метки архива."
        " Нативные наблюдения namespace-пути `l1->l1` — такие же архивные"
        " наблюдения, а не независимо валидированный Linux-эталон."
        " Нельзя переносить эти метки на нынешнюю реализацию классов без проверки.",
        "Независимый эталон отсутствует: сравнение каждого наблюдения с ним явно"
        " имеет статус `unavailable`. Ожидания сценария не подменяют эталон.",
        "",
        "## Результаты по отдельным архивам",
        "",
        "| Архив | Версия в архиве | ICMP | Классы пути | Совместимые пары / все |",
        "| --- | --- | ---: | ---: | ---: |",
    ]
    for run in runs:
        counts = run["within_archive_pair_counts"]
        paths = sum(p["status"] == "recorded" for p in run["path_coverage"].values())
        lines.append(
            f"| {Path(run['source']).name} | {run['polmon_version']} |"
            f" {len(run['observations'])} | {paths} |"
            f" {counts['compatible']} / {sum(counts.values())} |"
        )
    lines += [
        "",
        ("Во всех архивах для ICMP записано только `success=true`."
         if all_positive else "В выборке есть пропуски или отрицательные результаты."),
        "Таблица показывает согласованность записанных результатов,"
        " не доказательство одинаковой реализации протокола или точности модели.",
        "Архивы без наблюдений `l1->l0` (`unavailable`): " + (", ".join(missing) or "нет") + ".",
        "",
        "## Границы интерпретации",
        "",
        "- Пары имеют общие наблюдения и не являются независимыми повторами."
        " Число пар — описательный счётчик, не размер статистической выборки.",
        "- Разные действия, направления и узлы не образуют эквивалентные нагрузки."
        " Даже внутри архива сравнивается только результат достижимости;"
        " эквивалентность условий §7.3 не установлена.",
        "- Версии сохранены только как происхождение данных. Нет объединённой"
        " статистики по версиям, доверительных интервалов, ранжирования или"
        " вывода об улучшении между версиями.",
        "- Совпадение положительных ответов не проверяет недостижимость и фильтрацию.",
        "- Здесь не оцениваются TCP/сервисы, семантика ICMP-пакетов, потери,"
        " счётчики пакетов, задержки и ресурсы. Общий capture не даёт"
        " сопоставимых попарных измерений. Численный fidelity score не вычисляется.",
        "- Оценка L2 не входит в этот анализ."
        " Отсутствие данных не означает отсутствие поддержки возможности."
        " Новых опытов или проверки достоверности архивных событий не выполнялось.",
        "- Для полноценной проверки §7.3 нужны парные опыты при заранее"
        " зафиксированных одинаковых условиях, независимо валидированный Linux"
        " или L2-эталон, положительные и отрицательные исходы и критерии"
        " применимости каждого показателя.",
        "",
        "## Воспроизведение",
        "",
        "Из корня репозитория, с уже установленным пакетом в `.venv`:",
        "",
        "```sh",
        ".venv/bin/python scripts/evaluate-interoperability.py",
        ".venv/bin/ruff check scripts/evaluate-interoperability.py",
        "```",
        "",
        "Скрипт читает локальные JSON и перезаписывает только `analysis.json`"
        " и этот README в `docs/evidence/archived-interoperability/`."
        " Порядок входов и пар фиксирован; временные метки запуска не добавляются."
        " Сеть, привилегии, запуск backend и новые измерения не нужны.",
        "",
    ]
    return "\n".join(lines)


def main() -> None:
    sources = sorted((ROOT / "docs/demo").glob("*.json"))
    if not sources:
        raise ValueError("No archived demonstrations found")
    runs = [analyze(source) for source in sources]
    result = {
        "scope": "within-archive categorical ICMP cross-path agreement only",
        "method": {
            "function": "polmon.research.analysis.discrepancy",
            "metric": "exact boolean equality of success",
            "numeric_normalization": "not applicable",
            "scale": 1.0,
            "tolerance": 0.0,
            "equivalent_workloads_established": False,
            "independently_validated_reference_available": False,
            "pooled_version_statistics": False,
        },
        "runs": runs,
    }
    OUTPUT.mkdir(parents=True, exist_ok=True)
    (OUTPUT / "analysis.json").write_text(
        json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    (OUTPUT / "README.md").write_text(interpretation(runs), encoding="utf-8")
    print(f"Wrote {len(runs)} separate archive analyses to {OUTPUT.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
