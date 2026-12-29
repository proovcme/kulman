"""One Bolid controller. Ratings are bound to a specific manual and firmware."""

from collections import defaultdict
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import Field, StrictBool, StrictInt, model_validator

from . import topology
from .model import Key, Strict
from .topology import Name, Network

PROFILES = {
    "С2000-КДЛ": dict(
        firmware="2.36",
        manual="АЦДР.426469.012 РЭп изм. 8 от 15.09.2025",
        url="https://bolid.ru/files/373/566/s2000_kdl_rep_oct_25.pdf",
        max_address=127,
        recommended_ma=64,
        max_ma=84,
        max_drop_v=2,
        max_ohm=200,
        max_nf=100,
    ),
    "С2000-КДЛ-2И": dict(
        firmware="1.36",
        manual="АЦДР.426469.037 РЭп изм. 9 от 16.09.2025",
        url="https://bolid.ru/files/373/566/s2000_kdl_2i_rep_v.1.36_oct_25.pdf",
        max_address=127,
        recommended_ma=64,
        max_ma=84,
        max_drop_v=2,
        max_ohm=200,
        max_nf=100,
    ),
}
Value = Annotated[Decimal, Field(ge=0, max_digits=12, decimal_places=6)]


class Device(Strict):
    role: Literal["device", "isolator", "junction"]
    model: Key
    evidence: Key
    current_ma: Value
    addresses: list[StrictInt] = Field(default_factory=list, max_length=127)

    @model_validator(mode="after")
    def check_role(self):
        if self.role == "device" and not self.addresses:
            raise ValueError("Укажите все адреса АУ")
        if self.role == "junction" and (self.addresses or self.current_ma):
            raise ValueError("Пассивная точка разветвления не занимает адрес и не потребляет ток")
        return self


class Section(Strict):
    start: Name
    end: Name
    loop_ohm: Value = Field(gt=0, description="Сумма сопротивлений обеих жил участка, Ом")
    capacitance_nf: Value = Field(gt=0)
    evidence: Key


class DplsCheck(Strict):
    controller: Literal["С2000-КДЛ", "С2000-КДЛ-2И"]
    firmware: Key
    basis: Literal["documented", "assumed"]
    network: Network
    ring_enabled: StrictBool
    devices: dict[Name, Device] = Field(min_length=1, max_length=1999)
    sections: list[Section] = Field(min_length=1, max_length=2200)
    details: StrictBool = Field(False, description="Вернуть ток и падение напряжения каждого участка")


def radial(source, devices, sections, cut, profile, issues, details):
    """Orient the open circuit, sum downstream loads, then propagate voltage drops."""
    graph = defaultdict(list)
    for pair, line in sections.items():
        if pair != cut:
            graph[line.start].append((line.end, line.loop_ohm))
            graph[line.end].append((line.start, line.loop_ohm))
    parent = {source: None}
    order = [source]
    for node in order:
        for other, ohm in graph[node]:
            if other not in parent:
                parent[other] = node, ohm
                order.append(other)
    if len(order) != len(devices) + 1 or len(sections) - int(cut is not None) != len(devices):
        raise ValueError("Расчётная схема должна быть связным деревом")
    currents = {n: d.current_ma for n, d in devices.items()}
    currents[source] = Decimal(0)
    for n in reversed(order[1:]):
        currents[parent[n][0]] += currents[n]
    drop = {source: Decimal(0)}
    resistance = {source: Decimal(0)}
    for n in order[1:]:
        prev, ohm = parent[n]
        resistance[n] = resistance[prev] + ohm
        drop[n] = drop[prev] + ohm * currents[n] / 1000
    units = [n for n in order[1:] if devices[n].role != "junction"]
    opened = sorted(cut) if cut else None
    result = dict(open_edge=opened)
    if details:
        result["sections"] = [
            dict(
                start=parent[n][0],
                end=n,
                current_ma=float(currents[n]),
                section_drop_v=float(drop[n] - drop[parent[n][0]]),
                total_drop_v=float(drop[n]),
                total_ohm=float(resistance[n]),
            )
            for n in order[1:]
        ]
    for code, values, limit in [
        ("DROP_V", drop, profile["max_drop_v"]),
        ("RESISTANCE_OHM", resistance, profile["max_ohm"]),
    ]:
        worst = max(units, key=values.get)
        result[code.lower()] = dict(
            node=worst, value=float(values[worst]), margin=float(limit - values[worst])
        )
        if values[worst] > limit:
            issues.append(
                dict(code=code, open_edge=opened, node=worst, actual=float(values[worst]), limit=limit)
            )
    return result


