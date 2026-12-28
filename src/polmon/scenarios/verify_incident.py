"""Автономная проверка экспортированного отчёта incident-study-v1."""

import argparse
import json
from dataclasses import asdict
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, StrictBool, StrictFloat, StrictInt, ValidationError

from polmon.scenarios.incidents import Case, study
from polmon.topology.models import IDENTIFIER, Interface, StrictModel

MAX_BYTES = 256 * 1024
Identifier = Annotated[str, Field(pattern=IDENTIFIER.pattern)]


class Context(StrictModel):
    topology: Identifier
    network: Identifier
    source: Identifier
    target: Identifier
    source_port: Interface
    target_port: Interface


class Row(StrictModel):
    id: StrictInt
    observed: dict[str, str]
    expected: dict[str, StrictBool | str]
    decisions: dict[str, StrictBool]
    operator: StrictBool


class Weights(StrictModel):
    fp: StrictInt = Field(ge=1, le=1)
    fn: StrictFloat = Field(ge=0.1, le=100)


class Score(StrictModel):
    tp: StrictInt
    fp: StrictInt
    tn: StrictInt
    fn: StrictInt
    precision: StrictFloat | None
    recall: StrictFloat
    false_alarm_rate: StrictFloat
    cost: StrictFloat


class Report(StrictModel):
    model: Literal["incident-study-v1"]
    simulated: StrictBool
    case: Case
    context: Context
    reference: dict[str, str]
    records: list[Row] = Field(min_length=8, max_length=8)
    assumed_cost: Weights
    scores: dict[str, Score]


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Повтор ключа JSON")
    return result


def verify(report: Report) -> dict[str, Score]:
    ctx = report.context
    src, dst = ctx.source_port, ctx.target_port
    if (not report.simulated or ctx.source == ctx.target or src.ipv4 == dst.ipv4
            or src.mac == dst.mac or not src.network == ctx.network == dst.network):
        raise ValueError("Ожидается модель двух разных узлов общей сети")
    # Из исходной модели берём только фиксированную выборку и её разметку.
    sample = study(report.case, source_ip=str(src.ipv4), source_mac=src.mac, peer_mac=dst.mac)
    if report.reference != asdict(sample.reference):
        raise ValueError("Изменён справочник")
    rows = {r.id: r for r in report.records}
    if set(rows) != set(range(1, 9)):
        raise ValueError("Номера записей от 1 до 8 должны встречаться ровно один раз")

    incidents = set()
    alerts = {name: set() for name in ("accept_all", "identity", "either", "both", "operator")}
    if report.scores.keys() != alerts.keys():
        raise ValueError("Неверный набор итогов")
    for i, row in rows.items():
        if (row.observed != asdict(sample.records[i - 1])
                or row.expected != asdict(sample.truth[i - 1])):
            raise ValueError(f"Запись {i}: изменено наблюдение или разметка")
        first = row.observed["identity"] != report.reference["identity"]
        second = row.observed["attribute"] != report.reference["attribute"]
        if row.decisions != {"accept_all": False, "identity": first,
                             "either": first or second, "both": first and second}:
            raise ValueError(f"Запись {i}: решение расходится с правилом")
        if row.expected["incident"]:
            incidents.add(i)
        for rule, flag in (row.decisions | {"operator": row.operator}).items():
            if flag:
                alerts[rule].add(i)

    # Независимый пересчёт по множествам номеров, без Study.results и metrics.
    result = {}
    normal = rows.keys() - incidents
    tenths = round(report.assumed_cost.fn * 10)
    if report.assumed_cost.fn != tenths / 10:
        raise ValueError("Цена пропуска задаётся с шагом 0,1")
    for rule, flagged in alerts.items():
        tp, fp = len(incidents & flagged), len(normal & flagged)
        tn, fn = len(normal - flagged), len(incidents - flagged)
        score = Score(tp=tp, fp=fp, tn=tn, fn=fn,
                      precision=tp / len(flagged) if flagged else None,
                      recall=tp / len(incidents), false_alarm_rate=fp / len(normal),
                      cost=(10 * fp + tenths * fn) / 10)
        saved = report.scores[rule].model_dump()
        for field, value in score.model_dump().items():
            if saved[field] != value:
                raise ValueError(f"scores.{rule}.{field}: в файле {saved[field]}, расчёт {value}")
        result[rule] = score
    return result


def verify_file(path: Path) -> dict[str, Score]:
    if not path.is_file():
        raise ValueError("Ожидается файл отчёта")
    with path.open("rb") as stream:
        content = stream.read(MAX_BYTES + 1)
    if len(content) > MAX_BYTES:
        raise ValueError("Слишком большой файл отчёта")
    data = json.loads(content.decode("utf-8"), object_pairs_hook=_unique)
    return verify(Report.model_validate(data))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    args = parser.parse_args()
    try:
        scores = verify_file(args.report)
    except ValidationError as exc:
        error = exc.errors(include_input=False)[0]
        parser.error(f"{'.'.join(map(str, error['loc']))}: {error['msg']}")
    except (OSError, ValueError, RecursionError) as exc:
        parser.error(str(exc))
    print(json.dumps({key: score.model_dump() for key, score in scores.items()}, indent=2))


if __name__ == "__main__":
    main()
