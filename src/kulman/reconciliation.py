"""Preserve independent observations. Compare physical items, not the number of labels."""

from collections import defaultdict
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import Field

from .model import Key, Strict
from .quantity_cells import DwgCell, ExcelCell, PdfCell, verify_cells
from .verification import NonNeg, Report, unique

Stage = Literal["design", "selection", "delivery", "installed", "decision"]
Quantity = Annotated[Decimal, Field(ge=0, max_digits=20, decimal_places=8)]


class Observation(Strict):
    id: Key
    asset: Key
    parameter: Key
    stage: Stage
    value: Key
    unit: str = ""
    source: Key
    revision: Key
    locator: Key
    confirmed: bool


class Choice(Strict):
    observation: Key
    reason: Key


class Evidence(Strict):
    observations: list[Observation] = Field(min_length=1)
    choices: list[Choice] = []


def reconcile(data: Evidence):
    r = Report()
    unique(o.id for o in data.observations)
    groups = defaultdict(list)
    ids = {}
    for o in data.observations:
        ids[o.id] = o
        groups[o.asset, o.parameter].append(o)
    choices = {}
    for c in data.choices:
        if c.observation not in ids:
            raise ValueError("Нет указанного наблюдения")
        o = ids[c.observation]
        k = o.asset, o.parameter
        if k in choices:
            raise ValueError("Несколько решений для одного параметра")
        choices[k] = c
    rows = []
    for (asset, param), obs in groups.items():
        key = dict(asset=asset, parameter=param)
        choice = choices.get((asset, param))
        variants = defaultdict(set)
        for o in obs:
            variants[o.stage].add((o.value, o.unit))
        conflict = any(len(v) > 1 for v in variants.values())
        differs = len(set.union(*variants.values())) > 1
        if conflict:
            r.flag("STAGE_CONFLICT", **key, stages=sorted(k for k, v in variants.items() if len(v) > 1))
        if differs and not choice:
            r.flag("DECISION_REQUIRED", **key)
        if choice and not ids[choice.observation].confirmed:
            r.flag("UNCONFIRMED_CHOICE", **key)
        if not choice and not any(o.confirmed for o in obs):
            r.flag("NO_CONFIRMED_VALUE", **key)
        rows.append(
            dict(
                **key,
                differs=differs,
                observations=[o.model_dump() for o in obs],
                choice=choice.model_dump() if choice else None,
            )
        )
    return r.result(
        "Сравнение в согласованных единицах. Выбор не подтверждает поставку или монтаж.", items=rows
    )


class Equipment(Strict):
    asset: Key
    mark: Key
    model: Key
    system: Key
    room: Key
    served_rooms: list[Key] = Field(min_length=1)
    duty: Literal["working", "standby", "future", "spare"]
    delivery: Literal["purchase", "existing", "reuse", "in_kit", "other", "remove", "undecided"]
    total_kw: NonNeg | None = None
    sensible_kw: NonNeg | None = None
    components: dict[Key, Quantity] = {}
    evidence: Key


class EquipmentReview(Strict):
    reference: Key
    views: dict[Key, list[Equipment]] = Field(min_length=2)
    tolerance_kw: NonNeg = 0


class Row(Strict):
    position: Key
    asset: Key
    name: Key
    model: str = ""
    unit: Key
    quantity: Quantity | None
    quantity_cell: PdfCell | ExcelCell | DwgCell | None = None
    delivery: Literal["purchase", "existing", "reuse", "in_kit", "other", "remove"]
    accounted_in: str = ""
    evidence: Key


class Schedules(Strict):
    reference: Key
    views: dict[Key, list[Row]] = Field(min_length=2)
    tolerance: Quantity = Decimal(0)


