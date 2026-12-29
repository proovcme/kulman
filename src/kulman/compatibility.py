"""One supply output and its simultaneous loads, from cited ratings."""

from decimal import Decimal
from typing import Annotated, Literal

from pydantic import Field, StrictBool, model_validator

from .model import Key, Strict

Positive = Annotated[Decimal, Field(gt=0, max_digits=16, decimal_places=8)]
Drop = Annotated[Decimal, Field(ge=0, max_digits=16, decimal_places=8)]


class Port(Strict):
    tag: Key
    model: Key
    pin: Key
    manual: Key
    locator: Key
    basis: Literal["documented", "assumed"]
    kind: Literal["AC", "DC"]
    min_v: Positive
    max_v: Positive
    continuous_a: Positive
    peak_a: Positive | None = None
    peak_s: Positive | None = None
    frequency_hz: Positive | None = None
    polarity: Literal["+", "-", "either"] | None = None

    @model_validator(mode="after")
    def consistent(self):
        if self.min_v > self.max_v:
            raise ValueError("min_v > max_v")
        if (self.peak_a is None) != (self.peak_s is None):
            raise ValueError("Укажите вместе peak_a и peak_s")
        if self.peak_a is not None and self.peak_a < self.continuous_a:
            raise ValueError("peak_a < continuous_a")
        if self.kind == "AC" and self.polarity or self.kind == "DC" and self.frequency_hz:
            raise ValueError("Полярность задаётся для DC, частота для AC")
        return self


class Load(Port):
    drop_max_v: Drop | None = Field(None, description="Максимальные потери до входа, включая пуск")
    drop_basis: Key | None = None
    no_inrush: StrictBool = False

    @model_validator(mode="after")
    def startup(self):
        if self.no_inrush and self.peak_a is not None:
            raise ValueError("Для no_inrush не задавайте пусковой ток")
        return self


class Compatibility(Strict):
    source: Port
    loads: list[Load] = Field(min_length=1, max_length=500)


def check(data: Compatibility) -> dict:
    src = data.source
    issues, pending, inputs = [], [], []
    seen = set()
    for port in [src, *data.loads]:
        key = (port.tag, port.pin)
        if key in seen:
            raise ValueError(f"Повтор вывода {key}")
        seen.add(key)
        ref = dict(tag=port.tag, pin=port.pin)
        if port.basis == "assumed":
            pending.append(dict(code="ASSUMED", **ref))
        if port.kind == "AC" and port.frequency_hz is None:
            pending.append(dict(code="FREQUENCY_UNKNOWN", **ref))
        if port.kind == "DC" and (not port.polarity or port is src and port.polarity == "either"):
            pending.append(dict(code="POLARITY_UNKNOWN", **ref))

    for load in data.loads:
        ref = dict(tag=load.tag, pin=load.pin)
        minimum = None if load.drop_max_v is None else src.min_v - load.drop_max_v
        inputs.append(
            dict(**ref, min_v=float(minimum) if minimum is not None else None, max_v=float(src.max_v))
        )
        if load.drop_max_v is None or not load.drop_basis:
            pending.append(dict(code="DROP_UNVERIFIED", **ref))
        if not load.no_inrush and load.peak_a is None:
            pending.append(dict(code="INRUSH_UNKNOWN", **ref))
        if src.kind != load.kind:
            issues.append(dict(code="SUPPLY_KIND", **ref))
        elif src.kind == "AC":
            if src.frequency_hz and load.frequency_hz and src.frequency_hz != load.frequency_hz:
                issues.append(dict(code="FREQUENCY", **ref))
        elif (
            src.polarity in ("+", "-") and load.polarity in ("+", "-") and src.polarity != load.polarity
        ):
            issues.append(dict(code="POLARITY", **ref))
        if (minimum if minimum is not None else src.min_v) < load.min_v:
            issues.append(dict(code="UNDERVOLTAGE", **ref))
        if src.max_v > load.max_v:
            issues.append(dict(code="OVERVOLTAGE", **ref))

    steady = sum(x.continuous_a for x in data.loads)
    if steady > src.continuous_a:
        issues.append(dict(code="CONTINUOUS_OVERLOAD"))
    # All starts coincide. At each end of a pulse the load returns to its steady current.
    peak = sum(x.peak_a or x.continuous_a for x in data.loads)
    duration = Decimal(0)
    current = peak
    for load in sorted(data.loads, key=lambda x: x.peak_s or 0):
        if current <= src.continuous_a:
            break
        if load.peak_s:
            duration = load.peak_s
            current -= load.peak_a - load.continuous_a
    if peak > src.continuous_a:
        if src.peak_a is None:
            pending.append(dict(code="SOURCE_PEAK_UNKNOWN"))
        elif peak > src.peak_a:
            issues.append(dict(code="PEAK_OVERLOAD"))
        if src.peak_s and duration > src.peak_s:
            issues.append(dict(code="PEAK_DURATION"))
    return dict(
        status="conflict" if issues else "conditional" if pending else "ok",
        issues=issues,
        pending=pending,
        inputs=inputs,
        continuous_a=float(steady),
        margin_a=float(src.continuous_a - steady),
        peak_lower_bound_a=float(peak),
        overload_s=float(duration) if steady <= src.continuous_a else None,
        scope="Один выход, параллельные нагрузки, одновременный пуск. Сверка заданных паспортных значений. Защита, изоляция, режим КЗ и подлинность документов не проверялись.",
    )
