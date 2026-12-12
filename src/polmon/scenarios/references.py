"""Closed, bounded reference suite. All inputs are in memory; no host networking."""

import hashlib
import json
import statistics
from datetime import UTC, datetime
from itertools import pairwise

from polmon.backends.synthetic.engine import SyntheticEngine, SyntheticEngineError
from polmon.backends.synthetic.protocols import SyntheticProtocolNetwork
from polmon.version import __version__

# Each trace is immutable in the evaluator. The expected values are independent
# oracles, never consulted by the measurement functions.
CASES = {
    "normal": (
        "После разрешения адреса повторный обмен требует только двух кадров эха.",
        "After address resolution a second echo exchange needs only two frames.",
        {"echoes": 2}, {"frames": 6, "replies": 2},
    ),
    "resolution": (
        "Первый запрос заполняет пустой кэш ARP. Повторный использует запись.",
        "The first request populates an empty ARP cache. The second reuses it.",
        {"echoes": 2}, {"arp_exchanges": 1, "cache_entries": 1},
    ),
    "segmentation": (
        "Два раздельных сегмента без маршрута не доставляют кадры друг другу.",
        "Isolated segments without a route do not deliver frames to one another.",
        {"segments": ["a", "b"]}, {"blocked": True, "delivered": 0},
    ),
    "availability": (
        "Доступность — доля успешных ответов в заданной последовательности.",
        "Availability is the fraction of successful responses in the supplied trace.",
        {"success": [True, True, False, True]}, {"availability": 0.75},
    ),
    "burst": (
        "Отношение максимума к медиане показывает кратковременный всплеск нагрузки.",
        "The peak-to-median ratio describes a transient burst in equal time windows.",
        {"frames_per_second": [4, 4, 20, 4, 4]}, {"peak_to_median": 5},
    ),
    "identity": (
        "Сравнение с эталонной таблицей выявляет расхождения условных идентификаторов.",
        "Compare symbolic identities against the initial inventory to count mismatches.",
        {"inventory": {"a": "x", "b": "y"}, "observed": [["a", "x"], ["b", "z"]]},
        {"mismatches": 1},
    ),
    "congestion": (
        "Очередь без чтения заполняется. Новые записи отклоняются без вытеснения старых.",
        "A queue with no consumer fills up and rejects new arrivals without eviction.",
        {"arrivals": 260}, {"queued": 256, "rejected": 4, "loss_fraction": 4 / 260},
    ),
    "latency": (
        "Вариация задержки — среднее абсолютное изменение между соседними отсчётами.",
        "Jitter here is the mean absolute difference between consecutive delay samples.",
        {"delay_ms": [10, 12, 9, 10]}, {"mean_ms": 10.25, "jitter_ms": 2},
    ),
    "degradation": (
        "Сравнение медиан до и после изменения условий отделяет замедление от отказа.",
        "Compare response medians before and after a change, separately from availability.",
        {"before_ms": [8, 10, 12], "after_ms": [19, 20, 25]}, {"slowdown": 2},
    ),
    "filtering": (
        "Сопоставление разрешений с метками даёт число ошибочных допусков и отказов.",
        "Compare policy decisions with reference labels to count both kinds of error.",
        {"allowed": [True, False, True, False], "accepted": [True, False, False, False]},
        {"false_accept": 0, "false_reject": 1},
    ),
    "anomaly": (
        "По размеченным интервалам оцениваются точность и полнота готовых тревог.",
        "Labeled windows provide precision and recall for recorded alerts.",
        {"positive": [True, False, True, False], "alert": [True, True, False, False]},
        {"precision": 0.5, "recall": 0.5},
    ),
    "recovery": (
        "После пересоздания узлов кэш и очередь пусты, связь восстанавливается.",
        "Reconstruct both endpoints and verify empty state followed by a fresh exchange.",
        {"echoes": 1}, {"empty_state": True, "reconnected": True, "fresh_arp": True},
    ),
}
ENGINE_CASES = {"normal", "resolution", "segmentation", "congestion", "recovery"}