def check(data: DplsCheck) -> dict:
    net = data.network
    profile = PROFILES[data.controller]
    issues, pending, scenarios = [], [], []
    review = topology.check(net)
    if review["status"] != "ok":
        pending.append(dict(code="TOPOLOGY_REVIEW"))
    if data.firmware != profile["firmware"]:
        pending.append(dict(code="FIRMWARE_UNVERIFIED", actual=data.firmware))
    if data.basis == "assumed":
        pending.append(dict(code="ASSUMED"))
    if net.profile and net.profile not in ("dpls-ring", "dpls-tree", "dpls-mixed", "dpls-section"):
        raise ValueError("Профиль сети не относится к ДПЛС")
    ring = net.kind in ("ring", "ring_with_branches")
    if data.ring_enabled != ring:
        issues.append(dict(code="RING_SETTING"))
    if net.profile == "dpls-section":
        pending.append(dict(code="PARTIAL_CIRCUIT"))
    expected = set(net.nodes) - {net.source}
    if set(data.devices) != expected:
        raise ValueError(f"Проверьте состав узлов ДПЛС: {sorted(expected ^ set(data.devices))[:10]}")
    if not any(d.role == "device" for d in data.devices.values()):
        raise ValueError("Нет адресных устройств")
    sections = {frozenset((s.start, s.end)): s for s in data.sections}
    if (
        len(sections) != len(data.sections)
        or len(sections) != len(net.edges)
        or set(sections) != {frozenset((e.start, e.end)) for e in net.edges}
    ):
        raise ValueError("Каждому ребру ДПЛС нужен один участок с теми же концами")
    owners = defaultdict(list)
    for tag, d in data.devices.items():
        if d.role == "device" and not d.current_ma:
            pending.append(dict(code="VERIFY_ZERO_CURRENT", node=tag))
        for address in d.addresses:
            owners[address].append(tag)
    for address, tags in sorted(owners.items()):
        if not 1 <= address <= profile["max_address"]:
            issues.append(dict(code="ADDRESS_RANGE", address=address, nodes=tags))
        if len(tags) > 1:
            issues.append(dict(code="ADDRESS_REPEAT", address=address, nodes=tags))
    current = sum(d.current_ma for d in data.devices.values())
    capacitance = sum(s.capacitance_nf for s in data.sections)
    if current > profile["max_ma"]:
        issues.append(dict(code="CURRENT_LIMIT", limit=profile["max_ma"]))
    elif current > profile["recommended_ma"]:
        pending.append(dict(code="CURRENT_RECOMMENDATION", limit=profile["recommended_ma"]))
    if capacitance > profile["max_nf"]:
        issues.append(dict(code="CAPACITANCE", limit=profile["max_nf"]))
    if review["status"] == "ok":
        cuts = [pair for pair in sections if net.source in pair] if ring else [None]
        scenarios = [
            radial(net.source, data.devices, sections, cut, profile, issues, data.details)
            for cut in cuts
        ]
    return dict(
        status="conflict" if issues else "conditional" if pending else "ok",
        controller=data.controller,
        profile=profile,
        topology=review,
        scenarios=scenarios,
        current_ma=float(current),
        capacitance_nf=float(capacitance),
        occupied_addresses=len(owners.keys() & set(range(1, profile["max_address"] + 1))),
        issues=issues,
        pending=pending,
        scope="РЭп, пп. 1.2, 1.4.2 и разд. 10. Участки по двум жилам. Для кольца два обрыва у КДЛ. Отдельно проверить совместимость АУ, изоляцию, локализацию КЗ, монтаж и требования объекта.",
    )
