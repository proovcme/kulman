"""Declared operating modes, connected components and dimensional checks. No solver."""

from collections import defaultdict, deque
from typing import Literal

from pydantic import Field, PositiveInt

from .model import Key, Strict
from .verification import Link, NonNeg, Positive, Report, reachable, tree, unique


class Duct(Link):
    flow_m3h: NonNeg
    area_m2: Positive | None = None
    damper: Key | None = None


class AirMode(Strict):
    mode: Key
    source: Key
    supply_m3h: NonNeg
    ducts: list[Duct] = Field(min_length=1, max_length=5000)
    terminals: dict[Key, NonNeg] = Field(min_length=1)
    targets: dict[Key, list[Key]] = {}
    closed: list[Key] = []
    tolerance_m3h: NonNeg = 0
    evidence: Key
    connectivity: Literal["verified", "drawing_only", "assumed"]


class AirNetwork(Strict):
    modes: list[AirMode] = Field(min_length=1)


def air(data: AirNetwork):
    unique(m.mode for m in data.modes)
    results = []
    for m in data.modes:
        r = Report()
        graph, nodes, leaves = tree(r, m.source, m.ducts)
        if m.connectivity != "verified":
            r.flag("VERIFY_CONNECTIONS")
        terminals = set(m.terminals)
        if leaves != terminals:
            r.flag(
                "TERMINAL_SET", unknown=sorted(leaves - terminals), missing=sorted(terminals - leaves)
            )
        unique(e.damper for e in m.ducts if e.damper)
        dampers = {e.damper: e.id for e in m.ducts if e.damper}
        unique(m.closed)
        for key in sorted((set(m.closed) | set(m.targets)) - dampers.keys()):
            r.flag("UNKNOWN_DAMPER", damper=key)
        closed = {dampers[k] for k in m.closed if k in dampers}
        balance = defaultdict(float)
        balance[m.source] = m.supply_m3h
        speeds = {}
        for e in m.ducts:
            balance[e.start] -= e.flow_m3h
            balance[e.end] += e.flow_m3h
            if e.area_m2:
                speeds[e.id] = e.flow_m3h / 3600 / e.area_m2
            if e.id in closed and e.flow_m3h > m.tolerance_m3h:
                r.flag("FLOW_THROUGH_CLOSED", edge=e.id)
        for n in sorted(nodes | terminals):
            residual = balance[n] - m.terminals.get(n, 0)
            if abs(residual) > m.tolerance_m3h + 1e-8:
                r.flag("FLOW_IMBALANCE", node=n, residual_m3h=residual)
        live = reachable(graph, m.source, closed)
        for t in sorted(terminals - live):
            if m.terminals[t] > m.tolerance_m3h:
                r.flag("ISOLATED_DEMAND", terminal=t)
        controls = {}
        for name, edge in dampers.items():
            # Toggle this one damper, keeping the rest of the mode unchanged.
            before = reachable(graph, m.source, closed - {edge})
            after = reachable(graph, m.source, closed | {edge})
            affected = (before - after) & terminals
            controls[name] = dict(
                isolated=sorted(affected), declared_m3h=sum(m.terminals[t] for t in affected)
            )
            if name in m.targets:
                wanted = set(m.targets[name])
                if wanted != affected:
                    r.flag(
                        "CONTROL_SCOPE",
                        damper=name,
                        uncontrolled=sorted(wanted - affected),
                        unintended=sorted(affected - wanted),
                    )
        results.append(
            r.result(
                "Проверка по заданным расходам.",
                mode=m.mode,
                controls=controls,
                speed_m_s=speeds,
                reachable_terminals=sorted(terminals & live),
            )
        )
    return dict(
        status="review" if any(m["issues"] for m in results) else "ok",
        modes=results,
        scope="Деревья притока по режимам. Отключение проверено по связности. Перераспределение расходов и давления не рассчитаны.",
    )


class Pipe(Link):
    circuit: Key
    leg: Literal["supply", "return"]
    riser: Key
    outside_mm: Positive
    wall_mm: Positive
    material: Key
    length_m: Positive
    evidence: Key


class PipeView(Strict):
    segments: list[Pipe] = Field(min_length=1)
    transitions: list[Key] = []


class Pipes(Strict):
    reference: Key
    views: dict[Key, PipeView] = Field(min_length=2)
    length_tolerance_m: NonNeg = 0


