"""Checks for one explicitly specified bus segment and optional traffic sample."""

from collections import Counter
from decimal import Decimal
from heapq import heappop, heappush
from typing import Annotated, Literal

from pydantic import Field, PositiveFloat, StrictBool, StrictInt

from . import topology
from .model import Key, Strict
from .topology import Kind, Name, Network

Time = Annotated[StrictInt, Field(ge=0, le=10**12)]
Rate = Annotated[StrictInt, Field(gt=0)]
Address = Annotated[StrictInt, Field(ge=0, le=63)]
Milliamp = Annotated[Decimal, Field(ge=0, max_digits=12, decimal_places=6)]


class Station(Strict):
    model: Key
    evidence: Key


class SerialStation(Station):
    bitrate: Rate
    terminated: StrictBool


class RsStation(SerialStation):
    frame_format: Key
    address: Key | None = None


class Event(Strict):
    sender: Name
    start_us: Time
    duration_us: Annotated[StrictInt, Field(gt=0, le=10**12)]


class CanFrame(Event):
    identifier: Annotated[StrictInt, Field(ge=0, le=2047)]


class Serial(Strict):
    required_terminators: list[Name] | Literal["ends"] = Field(
        description="Конкретные узлы по РЭ или ends для обоих концов линейной шины"
    )


class RS485(Serial):
    protocol: Literal["RS-485"]
    stations: dict[Name, RsStation]
    unique_addresses: StrictBool
    events: list[Event] = Field(default_factory=list, max_length=1000)


class CAN(Serial):
    protocol: Literal["CAN"]
    stations: dict[Name, SerialStation]
    events: list[CanFrame] = Field(default_factory=list, max_length=1000)


class DaliStation(Station):
    role: Literal["gear", "control", "supply"]
    address: Address | None = None
    current_ma: Milliamp


class DaliCommand(Strict):
    sender: Name
    target: Address | Literal["broadcast"]


class DALI(Strict):
    protocol: Literal["DALI"]
    stations: dict[Name, DaliStation]
    available_ma: Milliamp = Field(
        gt=0, description="Гарантированный бюджет этой линии по РЭ источников"
    )
    commands: list[DaliCommand] = Field(default_factory=list, max_length=1000)


class BusCheck(Strict):
    network: Network
    system: RS485 | CAN | DALI = Field(discriminator="protocol")
    evidence: Key
    basis: Literal["documented", "assumed"]
    allowed_kinds: list[Kind] = Field(min_length=1, max_length=5)
    junctions: list[Name] = Field(default_factory=list, max_length=1999)
    length_m: PositiveFloat | None = None
    max_length_m: PositiveFloat | None = None


def schedule_can(events, issues):
    # Classical base-format data frames. Occupancy includes intermission.
    queue = []
    ready = sorted(enumerate(events), key=lambda p: p[1].start_us)
    now = i = 0
    trace = []
    while queue or i < len(ready):
        if not queue:
            now = max(now, ready[i][1].start_us)
        while i < len(ready) and ready[i][1].start_us <= now:
            index, frame = ready[i]
            heappush(queue, (frame.identifier, index, frame))
            i += 1
        identifier, index, frame = heappop(queue)
        if any(other_id == identifier and other.sender != frame.sender for other_id, _, other in queue):
            issues.append(dict(code="CAN_ID_CONTENTION", identifier=identifier, at_us=now))
            break
        trace.append(
            dict(
                event=index,
                sender=frame.sender,
                identifier=identifier,
                start_us=now,
                wait_us=now - frame.start_us,
                end_us=now + frame.duration_us,
            )
        )
        now += frame.duration_us
    return trace


