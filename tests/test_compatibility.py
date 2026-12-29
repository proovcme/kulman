import pytest
from conftest import example
from pydantic import ValidationError

from kulman.compatibility import Compatibility, check


@pytest.fixture
def pair():
    data = example("kit_check_compatibility.json")["data"]
    src, load = data["source"], data["loads"][0]
    src["basis"] = load["basis"] = "documented"
    return src, load


def run(src, *loads):
    return check(Compatibility(source=src, loads=loads))


def codes(result, key="issues"):
    return {i["code"] for i in result[key]}


def test_margins_and_evidence(pair):
    src, load = pair
    out = run(src, load)
    assert out["status"] == "ok" and out["inputs"][0]["min_v"] == 21.8
    assert out["margin_a"] == 0.6
    unknown = dict(load, basis="assumed", drop_max_v=None, peak_s=None, peak_a=None)
    out = run(src, unknown)
    assert out["status"] == "conditional" and out["inputs"][0]["min_v"] is None
    assert codes(out, "pending") == {"INRUSH_UNKNOWN", "DROP_UNVERIFIED", "ASSUMED"}
    assert codes(run(src, dict(load, polarity="-", min_v=22, max_v=24))) == {
        "POLARITY",
        "UNDERVOLTAGE",
        "OVERVOLTAGE",
    }
    ac = dict(load, kind="AC", polarity=None, frequency_hz=50)
    assert codes(run(src, ac)) == {"SUPPLY_KIND"}
    assert codes(run(dict(src, kind="AC", polarity=None, frequency_hz=60), ac)) == {"FREQUENCY"}


def test_simultaneous_start_and_recovery(pair):
    src, load = pair
    other = dict(load, tag="A2", peak_s=2, peak_a=0.6)
    result = run(src, load, other)
    assert result["status"] == "ok" and result["overload_s"] == 0.2
    assert codes(run(src, load, dict(other, peak_a=1.2))) == {"PEAK_OVERLOAD", "PEAK_DURATION"}
    assert "CONTINUOUS_OVERLOAD" in codes(run(src, load, dict(other, continuous_a=0.7, peak_a=0.9)))
    assert codes(run(dict(src, peak_a=None, peak_s=None), load), "pending") == {"SOURCE_PEAK_UNKNOWN"}


def test_invalid(pair):
    src, load = pair
    with pytest.raises(ValueError):
        run(src, load, load)
    for changes in [
        dict(min_v=30),
        dict(peak_a=0.1),
        dict(drop_max_v=-2),
        dict(no_inrush=True),
        dict(min_v=True),
    ]:
        with pytest.raises(ValidationError):
            run(src, dict(load, **changes))
