import pytest
from conftest import example

from kulman.dpls import DplsCheck, check


@pytest.fixture
def data():
    return dict(example("kit_check_dpls.json")["data"], basis="documented")


def run(data):
    return check(DplsCheck(**data))


def codes(result, key="issues"):
    return {i["code"] for i in result[key]}


def test_mixed_and_firmware(data):
    data["details"] = True
    out = run(data)
    assert [s["current_ma"] for s in out["scenarios"][0]["sections"]] == [10, 7, 5]
    assert out["status"] == "ok"
    assert out["occupied_addresses"] == 4 and out["current_ma"] == 10
    assert out["scenarios"][0]["drop_v"] == dict(node="А3", value=0.49, margin=1.51)
    assert out["scenarios"][1]["drop_v"]["value"] == 0.16
    data["controller"] = "С2000-КДЛ-2И"
    assert codes(run(data), "pending") == {"FIRMWARE_UNVERIFIED"}
    data["firmware"] = "1.36"
    assert "426469.037" in run(data)["profile"]["manual"]
    assert run(data)["status"] == "ok"


def test_2i_tree_and_boundary():
    data = example("kit_check_dpls_2i.json")["data"]
    out = run(data)
    assert out["scenarios"][0]["drop_v"]["value"] == 0.23
    data["devices"]["А1"]["current_ma"] = 5
    data["sections"][0].update(loop_ohm=170, capacitance_nf=80)
    data["sections"][2]["loop_ohm"] = 30
    assert not codes(run(data))
    data["sections"][2]["loop_ohm"] = 30.1
    assert codes(run(data)) == {"RESISTANCE_OHM"}


def test_limits(data):
    data["devices"]["А3"].update(addresses=[2, 128], current_ma=79)
    data["sections"][3].update(loop_ohm=180, capacitance_nf=71)
    out = run(data)
    assert "CURRENT_RECOMMENDATION" in codes(out, "pending")
    assert codes(out) == {"ADDRESS_REPEAT", "ADDRESS_RANGE", "RESISTANCE_OHM", "DROP_V", "CAPACITANCE"}
    data["devices"]["А3"]["current_ma"] = 79.01
    assert "CURRENT_LIMIT" in codes(run(data))


def test_tree(data):
    net = data["network"]
    net.update(kind="tree", profile="dpls-tree")
    net["edges"].pop(2)
    data["sections"].pop(2)
    assert codes(run(data)) == {"RING_SETTING"}
    data["ring_enabled"] = False
    assert run(data)["scenarios"][0]["drop_v"]["value"] == 0.16
    data["sections"].pop()
    with pytest.raises(ValueError):
        run(data)


def test_wrong_cycle(data):
    data["network"]["edges"][2]["end"] = "А3"
    data["sections"][2]["end"] = "А3"
    result = run(data)
    assert result["status"] == "conditional" and not result["scenarios"]
    assert "INVALID_RING_PORTS" in codes(result["topology"], "findings")
