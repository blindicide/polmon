"""Аддитивная оценка с явным отказом при отсутствии калибровки."""

import math
import statistics
from dataclasses import dataclass


@dataclass(frozen=True)
class MemoryProfile:
    """Коэффициенты в байтах; нельзя смешивать кучу, RSS и доступную память."""

    metric: str
    fixed: float
    coefficients: dict[str, float]
    margin: float = 0

    def __post_init__(self):
        if not self.metric or any(
            not math.isfinite(x) or x < 0
            for x in [self.fixed, self.margin, *self.coefficients.values()]
        ):
            raise ValueError("prediction.invalid_profile")

    def estimate(self, counts: dict[str, int]) -> dict:
        if any(type(n) is not int or n < 0 for n in counts.values()):
            raise ValueError("prediction.invalid_count")
        missing = sorted(k for k, n in counts.items() if n and k not in self.coefficients)
        if missing:
            return {"status": "unsupported", "missing": missing}
        parts = {k: n * self.coefficients[k] for k, n in counts.items() if n}
        predicted = self.fixed + sum(parts.values())
        return {
            "status": "estimated", "metric": self.metric, "terms": parts,
            "fixed_bytes": self.fixed, "predicted_bytes": predicted,
            "with_margin_bytes": math.ceil(predicted + self.margin),
        }


def fit_l0_heap(pairs: list[tuple[int, int]]) -> MemoryProfile:
    """МНК с неотрицательными коэффициентами; запас по худшей ошибке обучения."""
    if len({x for x, _ in pairs}) < 2 or any(x <= 0 or y < 0 for x, y in pairs):
        raise ValueError("prediction.insufficient_data")
    xs, ys = zip(*pairs, strict=True)
    slope, fixed = statistics.linear_regression(xs, ys)
    if slope < 0:
        fixed, slope = statistics.fmean(ys), 0.0
    elif fixed < 0:
        fixed = 0.0
        slope = sum(x * y for x, y in pairs) / sum(x * x for x in xs)
    margin = max(0.0, max(y - fixed - slope * x for x, y in pairs))
    return MemoryProfile("python_heap_deployed_bytes", fixed, {"l0": slope}, margin)
