"""Автономная модель общей сети с шагом в одну секунду."""

from dataclasses import dataclass
from enum import StrEnum


class Experiment(StrEnum):
    AVAILABILITY = "availability"
    HTTP = "http"
    THROUGHPUT = "throughput"


@dataclass(frozen=True)
class Observation:
    second: int
    phase: str
    outcome: str
    reachable: bool
    http_status: int | None = None
    delivered_mbps: int | None = None


def simulate(kind: Experiment, start: int, duration: int, limit: int = 2) -> list[Observation]:
    """Один отсчёт на секунду; после воздействия ещё три отсчёта."""
    if not 1 <= start <= 30 or not 1 <= duration <= 30 or not 1 <= limit <= 9:
        raise ValueError("Параметры модели вне допустимого диапазона")
    events = []
    for second in range(start + duration + 3):
        affected = start <= second < start + duration
        phase = "normal" if second < start else "impact" if affected else "recovery"
        if kind == Experiment.AVAILABILITY:
            event = Observation(second, phase, "timeout" if affected else "reply", not affected)
        elif kind == Experiment.HTTP:
            event = Observation(second, phase, "refused" if affected else "ok", True,
                                http_status=None if affected else 200)
        elif kind == Experiment.THROUGHPUT:
            event = Observation(second, phase, "limited" if affected else "full", True,
                                delivered_mbps=limit if affected else 10)
        else:
            raise ValueError("Неизвестный сценарий")
        events.append(event)
    return events
