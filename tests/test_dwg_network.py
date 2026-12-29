import os
import shutil
import subprocess
from pathlib import Path

import pytest
from conftest import example

from kulman import cad
from kulman.dwg_network import Extraction, extract, trace
from kulman.server import kit_drawing


def sample(tags, lines, **kw):
    data = Extraction(
        drawing_id="id",
        layout="Model",
        layers=["L"],
        blocks=["X"],
        attribute="TAG",
        source="a",
        kind="path",
        tolerance_mm=0.1,
        **kw,
    )
    refs = [
        dict(name="X", attributes={"TAG": tag}, handle=str(i), position=[x, y, 0])
        for i, (tag, x, y) in enumerate(tags)
    ]
    wires = [
        dict(handle=str(i), layer="L", points=[(x, y, 0) for x, y in line], reason=None)
        for i, line in enumerate(lines)
    ]
    return trace(data, refs, wires, "sha")


def test_trace():
    out = sample(
        [("a", 0, 0), ("b", 3, 1), ("c", 4, 1)], [[(1, 0), (0.05, 0)], [(4, 1), (3, 1), (1, 1), (1, 0)]]
    )
    assert out["status"] == "candidate"
    assert out["network"]["edges"][0]["via"] == [[1, 0], [1, 1]]
    assert out["edge_handles"] == [["0", "1"], ["1"]]


def test_uncertainty():
    tags = [("a", 0, 0), ("b", 2, 0), ("c", 1, 2)]
    out = sample(tags, [[(0, 0), (2, 0)], [(1, 0), (1, 2)]])
    assert out["status"] == "review" and len(out["network"]["edges"]) == 1
    assert "OPEN_END" in {f["code"] for f in out["findings"]}
    out = sample(tags + [("d", 0.05, 0)], [[(0, 0), (2, 0)]])
    assert out["network"] is None and out["findings"][0]["code"] == "AMBIGUOUS_NODE"
    out = sample(tags, [[(0, 0), (1, 0)], [(1, 0), (2, 0)], [(1, 0), (1, 2)]])
    assert out["findings"][0]["code"] == "UNNAMED_BRANCH"


@pytest.mark.skipif(not os.getenv("KULMAN_TEST_AUTOCAD"), reason="Requires AutoCAD 2024 and Kulman.dll")
def test_real_dwg(sandbox):
    # Work on an isolated copy of the bundled demonstration drawing.
    dwg = sandbox / "sample.dwg"
    shutil.copyfile(cad.REPO / "library/eom-control.dwg", dwg)
    script = sandbox / "sample.scr"
    script.write_text(
        "_.UCS\n_World\n_OSMODE\n0\n_.-LAYER\n_Make\nWIRE_TEST\n\n"
        "_.LINE\n211.83079,14.75058\n749.95173,14.75\n\n"
        "_.PLINE\n749.95173,14.75\n850,40\n946.48664,21.60894\n\n_.QSAVE\n",
        "ascii",
    )
    subprocess.run(
        [
            str(Path(r"C:\Program Files\Autodesk\AutoCAD 2024\accoreconsole.exe")),
            "/i",
            str(dwg),
            "/s",
            str(script),
            "/l",
            "en-US",
        ],
        cwd=sandbox,
        timeout=140,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        check=True,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    data = example("kit_extract_network.json")["data"]
    data["drawing_id"] = cad.index(dwg, "Demo")["drawing_id"]
    layers = kit_drawing(data["drawing_id"], section="wire_layers", layout="Model", query="WIRE_TEST")
    assert layers["items"] == [dict(layer="WIRE_TEST", count=2)]
    out = extract(Extraction(**data))
    assert out["status"] == "candidate", out
    assert len(out["network"]["edges"]) == 2 and out["network"]["edges"][1]["via"] == [[850, 40]]
    assert cad.sha(dwg) == out["sha256"]
