"""Автономная модель общей сети с шагом в одну секунду."""

from dataclasses import dataclass
from enum import StrEnum


class Experiment(StrEnum):
    AVAILABILITY = "availability"
    HTTP = "http"
    THROUGHPUT = "throughput"
    LOSS = "loss"
    SLOW_HTTP = "slow_http"
    DNS = "dns"


@dataclass(frozen=True)
class Observation:
    second: int
    phase: str
    outcome: str
    reachable: bool
    http_status: int | None = None
    delivered_mbps: int | None = None


@dataclass(frozen=True)
class HttpTiming(Observation):
    response_ms: int = 10


@dataclass(frozen=True)
class DnsAnswer(Observation):
    domain: str = "service.test"
    expected_ipv4: str = "192.0.2.1"
    answer_ipv4: str = "192.0.2.1"


def simulate(kind: Experiment, start: int, duration: int, limit: int = 2, *,
             loss_every: int = 2, response_ms: int = 250,
             dns_octet: int = 99) -> list[Observation]:
    """Один отсчёт на секунду; после воздействия ещё три отсчёта."""
    if not (1 <= start <= 30 and 1 <= duration <= 30 and 1 <= limit <= 9
            and 2 <= loss_every <= 10 and 11 <= response_ms <= 999 and 2 <= dns_octet <= 254):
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
        elif kind == Experiment.LOSS:
            # Первый пропуск в начале воздействия, далее через равные интервалы.
            lost = affected and (second - start) % loss_every == 0
            event = Observation(second, phase, "lost" if lost else "reply", True)
        elif kind == Experiment.SLOW_HTTP:
            event = HttpTiming(second, phase, "slow" if affected else "fast", True,
                               http_status=200, response_ms=response_ms if affected else 10)
        elif kind == Experiment.DNS:
            event = DnsAnswer(second, phase, "mismatch" if affected else "match", True,
                              answer_ipv4=f"192.0.2.{dns_octet if affected else 1}")
        else:
            raise ValueError("Неизвестный сценарий")
        events.append(event)
    return events
