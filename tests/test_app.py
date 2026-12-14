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
    def test_initial_render_has_no_sidebar(self) -> None:
        at = AppTest.from_file(APP_PATH).run(timeout=15)
        self.assertFalse(at.exception)
        self.assertEqual(len(at.sidebar), 0)
        self.assertEqual([t.value for t in at.title], ["Taxi receipt extractor"])

    def test_upload_and_extract_renders_table_and_metrics(self) -> None:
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
            at.file_uploader(key="receipt_uploader").upload("taxi_0001.jpg", _sample_png_bytes()).run(timeout=15)
            self.assertFalse(at.exception)

            at.button(key="run_extraction_btn").click().run(timeout=15)
            self.assertFalse(at.exception)
            self.assertEqual(len(at.sidebar), 0)
            self.assertEqual(at.metric[0].value, "1")
            self.assertEqual(at.metric[1].value, "1")
            self.assertEqual(at.metric[2].value, "0")
            self.assertEqual(len(at.data_editor), 1)
            df = at.data_editor[0].value
            self.assertEqual(list(df.columns), ["Date", "Time", "Total", "File Name"])
            self.assertEqual(df.iloc[0]["Date"], "2024-05-02")
            self.assertEqual(df.iloc[0]["Time"], "08:15")
            self.assertEqual(float(df.iloc[0]["Total"]), 36.5)


if __name__ == "__main__":
    unittest.main()
