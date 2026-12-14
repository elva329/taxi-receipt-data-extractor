"""Unit tests for Vision LLM parsing, multi-variant consensus, and preprocessing."""

import io
import unittest

from PIL import Image

from src.extractor import _build_vlm_result, _extract_json_object, _merge_variant_results, extract_receipt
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

    def test_extract_receipt_never_raises_on_corrupt_bytes(self) -> None:
        res = extract_receipt(b"not-an-image", file_name="bad.jpg")
        self.assertEqual(res.file_name, "bad.jpg")
        self.assertEqual(res.date, "")
        self.assertEqual(res.time, "")
        self.assertIsNone(res.total)
        self.assertEqual(res.status, "error")

    def test_prepare_receipt_images_produces_three_variants_and_rotates(self) -> None:
        img = Image.new("RGB", (200, 100), color=(220, 40, 40))
        buf = io.BytesIO()
        img.save(buf, format="JPEG")
        prepared = prepare_receipt_images(buf.getvalue(), rotation_degrees=90)
        self.assertEqual(prepared.display_image.size, (100, 200))
        self.assertEqual([name for name, _ in prepared.ocr_variants], ["original", "red_stamp_suppressed", "faded_enhanced"])
        self.assertGreater(len(prepared.jpeg_bytes_for_vlm), 0)


if __name__ == "__main__":
    unittest.main()
