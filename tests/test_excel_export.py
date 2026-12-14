"""Unit tests for Excel export sanitization and .xlsx workbook structure."""

import importlib.util
import io
import unittest

from src.excel_export import export_rows_to_xlsx, sanitize_rows_for_export
from src.models import OUTPUT_COLUMNS

HAS_OPENPYXL = importlib.util.find_spec("openpyxl") is not None


class TestExcelExport(unittest.TestCase):
    def test_sanitize_rows_preserves_order_filenames_and_blanks(self) -> None:
        rows = [
            {"Date": "2024/5/2", "Time": "8:05-8:30", "Total": "¥36.50", "File Name": "IMG_001.JPG"},
            {"Date": "", "Time": float("nan"), "Total": None, "File Name": "stamped_002.png"},
            {"Date": "invalid", "Time": "25:99", "Total": "abc", "File Name": "corrupt_003.jpeg"},
        ]
        cleaned, warnings = sanitize_rows_for_export(rows)
        self.assertEqual(len(cleaned), 3)
        self.assertEqual(
            cleaned[0],
            {"Date": "2024-05-02", "Time": "08:05", "Total": 36.5, "File Name": "IMG_001.JPG"},
        )
        self.assertIsInstance(cleaned[0]["Total"], float)
        self.assertEqual(
            cleaned[1],
            {"Date": None, "Time": None, "Total": None, "File Name": "stamped_002.png"},
        )
        self.assertEqual(
            cleaned[2],
            {"Date": None, "Time": None, "Total": None, "File Name": "corrupt_003.jpeg"},
        )
        self.assertEqual(len(warnings), 3)

    @unittest.skipUnless(HAS_OPENPYXL, "openpyxl not installed in current Python environment")
    def test_export_rows_to_xlsx_exact_headers_and_numeric_total(self) -> None:
        from openpyxl import load_workbook

        rows = [
            {"Date": "2024-05-02", "Time": "08:05", "Total": 36.5, "File Name": "IMG_001.JPG"},
            {"Date": "", "Time": "", "Total": None, "File Name": "stamped_002.png"},
        ]
        xlsx_bytes = export_rows_to_xlsx(rows)
        wb = load_workbook(io.BytesIO(xlsx_bytes))
        ws = wb.active

        headers = [ws.cell(row=1, column=c).value for c in range(1, 5)]
        self.assertEqual(headers, OUTPUT_COLUMNS)
        self.assertEqual(ws.max_row, 3)

        # Row 1 data
        self.assertEqual(ws.cell(row=2, column=1).value, "2024-05-02")
        self.assertEqual(ws.cell(row=2, column=2).value, "08:05")
        self.assertEqual(ws.cell(row=2, column=3).value, 36.5)
        self.assertIsInstance(ws.cell(row=2, column=3).value, (int, float))
        self.assertEqual(ws.cell(row=2, column=3).number_format, "0.00")
        self.assertEqual(ws.cell(row=2, column=4).value, "IMG_001.JPG")

        # Row 2 data (blanks must remain None, not empty strings or zeros)
        self.assertIsNone(ws.cell(row=3, column=1).value)
        self.assertIsNone(ws.cell(row=3, column=2).value)
        self.assertIsNone(ws.cell(row=3, column=3).value)
        self.assertEqual(ws.cell(row=3, column=4).value, "stamped_002.png")


if __name__ == "__main__":
    unittest.main()
