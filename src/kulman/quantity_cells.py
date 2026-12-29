"""Independent spot checks at explicit table cells, with no formula execution or OCR."""

import re
from contextlib import ExitStack
from decimal import Decimal
from typing import Literal
from xml.etree import ElementTree
from zipfile import ZipFile

import pymupdf
from pydantic import Field, PositiveInt

from . import cad, storage
from .model import Key, Strict


class PdfCell(Strict):
    kind: Literal["pdf"]
    file: Key
    page: PositiveInt
    rect_pt: tuple[float, float, float, float]


class ExcelCell(Strict):
    kind: Literal["xlsx"]
    file: Key
    sheet_part: PositiveInt
    address: str = Field(pattern=r"^[A-Z]{1,3}[1-9][0-9]{0,6}$")


class DwgCell(Strict):
    kind: Literal["dwg"]
    drawing_id: Key
    table_handle: Key
    row: PositiveInt
    column: PositiveInt


def worksheet(file, part):
    with ZipFile(storage.source(file, ".xlsx")) as book:
        sheet = book.getinfo(f"xl/worksheets/sheet{part}.xml")
        if sheet.file_size > 32_000_000:
            raise ValueError("Разделите лист для проверки")
        xml = book.read(sheet)
        if b"<!DOCTYPE" in xml or b"\x00" in xml:
            raise ValueError("Нужен XML листа UTF-8 без DTD")
        root = ElementTree.fromstring(xml)
        # Reject formula caches and string indices instead of counting stale or nonnumeric values.
        return {
            c.get("r"): c.findtext("{*}v", "")
            if c.find("{*}f") is None and c.get("t", "n") == "n"
            else None
            for c in root.findall(".//{*}sheetData/{*}row/{*}c")
        }


class Cells(ExitStack):
    def __init__(self):
        super().__init__()
        self.files = {}

    def read(self, c):
        if isinstance(c, PdfCell):
            if c.file not in self.files:
                self.files[c.file] = self.enter_context(pymupdf.open(storage.source(c.file, ".pdf")))
            page = self.files[c.file][c.page - 1]
            rect = pymupdf.Rect(c.rect_pt)
            if rect.is_empty or not page.rect.contains(rect):
                raise ValueError("Проверьте границы ячейки")
            return page.get_text(clip=rect * page.derotation_matrix)
        if isinstance(c, ExcelCell):
            key = c.file, c.sheet_part
            if key not in self.files:
                self.files[key] = worksheet(*key)
            return self.files[key].get(c.address)
        key = ("dwg", c.drawing_id)
        if key not in self.files:
            layouts = cad.drawing(c.drawing_id, live=True)["data"]["layouts"]
            self.files[key] = {
                t["handle"].upper(): t["rows"] for layout in layouts for t in layout["tables"]
            }
        return self.files[key][c.table_handle.upper()][c.row - 1][c.column - 1]


def verify_cells(data, report):
    checked = 0
    with Cells() as cells:
        for view, rows in data.views.items():
            for row in rows:
                if row.quantity_cell is None:
                    continue
                ctx = dict(view=view, key=[row.position, row.asset], evidence=row.evidence)
                raw = cells.read(row.quantity_cell)
                if raw is None:
                    report.flag("CELL_UNVERIFIED", **ctx)
                    continue
                raw = raw.strip()
                if not raw and row.quantity is None:
                    checked += 1
                elif not re.fullmatch(r"[0-9]+(?:[.,][0-9]+)?", raw):
                    report.flag("CELL_UNVERIFIED", **ctx)
                elif (
                    row.quantity is None
                    or abs(Decimal(raw.replace(",", ".")) - row.quantity) > data.tolerance
                ):
                    report.flag("CELL_MISMATCH", **ctx, actual=raw, expected=str(row.quantity))
                else:
                    checked += 1
    return checked
