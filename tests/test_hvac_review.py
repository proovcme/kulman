"""Synthetic fixtures. No project drawings or project-specific cutoffs."""

import json
import shutil
import subprocess
from copy import deepcopy
from pathlib import Path

import pytest
from pydantic import ValidationError

from kulman import cad, hvac, storage, takeoff, topology
from kulman import reconciliation as rec


def case(name):
    return json.loads((storage.REPO / "examples" / f"kit_{name}.json").read_text("utf8"))["data"]


def test_catalogue():
    profiles = topology.catalogue("ОВ")["sections"]["ОВ"]["profiles"]
    assert {p["id"] for p in profiles} >= {
        "air-supply",
        "air-extract",
        "heating-supply",
        "heating-return",
        "vrf-tree",
        "condensate",
    }


def test_intra_source_conflict_survives_choice():
    d = case("reconcile_evidence")
    a, b = d["observations"]
    d["observations"].append(dict(a, id="c", value="5", locator="diagram"))
    b["confirmed"] = False
    out = rec.reconcile(rec.Evidence(**d))
    assert set(out["counts"]) == {"STAGE_CONFLICT", "UNCONFIRMED_CHOICE"}
    assert len(out["items"][0]["observations"]) == 3
    d["choices"] = []
    assert "DECISION_REQUIRED" in rec.reconcile(rec.Evidence(**d))["counts"]
    d["choices"] = [dict(observation="missing", reason="test")]
    with pytest.raises(ValueError):
        rec.reconcile(rec.Evidence(**d))


def test_duplicate_decision():
    d = case("reconcile_evidence")
    d["choices"] *= 2
    with pytest.raises(ValueError):
        rec.reconcile(rec.Evidence(**d))


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("room", "other"),
        ("served_rooms", ["other"]),
        ("model", "B"),
        ("duty", "future"),
        ("delivery", "existing"),
        ("components", {}),
        ("sensible_kw", None),
        ("total_kw", 6.2),
    ],
)
def test_equipment_fields(field, value):
    d = case("compare_equipment")
    d["views"]["plan"][0][field] = value
    out = rec.compare(rec.EquipmentReview(**d))
    assert out["issues"][0]["field"] == field


def test_missing_and_repeated_assets():
    d = case("compare_equipment")
    d["views"]["plan"] *= 2
    d["views"]["selection"][0]["asset"] = "another"
    assert set(rec.compare(rec.EquipmentReview(**d))["counts"]) == {
        "MISSING_ROW",
        "EXTRA_ROW",
        "DUPLICATE_ROW",
    }


def test_compare_rows_by_key_and_quantity():
    d = case("compare_schedules")
    for rows in d["views"].values():
        rows.append(dict(rows[0], position="Z", asset="X", quantity=2))
    x = d["views"]["xlsx"]
    x.reverse()
    assert rec.compare(rec.Schedules(**d))["status"] == "ok"
    x[0]["quantity"] = "2.01"
    assert rec.compare(rec.Schedules(**d))["counts"] == {"MISMATCH": 1}
    d["tolerance"] = "0.01"
    assert rec.compare(rec.Schedules(**d))["status"] == "ok"
    x[0]["asset"] = "U"
    assert "DOUBLE_PURCHASE" in rec.compare(rec.Schedules(**d))["counts"]
    x[0]["delivery"] = "in_kit"
    assert {"MISSING_OWNER", "REPEATED_ORDER"} <= rec.compare(rec.Schedules(**d))["counts"].keys()


def test_change_boundaries():
    d = case("review_changes")
    s = d["sheets"][0]
    s.update(stamp="old", observed=["extra"], rechecked=False)
    d["sheet_register"] = []
    d["permit"]["missing"] = ["z"]
    assert set(rec.changes(rec.Changes(**d))["counts"]) == {
        "WRONG_STAMP",
        "RECHECK_PRINT",
        "NOT_LISTED",
        "MISSING_PRINT",
        "NOT_CHANGED",
        "UNDECLARED",
        "NO_CLOUD",
        "EXTRA_CLOUD",
    }


def test_cloud_exception_is_local():
    d = case("review_changes")
    d["sheets"][0].update(clouds=[], exceptions={"zone": "whole sheet"})
    assert rec.changes(rec.Changes(**d))["status"] == "ok"
    d["sheets"][0]["observed"].append("additional")
    assert "NO_CLOUD" in rec.changes(rec.Changes(**d))["counts"]


