"""Статистика независимых повторов и сравнение сопоставимых наблюдений."""

import math
import random
import statistics
from bisect import bisect_left, bisect_right
from collections.abc import Sequence


def _validate(values: Sequence[float]) -> None:
    if not values or any(
        isinstance(v, bool) or not isinstance(v, int | float) or not math.isfinite(v)
        for v in values
    ):
        raise ValueError("analysis.finite_values_required")


def _quantile(ordered: list[float], probability: float) -> float:
    index = (len(ordered) - 1) * probability
    low = math.floor(index)
    return ordered[low] + (ordered[math.ceil(index)] - ordered[low]) * (index - low)


def summarize(values: Sequence[float], *, seed: int = 0) -> dict:
    """Линейные квантили и 95% бутстреп-интервал среднего, без отбрасывания выбросов."""
    _validate(values)
    ordered = sorted(values)
    n = len(ordered)
    interval = None
    if 10 <= n <= 2000:
        rng = random.Random(seed)
        means = sorted(statistics.fmean(rng.choices(ordered, k=n)) for _ in range(2000))
        interval = [_quantile(means, p) for p in (0.025, 0.975)]
    return {
        "n": n,
        "mean": statistics.fmean(ordered),
        "median": statistics.median(ordered),
        "stdev": statistics.stdev(ordered) if n > 1 else None,
        "minimum": ordered[0],
        "maximum": ordered[-1],
        "p95": _quantile(ordered, 0.95),
        "p99": _quantile(ordered, 0.99),
        "bootstrap_mean_ci95": interval,
        "bootstrap_seed": seed if interval else None,
    }


def cliffs_delta(first: Sequence[float], second: Sequence[float]) -> float:
    """P(X>Y) − P(X<Y); совпадения имеют нулевой вклад."""
    _validate(first)
    _validate(second)
    other = sorted(second)
    numerator = sum(
        bisect_left(other, x) + bisect_right(other, x) - len(other) for x in first
    )
    return numerator / (len(first) * len(other))


def discrepancy(
    observed: float | str | bool | None,
    reference: float | str | bool | None,
    *,
    scale: float,
    tolerance: float,
    supported: bool = True,
) -> dict:
    """Масштаб и порог задаются до опыта; пропуски не становятся нулём."""
    if not supported:
        return {"status": "unsupported"}
    if observed is None or reference is None:
        return {"status": "unavailable"}
    if isinstance(reference, str | bool) or isinstance(observed, str | bool):
        if type(observed) is not type(reference):
            raise ValueError("analysis.incompatible_types")
        return {"status": "compatible" if observed == reference else "different"}
    _validate([observed, reference, scale, tolerance])
    if scale <= 0 or tolerance < 0:
        raise ValueError("analysis.invalid_threshold")
    error = abs(observed - reference) / scale
    return {
        "status": "compatible" if error <= tolerance else "different",
        "normalized_error": error,
        "scale": scale,
        "tolerance": tolerance,
    }


def pareto(points: dict[str, Sequence[float]]) -> list[str]:
    """Минимизируем все координаты внутри одной группы эквивалентных нагрузок."""
    if len({len(v) for v in points.values()}) > 1:
        raise ValueError("analysis.inconsistent_dimensions")
    for vector in points.values():
        _validate(vector)

    def dominates(a, b):
        pairs = list(zip(a, b, strict=True))
        return all(x <= y for x, y in pairs) and any(x < y for x, y in pairs)

    return sorted(
        key for key, point in points.items()
        if not any(dominates(other, point) for other in points.values())
    )


def prediction_error(predicted: Sequence[float], measured: Sequence[float]) -> dict:
    _validate(predicted)
    _validate(measured)
    errors = [p - m for p, m in zip(predicted, measured, strict=True)]
    return {
        "n": len(errors),
        "bias": statistics.fmean(errors),
        "mae": statistics.fmean(map(abs, errors)),
        "rmse": math.sqrt(statistics.fmean(e * e for e in errors)),
        "underestimates": sum(e < 0 for e in errors),
        "overestimates": sum(e > 0 for e in errors),
        "largest_shortfall": max(0, -min(errors)),
    }
