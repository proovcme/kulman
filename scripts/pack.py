"""Build the portable source kit from an explicit set of deliverables."""

import json
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from kulman import storage

root = storage.REPO
files = [
    root / i
    for i in [
        "README.md",
        "docs/circuits.md",
        "docs/networks.md",
        "examples/kit_check_compatibility.json",
        "examples/kit_extract_network.json",
        "examples/kit_check_bus.json",
        "examples/kit_check_bus_can.json",
        "examples/kit_check_bus_dali.json",
        "examples/kit_check_dpls.json",
        "examples/kit_check_dpls_2i.json",
        "examples/kit_check_circuits.json",
        "pyproject.toml",
        "uv.lock",
        ".python-version",
        ".gitignore",
        ".gitattributes",
        "native/Commands.cs",
        "native/Kulman.csproj",
        "skills/kulman/SKILL.md",
        "skills/kulman/references/design-tools.md",
        "skills/kulman/references/sheet-review.md",
        "skills/kulman/references/volume-review.md",
        "skills/aec-design-security-systems/SKILL.md",
        "skills/aec-design-security-systems/agents/openai.yaml",
        "skills/aec-engineering-design-process/SKILL.md",
        "skills/aec-engineering-design-process/agents/openai.yaml",
        "skills/aec-engineering-design-process/references/process.md",
        "examples/coordination.json",
        "examples/panels.json",
        "examples/kit_review_release.json",
        "examples/kit_check_clearance.json",
        "examples/networks.json",
        "docs/hvac.md",
        "skills/aec-reconcile-as-built/SKILL.md",
        "skills/aec-issue-design-changes/SKILL.md",
        "skills/aec-audit-dwg-quantities/SKILL.md",
        "skills/hvac-check-network-consistency/SKILL.md",
        "skills/hvac-design-vrf/SKILL.md",
        "skills/hvac-check-installability/SKILL.md",
        "skills/hvac-check-acoustics/SKILL.md",
        "skills/hvac-validate-cfd/SKILL.md",
        "skills/hvac-issue-rf-documentation/SKILL.md",
        "examples/kit_reconcile_evidence.json",
        "examples/kit_compare_equipment.json",
        "examples/kit_compare_schedules.json",
        "examples/kit_review_changes.json",
        "examples/kit_measure_dwg.json",
        "examples/kit_check_air_network.json",
        "examples/kit_check_pipe_network.json",
        "examples/kit_check_installation.json",
        "examples/kit_check_vrf.json",
    ]
]
for pattern in [
    "src/kulman/*.py",
    "src/kulman/aliases.json",
    "src/kulman/topologies.json",
    "src/sp_mcp/*.py",
    "src/equipment_catalog_mcp/*.py",
    "licenses/sp-mcp.txt",
    "THIRD_PARTY.md",
    "tests/*.py",
    "tests/catalog/*.py",
    "tests/sp/*.py",
    "scripts/*.py",
    "examples/office.json",
    "examples/outlet.json",
    "library/CATALOG.md",
]:
    files.extend(root.glob(pattern))
for name in [
    "eom-control",
    "eom-power",
    "security-plan",
    "sks-equipment",
    "sks-plan",
    "symbols-ak",
    "symbols-eom",
    "symbols-extra-dm",
    "symbols-extra-eom",
    "symbols-extra-os",
    "symbols-extra-sks",
    "symbols-os",
    "symbols-sks",
    "symbols-skud",
    "symbols-sot",
    "symbols-soue",
    "symbols-sps",
]:
    p = root / "library" / (name + ".dwg")
    meta = p.with_suffix(".json")
    data = json.loads(meta.read_text("utf8"))
    if storage.sha(p) != data["sha256"]:
        raise ValueError(p.name)
    files.extend([meta, p])
out = root / "dist" / "kulman.zip"
out.parent.mkdir(exist_ok=True)
with ZipFile(out, "w", compression=ZIP_DEFLATED) as z:
    for f in sorted(files):
        if not f.is_file() or f.is_symlink():
            raise FileNotFoundError(f)
        z.write(f, Path("kulman") / f.relative_to(root))
with ZipFile(out) as z:
    assert z.testzip() is None
print(out, len(files), storage.sha(out))