def test_takeoff_overlap_and_exclusions():
    d = case("measure_dwg")
    d["paths"].append(dict(d["paths"][0], handle="C", layer="annotation"))
    out = takeoff.measure(takeoff.Takeoff(**d))
    assert out["total_m"] == 6
    assert out["items"][0]["full_mm"] == 9000
    assert out["items"][1]["counted_mm"] == out["items"][2]["counted_mm"] == 0
    d["paths"][2].update(layer="pipe", points=list(reversed(d["paths"][0]["points"])))
    assert "COINCIDENT_PATH" in takeoff.measure(takeoff.Takeoff(**d))["counts"]
    d["paths"][2]["handle"] = "a"
    with pytest.raises(ValueError):
        takeoff.measure(takeoff.Takeoff(**d))


def test_invalid_window_and_scale():
    d = case("measure_dwg")
    d["windows"]["b"] = [[0, 0], [1, 1], [0, 1], [1, 0]]
    with pytest.raises(ValueError):
        takeoff.measure(takeoff.Takeoff(**d))
    del d["mm_per_unit"]
    with pytest.raises(ValidationError):
        takeoff.Takeoff(**d)


def test_native_adapter(monkeypatch, sandbox):
    d = case("measure_dwg")
    raw = {"paths": d.pop("paths"), "units": "Millimeters", "skipped": [{"handle": "F", "kind": "Arc"}]}
    path = sandbox / "sample.dwg"
    path.touch()
    d["dwg"] = str(path)
    monkeypatch.setattr(cad, "console", lambda *a, **kw: ("digest", raw))
    result = takeoff.measure(takeoff.Takeoff(**d))
    assert result["total_m"] == 6 and result["counts"] == {"UNSUPPORTED_OBJECT": 1}
    d["mm_per_unit"] = 1000
    with pytest.raises(ValueError):
        takeoff.measure(takeoff.Takeoff(**d))


