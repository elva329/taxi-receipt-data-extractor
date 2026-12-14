"""Excel (.xlsx) export and review-table sanitization utilities."""

from __future__ import annotations

import io
import math
from typing import Any, Iterable

from src.models import OUTPUT_COLUMNS
from src.parser import normalize_amount, normalize_date, normalize_time


def _is_missing(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, float) and math.isnan(value):
        return True
    text = str(value).strip()
    return text == "" or text.lower() in {"nan", "none", "<na>"}


def sanitize_rows_for_export(rows: Iterable[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[str]]:
    """
    Sanitize user-reviewed rows before Excel export and collect validation warnings.

    - Preserves exact row count and original File Name values unchanged.
    - Converts Date -> 'YYYY-MM-DD' or None (blank cell).
    - Converts Time -> 'HH:MM' or None (blank cell).
    - Converts Total -> float or None (blank cell), never string/currency/thousands separator.
    """
    cleaned: list[dict[str, Any]] = []
    warnings: list[str] = []

    for idx, row in enumerate(rows, start=1):
        file_name = "" if row.get("File Name") is None else str(row.get("File Name"))

        raw_date = row.get("Date")
        if _is_missing(raw_date):
            date_val = None
        else:
            norm_date = normalize_date(raw_date)
            if not norm_date:
                warnings.append(
                    f"Row {idx} ({file_name}): Date '{raw_date}' is not a valid YYYY-MM-DD date; exported as blank."
                )
                date_val = None
            else:
                date_val = norm_date

        raw_time = row.get("Time")
        if _is_missing(raw_time):
            time_val = None
        else:
            norm_time = normalize_time(raw_time)
            if not norm_time:
                warnings.append(
                    f"Row {idx} ({file_name}): Time '{raw_time}' is not a valid 24-hour HH:MM time; exported as blank."
                )
                time_val = None
            else:
                time_val = norm_time

        raw_total = row.get("Total")
        if _is_missing(raw_total):
            total_val = None
        else:
            norm_total = normalize_amount(raw_total)
            if norm_total is None:
                warnings.append(
                    f"Row {idx} ({file_name}): Total '{raw_total}' is not a valid number; exported as blank."
                )
                total_val = None
            else:
                total_val = float(norm_total)

        cleaned.append(
            {
                "Date": date_val,
                "Time": time_val,
                "Total": total_val,
                "File Name": file_name,
            }
        )

    return cleaned, warnings


def export_rows_to_xlsx(rows: Iterable[dict[str, Any]]) -> bytes:
    """
    Generate an .xlsx workbook with exact columns ['Date', 'Time', 'Total', 'File Name'].

    - Total cells are written as numeric values with format '0.00' (no currency symbol or thousands separator),
      or left truly blank (None) when missing.
    - Date and Time cells are written as plain text ('YYYY-MM-DD', 'HH:MM') or blank (None) so Excel
      never alters their string formatting.
    """
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill

    sanitized, _ = sanitize_rows_for_export(rows)

    wb = Workbook()
    ws = wb.active
    ws.title = "Taxi Receipts"

    # Write exact header row.
    ws.append(OUTPUT_COLUMNS)
    header_font = Font(bold=True)
    header_fill = PatternFill(start_color="EEF2F6", end_color="EEF2F6", fill_type="solid")
    for col_idx in range(1, len(OUTPUT_COLUMNS) + 1):
        cell = ws.cell(row=1, column=col_idx)
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = Alignment(horizontal="center" if col_idx <= 3 else "left")

    # Write one row per uploaded receipt.
    for row_idx, item in enumerate(sanitized, start=2):
        date_cell = ws.cell(row=row_idx, column=1, value=item["Date"])
        time_cell = ws.cell(row=row_idx, column=2, value=item["Time"])
        total_cell = ws.cell(row=row_idx, column=3, value=item["Total"])
        name_cell = ws.cell(row=row_idx, column=4, value=item["File Name"])

        if item["Date"] is not None:
            date_cell.number_format = "@"
        if item["Time"] is not None:
            time_cell.number_format = "@"
        if item["Total"] is not None:
            # Plain decimal number without currency symbol or thousands separator.
            total_cell.number_format = "0.00"
        name_cell.number_format = "@"

    ws.freeze_panes = "A2"
    ws.column_dimensions["A"].width = 14
    ws.column_dimensions["B"].width = 10
    ws.column_dimensions["C"].width = 12
    ws.column_dimensions["D"].width = 36

    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()
