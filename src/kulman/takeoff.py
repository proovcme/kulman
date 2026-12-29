"""Plan length in the union of selected model-space windows."""

from collections import defaultdict

from pydantic import Field, model_validator
from shapely import LineString, Polygon, union_all

from . import cad, storage
from .model import XY, Key, Strict
from .verification import Positive, Report, unique


class Path(Strict):
    handle: Key
    layer: Key
    points: list[XY] = Field(min_length=2)


class Takeoff(Strict):
    evidence: Key
    layers: list[Key] = Field(min_length=1)
    windows: dict[Key, list[XY]] = Field(min_length=1)
    exclude: dict[Key, Key] = {}
    dwg: str | None = None
    paths: list[Path] | None = None
    mm_per_unit: Positive | None = None

    @model_validator(mode="after")
    def check(self):
        if bool(self.dwg) == bool(self.paths):
            raise ValueError("Укажите либо DWG, либо непустую выборку геометрии")
        if self.paths and self.mm_per_unit is None:
            raise ValueError("Укажите масштаб единиц")
        return self


def measure(data: Takeoff):
    r = Report()
    polygons = []
    for name, points in data.windows.items():
        if len(points) < 3:
            raise ValueError(name)
        poly = Polygon(points)
        if not poly.is_valid or poly.area <= 0:
            raise ValueError(f"Недопустимый контур {name}")
        polygons.append(poly)
    clip = union_all(polygons)
    layers = {s.casefold() for s in data.layers}
    exclude = {k.upper(): v for k, v in data.exclude.items()}
    paths = data.paths
    scale = data.mm_per_unit
    digest = None
    if data.dwg:
        digest, raw = cad.console(storage.source(data.dwg, ".dwg"), measure_layers=data.layers)
        if "paths" not in raw:
            raise ValueError("Обновите модуль Kulman.dll")
        factor = {
            "Millimeters": 1,
            "Centimeters": 10,
            "Meters": 1000,
            "Inches": 25.4,
            "Feet": 304.8,
        }.get(raw["units"])
        if factor and scale and factor != scale:
            raise ValueError("Масштаб расходится с INSUNITS")
        scale = scale or factor
        if not scale:
            raise ValueError("Уточните mm_per_unit по контрольному размеру")
        paths = [Path.model_validate(p) for p in raw["paths"]]
        for obj in raw["skipped"]:
            r.flag("UNSUPPORTED_OBJECT", **obj)
    unique(p.handle.upper() for p in paths)
    seen = {}
    totals = defaultdict(float)
    rows = []
    for path in paths:
        line = LineString(path.points)
        layer = path.layer.casefold()
        handle = path.handle.upper()
        reason = exclude.get(handle)
        if layer not in layers:
            reason = "Вне выбранных слоёв"
        if not line.length or not line.is_simple:
            r.flag("CHECK_GEOMETRY", handle=handle)
        inside = line.intersection(clip).length * scale
        if not reason and inside:
            key = layer, line.normalize().wkb
            if key in seen:
                r.flag("COINCIDENT_PATH", handle=handle, other=seen[key])
            seen[key] = handle
            totals[layer] += inside
        rows.append(
            dict(
                handle=handle,
                layer=path.layer,
                full_mm=line.length * scale,
                inside_mm=inside,
                counted_mm=inside if not reason else 0,
                excluded=reason,
            )
        )
    for k in sorted(exclude.keys() - {p.handle.upper() for p in paths}):
        r.flag("UNKNOWN_EXCLUSION", handle=k)
    for k in sorted(layers - totals.keys()):
        r.flag("NO_MEASURED_LENGTH", layer=k)
    return r.result(
        "Длина в плане по объединению контуров в координатах модели. Совпадающие разные объекты требуют решения. Без вертикалей и запаса.",
        sha256=digest,
        mm_per_unit=scale,
        items=rows,
        by_layer_mm=dict(totals),
        total_m=sum(totals.values()) / 1000,
    )
