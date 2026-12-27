"""Учебные наблюдения и сравнение решений. Сетевой ввод-вывод отсутствует."""

from dataclasses import asdict, dataclass
from enum import StrEnum


class Case(StrEnum):
    MAIL = "mail"
    ARP = "arp"
    DHCP = "dhcp"


@dataclass(frozen=True)
class Record:
    identity: str
    attribute: str
    topic: str = ""


@dataclass(frozen=True)
class Verdict:
    incident: bool
    reason: str


@dataclass(frozen=True)
class Study:
    case: Case
    reference: Record
    records: tuple[Record, ...]
    truth: tuple[Verdict, ...]

    def decisions(self, record: Record) -> dict[str, bool]:
        # Правила получают только наблюдение и справочник, без эталонной метки.
        identity = record.identity != self.reference.identity
        attribute = record.attribute != self.reference.attribute
        return {"accept_all": False, "identity": identity, "either": identity or attribute,
                "both": identity and attribute}

    def results(self, answers: dict[int, bool]) -> dict:
        rows = []
        for i, record in enumerate(self.records):
            rows.append({"id": i + 1, "observed": asdict(record),
                         "expected": asdict(self.truth[i]), "decisions": self.decisions(record),
                         "operator": answers.get(i)})
        expected = [v.incident for v in self.truth]
        scores = {key: metrics(expected, [r["decisions"][key] for r in rows])
                  for key in self.decisions(self.reference)}
        if all(r["operator"] is not None for r in rows):
            scores["operator"] = metrics(expected, [r["operator"] for r in rows])
        return {"model": "incident-study-v1", "simulated": True, "case": self.case.value,
                "reference": asdict(self.reference), "records": rows, "scores": scores}


def metrics(expected: list[bool], decisions: list[bool]) -> dict:
    counts = dict.fromkeys(("tp", "fp", "tn", "fn"), 0)
    for incident, flag in zip(expected, decisions, strict=True):
        counts[("t" if incident == flag else "f") + ("p" if flag else "n")] += 1
    tp, fp, tn, fn = (counts[k] for k in ("tp", "fp", "tn", "fn"))
    return {**counts, "recall": tp / (tp + fn) if tp + fn else None,
            "precision": tp / (tp + fp) if tp + fp else None,
            "false_alarm_rate": fp / (fp + tn) if fp + tn else None}


def study(case: Case, *, source_ip: str, source_mac: str, peer_mac: str) -> Study:
    """Фиксированные выборки. Повтор не увеличивает объём наблюдений."""
    normal = Verdict(False, "normal")
    if case == Case.MAIL:
        # Только зарезервированные домены и текстовые темы, без реальных писем.
        sender = "desk@campus.test"
        return Study(case, Record(sender, sender), (
            Record(sender, sender, "schedule"),
            Record("desk@outside.test", sender, "report"),
            Record(sender, "archive@campus.test", "report"),
            Record("notice@other.test", "reply@other.test", "maintenance"),
            Record(sender, sender, "maintenance"),
            Record("desk@campus.test", "reply@other.test", "schedule"),
            Record("guest@partner.test", "guest@partner.test", "schedule"),
            Record(sender, sender, "report"),
        ), (normal, Verdict(True, "sender"), Verdict(False, "archive"), Verdict(True, "forged"),
            normal, Verdict(True, "reply"), Verdict(False, "partner"), normal))
    if case == Case.ARP:
        replacement = next(f"02:00:5e:00:53:{i:02x}" for i in range(1, 4)
                           if f"02:00:5e:00:53:{i:02x}" not in (source_mac, peer_mac))
        return Study(case, Record(source_ip, source_mac), (
            Record(source_ip, source_mac), Record(source_ip, peer_mac),
            Record(source_ip, source_mac), Record("192.0.2.31", source_mac),
            Record("192.0.2.32", peer_mac), Record(source_ip, replacement),
            Record("192.0.2.33", source_mac), Record(source_ip, source_mac),
        ), (normal, Verdict(True, "conflict"), normal, Verdict(False, "alias"),
            Verdict(True, "unknown_pair"), Verdict(False, "replacement"),
            Verdict(True, "wrong_ip"), normal))
    if case == Case.DHCP:
        return Study(case, Record(source_ip, source_ip), (
            Record(source_ip, "192.0.2.80"), Record(source_ip, source_ip),
            Record("192.0.2.81", source_ip), Record("192.0.2.82", "192.0.2.83"),
            Record(source_ip, source_ip), Record("192.0.2.84", source_ip),
            Record(source_ip, "192.0.2.85"), Record(source_ip, source_ip),
        ), (Verdict(True, "wrong_gateway"), normal, Verdict(False, "standby"),
            Verdict(True, "rogue"), normal, Verdict(True, "unauthorized"),
            Verdict(False, "migration"), normal))
    raise ValueError("Неизвестный вид наблюдений")
