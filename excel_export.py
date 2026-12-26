"""
Styled Excel (.xlsx) exporter for Job Search Engine leads.
"""

from __future__ import annotations

import io
from typing import Dict, List

import openpyxl
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

COLUMNS = [
    ("Job Title", "title", 34),
    ("Company Name", "company", 26),
    ("Location", "location", 20),
    ("Posted / Freshness", "posted", 18),
    ("Work Mode", "work_mode", 14),
    ("Salary", "salary", 18),
    ("Match %", "match_pct", 10),
    ("HR Email", "email", 28),
    ("Phone", "phone", 18),
    ("Direct Apply URL", "apply_url", 42),
    ("Company Website", "website", 28),
    ("Source", "source", 14),
]


def build_jobs_excel_bytes(rows: List[Dict[str, str]], sheet_name: str = "Recent Jobs") -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = (sheet_name or "Recent Jobs")[:31]

    header_fill = PatternFill(start_color="0B2447", end_color="0B2447", fill_type="solid")
    header_font = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
    link_font = Font(name="Calibri", size=10.5, color="0563C1", underline="single")
    body_font = Font(name="Calibri", size=10.5)

    for col_idx, (title, _key, width) in enumerate(COLUMNS, start=1):
        cell = ws.cell(row=1, column=col_idx, value=title)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="left", vertical="center")
        ws.column_dimensions[get_column_letter(col_idx)].width = width
    ws.row_dimensions[1].height = 24
    ws.freeze_panes = "A2"

    for row_idx, item in enumerate(rows, start=2):
        for col_idx, (_title, key, _width) in enumerate(COLUMNS, start=1):
            val = item.get(key, "")
            cell = ws.cell(row=row_idx, column=col_idx, value=val)
            cell.alignment = Alignment(vertical="center", wrap_text=False)
            if key in ("apply_url", "website") and isinstance(val, str) and val.startswith("http"):
                cell.hyperlink = val
                cell.font = link_font
            else:
                cell.font = body_font

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
