"""Калибровка по независимым запускам одной серии и проверка на отложенных конфигурациях."""

from dataclasses import asdict
from typing import Literal

from pydantic import Field, StrictInt, model_validator

from polmon.research.analysis import prediction_error
from polmon.research.prediction import ADMISSION_FEATURES, ScopedProfile, fit_profile
from polmon.topology.models import StrictModel


class Trial(StrictModel):
    run: str = Field(min_length=1, max_length=128)
    split: Literal["train", "test"]
    features: dict[str, StrictInt]
    incremental_memory_bytes: StrictInt = Field(ge=0, le=2**60)

    @model_validator(mode="after")
    def check_features(self):
        x = self.features
        if (x.keys() != ADMISSION_FEATURES or any(not 0 <= n <= 2**60 for n in x.values())
                or x["monitor"] > 1 or bool(x["l2"]) != bool(x["guest_ram_mb"])):
            raise ValueError("prediction.invalid_features")
        return self


class Study(StrictModel):
    environment: str = Field(min_length=1, max_length=256)
    measurement: str = Field(min_length=1, max_length=1024)
    trials: list[Trial] = Field(min_length=1, max_length=10_000)

    def evaluate(self) -> dict:
        train = [r for r in self.trials if r.split == "train"]
        test = [r for r in self.trials if r.split == "test"]
        if not train or not test:
            raise ValueError("prediction.empty_split")
        if len({r.run for r in self.trials}) != len(self.trials):
            raise ValueError("prediction.duplicate_run")
        seen = {frozenset(r.features.items()) for r in train}
        if any(frozenset(r.features.items()) in seen for r in test):
            raise ValueError("prediction.overlapping_configurations")
        profile = _fit(train)
        details = [{"run": r.run, "measured_bytes": r.incremental_memory_bytes,
                    **profile.estimate(r.features)} for r in test]
        groups = {}
        for status in ("estimated", "extrapolated", "unsupported"):
            subset = [row for row in details if row["status"] == status]
            groups[status] = {"n": len(subset)}
            if subset and status != "unsupported":
                for key in ("predicted_bytes", "with_margin_bytes"):
                    groups[status][key] = prediction_error(
                        [row[key] for row in subset], [row["measured_bytes"] for row in subset]
                    )
        return {
            "environment": self.environment, "measurement": self.measurement,
            "training_runs": [r.run for r in train], "profile": asdict(profile),
            "groups": groups, "test": details,
        }


def _fit(train: list[Trial]) -> ScopedProfile:
    inputs = [r.features for r in train]
    constants = {k: inputs[0][k] for k in sorted(ADMISSION_FEATURES)
                 if all(x[k] == inputs[0][k] for x in inputs)}
    varying = ADMISSION_FEATURES - constants.keys()
    single = all(x["interfaces"] == x["l0"] + x["l1"] + x["l2"] for x in inputs)
    if single:
        constants.pop("interfaces", None)
        varying.discard("interfaces")
    ram = None
    if "l2" in varying:
        guest = next(x for x in inputs if x["l2"])
        ratio = guest["guest_ram_mb"] // guest["l2"]
        if all(x["guest_ram_mb"] == ratio * x["l2"] for x in inputs):
            ram = ratio
            varying.remove("guest_ram_mb")
    model = fit_profile("incremental_memory_bytes", [
        ({k: r.features[k] for k in varying}, r.incremental_memory_bytes) for r in train
    ])
    return ScopedProfile(**asdict(model), constants=constants, single_interface=single,
                         ram_per_guest=ram)
