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


def report_html(document: dict, language: str = "ru") -> str:
    ru = language == "ru"
    title = ("Эксперимент " if ru else "Experiment ") + str(document["experiment_id"])
    columns = ("action", "field", "expected", "actual", "outcome")
    labels = ("Шаг", "Поле", "Критерий", "Результат", "Оценка") if ru else columns
    headings = "".join(f"<th>{label}</th>" for label in labels)
    rows = []
    for row in document.get("expected_vs_actual", []):
        cells = "".join(f"<td>{escape(_text(row.get(key)))}</td>" for key in columns)
        rows.append(f"<tr>{cells}</tr>")
    raw = escape(json.dumps(document, indent=2, ensure_ascii=False, sort_keys=True))
    diagram = topology_svg(document.get("topology", {}), "Топология" if ru else "Topology")
    samples = document.get("resource_summary", {})
    chart = bars(
        [(name, values["peak"]) for name, values in samples.items()
         if name.endswith("_bytes") and values.get("peak") is not None],
        "Пиковые значения, байт" if ru else "Peak readings, bytes",
    )
    purpose = document.get("scenario", {}).get("purpose") or ""
    errors = "".join(f"<li>{escape(str(item))}</li>" for item in document.get("errors", []))
    return (
        f'<!doctype html><html lang="{"ru" if ru else "en"}"><meta charset="utf-8">'
        f"<title>{escape(title)}</title><style>"
        "body{font:15px/1.5 sans-serif;max-width:70rem;margin:2em auto;color:#162536}"
        "table{border-collapse:collapse;width:100%}td,th{border:1px solid #888;padding:.5em}"
        "td,pre{white-space:pre-wrap;overflow-wrap:anywhere}tr{break-inside:avoid}"
        "svg{width:100%;height:auto;max-height:90vh;break-inside:avoid}"
        "@media print{body{font-size:10pt}pre{font-size:8pt}}</style>"
        f"<h1>{escape(title)}</h1><p>{escape(str(document['status']))}</p>"
        f"<p>{escape(purpose)}</p>{diagram}"
        f"<table><thead><tr>{headings}</tr></thead><tbody>{''.join(rows)}</tbody></table>"
        f"<ul>{errors}</ul>{chart}"
        f"<h2>{'Протокол' if ru else 'Record'}</h2><pre>{raw}</pre></html>"
    )