def serial(bus, net, issues, pending):
    stations = bus.stations
    if len({s.bitrate for s in stations.values()}) != 1:
        issues.append(dict(code="BITRATE"))
    actual = {tag for tag, s in stations.items() if s.terminated}
    if bus.required_terminators == "ends":
        degree = Counter(n for e in net.edges for n in (e.start, e.end))
        required = {tag for tag, d in degree.items() if d == 1}
        if len(required) != 2 or not required <= stations.keys() or max(degree.values()) > 2:
            issues.append(dict(code="NOT_LINEAR"))
    else:
        required = set(bus.required_terminators)
        if not required <= stations.keys() or len(required) != len(bus.required_terminators):
            raise ValueError("Проверьте перечень точек согласования")
    if actual != required:
        issues.append(
            dict(code="TERMINATION", missing=sorted(required - actual), extra=sorted(actual - required))
        )
    if any(e.sender not in stations for e in bus.events):
        raise ValueError("Неизвестный передатчик")
    if isinstance(bus, CAN):
        return schedule_can(bus.events, issues)
    if len({s.frame_format for s in stations.values()}) != 1:
        issues.append(dict(code="FRAME_FORMAT"))
    if bus.unique_addresses:
        seen = set()
        for tag, s in stations.items():
            if s.address is None:
                pending.append(dict(code="ADDRESS_UNKNOWN", node=tag))
            elif s.address in seen:
                issues.append(dict(code="ADDRESS_REPEAT", address=s.address, node=tag))
            seen.add(s.address)
    end = 0
    owner = None
    trace = []
    for index, e in sorted(enumerate(bus.events), key=lambda p: p[1].start_us):
        if e.start_us < end:
            issues.append(dict(code="TX_OVERLAP", events=[owner, index]))
        stop = e.start_us + e.duration_us
        if stop > end:
            end, owner = stop, index
        trace.append(dict(event=index, sender=e.sender, start_us=e.start_us, end_us=stop))
    return trace


def dali(bus, issues, pending):
    addresses = {}
    total = sum(s.current_ma for s in bus.stations.values())
    if total > bus.available_ma:
        issues.append(
            dict(code="BUS_CURRENT", actual_ma=float(total), limit_ma=float(bus.available_ma))
        )
    for tag, s in bus.stations.items():
        key = (s.role, s.address)
        if s.role == "supply":
            if s.address is not None:
                raise ValueError("Для отдельного источника адрес не предусмотрен")
            continue
        if s.address is None:
            pending.append(dict(code="ADDRESS_UNKNOWN", node=tag))
        elif key in addresses:
            issues.append(dict(code="ADDRESS_REPEAT", nodes=[addresses[key], tag], address=s.address))
        else:
            addresses[key] = tag
    for role in ("gear", "control"):
        if sum(s.role == role for s in bus.stations.values()) > 64:
            issues.append(dict(code="ADDRESS_CAPACITY", role=role))
    trace = []
    for index, c in enumerate(bus.commands):
        if c.sender not in bus.stations or bus.stations[c.sender].role != "control":
            raise ValueError("Для команды DALI укажите передающее устройство управления")
        recipients = [
            n
            for n, s in bus.stations.items()
            if s.role == "gear" and (c.target == "broadcast" or s.address == c.target)
        ]
        if not recipients:
            issues.append(dict(code="NO_RECIPIENT", command=index))
        trace.append(dict(command=index, recipients=recipients))
    return trace, float(total)


def check(data: BusCheck) -> dict:
    net, bus = data.network, data.system
    review = topology.check(net)
    junctions = set(data.junctions)
    if (
        junctions & bus.stations.keys()
        or junctions | bus.stations.keys() != net.nodes.keys()
        or not bus.stations
    ):
        raise ValueError("Узлы сети должны совпадать с составом станций и пассивных точек")
    issues, pending = [], []
    if review["status"] != "ok":
        pending.append(dict(code="TOPOLOGY_REVIEW"))
    if data.basis == "assumed":
        pending.append(dict(code="ASSUMED"))
    profiles = {"CAN": {"can-ft"}, "RS-485": {"rs485"}, "DALI": {"dali-tree"}}
    if net.kind not in data.allowed_kinds or net.profile and net.profile not in profiles[bus.protocol]:
        issues.append(dict(code="BUS_TOPOLOGY"))
    if data.length_m is None or data.max_length_m is None:
        pending.append(dict(code="LENGTH_UNVERIFIED"))
    elif data.length_m > data.max_length_m:
        issues.append(dict(code="LENGTH_LIMIT", actual_m=data.length_m, limit_m=data.max_length_m))
    current = None
    if isinstance(bus, DALI):
        trace, current = dali(bus, issues, pending)
    else:
        trace = serial(bus, net, issues, pending)
    return dict(
        status="conflict" if issues else "conditional" if pending else "ok",
        protocol=bus.protocol,
        evidence=data.evidence,
        topology=review,
        issues=issues,
        pending=pending,
        trace=trace,
        current_ma=current,
        scope="Один сегмент по заданному РЭ. Сценарий по переданным событиям. RS-485 полудуплекс, CAN базовые кадры данных 11 бит, DALI адресация ПРА. Без моделирования сигнала, подтверждений и повторов.",
    )
