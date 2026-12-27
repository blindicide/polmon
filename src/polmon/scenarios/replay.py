"""Проверка сохранённой автономной модели до изменения состояния редактора."""

import json
from dataclasses import asdict
from pathlib import Path
from typing import Literal

from pydantic import Field, StrictBool, model_validator

from polmon.scenarios.timeline import Experiment, simulate
from polmon.topology.models import StrictModel, Topology

MODEL = "shared-segment-v1"
MAX_BYTES = 4_000_000


class Replay(StrictModel):
    model: Literal["shared-segment-v1"]
    simulated: StrictBool
    topology: Topology
    scenario: Experiment
    source: str
    target: str
    network: str
    start_s: int = Field(strict=True, ge=1, le=30)
    duration_s: int = Field(strict=True, ge=1, le=30)
    limit_mbps: int | None = Field(strict=True, ge=1, le=9)
    loss_every: int | None = Field(default=None, strict=True, ge=2, le=10,
                                   exclude_if=lambda v: v is None)
    response_ms: int | None = Field(default=None, strict=True, ge=11, le=999,
                                    exclude_if=lambda v: v is None)
    dns_octet: int | None = Field(default=None, strict=True, ge=2, le=254,
                                  exclude_if=lambda v: v is None)
    events: list[dict] = Field(max_length=63)

    @model_validator(mode="after")
    def check_replay(self):
        members = {node.id for node in self.topology.nodes
                   if any(port.network == self.network for port in node.interfaces)}
        if not self.simulated or self.source == self.target or not {
            self.source, self.target
        } <= members:
            raise ValueError("Нужны два разных узла модели в общей сети")
        for kind, value in ((Experiment.THROUGHPUT, self.limit_mbps),
                            (Experiment.LOSS, self.loss_every),
                            (Experiment.SLOW_HTTP, self.response_ms),
                            (Experiment.DNS, self.dns_octet)):
            if (self.scenario == kind) != (value is not None):
                raise ValueError("Параметр не соответствует сценарию")
        expected = simulate(self.scenario, self.start_s, self.duration_s, self.limit_mbps or 2,
                            loss_every=self.loss_every or 2, response_ms=self.response_ms or 250,
                            dns_octet=self.dns_octet or 99)
        # Учитываем типы JSON: в Python равенство допускает подмену true числом 1.
        if json.dumps(self.events, sort_keys=True) != json.dumps(
            [asdict(event) for event in expected], sort_keys=True
        ):
            raise ValueError("События расходятся с расчётом")
        return self


def _unique(pairs):
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError("Повтор ключа JSON")
    return data


def read_replay(path: Path) -> Replay:
    if not path.is_file():
        raise ValueError("Ожидается файл модели")
    with path.open("rb") as stream:
        content = stream.read(MAX_BYTES + 1)
    return parse_replay(content)


def parse_replay(content: bytes) -> Replay:
    """Единая проверка файла при чтении и перед записью."""
    if len(content) > MAX_BYTES:
        raise ValueError("Слишком большой файл модели")
    data = json.loads(content.decode("utf-8"), object_pairs_hook=_unique)
    # Ограничиваем объём работы до попарной проверки пересечений подсетей.
    topology = data.get("topology") if isinstance(data, dict) else None
    if isinstance(topology, dict):
        for key in ("networks", "nodes"):
            items = topology.get(key)
            if isinstance(items, list) and len(items) > 1024:
                raise ValueError("Слишком много объектов на схеме")
    return Replay.model_validate(data)
