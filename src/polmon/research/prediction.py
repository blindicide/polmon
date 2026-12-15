"""Аддитивная оценка с явным отказом при отсутствии калибровки."""

import math
import statistics
from dataclasses import dataclass

from polmon.topology.models import Topology

ADMISSION_FEATURES = {"l0", "l1", "l2", "guest_ram_mb", "networks", "interfaces",
                      "services", "monitor", "capture_bytes"}


@dataclass(frozen=True)
class MemoryProfile:
    """Коэффициенты в байтах; нельзя смешивать кучу, RSS и доступную память."""

    metric: str
    fixed: float
    coefficients: dict[str, float]
    margin: float = 0

    def __post_init__(self):
        if (not isinstance(self.metric, str) or not self.metric
                or not isinstance(self.coefficients, dict)
                or any(not isinstance(key, str) or not key for key in self.coefficients)):
            raise ValueError("prediction.invalid_profile")
        if any(
            type(x) not in (int, float) or not 0 <= x <= 2**60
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

    def topology_estimate(
        self, topology: Topology, *, monitor: bool, capture_bytes: int, guest_ram_mb: int = 256,
    ) -> dict:
        counts = topology.estimate_resources()
        return self.estimate({
            "l0": counts.l0_endpoints, "l1": counts.l1_namespaces,
            "l2": counts.l2_virtual_machines,
            "guest_ram_mb": counts.l2_virtual_machines * guest_ram_mb,
            "networks": len(topology.networks),
            "interfaces": sum(len(node.interfaces) for node in topology.nodes),
            "services": sum(len(node.services) for node in topology.nodes),
            "monitor": int(monitor), "capture_bytes": capture_bytes,
        })


@dataclass(frozen=True, kw_only=True)
class CalibratedProfile(MemoryProfile):
    """Keep extrapolations visible without mistaking them for validated estimates."""

    ranges: dict[str, list[int]]

    def __post_init__(self):
        super().__post_init__()
        if (not isinstance(self.ranges, dict) or self.ranges.keys() != self.coefficients.keys()
                or any(not isinstance(bounds, list) or len(bounds) != 2
                       or any(type(value) is not int for value in bounds)
                       or not 0 <= bounds[0] <= bounds[1] <= 2**60
                       for bounds in self.ranges.values())):
            raise ValueError("prediction.invalid_ranges")

    def estimate(self, counts: dict[str, int]) -> dict:
        result = super().estimate(counts)
        if result["status"] == "estimated":
            outside = sorted(
                name for name, (low, high) in self.ranges.items()
                if not low <= counts.get(name, 0) <= high
            )
            if outside:
                result.update(status="extrapolated", outside_ranges=outside)
        return result


@dataclass(frozen=True, kw_only=True)
class ScopedProfile(CalibratedProfile):
    """Неотделимые затраты входят в коэффициент узла только при заданных условиях."""

    single_interface: bool
    ram_per_guest: int | None
    constants: dict[str, int]

    def __post_init__(self):
        super().__post_init__()
        if (type(self.single_interface) is not bool
                or self.ram_per_guest is not None and (
                    type(self.ram_per_guest) is not int or not 0 < self.ram_per_guest <= 2**60)
                or not isinstance(self.constants, dict)
                or any(type(n) is not int or not 0 <= n <= 2**60
                       for n in self.constants.values())):
            raise ValueError("prediction.invalid_scope")
        bundled = set()
        if self.single_interface:
            bundled.add("interfaces")
        if self.ram_per_guest is not None:
            bundled.add("guest_ram_mb")
        keys = [*bundled, *self.constants, *self.coefficients]
        if len(keys) != len(ADMISSION_FEATURES) or set(keys) != ADMISSION_FEATURES:
            raise ValueError("prediction.invalid_scope")

    def estimate(self, counts: dict[str, int]) -> dict:
        if any(type(n) is not int or n < 0 for n in counts.values()):
            raise ValueError("prediction.invalid_count")
        counts = counts.copy()
        required = self.constants.copy()
        if self.single_interface:
            required["interfaces"] = sum(counts.get(k, 0) for k in ("l0", "l1", "l2"))
        if self.ram_per_guest is not None:
            required["guest_ram_mb"] = counts.get("l2", 0) * self.ram_per_guest
        outside = sorted(k for k, n in required.items() if counts.pop(k, 0) != n)
        if outside:
            return {"status": "unsupported", "outside_scope": outside}
        return super().estimate(counts)


def admission_profile(document: dict) -> MemoryProfile:
    """Only predictors known before deployment can contribute to the reservation."""
    cls = CalibratedProfile if "ranges" in document else MemoryProfile
    if "constants" in document:
        cls = ScopedProfile
    profile = cls(**document)
    if profile.metric != "incremental_memory_bytes":
        raise ValueError("expected incremental_memory_bytes")
    if profile.coefficients.keys() - ADMISSION_FEATURES:
        raise ValueError("prediction.unknown_admission_feature")
    return profile


def fit_profile(metric: str, rows: list[tuple[dict[str, int], int]]) -> CalibratedProfile:
    """Nonnegative least squares with column scaling and an explicit intercept.

    Reject unidentifiable coefficients (e.g. networks constant in every trial).
    Calibrate only features independently varied by the study design.
    """
    names = sorted({key for counts, _ in rows for key in counts})
    if not names or len(names) > 16 or not len(names) + 1 <= len(rows) <= 10_000:
        raise ValueError("prediction.insufficient_data")
    if any(type(x) is not int or not 0 <= x <= 2**60
           for counts, value in rows for x in [*counts.values(), value]):
        raise ValueError("prediction.invalid_count")
    columns = [[1.0] * len(rows)]
    scales = [1]
    ranges = {}
    for name in names:
        values = [counts.get(name, 0) for counts, _ in rows]
        ranges[name] = [min(values), max(values)]
        scales.append(max(values) or 1)
        columns.append([x / scales[-1] for x in values])
    basis = []
    for col in columns:
        residual = col.copy()
        for unit in basis:
            projection = math.sumprod(residual, unit)
            residual = [x - projection * y for x, y in zip(residual, unit, strict=True)]
        norm = math.hypot(*residual)
        if norm < 1e-8:
            raise ValueError("prediction.collinear_features")
        basis.append([x / norm for x in residual])
    # Work in the small Gram matrix so the iteration bound is independent of sample count.
    gram = [[math.sumprod(a, b) for b in columns] for a in columns]
    target = [y for _, y in rows]
    rhs = [math.sumprod(col, target) for col in columns]
    beta = [0.0] * len(columns)
    for _ in range(10_000):
        change = 0.0
        for j, row in enumerate(gram):
            step = (rhs[j] - math.sumprod(row, beta)) / row[j]
            updated = max(0.0, beta[j] + step)
            change = max(change, abs(updated - beta[j]))
            beta[j] = updated
        if change <= 1e-10 * max(1.0, max(beta)):
            break
    else:
        raise ValueError("prediction.no_convergence")
    coefficients = {name: beta[i] / scales[i] for i, name in enumerate(names, 1)}
    model = MemoryProfile(metric, beta[0], coefficients)
    margin = max(0.0, max(y - model.estimate(x)["predicted_bytes"] for x, y in rows))
    return CalibratedProfile(metric, beta[0], coefficients, margin, ranges=ranges)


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