def test_core_console_measure(sandbox):
    app = Path(r"C:\Program Files\Autodesk\AutoCAD 2024\accoreconsole.exe")
    if not app.exists() or not (storage.REPO / "native/bin/Release/net481/Kulman.dll").exists():
        pytest.skip("Optional native AutoCAD test")
    dwg = sandbox / "demo.dwg"
    shutil.copyfile(storage.REPO / "library/eom-control.dwg", dwg)
    scr = sandbox / "create.scr"
    scr.write_text(
        "_.UCS _World\n_.-LAYER _Make TAKEOFF_TEST\n\n_.LINE -1000,500 8000,500\n\n_.PLINE 0,100 900,100 900,200\n\n_.QSAVE\n",
        encoding="ascii",
    )
    subprocess.run(
        [str(app), "/i", str(dwg), "/s", str(scr), "/l", "en-US"],
        cwd=sandbox,
        timeout=140,
        capture_output=True,
        check=True,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    d = case("measure_dwg")
    del d["paths"]
    d.update(dwg=str(dwg), layers=["TAKEOFF_TEST"], exclude={})
    digest = storage.sha(dwg)
    out = takeoff.measure(takeoff.Takeoff(**d))
    assert out["sha256"] == digest == storage.sha(dwg)
    assert out["total_m"] == pytest.approx(7), out


def test_air_isolation_and_modes():
    d = case("check_air_network")
    day = d["modes"][0]
    day["targets"]["V"] = ["A", "B"]
    night = deepcopy(day)
    night.update(mode="night", closed=["V"], supply_m3h=600)
    night["ducts"][0]["flow_m3h"] = 600
    night["ducts"][1]["flow_m3h"] = night["terminals"]["A"] = 0
    d["modes"].append(night)
    a, b = hvac.air(hvac.AirNetwork(**d))["modes"]
    assert a["speed_m_s"]["trunk"] == 2.5
    assert (
        a["issues"]
        == b["issues"]
        == [dict(code="CONTROL_SCOPE", damper="V", uncontrolled=["B"], unintended=[])]
    )
    assert b["reachable_terminals"] == ["B"]
    assert a["controls"]["V"]["declared_m3h"] == 300
    day["ducts"][0]["damper"] = day["ducts"][1].pop("damper")
    assert hvac.air(hvac.AirNetwork(**d))["modes"][0]["status"] == "ok"


def test_air_unverified_and_invalid_flow():
    d = case("check_air_network")
    m = d["modes"][0]
    m.update(connectivity="drawing_only", closed=["V"], supply_m3h=700)
    assert set(hvac.air(hvac.AirNetwork(**d))["modes"][0]["counts"]) == {
        "VERIFY_CONNECTIONS",
        "FLOW_THROUGH_CLOSED",
        "FLOW_IMBALANCE",
        "ISOLATED_DEMAND",
    }


def test_pipe_cross_check():
    d = case("check_pipe_network")
    rows = d["views"]["diagram"]["segments"]
    rows[0].update(wall_mm=4, material="other", length_m=12)
    rows.pop()
    rows.append(dict(rows[0], id="extension", start="B", end="Z", wall_mm=2))
    result = hvac.pipes(hvac.Pipes(**d))
    assert {"UNPAIRED_RISER", "MISSING_PIPE", "EXTRA_PIPE", "UNMARKED_TRANSITION"} <= result[
        "counts"
    ].keys()
    assert result["counts"]["PIPE_MISMATCH"] == 3
    assert result["lengths_m"]["diagram"] == {"supply": 24}


def test_service_and_unknown_allowance():
    d = case("check_installation")
    p = d["places"][0]
    p["opening"]["height_mm"] = 550
    r = hvac.installation(hvac.Installation(**d))
    assert r["items"][0]["margin_mm"]["mounted"]["height_mm"] == 30
    assert r["issues"][0]["minimum_shortage_mm"] == 120
    p.update(fixing=None, removal_verified=None)
    r = hvac.installation(hvac.Installation(**d))
    assert r["items"][0]["margin_mm"]["mounted"]["height_mm"] is None
    assert set(r["counts"]) == {"SHORTAGE", "UNKNOWN_ALLOWANCE", "REMOVAL_NOT_VERIFIED"}


def test_connected_and_working_capacity():
    d = case("check_vrf")
    out = hvac.vrf(hvac.VRF(**d))
    assert (out["total_m"], out["paths_m"]) == (29, {"A": 17, "B": 22})
    assert (out["connected_kw"], out["working_load_kw"]) == (12, 5)
    d["indoors"]["B"]["duty"] = "working"
    d["indoors"]["A"]["sensible_load_kw"] = 4.5
    assert set(hvac.vrf(hvac.VRF(**d))["counts"]) == {"SENSIBLE_CAPACITY", "OUTDOOR_CAPACITY"}


def test_vrf_limits():
    d = case("check_vrf")
    d.update(max_total_m=28, max_path_m=20, connected_limit_kw=10, verified_drains={})
    d["branches"]["J"]["ports"] = 3
    d["lines"][0]["gas_mm"] = 11
    r = hvac.vrf(hvac.VRF(**d))
    assert set(r["counts"]) == {
        "TOTAL_LENGTH",
        "PATH_LENGTH",
        "CONNECTED_LIMIT",
        "DRAIN_UNVERIFIED",
        "PIPE_PAIR",
        "BRANCH_MISMATCH",
    }


def test_vrf_cycle_stops_calculation():
    d = case("check_vrf")
    d["lines"][0]["start"] = "A"
    out = hvac.vrf(hvac.VRF(**d))
    assert "DISCONNECTED" in out["counts"] and "total_m" not in out


def test_read_independent_quantity_cells(sandbox, monkeypatch):
    from zipfile import ZipFile

    import pymupdf

    xlsx = sandbox / "sample.xlsx"
    with ZipFile(xlsx, "w") as archive:
        archive.writestr(
            "xl/worksheets/sheet2.xml",
            '<worksheet><sheetData><row><c r="G7"><v>1</v></c><c r="G8"><f>1</f><v>1</v></c></row></sheetData></worksheet>',
        )
    pdf = sandbox / "sample.pdf"
    with pymupdf.open() as doc:
        page = doc.new_page()
        page.insert_text((40, 60), "1,00")
        doc.save(pdf)

    def drawing(ref, live=False):
        assert ref == "sample" and live
        return {"data": {"layouts": [{"tables": [{"handle": "AB", "rows": [["1"]]}]}]}}

    monkeypatch.setattr(cad, "drawing", drawing)
    d = case("compare_schedules")
    views = d["views"]
    views["dwg"] = [
        dict(
            views["pdf"][0],
            evidence="table",
            quantity_cell=dict(kind="dwg", drawing_id="sample", table_handle="ab", row=1, column=1),
        )
    ]
    views["pdf"][0]["quantity_cell"] = dict(kind="pdf", file=str(pdf), page=1, rect_pt=[30, 30, 90, 90])
    views["xlsx"][0]["quantity_cell"] = dict(kind="xlsx", file=str(xlsx), sheet_part=2, address="G7")
    out = rec.compare(rec.Schedules(**d))
    assert out["verified_quantity_cells"] == 3 and out["status"] == "ok"
    views["xlsx"][0]["quantity_cell"]["address"] = "G8"
    views["pdf"][0]["quantity"] = 3
    assert set(rec.compare(rec.Schedules(**d))["counts"]) == {
        "CELL_UNVERIFIED",
        "CELL_MISMATCH",
        "MISMATCH",
    }


def test_pipe_break_even_if_views_agree():
    d = case("check_pipe_network")
    for view in d["views"].values():
        edges = view["segments"]
        edges.append(dict(edges[0], id="orphan", start="X", end="Y"))
    assert hvac.pipes(hvac.Pipes(**d))["counts"] == {"DISCONNECTED_PIPE": 2}
