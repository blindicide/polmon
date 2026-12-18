"""Проверка переноса исходной модели на независимую серию с разной памятью ВМ."""

import argparse
import json
import runpy
from pathlib import Path

from polmon.research.analysis import prediction_error
from polmon.research.calibration import Study
from polmon.research.prediction import admission_profile

VERIFY = runpy.run_path(str(Path(__file__).with_name("verify-mixed-memory.py")))["verify"]


def compare(original, variable):
    VERIFY(original)
    groups = VERIFY(variable)
    profile = admission_profile(json.loads((original / "analysis/profile.json").read_bytes()))
    study = Study.model_validate_json((variable / "study.json").read_bytes())
    report = {}
    for ram in (256, 288, 320):
        trials = [r for r in study.trials if r.features["guest_ram_mb"] == ram * r.features["l2"]]
        if len(trials) != 6 or any(r.split != ("test" if ram == 288 else "train") for r in trials):
            raise ValueError("Нарушено разделение конфигураций по памяти ВМ")
        forecasts = [profile.estimate(r.features) for r in trials]
        if ram != 256:
            if any(f != {"status": "unsupported", "outside_scope": ["guest_ram_mb"]}
                   for f in forecasts):
                raise ValueError("Исходная модель не распознала изменение памяти ВМ")
            report[str(ram)] = {"unsupported": len(trials)}
        else:
            if any(f["status"] != "estimated" for f in forecasts):
                raise ValueError("Контрольная группа вне области исходной модели")
            report[str(ram)] = {
                key: prediction_error([f[key] for f in forecasts],
                                      [r.incremental_memory_bytes for r in trials])
                for key in ("predicted_bytes", "with_margin_bytes")
            }
    if groups["estimated"]["n"] != 6 or len(study.trials) != 18:
        raise ValueError("Не все отложенные запуски получили прогноз")
    return {"original_profile_by_guest_mib": report, "refitted_288_mib": groups["estimated"]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("original", type=Path)
    parser.add_argument("variable", type=Path)
    args = parser.parse_args()
    print(json.dumps(compare(args.original, args.variable), indent=2, allow_nan=False))
