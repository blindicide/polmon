"""Автономные представления сохранённого отчёта, без зависимостей от Qt и сервера."""

import csv
import io
import json
from html import escape

from polmon.core.figures import bars, topology_svg


def _text(value: object) -> str:
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def report_csv(document: dict) -> str:
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    # Каждая секция остаётся восстанавливаемой через JSON, включая пустые коллекции.
    writer.writerow(("section", "index", "json"))
    for section, value in document.items():
        rows = value if isinstance(value, list) and value else [value]
        for index, row in enumerate(rows):
            writer.writerow(
                (section, index, json.dumps(row, ensure_ascii=False, sort_keys=True))
            )
    return output.getvalue()


def _table(labels, rows) -> str:
    headings = "".join(f"<th>{escape(label)}</th>" for label in labels)
    body = []
    for row in rows:
        cells = "".join(f"<td>{escape(_text(v)) if v is not None else '—'}</td>" for v in row)
        body.append(f"<tr>{cells}</tr>")
    return f"<table><thead><tr>{headings}</tr></thead><tbody>{''.join(body)}</tbody></table>"


def report_html(document: dict, language: str = "ru") -> str:
    ru = language == "ru"
    title = ("Эксперимент " if ru else "Experiment ") + str(document["experiment_id"])
    columns = ("role", "action", "field", "expected", "actual", "outcome")
    labels = ("Условие", "Шаг", "Поле", "Критерий", "Результат", "Оценка") if ru else columns
    terms = {
        "success_requirement": "Успех", "failure_trigger": "Отказ",
        "met": "Выполнено", "not_met": "Не выполнено", "triggered": "Сработало",
        "not_triggered": "Не сработало", "unsupported": "Не поддерживается",
    } if ru else {}
    comparisons = _table(labels, (
        [terms.get(row.get(k), row.get(k)) if k in {"role", "outcome"} else row.get(k)
         for k in columns] for row in document.get("expected_vs_actual", [])
    ))
    scenario = document.get("scenario", {})
    record = document.get("reproducibility", {})
    execution = document.get("execution", {})
    setup = _table(("Параметр", "Значение") if ru else ("Parameter", "Value"), [
        ("POLMON", document.get("polmon_version")),
        ("Начальные условия" if ru else "Initial conditions", scenario.get("initial_conditions")),
        ("Классы узлов" if ru else "Node classes", record.get("allocation")),
        ("Источник выбора" if ru else "Allocation source", record.get("allocation_source")),
        ("Начало" if ru else "Started", execution.get("started_at")),
        ("Окончание" if ru else "Finished", execution.get("finished_at")),
        ("Очистка выполнена" if ru else "Cleanup performed", execution.get("cleanup_performed")),
        ("SHA-256", record.get("configuration_sha256")),
    ])
    procedure = "".join(f"<li>{escape(_text(step))}</li>" for step in scenario.get("sequence", []))
    raw = escape(json.dumps(document, indent=2, ensure_ascii=False, sort_keys=True))
    diagram = topology_svg(document.get("topology", {}), "Топология" if ru else "Topology")
    samples = document.get("resource_summary", {})
    chart = bars(
        [(name, values["peak"]) for name, values in samples.items()
         if name.endswith("_bytes") and values.get("peak") is not None],
        "Пиковые значения, байт" if ru else "Peak readings, bytes",
    )
    statistics = _table(
        ("Показатель", "Отсчёты", "Пропуски", "Медиана", "Пик") if ru else
        ("Metric", "Readings", "Missing", "Median", "Peak"),
        ([key, values.get("n"), values.get("missing"), values.get("median"), values.get("peak")]
         for key, values in samples.items()),
    )
    caveat = (
        "Отсчёты одного запуска не являются независимыми повторами. RSS процесса не "
        "характеризует всю память стенда. Прочерк означает отсутствие данных."
        if ru else "Readings from one run are not independent replicates. Process RSS does not "
        "cover all lab memory. A dash indicates missing data."
    )
    purpose = scenario.get("purpose") or ""
    errors = "".join(f"<li>{escape(str(item))}</li>" for item in document.get("errors", []))
    return (
        f'<!doctype html><html lang="{"ru" if ru else "en"}"><meta charset="utf-8">'
        f"<title>{escape(title)}</title><style>"
        "body{font:15px/1.5 sans-serif;max-width:70rem;margin:2em auto;color:#162536}"
        "table{border-collapse:collapse;width:100%}td,th{border:1px solid #888;padding:.5em}"
        "td,pre,li{white-space:pre-wrap;overflow-wrap:anywhere}tr{break-inside:avoid}"
        "svg{width:100%;height:auto;max-height:90vh;break-inside:avoid}"
        "@media print{body{font-size:10pt}pre{font-size:8pt}}</style>"
        f"<h1>{escape(title)}</h1><p>{escape(str(document['status']))}</p>"
        f"<p>{escape(purpose)}</p>{diagram}{setup}"
        f"<h2>{'Порядок опыта' if ru else 'Procedure'}</h2><ol>{procedure}</ol>"
        f"<h2>{'Проверка условий' if ru else 'Evaluation'}</h2>{comparisons}"
        f"<ul>{errors}</ul><h2>{'Ресурсы' if ru else 'Resources'}</h2>"
        f"{statistics}{chart}<p>{caveat}</p>"
        f"<h2>{'Протокол' if ru else 'Record'}</h2><pre>{raw}</pre></html>"
    )
