"""Headless Streamlit UI tests for app.py."""

import io
import os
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
        # Engine text removed per UI optimization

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
            self.assertEqual(len(at.info), 0)
            self.assertFalse(at.session_state["is_extracting"])

    def test_blank_extracted_fields_show_reason_note(self) -> None:
        mocked = ExtractionResult(
            file_name="taxi_0001.jpg",
            date="2024-05-02",
            time="08:15",
            total=None,
            status="ok",
            backend="rapidocr",
        )
        with patch("src.extractor.extract_receipt", return_value=mocked):
            at = AppTest.from_file(APP_PATH).run(timeout=15)
            at.file_uploader(key="receipt_uploader").upload(
                "taxi_0001.jpg", _sample_png_bytes()).run(timeout=15)
            at.button(key="extract_btn").click().run(timeout=15)

        self.assertFalse(at.exception)
        self.assertEqual(len(at.info), 1)
        self.assertIn("This usually happens", at.info[0].value)
        self.assertNotIn("FareSheet leaves values", at.info[0].value)
        self.assertEqual(at.info[0].proto.title, "Why some fields may be blank")

    def test_missing_ocr_engine_surfaces_actionable_error(self) -> None:
        with patch("src.extractor.rapidocr_available", return_value=False):
            at = AppTest.from_file(APP_PATH).run(timeout=15)
        self.assertFalse(at.exception)
        messages = " ".join(e.value for e in at.error)
        self.assertIn("Extraction engine unavailable", messages)
        self.assertIn("requirements.txt", messages)

    def test_uploader_does_not_filter_file_types_in_the_browser(self) -> None:
        """No ``type=`` filter: every selected file reaches the app for screening."""
        at = AppTest.from_file(APP_PATH).run(timeout=15)
        self.assertEqual(at.file_uploader[0].allowed_type, [])

    def test_unsupported_files_are_reported_instead_of_silently_dropped(self) -> None:
        at = AppTest.from_file(APP_PATH).run(timeout=15)
        at.file_uploader(key="receipt_uploader").set_value(
            [
                ("taxi_0001.jpg", _sample_png_bytes(), "image/jpeg"),
                ("notes.txt", b"not a receipt", "text/plain"),
            ]
        ).run(timeout=15)

        self.assertFalse(at.exception)
        warnings = " ".join(w.value for w in at.warning)
        self.assertIn("notes.txt", warnings)
        self.assertIn("will be skipped", warnings)
        captions = " ".join(c.value for c in at.caption)
        self.assertIn("1 of 2 file(s) ready", captions)

    def test_over_total_size_limit_prompts_user_to_remove_files(self) -> None:
        with patch.dict(os.environ, {"FARESHEET_MAX_UPLOAD_MB": "1"}):
            at = AppTest.from_file(APP_PATH).run(timeout=15)
            at.file_uploader(key="receipt_uploader").set_value(
                [
                    ("a.png", b"x" * 600_000, "image/png"),
                    ("b.png", b"x" * 600_000, "image/png"),
                ]
            ).run(timeout=15)

        self.assertFalse(at.exception)
        errors = " ".join(e.value for e in at.error)
        self.assertIn("over the 1 MB limit", errors)
        self.assertIn("Remove about 1 file", errors)
        self.assertIn("remove files to continue", " ".join(
            c.value for c in at.caption))
        self.assertTrue(at.button(key="extract_btn").disabled)

    def test_oversized_single_file_prompts_and_blocks_extraction(self) -> None:
        with patch.dict(os.environ, {"FARESHEET_MAX_FILE_MB": "1"}):
            at = AppTest.from_file(APP_PATH).run(timeout=15)
            at.file_uploader(key="receipt_uploader").set_value(
                [("huge.png", b"x" * 1_100_000, "image/png")]
            ).run(timeout=15)

        self.assertFalse(at.exception)
        errors = " ".join(e.value for e in at.error)
        self.assertIn("per-file limit is 1 MB", errors)
        self.assertIn("huge.png", errors)
        self.assertTrue(at.button(key="extract_btn").disabled)


if __name__ == "__main__":
    unittest.main()
