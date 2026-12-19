"""Envelope in one uninterrupted, level installation space. Dimensions are vertical projections."""

from decimal import Decimal, localcontext
from typing import Annotated

from pydantic import Field, model_validator

from .capacity import unique_marks
from .model import Key, Strict

NonNeg = Annotated[Decimal, Field(ge=0, max_digits=15, decimal_places=8)]
Positive = Annotated[Decimal, Field(gt=0, max_digits=15, decimal_places=8)]


class Reach(Strict):
    id: Key
    run_mm: Positive = Field(description="Горизонтальная проекция участка")
    slope: NonNeg = Field(description="Понижение на единицу длины, безразмерное")
    drop_mm: NonNeg = Field(
        description="Дополнительный перепад в конце участка, мм. При отсутствии задать 0"
    )


class Envelope(Strict):
    id: Key
    evidence: str = Field("", description="Источник отметок, размеров и уклонов")
    gross_mm: Positive | None = Field(None, description="Общая высота зоны до вычета занятых слоёв")
    occupied_mm: NonNeg | None = Field(
        None, description="Занятые слои, включая плиту. 0 при вводе чистой высоты"
    )
    body_mm: Positive = Field(description="Вертикальный габарит тела с изоляцией без перепада")
    extra_mm: NonNeg | None = Field(
        None, description="Дополнительный габарит крепежа, соединений и зазоров"
    )
    reaches: list[Reach] = Field(
        default_factory=list,
        max_length=1000,
        description="По ходу стока. Для горизонтальной установки пустой список",
    )

    @model_validator(mode="after")
    def check(self):
        unique_marks([s.id for s in self.reaches])
        if self.gross_mm is not None and (self.occupied_mm or 0) > self.gross_mm:
            raise ValueError("Занятая высота больше полной")
        return self


def check(items: list[Envelope]):
    if not items:
        raise ValueError("Укажите хотя бы одну зону")
    unique_marks([r.id for r in items])
    with localcontext() as ctx:
        ctx.prec = 64
        return _calculate(items)


def _calculate(items):
    results = []
    for r in items:
        fall = Decimal(0)
        profile = []
        for s in r.reaches:
            fall += s.run_mm * s.slope + s.drop_mm
            profile.append(dict(id=s.id, fall_mm=float(fall)))
        missing = [k for k in ("gross_mm", "occupied_mm", "extra_mm") if getattr(r, k) is None]
        if not r.evidence:
            missing.append("evidence")
        minimum = fall + r.body_mm + (r.extra_mm or 0)
        ceiling = None if r.gross_mm is None else r.gross_mm - (r.occupied_mm or 0)
        shortage = max(0, minimum - ceiling) if ceiling is not None else None
        status = "conflict" if shortage else "unknown" if missing else "calculated"
        results.append(
            dict(
                id=r.id,
                status=status,
                missing=missing,
                evidence=r.evidence,
                profile=profile,
                fall_mm=float(fall),
                minimum_mm=float(minimum),
                clear_mm=float(ceiling) if ceiling is not None and r.occupied_mm is not None else None,
                margin_mm=float(ceiling - minimum) if not missing else None,
                minimum_shortage_mm=float(shortage) if shortage is not None else None,
            )
        )
    return dict(
        items=results,
        review_required=any(x["status"] != "calculated" for x in results),
        scope="Проверена высота переданного габарита внутри одной зоны. Отметки врезок, местные препятствия, уклоны по расчёту и технологию монтажа проверяют отдельно.",
    )
