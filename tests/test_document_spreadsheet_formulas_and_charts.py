"""A spreadsheet's read keeps what it cannot compute, and a chart its labels.

* A formula whose result was never saved (a workbook no spreadsheet program
  has calculated) read as an empty cell, so a missing total looked like a
  blank: it is kept as its formula, marked not calculated, and said in the
  read's warnings (``read_gaps``).
* A pie or doughnut chart of a generated workbook had no category labels:
  its slices were drawn unnamed. Every kind names them by the label column
  now, English or Arabic.

Negative control: a bar chart had its labels before, and keeps them.
"""

from __future__ import annotations

import hashlib
import re
import zipfile
from pathlib import Path

import pytest
from kazma_core.documents.config import DocumentConfig
from kazma_core.documents.parsers.common import ParseContext
from kazma_core.documents.read_gaps import read_gaps


def _context(path: Path, mime: str, parser_id: str) -> ParseContext:
    return ParseContext(config=DocumentConfig(storage_root=path.parent), source_sha256=hashlib.sha256(
        path.read_bytes()).hexdigest(), mime_type=mime, extension=path.suffix, parser_id=parser_id,
        parser_version="1")


def test_a_formula_with_no_saved_result_is_kept_and_said(tmp_path):
    from openpyxl import Workbook

    from kazma_core.documents.parsers.ooxml import XlsxParser

    path = tmp_path / "totals.xlsx"
    book = Workbook()
    sheet = book.active
    sheet.title = "Totals"
    for row in (("Item", "Amount"), ("Rent", 400), ("Food", 250)):
        sheet.append(row)
    sheet["B4"] = "=SUM(B2:B3)"  # openpyxl never calculates: no saved result
    book.save(path)
    ir = XlsxParser().parse(path, _context(
        path, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "xlsx"))
    text = ir.pages[0].blocks[0].text
    assert "=SUM(B2:B3) (not calculated)" in text
    assert any("B4" in w and "no saved result" in w for w in ir.metadata["warnings"])
    assert read_gaps(ir)["complete"] is False


def _chart_categories(path: Path) -> list[str]:
    with zipfile.ZipFile(path) as archive:
        charts = [name for name in archive.namelist() if name.startswith("xl/charts/chart")]
        return [archive.read(name).decode("utf-8") for name in charts]


@pytest.mark.parametrize("kind", ["pie", "doughnut", "bar"])
@pytest.mark.parametrize("labels", [("Kuwait", "Bahrain"), ("الكويت", "البحرين")], ids=["english", "arabic"])
def test_every_chart_names_its_categories(tmp_path, kind, labels):
    from openpyxl import load_workbook

    from kazma_core.documents import renderer_worker as rw

    path = tmp_path / f"{kind}.xlsx"
    rw._generate_xlsx(path, {"title": "Sales", "sheets": [{
        "name": "S", "title": "Sales", "rows": [["Region", "Sales"], [labels[0], 10], [labels[1], 7]],
        "chart": {"type": kind, "category_col": 1, "value_col": 2}}]})
    (xml,) = _chart_categories(path)
    assert re.search(r"<(\w+:)?cat>", xml), f"{kind} chart has no category labels"
    assert "$A$3:$A$4" in xml
    sheet = load_workbook(path)["S"]
    assert [sheet["A3"].value, sheet["A4"].value] == list(labels)