def compare(data: EquipmentReview | Schedules):
    """Compare separately transcribed registers, never aggregate repeated rows by SKU."""
    if data.reference not in data.views or not data.views[data.reference]:
        raise ValueError("Нужна непустая исходная ведомость")
    r = Report()
    schedules = isinstance(data, Schedules)
    tables = {}
    for view, entries in data.views.items():
        table = {}
        owners = {}
        for item in entries:
            k = (item.position, item.asset) if schedules else (item.asset,)
            ctx = dict(view=view, key=list(k), evidence=item.evidence)
            if k in table:
                r.flag("DUPLICATE_ROW", **ctx)
                continue
            table[k] = item
            if schedules:
                if item.delivery == "purchase":
                    if not item.quantity:
                        r.flag("MISSING_QUANTITY", **ctx)
                    if item.asset in owners:
                        r.flag("DOUBLE_PURCHASE", **ctx, other=owners[item.asset])
                    owners[item.asset] = item.position
                elif item.delivery in ("other", "in_kit"):
                    if item.quantity:
                        r.flag("REPEATED_ORDER", **ctx)
                    if not item.accounted_in:
                        r.flag("MISSING_OWNER", **ctx)
            else:
                if item.delivery == "undecided":
                    r.flag("DELIVERY_UNKNOWN", **ctx)
                if (
                    item.total_kw is not None
                    and item.sensible_kw is not None
                    and item.sensible_kw > item.total_kw
                ):
                    r.flag("POWER_CONFLICT", **ctx)
        tables[view] = table
    base = tables[data.reference]
    for view, table in tables.items():
        if view == data.reference:
            continue
        for k in sorted(table.keys() | base.keys()):
            ctx = dict(view=view, key=list(k))
            if k not in table or k not in base:
                r.flag(
                    "MISSING_ROW" if k not in table else "EXTRA_ROW",
                    **ctx,
                    evidence=(table.get(k) or base[k]).evidence,
                )
                continue
            a, b = base[k], table[k]
            for field in type(a).model_fields:
                if field in ("evidence", "quantity_cell"):
                    continue
                x, y = getattr(a, field), getattr(b, field)
                if field == "served_rooms":
                    x, y = sorted(x), sorted(y)
                if x == y:
                    continue
                if x is not None and y is not None:
                    if field == "quantity" and abs(x - y) <= data.tolerance:
                        continue
                    if field.endswith("_kw") and abs(x - y) <= data.tolerance_kw + 1e-10:
                        continue
                r.flag(
                    "MISMATCH",
                    **ctx,
                    field=field,
                    expected=a.model_dump(mode="json")[field],
                    actual=b.model_dump(mode="json")[field],
                    sources=[a.evidence, b.evidence],
                )
    return r.result(
        "Сверены переданные строки по независимым источникам в одинаковых единицах.",
        verified_quantity_cells=verify_cells(data, r) if schedules else None,
        reference=data.reference,
        rows={k: len(v) for k, v in tables.items()},
    )


class ChangeSheet(Strict):
    sheet: Key
    stamp: Key | None
    observed: list[Key]
    clouds: list[Key]
    exceptions: dict[Key, Key] = {}
    evidence: Key
    rechecked: bool


class Changes(Strict):
    revision: Key
    permit: dict[Key, list[Key]] = Field(min_length=1)
    sheet_register: list[Key]
    sheets: list[ChangeSheet]


def changes(data: Changes):
    r = Report()
    unique(data.sheet_register)
    unique(s.sheet for s in data.sheets)
    sheets = {s.sheet: s for s in data.sheets}
    for sheet in sorted(set(data.permit) | set(data.sheet_register) | set(sheets)):
        expected = set(data.permit.get(sheet, []))
        unique(data.permit.get(sheet, []))
        if not expected:
            r.flag("NO_PERMIT_SCOPE", sheet=sheet)
        if sheet not in data.sheet_register:
            r.flag("NOT_LISTED", sheet=sheet)
        s = sheets.get(sheet)
        if not s:
            r.flag("MISSING_PRINT", sheet=sheet)
            continue
        if s.stamp != data.revision:
            r.flag("WRONG_STAMP", sheet=sheet, actual=s.stamp, expected=data.revision)
        if not s.rechecked:
            r.flag("RECHECK_PRINT", sheet=sheet)
        unique(s.observed)
        unique(s.clouds)
        seen = set(s.observed)
        for code, items in [
            ("NOT_CHANGED", expected - seen),
            ("UNDECLARED", seen - expected),
            ("NO_CLOUD", seen - set(s.clouds) - set(s.exceptions)),
            ("EXTRA_CLOUD", set(s.clouds) - seen),
            ("STALE_EXCEPTION", set(s.exceptions) - seen),
        ]:
            if items:
                r.flag(code, sheet=sheet, areas=sorted(items), evidence=s.evidence)
    return r.result(
        "Сопоставлены идентификаторы участков по разрешению, ведомости и проверенным отпечаткам."
    )
