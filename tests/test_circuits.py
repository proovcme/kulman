import pytest
from pydantic import ValidationError

from aec_design_kit.circuits import CircuitCheck, check

base = dict(tag="x", source="Sheet 1", basis="assumed")


def run(key, **data):
    return check(CircuitCheck.model_validate({key: [dict(base, **data)]}))


def test_boards():
    b = dict(
        phase_w=[100, 100, 105],
        power_factors=[0.75] * 3,
        voltage_ln_v=220,
        limit_pct=10,
        expected_w=305,
    )
    result = run("boards", **b)
    assert result["status"] == "conditional"
    assert result["results"][0]["metrics"]["spread_pct"] == pytest.approx(5.0)
    b["phase_w"] = [70, 90, 110]
    assert run("boards", **b)["issues"] == ["x/missing_load", "x/unbalanced"]
    b["phase_w"] = [0, 0, 0]
    assert "x/unpowered_phase" in run("boards", **b)["issues"]


def test_feeder():
    f = dict(
        xy_mm=[[0, 0], [3000, 0], [3000, 4000]],
        rises_m=[1, 2],
        allowance_pct=5,
        journal_m=11,
        diagram_m=10,
    )
    assert run("feeders", **f)["issues"] == ["x/diagram_mismatch"]
    f.update(diagram_m=11, basis="documented")
    assert run("feeders", **f)["status"] == "pass"
    f["allowance_pct"] = -1
    with pytest.raises(ValidationError):
        run("feeders", **f)


def test_reserve():
    r = dict(
        supply_min_v=10,
        input_drop_v=0.1,
        converter_min_v=9,
        output_min_v=12,
        output_max_v=12.4,
        efficiency=0.84,
        idle_a=2,
        peak_a=5,
        continuous_limit_a=5,
        peak_limit_a=8,
        peak_limit_s=60,
        peak_s=6,
        duration_h=1,
        cable_drop_v=0.5,
        contacts_v=0.15,
        load_min_v=10.8,
    )
    result = run("reserves", **r)
    assert result["results"][0]["metrics"]["terminal_min_v"] == pytest.approx(11.35)
    assert not result["issues"] and "x/usable_wh" in result["verify"]
    r.update(peak_limit_a=7, output_min_v=11.1, usable_wh=4, startup_a=10, peak_s=61)
    assert set(run("reserves", **r)["issues"]) == {
        "x/peak_overload",
        "x/terminal_low",
        "x/energy",
        "x/startup",
        "x/pulse_too_long",
    }


def test_empty():
    with pytest.raises(ValueError):
        check(CircuitCheck())
