"""Independent arithmetic for an issued circuit schedule. No database or drawing changes."""

from math import ceil, dist, fsum, isclose
from typing import Annotated, Literal

from pydantic import Field, NonNegativeFloat, PositiveFloat

from .model import XY, Key, Strict

Fraction = Annotated[float, Field(gt=0, le=1)]


class Evidence(Strict):
    tag: Key
    source: Key
    basis: Literal["assumed", "documented", "measured"]


class Reserve(Evidence):
    """Regulated output. Enter guaranteed minima or set basis to assumed."""

    supply_min_v: PositiveFloat
    input_drop_v: NonNegativeFloat
    converter_min_v: PositiveFloat
    output_min_v: PositiveFloat
    output_max_v: PositiveFloat
    efficiency: Fraction
    idle_a: PositiveFloat
    peak_a: PositiveFloat
    continuous_limit_a: PositiveFloat
    peak_limit_a: PositiveFloat
    peak_limit_s: PositiveFloat
    peak_s: PositiveFloat
    duration_h: PositiveFloat
    cable_drop_v: NonNegativeFloat
    contacts_v: NonNegativeFloat
    load_min_v: PositiveFloat
    usable_wh: PositiveFloat | None = None
    startup_a: NonNegativeFloat | None = None


class Feeder(Evidence):
    """2D path in mm. Add each vertical segment or tail in metres once."""

    xy_mm: Annotated[list[XY], Field(min_length=2)]
    rises_m: list[NonNegativeFloat]
    allowance_pct: NonNegativeFloat
    journal_m: PositiveFloat | None = None
    diagram_m: PositiveFloat | None = None


class Board(Evidence):
    phase_w: tuple[NonNegativeFloat, NonNegativeFloat, NonNegativeFloat]
    power_factors: tuple[Fraction, Fraction, Fraction]
    voltage_ln_v: PositiveFloat
    limit_pct: PositiveFloat
    expected_w: PositiveFloat


class CircuitCheck(Strict):
    boards: list[Board] = Field(default_factory=list)
    reserves: list[Reserve] = Field(default_factory=list)
    feeders: list[Feeder] = Field(default_factory=list)


def check(data: CircuitCheck) -> dict:
    results = []
    issues = []
    pending = []
    seen = set()

    def add(item, metrics, errors, verify=()):
        if item.tag in seen:
            raise ValueError(f"Duplicate tag {item.tag}")
        seen.add(item.tag)
        problems = [k for k, v in errors.items() if v]
        notes = list(verify)
        if item.basis == "assumed":
            notes.append("assumed_input")
        issues.extend(f"{item.tag}/{k}" for k in problems)
        pending.extend(f"{item.tag}/{k}" for k in notes)
        results.append(
            dict(
                tag=item.tag,
                basis=item.basis,
                source=item.source,
                metrics=metrics,
                issues=problems,
                verify=notes,
            )
        )

    for b in data.boards:
        amps = [w / (b.voltage_ln_v * pf) for w, pf in zip(b.phase_w, b.power_factors)]
        spread = 100 * (max(amps) - min(amps)) / min(amps) if min(amps) else None
        add(
            b,
            dict(phase_a=amps, spread_pct=spread, total_w=fsum(b.phase_w)),
            dict(
                missing_load=not isclose(fsum(b.phase_w), b.expected_w, abs_tol=1e-6),
                unpowered_phase=spread is None,
                unbalanced=spread is not None and spread > b.limit_pct + 1e-9,
            ),
        )
    for f in data.feeders:
        plan = fsum(dist(a, b) for a, b in zip(f.xy_mm, f.xy_mm[1:])) / 1000
        length = (plan + fsum(f.rises_m)) * (1 + f.allowance_pct / 100)
        cut = ceil(round(length, 9))
        add(
            f,
            dict(plan_m=plan, gross_m=length, cut_m=cut),
            dict(
                empty_route=not (plan + fsum(f.rises_m)),
                journal_mismatch=f.journal_m != cut,
                diagram_mismatch=f.diagram_m != cut,
            ),
        )
    for r in data.reserves:
        u = r.supply_min_v - r.input_drop_v
        if (
            u <= 0
            or r.output_max_v < r.output_min_v
            or r.idle_a > r.peak_a
            or r.peak_s > 3600 * r.duration_h
        ):
            raise ValueError(f"Inconsistent voltage, current or duration for {r.tag}")
        factor = r.output_max_v / (u * r.efficiency)
        idle, peak = r.idle_a * factor, r.peak_a * factor
        wh = u * (idle * r.duration_h + (peak - idle) * r.peak_s / 3600)
        end = r.output_min_v - r.cable_drop_v - r.contacts_v
        missing = [field for field in ("usable_wh", "startup_a") if getattr(r, field) is None]
        add(
            r,
            dict(
                input_min_v=u,
                idle_a=idle,
                peak_a=peak,
                required_wh=wh,
                terminal_min_v=end,
                margin_v=end - r.load_min_v,
            ),
            dict(
                input_low=u < r.converter_min_v,
                terminal_low=end + 1e-9 < r.load_min_v,
                overload=idle > r.continuous_limit_a,
                peak_overload=peak > r.peak_limit_a,
                pulse_too_long=peak > r.continuous_limit_a and r.peak_s > r.peak_limit_s,
                startup=(r.startup_a or 0) > r.peak_limit_a,
                energy=r.usable_wh is not None and wh > r.usable_wh,
            ),
            missing,
        )
    if not results:
        raise ValueError("Provide at least one circuit")
    return dict(
        results=results,
        issues=issues,
        verify=pending,
        status="fail" if issues else "conditional" if pending else "pass",
    )
