"""Read-only reconciliation of an independent issue list and the project's clause register."""

from collections import Counter, defaultdict
from typing import Literal, get_args

from pydantic import Field, model_validator

from .audit import run
from .capacity import unique_marks
from .model import Key, Project, Strict

Role = Literal["brief", "conditions", "special_conditions", "standard", "reference"]


class Volume(Strict):
    state: Literal["current", "draft", "prior"]
    evidence: Key = Field(description="Обозначение, редакция по штампу или основание прежней выдачи")
    sheets: list[Key] = Field(default_factory=list, description="Идентификаторы листов этой редакции")
    exclusions: dict[Role, Key] = Field(
        default_factory=dict, description="Основание неприменимости вида источника к тому"
    )


class Release(Strict):
    expected: list[Key] = Field(
        min_length=1, description="Состав по заданию, включая ранее выданные комплекты"
    )
    volumes: dict[Key, Volume]
    retired: dict[Key, Key] = Field(
        default_factory=dict, description="ID исключённого пункта и основание изменения состава"
    )

    @model_validator(mode="after")
    def distinct(self):
        unique_marks(self.expected)
        unique_marks(self.volumes)
        for v in self.volumes.values():
            unique_marks(v.sheets)
        return self


def contract(r):
    return r.source, r.clause, r.volume, r.criterion


def review(data: Release, project: Project, previous: Project | None = None, *, audit=None):
    if audit is None:
        audit = run(project)
    sources = {r["citation"]: r["kind"] for r in audit["sources"]}
    pages = {r["id"]: r for r in audit["sheets"]}
    claims = defaultdict(list)
    for r in audit["requirements"]:
        claims[r["volume"]].append(r)
    owners = defaultdict(list)
    issues = []
    summary = {}

    def flag(code, volume, **details):
        issues.append(dict(code=code, volume=volume, **details))

    for v in data.expected:
        if v not in data.volumes:
            flag("VOLUME_MISSING", v)
    for v in sorted((claims.keys() | data.volumes.keys()) - set(data.expected)):
        flag("VOLUME_UNEXPECTED", v)
    for v, vol in data.volumes.items():
        if vol.state == "draft":
            flag("DRAFT", v)
        if not vol.sheets:
            flag("NO_SHEETS", v)
        for sheet in vol.sheets:
            owners[sheet].append(v)
            if not pages.get(sheet, {}).get("text_checked"):
                flag("PRINT_UNVERIFIED", v, sheet=sheet)
        counts = Counter()
        indexed = {b.kind for b in project.basis if any(v in volumes for volumes in b.clauses.values())}
        if not indexed.intersection(get_args(Role)):
            flag("NO_INDEX", v)
        for role in get_args(Role):
            if role not in indexed and role not in vol.exclusions:
                flag("BASIS_GAP", v, kind=role)
            if role in indexed and role in vol.exclusions:
                flag("BASIS_EXCLUDED", v, kind=role)
        for r in claims[v]:
            state = r["status"]
            if state == "review":
                if "recheck" in r["flags"]:
                    state = "recheck"
                elif r["decision"] not in ("verified", "not_applicable"):
                    state = r["decision"]
            if state == "verified" and not set(r["sheets"]).intersection(vol.sheets):
                state = "wrong_volume"
            counts[state] += 1
            if state not in ("verified", "not_applicable"):
                flag(
                    "CLAUSE_OPEN",
                    v,
                    source=r["source"],
                    kind=sources.get(r["source"]),
                    clause=r["clause"],
                    id=r.get("id"),
                    status=state,
                    sheets=r.get("sheets", []),
                    flags=r.get("flags", []),
                )
        summary[v] = dict(
            state=vol.state,
            evidence=vol.evidence,
            sheets=len(vol.sheets),
            checks=dict(counts),
            excluded=vol.exclusions,
        )
    for sheet in sorted(set(pages) | set(owners)):
        if len(owners[sheet]) != 1:
            flag("SHEET_OWNER", None, sheet=sheet, owners=owners[sheet])

    # A claimed volume must account for continuations and appendices too.
    pdfs = {}
    for s in pages.values():
        if s.get("pdf_sha256"):
            document = pdfs.setdefault(
                s["pdf_sha256"], dict(first=s["id"], count=s["pdf_pages"], seen=set())
            )
            document["seen"].add(s["page"])
    for document in pdfs.values():
        missing = sorted(set(range(1, document["count"] + 1)) - document["seen"])
        if missing:
            flag(
                "PAGES_MISSING",
                None,
                first_sheet=document["first"],
                missing=missing[:100],
                count=len(missing),
            )

    current = {r.id: r for r in project.requirements}
    dropped = set()
    if previous is not None:

        def indexed_points(p):
            return {(b.citation, c, v) for b in p.basis for c, vs in b.clauses.items() for v in vs}

        previous_rows = {(r.source, r.clause, r.volume) for r in previous.requirements}
        for source, clause, v in sorted(
            indexed_points(previous) - indexed_points(project) - previous_rows
        ):
            flag("INDEX_DROPPED", v, source=source, clause=clause)
        for old in previous.requirements:
            item = current.get(old.id)
            if not item:
                dropped.add(old.id)
                if old.id not in data.retired:
                    flag("CLAUSE_DROPPED", old.volume, id=old.id, source=old.source, clause=old.clause)
            elif contract(old) != contract(item):
                flag("CLAUSE_REASSIGNED", old.volume, id=old.id, old=contract(old), new=contract(item))
    for k in sorted(data.retired.keys() - dropped):
        flag("RETIREMENT_UNVERIFIED", None, id=k)
    return dict(
        status="review" if issues or audit["findings"] else "ready_for_human_review",
        volumes=summary,
        compared_previous=previous is not None,
        retired=data.retired,
        counts=dict(Counter(i["code"] for i in issues)),
        findings=issues,
        project_counts=audit["counts"],
        project_status=audit["status"],
        scope="Состав и основания проверены по переданному перечню и модели. Замечания модели см. kit_check. Редакцию штампа, применимость, содержание и графику сверяет специалист.",
    )