def pipes(data: Pipes):
    r = Report()
    if data.reference not in data.views:
        raise ValueError("Нет исходной сети")
    base = {s.id: s for s in data.views[data.reference].segments}
    totals = {}
    for view, network in data.views.items():
        unique(s.id for s in network.segments)
        rows = {s.id: s for s in network.segments}
        sections = defaultdict(set)
        adjacency = defaultdict(lambda: defaultdict(set))
        pairs = defaultdict(set)
        lengths = defaultdict(float)
        for edge in rows.values():
            if edge.wall_mm * 2 >= edge.outside_mm:
                r.flag("NO_BORE", view=view, edge=edge.id)
            if edge.start == edge.end:
                r.flag("SELF_LOOP", view=view, edge=edge.id)
            for node in (edge.start, edge.end):
                sections[edge.circuit, edge.leg, node].add(
                    (edge.outside_mm, edge.wall_mm, edge.material)
                )
            links = adjacency[edge.circuit, edge.leg]
            links[edge.start].add(edge.end)
            links[edge.end].add(edge.start)
            pairs[edge.circuit, edge.riser].add(edge.leg)
            lengths[edge.leg] += edge.length_m
        for (circuit, leg), links in adjacency.items():
            seen = set()
            pending = [next(iter(links))]
            while pending:
                node = pending.pop()
                if node in seen:
                    continue
                seen.add(node)
                pending.extend(links[node] - seen)
            if seen != links.keys():
                r.flag(
                    "DISCONNECTED_PIPE",
                    view=view,
                    circuit=circuit,
                    leg=leg,
                    nodes=sorted(links.keys() - seen),
                )
        for (circuit, leg, node), sizes in sections.items():
            if len(sizes) > 1 and node not in network.transitions:
                r.flag("UNMARKED_TRANSITION", view=view, circuit=circuit, leg=leg, node=node)
        for (circuit, riser), legs in pairs.items():
            if len(legs) != 2:
                r.flag("UNPAIRED_RISER", view=view, circuit=circuit, riser=riser, present=sorted(legs))
        totals[view] = dict(lengths)
        if view == data.reference:
            continue
        for key in sorted(rows.keys() | base.keys()):
            if key not in rows or key not in base:
                r.flag("MISSING_PIPE" if key not in rows else "EXTRA_PIPE", view=view, edge=key)
                continue
            a, b = base[key], rows[key]
            for field in Pipe.model_fields:
                x, y = getattr(a, field), getattr(b, field)
                if field == "evidence" or x == y:
                    continue
                if field == "length_m" and abs(x - y) <= data.length_tolerance_m + 1e-9:
                    continue
                r.flag(
                    "PIPE_MISMATCH",
                    view=view,
                    edge=key,
                    field=field,
                    expected=x,
                    actual=y,
                    sources=[a.evidence, b.evidence],
                )
    return r.result(
        "Сверены парные стояки, переходы и участки. Длины без запаса и изоляции.", lengths_m=totals
    )


class Envelope(Strict):
    width_mm: Positive
    height_mm: Positive
    depth_mm: Positive


class Allowance(Strict):
    left: NonNeg
    right: NonNeg
    top: NonNeg
    bottom: NonNeg
    front: NonNeg
    back: NonNeg


class Place(Strict):
    id: Key
    opening: Envelope
    body: Envelope
    insulation: Allowance | None
    flanges: Allowance | None
    drive: Allowance | None
    fixing: Allowance | None
    service: Allowance | None
    removal_verified: bool | None
    evidence: Key


class Installation(Strict):
    places: list[Place] = Field(min_length=1)


def installation(data: Installation):
    unique(p.id for p in data.places)
    r = Report()
    items = []
    for p in data.places:
        margins = {}
        layers = ["insulation", "flanges", "drive", "fixing", "service"]
        missing = [layer for layer in layers if getattr(p, layer) is None]
        if missing:
            r.flag("UNKNOWN_ALLOWANCE", place=p.id, missing=missing)
        if p.removal_verified is not True:
            r.flag("REMOVAL_NOT_VERIFIED", place=p.id)
        for dim, sides in [
            ("width_mm", ("left", "right")),
            ("height_mm", ("top", "bottom")),
            ("depth_mm", ("front", "back")),
        ]:
            needed = getattr(p.body, dim)
            for layer in layers:
                extra = getattr(p, layer)
                if extra:
                    needed += sum(getattr(extra, side) for side in sides)
                if layer in ("fixing", "service"):
                    margin = getattr(p.opening, dim) - needed
                    stage = "mounted" if layer == "fixing" else "service"
                    unknown = any(m != "service" or stage == "service" for m in missing)
                    margins.setdefault(stage, {})[dim] = None if unknown else margin
                    if margin < -1e-8:
                        r.flag(
                            "SHORTAGE",
                            place=p.id,
                            stage=stage,
                            dimension=dim,
                            minimum_shortage_mm=-margin,
                        )
        items.append(dict(id=p.id, margin_mm=margins))
    return r.result(
        "Прямоугольный свободный проём, дополнительные вылеты без перекрытий. Проверить положение осей и путь снятия на разрезе.",
        items=items,
    )


