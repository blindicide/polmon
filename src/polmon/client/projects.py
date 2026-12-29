"""Автономный проект: схема, необязательный сценарий и ссылки на отчёты."""

import json
import math
import re
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID

import yaml
from PySide6.QtCore import QIODevice, QSaveFile

from polmon.client.studio import TopologyStudioModel
from polmon.core.yaml_loader import UniqueKeyLoader

FORMAT = "polmon-project-v1"
MAX_BYTES = 5_000_000
MAX_SOURCE = 2_000_000
MAX_REPORTS = 100


class ProjectError(ValueError):
    """Ключ сообщения для интерфейса."""


def _unique(pairs: list[tuple]) -> dict:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ProjectError("project.invalid")
    return result


def _check_source(text: str) -> None:
    if not isinstance(text, str) or "\0" in text or len(text.encode("utf-8")) > MAX_SOURCE:
        raise ProjectError("project.invalid")
    # Не разрешаем ссылки на общие поддеревья и циклические документы.
    for token in yaml.scan(text, Loader=yaml.SafeLoader):
        if isinstance(token, yaml.tokens.AliasToken | yaml.tokens.AnchorToken):
            raise ProjectError("project.alias")


def _check_scenario(text: str, topology: dict) -> None:
    data = yaml.load(text, Loader=UniqueKeyLoader)
    if (not isinstance(data, dict) or not isinstance(data.get("id"), str)
            or data.get("required_topology") != topology["id"]
            or not isinstance(data.get("initial_conditions", []), list)
            or not math.isfinite(float(data.get("timeout_seconds", 60)))):
        raise ValueError
    nodes = {node["id"]: node for node in topology["nodes"]}
    for section in ("sequence", "cleanup"):
        steps = data.get(section, [])
        if not isinstance(steps, list) or (section == "sequence" and not steps):
            raise ValueError
        for step in steps:
            if not isinstance(step, dict) or not isinstance(step.get("id"), str):
                raise ValueError
            if not math.isfinite(float(step.get("seconds", 1))):
                raise ValueError
            if not 0 <= int(step.get("expected_exit_status", 0)) <= 255:
                raise ValueError
            for key in ("source", "target"):
                if key in step and step[key] is not None and step[key] not in nodes:
                    raise ValueError
            if step.get("service") is not None:
                target = nodes[step["target"]]
                if step["service"] not in {s["id"] for s in target["services"]}:
                    raise ValueError


@dataclass(frozen=True)
class LabProject:
    topology: str
    scenario: str = ""
    reports: tuple[str, ...] = ()

    def checked(self) -> "LabProject":
        if len(self.reports) > MAX_REPORTS or any(
            not isinstance(key, str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}", key)
            for key in self.reports
        ) or len(set(self.reports)) != len(self.reports):
            raise ProjectError("project.invalid")
        try:
            _check_source(self.topology)
            topology = TopologyStudioModel.parse_document(self.topology)
            if not isinstance(topology.get("id"), str) or not topology["id"].strip():
                raise ValueError
            if len({UUID(n["uuid"]) for n in topology["nodes"]}) != len(topology["nodes"]):
                raise ValueError
            # В старых схемах UUID генерируется при чтении. Фиксируем его один раз.
            raw = yaml.safe_load(self.topology)
            source = self.topology
            if any("uuid" not in n for n in raw["nodes"]):
                for node, parsed in zip(raw["nodes"], topology["nodes"], strict=True):
                    node["uuid"] = parsed["uuid"]
                source = yaml.safe_dump(raw, sort_keys=False, allow_unicode=True)
            if len(source.encode("utf-8")) > MAX_SOURCE:
                raise ProjectError("project.invalid")
        except ProjectError:
            raise
        except (ValueError, yaml.YAMLError, TypeError, RecursionError, OverflowError) as exc:
            raise ProjectError("project.topology_error") from exc
        try:
            _check_source(self.scenario)
            if self.scenario.strip():
                _check_scenario(self.scenario, topology)
        except ProjectError:
            raise
        except (ValueError, KeyError, yaml.YAMLError, TypeError, RecursionError,
                OverflowError) as exc:
            raise ProjectError("project.scenario_error") from exc
        return LabProject(source, self.scenario, self.reports)

    @classmethod
    def read(cls, path: Path) -> "LabProject":
        if not path.is_file():
            raise OSError
        with path.open("rb") as stream:
            raw = stream.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            raise ProjectError("project.invalid")
        try:
            data = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
            if (not isinstance(data, dict)
                    or set(data) != {"format", "topology", "scenario", "reports"}
                    or data["format"] != FORMAT or not isinstance(data["reports"], list)):
                raise ProjectError("project.invalid")
            return cls(data["topology"], data["scenario"], tuple(data["reports"])).checked()
        except ProjectError:
            raise
        except (ValueError, RecursionError) as exc:
            raise ProjectError("project.invalid") from exc

    def save(self, path: Path) -> "LabProject":
        project = self.checked()
        data = {"format": FORMAT, "topology": project.topology, "scenario": project.scenario,
                "reports": project.reports}
        raw = (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        if len(raw) > MAX_BYTES:
            raise ProjectError("project.invalid")
        output = QSaveFile(str(path))
        if not output.open(QIODevice.OpenModeFlag.WriteOnly):
            raise OSError(output.errorString())
        if output.write(raw) != len(raw) or not output.commit():
            output.cancelWriting()
            raise OSError(output.errorString())
        return project
