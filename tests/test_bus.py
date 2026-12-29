import pytest
from conftest import example
from pydantic import ValidationError

from kulman.bus import BusCheck, check


@pytest.fixture
def data():
    return dict(example("kit_check_bus.json")["data"], basis="documented")


def run(data):
    return check(BusCheck(**data))


def codes(data):
    return {i["code"] for i in run(data)["issues"]}


def test_serial(data):
    assert run(data)["status"] == "ok"
    bus = data["system"]
    bus["stations"]["A"].update(address="1", terminated=False, bitrate=1200, frame_format="8E1")
    bus["events"][1]["start_us"] = 4999
    data["length_m"] = 101
    assert codes(data) == {
        "ADDRESS_REPEAT",
        "BITRATE",
        "FRAME_FORMAT",
        "TERMINATION",
        "TX_OVERLAP",
        "LENGTH_LIMIT",
    }
    bus["unique_addresses"] = False
    assert "ADDRESS_REPEAT" not in codes(data)


def test_can(data):
    data["network"].pop("profile")
    bus = data["system"]
    bus.update(protocol="CAN")
    bus.pop("unique_addresses")
    for s in bus["stations"].values():
        s.pop("frame_format")
        s.pop("address")
    for i, e in enumerate(bus["events"]):
        e.update(start_us=0, identifier=20 - i)
    result = run(data)
    assert result["trace"][1]["wait_us"] == 2000
    assert result["trace"][0]["sender"] == "A"
    bus["events"][0]["identifier"] = 19
    assert codes(data) == {"CAN_ID_CONTENTION"}
    bus["events"][0]["identifier"] = 2048
    with pytest.raises(ValidationError):
        run(data)


def test_dali(data):
    data["network"].update(profile="dali-tree", kind="tree")
    data["allowed_kinds"] = ["tree"]
    station = dict(model="Demo", evidence="1", address=0, current_ma=5)
    data["system"] = dict(
        protocol="DALI",
        available_ma=10,
        stations={"P": dict(station, role="control"), "A": dict(station, role="gear")},
        commands=[dict(sender="P", target=0)],
    )
    out = run(data)
    assert out["status"] == "ok" and out["trace"][0]["recipients"] == ["A"]
    data["system"]["available_ma"] = 8
    data["system"]["commands"][0]["target"] = 1
    assert codes(data) == {"BUS_CURRENT", "NO_RECIPIENT"}
    data["system"]["stations"]["A"]["address"] = 64
    with pytest.raises(ValidationError):
        run(data)
