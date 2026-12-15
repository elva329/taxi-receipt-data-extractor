"""Unit tests for Vision LLM parsing, multi-variant consensus, and preprocessing."""

import io
from types import SimpleNamespace
import unittest

from PIL import Image

from src.extractor import (
    ExtractorConfig,
    _build_vlm_result,
    _extract_json_object,
    _merge_variant_results,
    _normalize_rapidocr_output,
    backend_label,
    extract_receipt,
)
from src.models import ExtractionResult
from src.preprocessing import prepare_receipt_images


class TestExtractorHelpers(unittest.TestCase):
    def test_extract_json_object_handles_fenced_markdown(self) -> None:
        raw = '```json\n{"date": "2024-09-01", "time": "07:15-07:40", "total": "¥42.50", "fare": 41.5, "notes": ""}\n```'
        parsed = _extract_json_object(raw)
        res = _build_vlm_result(parsed, file_name="a.jpg", backend_name="gemini:test", raw_text=raw)
        self.assertEqual(res.date, "2024-09-01")
        self.assertEqual(res.time, "07:15")
        self.assertEqual(res.total, 42.5)
        self.assertEqual(res.fare, 41.5)
        self.assertEqual(res.status, "ok")

    def test_vlm_result_never_substitutes_fare_when_total_null(self) -> None:
        payload = {"date": "2024-09-01", "time": "10:00", "total": None, "fare": 30.0, "notes": "Total cropped"}
        res = _build_vlm_result(payload, file_name="crop.png", backend_name="vision:test", raw_text="{}")
        self.assertIsNone(res.total)
        self.assertEqual(res.fare, 30.0)
        self.assertEqual(res.status, "needs_review")

    def test_merge_variant_results_flags_conflicting_readings(self) -> None:
        v1 = ExtractionResult(file_name="s.jpg", date="2024-05-01", time="08:00", total=36.0)
        v2 = ExtractionResult(file_name="s.jpg", date="2024-05-01", time="08:00", total=38.0)
        merged = _merge_variant_results([("original", v1), ("faded_enhanced", v2)], file_name="s.jpg")
        self.assertEqual(merged.date, "2024-05-01")
        self.assertEqual(merged.time, "08:00")
        self.assertIsNone(merged.total)
        self.assertEqual(merged.status, "needs_review")
        self.assertTrue(any("Conflicting Total" in w for w in merged.warnings))

    def test_merge_variant_results_accepts_two_of_three_majority(self) -> None:
        v1 = ExtractionResult(file_name="s.jpg", date="2024-05-02", time="08:15", total=36.5)
        v2 = ExtractionResult(file_name="s.jpg", date="2024-06-02", time="08:15", total=38.5)
        v3 = ExtractionResult(file_name="s.jpg", date="2024-05-02", time="08:15", total=36.5)
        merged = _merge_variant_results(
            [("original", v1), ("red_stamp_suppressed", v2), ("faded_enhanced", v3)],
            file_name="s.jpg",
        )
        self.assertEqual(merged.date, "2024-05-02")
        self.assertEqual(merged.time, "08:15")
        self.assertEqual(merged.total, 36.5)
        self.assertEqual(merged.status, "ok")

    def test_extract_receipt_never_raises_on_corrupt_bytes(self) -> None:
        res = extract_receipt(b"not-an-image", file_name="bad.jpg")
        self.assertEqual(res.file_name, "bad.jpg")
        self.assertEqual(res.date, "")
        self.assertEqual(res.time, "")
        self.assertIsNone(res.total)
        self.assertEqual(res.status, "error")

    def test_extract_receipt_reports_missing_ocr_engine_clearly(self) -> None:
        from unittest.mock import patch

        with patch("src.extractor.rapidocr_available", return_value=False):
            res = extract_receipt(b"any-bytes", file_name="receipt.png")
        self.assertEqual(res.status, "error")
        message = " ".join(res.warnings)
        self.assertIn("RapidOCR", message)
        self.assertIn("requirements.txt", message)

    def test_backend_label_flags_missing_ocr_engine(self) -> None:
        from unittest.mock import patch

        cfg = ExtractorConfig(mode="offline_ocr")
        with patch("src.extractor.rapidocr_available", return_value=False):
            self.assertIn("not installed", backend_label(cfg))
        with patch("src.extractor.rapidocr_available", return_value=True):
            self.assertNotIn("not installed", backend_label(cfg))

    def test_prepare_receipt_images_produces_three_variants_and_rotates(self) -> None:
        img = Image.new("RGB", (200, 100), color=(220, 40, 40))
        buf = io.BytesIO()
        img.save(buf, format="JPEG")
        prepared = prepare_receipt_images(buf.getvalue(), rotation_degrees=90)
        self.assertEqual(prepared.display_image.size, (100, 200))
        self.assertEqual([name for name, _ in prepared.ocr_variants], [
                         "original", "red_stamp_suppressed", "faded_enhanced"])
        self.assertEqual([name for name, _ in prepared.ocr_extra_variants], [
                         "clahe_enhanced", "red_channel_clahe"])
        self.assertGreater(len(prepared.jpeg_bytes_for_vlm), 0)

    def test_normalize_rapidocr_output_supports_v1_tuple_and_v3_object(self) -> None:
        box = [[0, 0], [10, 0], [10, 10], [0, 10]]
        self.assertEqual(_normalize_rapidocr_output(([[box, "36.50", 0.99]], 0.1)), [[box, "36.50", 0.99]])
        self.assertEqual(_normalize_rapidocr_output((None, 0.1)), [])

        v3_obj = SimpleNamespace(boxes=[box], txts=("36.50",), scores=(0.98,))
        self.assertEqual(_normalize_rapidocr_output(v3_obj), [(box, "36.50", 0.98)])

        v3_empty = SimpleNamespace(boxes=None, txts=None, scores=None)
        self.assertEqual(_normalize_rapidocr_output(v3_empty), [])


if __name__ == "__main__":
    unittest.main()
