"""Контрольный эхообмен и сравнение наблюдений для одной пары узлов."""

import json
from pathlib import Path
from typing import Literal

from pydantic import Field, StrictBool, StrictInt, model_validator

from polmon.backends.synthetic.engine import SyntheticEngine, SyntheticEngineError
from polmon.backends.synthetic.protocols import ETHERTYPE_ARP, SyntheticProtocolNetwork
from polmon.networking.arp import ARP_REQUEST, ArpPacket
from polmon.networking.ethernet import EthernetFrame
from polmon.networking.icmp import ECHO_REQUEST, IcmpEcho
from polmon.networking.ipv4 import IPv4Packet
from polmon.topology.models import IDENTIFIER, Interface, StrictModel

LEVELS = ("l0", "l1", "l2")


class Observation(StrictModel):
    origin: Literal["synthetic", "namespace", "guest"]
    delivered: StrictBool
    observed_at: StrictInt | None = Field(ge=0, le=253402300799999999)


class Exchange(StrictModel):
    """Метки времени — микросекунды Unix. Неизвестное время архива — null."""

    model: Literal["echo-observations-v1"] = "echo-observations-v1"
    source: str = Field(pattern=IDENTIFIER.pattern)
    target: str = Field(pattern=IDENTIFIER.pattern)
    source_port: Interface
    target_port: Interface
    observations: dict[str, Observation]
    block: StrictInt = Field(ge=1)

    @model_validator(mode="after")
    def check_pair(self):
        a, b = self.source_port, self.target_port
        if self.source == self.target or a.ipv4 == b.ipv4 or a.mac == b.mac:
            raise ValueError("Нужны два разных узла")
        origins = {"l0": "synthetic", "l1": "namespace", "l2": "guest"}
        if any(origins.get(k) != v.origin for k, v in self.observations.items()):
            raise ValueError("Источник не соответствует уровню")
        return self

    def compare(self):
        expected = self.source_port.network == self.target_port.network
        return {
            level: "missing" if level not in self.observations else
            "match" if self.observations[level].delivered == expected else "different"
            for level in LEVELS
        }

    def trace(self):
        """Новый изолированный L0, без доступа к интерфейсам хоста."""
        engine = SyntheticEngine(max_endpoints=2)
        net = SyntheticProtocolNetwork(engine)
        names = {}
        try:
            for name, port in ((self.source, self.source_port), (self.target, self.target_port)):
                engine.create_endpoint(name, network=port.network, mac=port.mac, ipv4=port.ipv4)
                names[port.mac] = name
            try:
                net.ping(self.source, self.target_port.ipv4, payload=bytes(56))
            except SyntheticEngineError as exc:
                if exc.message_code != "synthetic.no_endpoint_for_ipv4":
                    raise
            frames = []
            for stamp, raw in net.capture.snapshot()[1]:
                packet = EthernetFrame.from_bytes(raw)
                if packet.ethertype == ETHERTYPE_ARP:
                    request = ArpPacket.from_bytes(packet.payload).operation == ARP_REQUEST
                    kind = "arp_request" if request else "arp_reply"
                else:
                    echo = IcmpEcho.from_bytes(IPv4Packet.from_bytes(packet.payload).payload)
                    kind = "echo_request" if echo.echo_type == ECHO_REQUEST else "echo_reply"
                frames.append({"observed_at": round(stamp * 1_000_000), "kind": kind,
                               "source": names[packet.source],
                               "target": names.get(packet.destination, "ff:ff:ff:ff:ff:ff")})
            return frames
        finally:
            engine.destroy_all()

    def report(self, *, local=False):
        frames = self.trace()
        shared = self.source_port.network == self.target_port.network
        reference = [
            ("arp_request", self.source, "ff:ff:ff:ff:ff:ff"),
            ("arp_reply", self.target, self.source),
            ("echo_request", self.source, self.target),
            ("echo_reply", self.target, self.source),
        ] if shared else []
        actual = [(f["kind"], f["source"], f["target"]) for f in frames]
        result = self.model_copy(deep=True)
        if local:
            result.observations["l0"] = Observation(
                origin="synthetic", delivered=any(f["kind"] == "echo_reply" for f in frames),
                observed_at=frames[-1]["observed_at"] if frames else None,
            )
        return {**result.model_dump(mode="json"), "comparison": result.compare(),
                "expected": shared, "trace_source": "local_l0_replay", "frames": frames,
                "reference_match": actual == reference}


def _unique(pairs):
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError("Повтор ключа JSON")
    return data


def read_exchange(path: Path) -> Exchange:
    if not path.is_file():
        raise ValueError("Ожидается файл")
    with path.open("rb") as stream:
        raw = stream.read(65537)
    if len(raw) > 65536:
        raise ValueError("Слишком большой файл")
    data = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
    if not isinstance(data, dict) or data.get("model") != "echo-observations-v1":
        raise ValueError("Неизвестный формат")
    # Производные поля пересчитываются; импортированные кадры не воспроизводятся.
    for key in ("comparison", "expected", "trace_source", "frames", "reference_match"):
        data.pop(key, None)
    return Exchange.model_validate(data)