def _trace(name, inputs):
    match name:
        case "availability":
            return {"availability": statistics.fmean(inputs["success"])}
        case "burst":
            counts = inputs["frames_per_second"]
            return {"peak_to_median": max(counts) / statistics.median(counts)}
        case "identity":
            errors = sum(inputs["inventory"][k] != v for k, v in inputs["observed"])
            return {"mismatches": errors}
        case "latency":
            delays = inputs["delay_ms"]
            return {"mean_ms": statistics.fmean(delays),
                    "jitter_ms": statistics.fmean(abs(a - b) for a, b in pairwise(delays))}
        case "degradation":
            return {"slowdown": statistics.median(inputs["after_ms"])
                    / statistics.median(inputs["before_ms"])}
        case "filtering":
            pairs = list(zip(inputs["allowed"], inputs["accepted"], strict=True))
            return {"false_accept": pairs.count((False, True)),
                    "false_reject": pairs.count((True, False))}
        case "anomaly":
            pairs = zip(inputs["positive"], inputs["alert"], strict=True)
            hits = sum(actual and alert for actual, alert in pairs)
            return {"precision": hits / sum(inputs["alert"]),
                    "recall": hits / sum(inputs["positive"])}
        case _:
            raise ValueError(name)


def _lab(engine, segments):
    for i, segment in enumerate(segments, 1):
        engine.create_endpoint(
            f"n{i}", network=segment, mac=f"02:00:00:00:00:0{i}", ipv4=f"192.168.239.{i}"
        )
    return SyntheticProtocolNetwork(engine)


def _measure(name, inputs, engine):
    segments = inputs.get("segments", ["a", "a"])
    network = _lab(engine, segments)
    if name in {"segmentation", "congestion"}:
        arrivals = inputs.get("arrivals", 1)
        rejected = 0
        reason = "different_networks" if name == "segmentation" else "queue_full"
        for _ in range(arrivals):
            try:
                engine.dispatch("n1", "n2", b"sample")
            except SyntheticEngineError as error:
                if error.message_code != f"synthetic.{reason}":
                    raise
                rejected += 1
        count = engine.stats().queued_packet_count
        if name == "segmentation":
            return {"blocked": rejected == 1, "delivered": count}
        return {"queued": count, "rejected": rejected, "loss_fraction": rejected / arrivals}
    replies = [network.ping("n1", "192.168.239.2") for _ in range(inputs["echoes"])]
    if name == "normal":
        return {"frames": len(network.capture), "replies": len(replies)}
    if name == "resolution":
        return {"arp_exchanges": sum(reply.arp_resolved for reply in replies),
                "cache_entries": len(network.arp_cache["n1"])}
    if name != "recovery":
        raise ValueError(name)
    engine.destroy_all()
    restored = _lab(engine, segments)
    empty = not restored.arp_cache and not engine.stats().queued_packet_count
    reply = restored.ping("n1", "192.168.239.2")
    return {"empty_state": empty, "reconnected": reply.payload == b"polmon",
            "fresh_arp": reply.arp_resolved}


def run_references() -> dict:
    runs = []
    for name, (ru, en, inputs, expected) in CASES.items():
        engine = SyntheticEngine(max_endpoints=2) if name in ENGINE_CASES else None
        started = datetime.now(UTC)
        failure = None
        try:
            actual = _measure(name, inputs, engine) if engine else _trace(name, inputs)
        except (SyntheticEngineError, ValueError, ArithmeticError, KeyError) as error:
            actual = None
            failure = getattr(error, "message_code", type(error).__name__)
        finally:
            if engine:
                engine.destroy_all()
        cleaned = not engine or not (engine.endpoints or engine.networks or len(engine.scheduler))
        runs.append({
            "id": name, "theory": {"ru": ru, "en": en},
            "source": "l0" if engine else "synthetic_trace",
            "diagram": ("n1 ── a ╳ b ── n2" if name == "segmentation" else "n1 ── a ── n2")
            if engine else "trace → evaluator → metrics",
            "started_at": started.isoformat(), "finished_at": datetime.now(UTC).isoformat(),
            "inputs": inputs, "expected": expected, "observed": actual,
            "cleanup_complete": cleaned, "error": failure,
            "status": "passed" if actual == expected and cleaned else "failed",
        })
    return {
        "polmon_version": __version__,
        "definitions_sha256": hashlib.sha256(
            json.dumps(CASES, sort_keys=True).encode()
        ).hexdigest(),
        "evaluation": "exact metric equality and empty state after cleanup",
        "runs": runs, "passed": sum(row["status"] == "passed" for row in runs),
    }