class RefrigerantLine(Link):
    length_m: Positive
    gas_mm: Positive
    liquid_mm: Positive


class Indoor(Strict):
    total_kw: Positive
    sensible_kw: Positive | None
    load_kw: NonNeg
    sensible_load_kw: NonNeg
    duty: Literal["working", "standby", "future", "spare"]
    drain: Key | None
    evidence: Key


class Branch(Strict):
    model: Key
    ports: PositiveInt
    limit_kw: Positive


class VRF(Strict):
    outdoor: Key
    outdoor_available_kw: Positive
    connected_limit_kw: Positive
    max_path_m: Positive
    max_total_m: Positive
    lines: list[RefrigerantLine] = Field(min_length=1)
    indoors: dict[Key, Indoor] = Field(min_length=1)
    branches: dict[Key, Branch]
    verified_drains: dict[Key, Key]
    allowed_pairs_mm: list[tuple[Positive, Positive]] = Field(min_length=1)
    evidence: Key


def vrf(data: VRF):
    r = Report()
    graph, nodes, leaves = tree(r, data.outdoor, data.lines)
    if r.issues:
        return r.result("Исправьте структуру дерева до подсчёта длин и нагрузок.")
    connected = {k for k, u in data.indoors.items() if u.duty in ("working", "standby")}
    if connected != leaves:
        r.flag("INDOOR_SET", missing=sorted(connected - leaves), unexpected=sorted(leaves - connected))
    forks = {n for n in nodes if len(graph[n]) > 1}
    if forks != data.branches.keys():
        r.flag(
            "BRANCH_SET",
            missing=sorted(forks - data.branches.keys()),
            extra=sorted(data.branches.keys() - forks),
        )
    distances = {data.outdoor: 0.0}
    order = []
    queue = deque([data.outdoor])
    while queue:
        node = queue.popleft()
        order.append(node)
        for edge in graph[node]:
            distances[edge.end] = distances[node] + edge.length_m
            if (edge.gas_mm, edge.liquid_mm) not in data.allowed_pairs_mm:
                r.flag("PIPE_PAIR", edge=edge.id)
            queue.append(edge.end)
    total = sum(e.length_m for e in data.lines)
    if total > data.max_total_m + 1e-9:
        r.flag("TOTAL_LENGTH", actual=total, limit=data.max_total_m)
    for n in sorted(leaves):
        if distances[n] > data.max_path_m + 1e-9:
            r.flag("PATH_LENGTH", unit=n, actual=distances[n], limit=data.max_path_m)
    loads = defaultdict(float)
    demand = 0.0
    if not any(u.duty == "working" for u in data.indoors.values()):
        r.flag("NO_WORKING_UNIT")
    for key in sorted(connected):
        u = data.indoors[key]
        loads[key] = u.total_kw
        if u.duty == "working":
            demand += u.load_kw
        if not u.drain or u.drain not in data.verified_drains:
            r.flag("DRAIN_UNVERIFIED", unit=key)
        if u.load_kw > u.total_kw or u.sensible_load_kw > u.load_kw:
            r.flag("UNIT_CAPACITY", unit=key)
        if u.sensible_kw is None or not u.sensible_load_kw <= u.sensible_kw <= u.total_kw:
            r.flag(
                "SENSIBLE_CAPACITY",
                unit=key,
                required_kw=u.sensible_load_kw,
                available_kw=u.sensible_kw,
            )
    for n in reversed(order):
        if graph[n]:
            loads[n] = sum(loads[e.end] for e in graph[n])
        if n in data.branches:
            b = data.branches[n]
            if len(graph[n]) != b.ports or loads[n] > b.limit_kw + 1e-9:
                r.flag(
                    "BRANCH_MISMATCH", node=n, model=b.model, ports=len(graph[n]), connected_kw=loads[n]
                )
    connected_kw = sum(data.indoors[k].total_kw for k in sorted(connected))
    if connected_kw > data.connected_limit_kw + 1e-9:
        r.flag("CONNECTED_LIMIT", connected_kw=connected_kw, limit_kw=data.connected_limit_kw)
    if demand > data.outdoor_available_kw + 1e-9:
        r.flag("OUTDOOR_CAPACITY", required_kw=demand, available_kw=data.outdoor_available_kw)
    return r.result(
        "Один рабочий режим. Пределы и доступная мощность из подбора. Геометрические длины без эквивалентов и дозаправки.",
        connected_kw=connected_kw,
        working_load_kw=demand,
        total_m=total,
        paths_m={n: distances[n] for n in sorted(leaves)},
    )
