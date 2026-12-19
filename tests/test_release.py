import json
from typing import get_args

import pymupdf
import pytest
from pydantic import ValidationError

from aec_design_kit import storage
from aec_design_kit.audit import run
from aec_design_kit.clearance import Envelope, check
from aec_design_kit.model import Project
from aec_design_kit.panels import PanelReview
from aec_design_kit.release import Release, Role
from aec_design_kit.server import kit_check_panels, kit_review_release, kit_save_project


def codes(report):
    return {f["code"] for f in report["findings"]}


def pdf(path, *pages):
    with pymupdf.open() as doc:
        for text in pages:
            doc.new_page().insert_text((20, 30), text)
        doc.save(path)


def example():
    return Release(
        expected=["A"], volumes={"A": dict(state="current", evidence="drawing A-2", sheets=["S"])}
    )


@pytest.fixture
def model(sandbox):
    path = sandbox / "out.pdf"
    pdf(path, "sheet A")
    src = []
    rows = []
    for role in get_args(Role):
        src.append(
            dict(
                kind=role,
                citation=role,
                revision="2",
                confirmed=True,
                clauses={"1": ["A"]},
                applicability="training",
                status_evidence="confirmed",
                as_of="2025-01-01",
                status_as_of="confirmed",
                snapshot_id="training",
            )
        )
        rows.append(
            dict(
                id=role,
                source=role,
                clause="1",
                volume="A",
                criterion="point",
                solution="result",
                evidence="verified at A",
                sheets=["S"],
            )
        )
    p = Project(
        title="demo",
        coordinate_basis="plane",
        basis=src,
        requirements=rows,
        sheets=[dict(id="S", kind="other", pdf=str(path), page=1)],
        network_not_applicable="example",
        purchase_not_applicable="example",
    )
    for item, r in zip(p.requirements, run(p)["requirements"], strict=True):
        item.reviewed_for = r["signature"]
        item.decision = "verified"
    return p


def test_release_rereads_pdf(model):
    assert kit_review_release(example(), project=model)["status"] == "ready_for_human_review"
    pdf(model.sheets[0].pdf, "reprinted", "new page")
    r = kit_review_release(example(), project=model)
    assert r["volumes"]["A"]["checks"] == {"recheck": 5}
    assert "PAGES_MISSING" in codes(r)
    model.sheets[0].page = 99
    r = kit_review_release(example(), project=model)
    assert "PRINT_UNVERIFIED" in codes(r)
    assert "deliverable" in run(model)["requirements"][0]["flags"]


@pytest.mark.parametrize("decision", ["partial", "needs_data", "conflict", "open"])
def test_open_states_never_sign_off(model, decision):
    model.requirements[0].decision = decision
    report = kit_review_release(example(), project=model)
    assert report["volumes"]["A"]["checks"][decision] == 1
    assert report["status"] == "review"
    if decision == "conflict":
        assert report["project_status"] == "errors"


def test_scope_and_claim_ownership(model):
    data = Release(
        expected=["A", "B", "C"],
        volumes={
            "A": dict(state="current", evidence="2", sheets=["X"], exclusions={"conditions": "basis"}),
            "B": dict(state="draft", evidence="1", sheets=["S"]),
        },
    )
    r = kit_review_release(data, project=model)
    assert r["volumes"]["A"]["checks"] == {"wrong_volume": 5}
    assert {"VOLUME_MISSING", "BASIS_EXCLUDED", "DRAFT", "NO_INDEX", "PRINT_UNVERIFIED"} <= codes(r)
    data.volumes["A"].sheets.append("S")
    assert "SHEET_OWNER" in codes(kit_review_release(data, project=model))
    with pytest.raises(ValidationError):
        Release(expected=["A", "a"], volumes={})


def test_retired_scope_and_pagination(model):
    model.basis[0].clauses["2"] = ["A"]
    kit_save_project("a", model)
    model.basis[0].clauses.pop("2")
    model.requirements.pop(0)
    model.requirements[0].criterion = "changed"
    kit_save_project("a", model, 1)
    data = example()
    r = kit_review_release(data, name="a", previous_revision=1)
    assert {"CLAUSE_DROPPED", "INDEX_DROPPED", "CLAUSE_REASSIGNED", "CLAUSE_OPEN"} <= codes(r)
    assert r["volumes"]["A"]["checks"]["missing"] == 1
    page = kit_review_release(data, name="a", previous_revision=1, limit=1, offset=1)
    assert page["total"] == len(r["findings"]) and page["findings"] == r["findings"][1:2]
    data.retired["brief"] = "reason"
    assert "CLAUSE_DROPPED" not in codes(kit_review_release(data, name="a", previous_revision=1))
    with pytest.raises(ValueError):
        kit_review_release(data, name="a", previous_revision=2)


