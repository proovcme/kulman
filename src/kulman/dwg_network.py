"""Candidate device connections from one named layout of a verified drawing."""

from collections import defaultdict

from pydantic import Field
from shapely import Point, STRtree

from . import cad, topology
from .model import Strict
from .topology import Kind, Name, Network, Segment


class Extraction(Strict):
    drawing_id: Name
    layout: Name
    layers: list[Name] = Field(min_length=1, max_length=50)
    blocks: list[Name] = Field(min_length=1, max_length=200)
    attribute: Name
    source: Name
    kind: Kind
    profile: Name | None = None
    tolerance_mm: float = Field(ge=0, le=100)
    z_mm: float = 0


def extract(data: Extraction) -> dict:
    drawing = cad.drawing(data.drawing_id, True)
    if drawing["data"]["units"] != "Millimeters":
        raise ValueError("Для извлечения нужен DWG в мм")
    layout = next((row for row in drawing["data"]["layouts"] if row["name"] == data.layout), None)
    if layout is None:
        raise ValueError("Проверьте layout в kit_drawing")
    result = cad.read_wires(drawing, data.layout, data.layers)
    digest = drawing["sha"]
    return dict(
        sha256=digest, layout=data.layout, **trace(data, layout["references"], result["wires"], digest)
    )


def trace(data, refs, wires, digest):
    findings, nodes, devices = [], {}, {}
    count = 0

    def flag(code, **details):
        nonlocal count
        count += 1
        if len(findings) < 250:
            findings.append(dict(code=code, **details))

    names = {name.casefold() for name in data.blocks}
    found = set()
    for ref in refs:
        if ref["name"].casefold() not in names:
            continue
        x, y, z = ref["position"]
        if abs(z - data.z_mm) > 1e-6:
            flag("OTHER_ELEVATION", handle=ref["handle"])
            continue
        found.add(ref["name"].casefold())
        attrs = {k.casefold(): (v or "").strip() for k, v in ref["attributes"].items()}
        tag = attrs.get(data.attribute.casefold())
        if not tag or len(tag) > 128 or tag in nodes:
            flag("INVALID_OR_DUPLICATE_TAG", handle=ref["handle"], tag=tag)
            continue
        nodes[tag] = (x, y)
        devices[tag] = ref["handle"]
    if len(nodes) > 2000:
        raise ValueError("Выберите один контур до 2000 узлов")
    for name in data.blocks:
        if name.casefold() not in found:
            flag("BLOCK_NOT_FOUND", name=name)
    layers = {w["layer"].casefold() for w in wires}
    for layer in data.layers:
        if layer.casefold() not in layers:
            flag("EMPTY_LAYER", layer=layer)
    tags = list(nodes)
    index = STRtree([Point(p) for p in nodes.values()])
    # Only named devices become junctions. Exact unmarked endpoints may form bends.
    adjacency = defaultdict(list)
    parts = []
    for wire in wires:
        handle = wire["handle"]
        points = wire["points"]
        if wire["reason"]:
            flag(wire["reason"], handle=handle, entity=wire["type"])
            continue
        if any(abs(p[2] - data.z_mm) > 1e-6 for p in points):
            flag("OTHER_ELEVATION", handle=handle)
            continue
        path = []
        for x, y, _ in points:
            candidates = index.query(Point(x, y), predicate="dwithin", distance=data.tolerance_mm)
            if len(candidates) > 1:
                flag(
                    "AMBIGUOUS_NODE",
                    handle=handle,
                    point=[x, y],
                    nodes=[tags[i] for i in candidates[:10]],
                )
                break
            path.append(tags[candidates[0]] if len(candidates) else (x, y))
        else:
            start = 0
            for i in range(1, len(path)):
                if i < len(path) - 1 and not isinstance(path[i], str):
                    continue
                a, b = path[start], path[i]
                adjacency[a].append(len(parts))
                adjacency[b].append(len(parts))
                parts.append((a, b, path[start + 1 : i], handle))
                start = i

    for p, ids in adjacency.items():
        if isinstance(p, tuple) and len(ids) != 2:
            flag(
                "OPEN_END" if len(ids) == 1 else "UNNAMED_BRANCH",
                point=p,
                handles=[parts[i][3] for i in ids[:10]],
            )
    used, edges, handles = set(), [], []
    for tag in tags:
        for first in adjacency[tag]:
            if first in used:
                continue
            current, part = tag, first
            via, chain = [], []
            while part not in used:
                used.add(part)
                a, b, bends, handle = parts[part]
                chain.append(handle)
                via.extend(bends if current == a else reversed(bends))
                current = b if current == a else a
                if isinstance(current, str):
                    if len(via) > 500 or len(edges) >= 2200:
                        raise ValueError("Слишком много участков или вершин для Network")
                    edges.append(Segment(start=tag, end=current, via=via))
                    handles.append(chain)
                    break
                via.append(current)
                ids = adjacency[current]
                if len(ids) != 2:
                    break
                part = ids[1] if ids[0] == part else ids[0]
    for i, part in enumerate(parts):
        if i not in used:
            flag("UNTRACED", handle=part[3])
    network = review = None
    if len(nodes) >= 2 and edges:
        net = Network(
            kind=data.kind,
            source=data.source,
            nodes=nodes,
            edges=edges,
            profile=data.profile,
            evidence=f"DWG {digest} / {data.layout[:55]}",
        )
        review = topology.check(net)
        network = net.model_dump(mode="json", exclude_none=True)
    else:
        flag("NO_NETWORK")
    return dict(
        status="review" if findings or not review or review["status"] != "ok" else "candidate",
        network=network,
        topology=review,
        devices=devices,
        edge_handles=handles,
        findings=findings,
        truncated=count > len(findings),
        scope="Черновик по точкам вставки и вершинам. Проверьте полноту, привязки, клеммы и марки. Направление обхода условное. Пересечения не соединяются автоматически.",
    )
