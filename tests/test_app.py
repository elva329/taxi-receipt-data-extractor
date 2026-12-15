"""Headless Streamlit UI tests for app.py."""

import io
from pathlib import Path
import unittest
from unittest.mock import patch

from PIL import Image
from streamlit.testing.v1 import AppTest

from src.models import ExtractionResult

APP_PATH = str(Path(__file__).resolve().parent.parent / "app.py")


def _sample_png_bytes() -> bytes:
    img = Image.new("RGB", (120, 120), color=(240, 240, 240))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


class TestStreamlitApp(unittest.TestCase):
    def test_initial_render_shows_uploader_and_engine(self) -> None:
        at = AppTest.from_file(APP_PATH).run(timeout=15)
        self.assertFalse(at.exception)
        self.assertEqual(len(at.sidebar), 0)
        rendered = " ".join(
            m.value for m in at.markdown) + " ".join(h.value for h in at.html)
        self.assertIn("FareSheet", rendered)
        self.assertEqual(len(at.file_uploader), 1)
        self.assertTrue(
            any("Engine:" in m.value for m in at.markdown),
            "Extraction engine status should be visible before extraction.",
        )

    def test_upload_and_extract_renders_results_table(self) -> None:
        mocked = ExtractionResult(
            file_name="taxi_0001.jpg",
            date="2024-05-02",
            time="08:15",
            total=36.5,
            status="ok",
            backend="rapidocr",
        )
        with patch("src.extractor.extract_receipt", return_value=mocked):
            at = AppTest.from_file(APP_PATH).run(timeout=15)
            at.file_uploader(key="receipt_uploader").upload(
                "taxi_0001.jpg", _sample_png_bytes()).run(timeout=15)
            self.assertFalse(at.exception)

            at.button(key="extract_btn").click().run(timeout=15)
            self.assertFalse(at.exception)

            self.assertEqual(len(at.dataframe), 1)
            df = at.dataframe[0].value
            self.assertEqual(
                list(df.columns), ["Date", "Time", "Total", "File Name"])
            self.assertEqual(df.iloc[0]["Date"], "2024-05-02")
            self.assertEqual(df.iloc[0]["Time"], "08:15")
            self.assertEqual(df.iloc[0]["Total"], "36.50")
            self.assertEqual(df.iloc[0]["File Name"], "taxi_0001.jpg")
            self.assertTrue(at.get("download_button"))

    def test_missing_ocr_engine_surfaces_actionable_error(self) -> None:
        with patch("src.extractor.rapidocr_available", return_value=False):
            at = AppTest.from_file(APP_PATH).run(timeout=15)
        self.assertFalse(at.exception)
        messages = " ".join(e.value for e in at.error)
        self.assertIn("Extraction engine unavailable", messages)
        self.assertIn("requirements.txt", messages)


if __name__ == "__main__":
    unittest.main()