def test_conditions_and_references_require_index(model):
    model.basis[1].clauses.clear()
    model.basis[2].status_evidence = ""
    model.basis[-1].clauses.clear()
    review = run(model)
    assert "clause_index" in review["sources"][1]["flags"]
    assert "clause_index" in review["sources"][-1]["flags"]
    assert "approval_or_scope" in review["sources"][2]["flags"]
    assert kit_review_release(example(), project=model)["counts"]["BASIS_GAP"] == 2


def test_fall_and_unknown_clearances():
    e = Envelope(
        id="x",
        gross_mm=110,
        body_mm=90,
        occupied_mm=2,
        extra_mm=3,
        evidence="section",
        reaches=[
            dict(id="s1", run_mm=1000, slope="0.01", drop_mm=0),
            dict(id="s2", run_mm=100, slope="0.02", drop_mm=3),
        ],
    )

    def item(**updates):
        return check([e.model_copy(update=updates)])["items"][0]

    assert item()["margin_mm"] == 0 and item()["fall_mm"] == 15
    assert item(extra_mm=None)["status"] == "unknown"
    assert item(occupied_mm=None)["margin_mm"] is None
    assert item(gross_mm=100, extra_mm=None)["minimum_shortage_mm"] == 7
    assert item(gross_mm=100, extra_mm=None)["status"] == "conflict"
    assert item(evidence="")["status"] == "unknown"
    with pytest.raises(ValidationError):
        Envelope(id="bad", body_mm=20, gross_mm=20, occupied_mm=21)
    with pytest.raises(ValueError):
        check([e, e])


def test_tray_minimum_with_missing_transit(sample):
    e = sample["edges"][0]
    e.update(phase="existing", usable_mm2=100)

    def audit():
        return run(Project.model_validate(sample))

    row = audit()["routes"][0]
    assert row["fill_pct"] is None and row["minimum_usable_mm2"] == 142
    assert {"FILL_RETAINED", "OVERFILL"} <= codes(audit())
    e["retained_mm2"] = 0
    assert audit()["routes"][0]["fill_pct"] is None
    e["retained_evidence"] = "survey"
    assert audit()["routes"][0]["fill_pct"] == 56.549
    e["usable_mm2"] = None
    sample["links"][1]["diameter_mm"] = None
    assert audit()["routes"][0]["minimum_usable_mm2"] == 71


def test_possible_supply_breach_without_assuming_external_zero():
    data = json.loads((storage.REPO / "examples/panels.json").read_text("utf8"))["data"]
    mode = data["modes"][0]
    mode["feeds"]["F1"].update(extra_kw=None, limit_kw=2)
    result = kit_check_panels(PanelReview.model_validate(data))
    assert {"FEED_LIMIT", "UNKNOWN_EXTERNAL"} <= codes(result)
    assert result["modes"]["I"]["minimum_kw"]["F1"] == 2.07
    assert result["modes"]["I"]["feeds_kw"]["F1"] is None
    mode["feeds"]["F1"]["extra_kw"] = 0
    mode["feeds"]["F3"] = dict(boards=[], extra_kw=None)
    data["feed_spread"] = dict(base="min", maximum_pct=10)
    r = kit_check_panels(PanelReview.model_validate(data))
    assert "FEED_SPREAD_LOWER_BOUND" in codes(r) and r["modes"]["I"]["spread_pct"] is None
    data["feed_spread"]["base"] = "mean"
    assert "FEED_SPREAD_LOWER_BOUND" not in codes(kit_check_panels(PanelReview.model_validate(data)))


def test_design_rechecks_saved_manifest(model):
    from aec_design_kit.server import kit_design_review, kit_design_update

    kit_save_project("a", model)
    manifest = example()
    manifest.expected.append("B")
    preview = kit_design_update("a", 1, 0, manifest=manifest)
    assert preview["release"]["counts"] == {"VOLUME_MISSING": 1}
    assert kit_design_review("a")["release"] is None
    kit_design_update("a", 1, 0, manifest=manifest, preview=False)
    read = kit_design_review("a")
    assert read["release"] == preview["release"]
    assert "VOLUME_MISSING" in codes(read["stages"]["review"])
    pdf(model.sheets[0].pdf, "new page")
    assert kit_design_review("a")["release"]["volumes"]["A"]["checks"] == {"recheck": 5}
    assert kit_design_review("a")["design_revision"] == 1
