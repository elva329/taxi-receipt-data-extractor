"""Unit tests for conservative normalization and Beijing taxi receipt OCR parsing."""

import unittest

from src.parser import (
    group_ocr_boxes_into_lines,
    normalize_amount,
    normalize_date,
    normalize_time,
    parse_ocr_lines,
)


class TestFieldNormalizers(unittest.TestCase):
    def test_normalize_date_formats_and_conservative_rejections(self) -> None:
        self.assertEqual(normalize_date("2024-05-12"), "2024-05-12")
        self.assertEqual(normalize_date("2024/5/2"), "2024-05-02")
        self.assertEqual(normalize_date("2024年05月12日"), "2024-05-12")
        self.assertEqual(normalize_date("24-05-12"), "2024-05-12")
        self.assertEqual(normalize_date("17.09.03"), "2017-09-03")
        self.assertEqual(normalize_date("2017 09 03"), "2017-09-03")
        self.assertEqual(normalize_date("2017-10-2118:02"), "2017-10-21")
        self.assertEqual(normalize_date("日期 20171021", allow_compact_yyyymmdd=True), "2017-10-21")
        # Hong Kong receipts print DD/MM/YYYY (also accepts unambiguous MM/DD/YYYY).
        self.assertEqual(normalize_date("START 04/11/2025 18:02"), "2025-11-04")
        self.assertEqual(normalize_date("13/02/2025"), "2025-02-13")
        self.assertEqual(normalize_date("02/13/2025"), "2025-02-13")
        self.assertEqual(normalize_date("2024-02-30"), "")  # invalid calendar date
        self.assertEqual(normalize_date("2024-05-??"), "")  # uncertain
        self.assertEqual(normalize_date("05-12"), "")  # missing year
        self.assertEqual(normalize_date(None), "")

    def test_normalize_time_start_time_and_rejections(self) -> None:
        self.assertEqual(normalize_time("08:15"), "08:15")
        self.assertEqual(normalize_time("8:05"), "08:05")
        self.assertEqual(normalize_time("14:23-14:48"), "14:23")
        self.assertEqual(normalize_time("14:23 ~ 14:48"), "14:23")
        self.assertEqual(normalize_time("09:05:12-09:30:00"), "09:05")
        self.assertEqual(normalize_time("2017-10-2118:02"), "18:02")
        self.assertEqual(normalize_time("14;23"), "14:23")
        self.assertEqual(normalize_time("25:10"), "")  # invalid hour
        self.assertEqual(normalize_time("14:??"), "")  # uncertain
        self.assertEqual(normalize_time("2:30 PM"), "")  # ambiguous 12h

    def test_normalize_amount_strips_currency_and_rejects_ambiguous(self) -> None:
        self.assertEqual(normalize_amount("¥36.50"), 36.5)
        self.assertEqual(normalize_amount("￥1,234.50"), 1234.5)
        self.assertEqual(normalize_amount("RMB 42元"), 42.0)
        self.assertEqual(normalize_amount(28), 28.0)
        self.assertIsNone(normalize_amount(""))
        self.assertIsNone(normalize_amount(None))
        self.assertIsNone(normalize_amount("3?.00"))
        self.assertIsNone(normalize_amount("-10.00"))
        self.assertIsNone(normalize_amount("12,5"))


class TestParseOcrLines(unittest.TestCase):
    def test_distinguishes_fare_from_collected_total(self) -> None:
        lines = [
            "北京市出租汽车专用发票",
            "车号 京B12345",
            "日期 2024-05-18",
            "时间 08:15-08:42",
            "单价 2.30元",
            "里程 12.5公里",
            "金额 35.00元",
            "燃油附加费 1.00元",
            "实收金额 36.00元",
        ]
        res = parse_ocr_lines(lines, file_name="receipt_01.jpg")
        self.assertEqual(res.date, "2024-05-18")
        self.assertEqual(res.time, "08:15")
        self.assertEqual(res.total, 36.0)
        self.assertEqual(res.fare, 35.0)
        self.assertEqual(res.file_name, "receipt_01.jpg")
        self.assertEqual(res.status, "ok")

    def test_does_not_substitute_fare_when_total_unreadable(self) -> None:
        lines = [
            "日期 2024-05-18",
            "上车 19:05",
            "下车 19:22",
            "金额 28.00",
            "实收金额 ***",
        ]
        res = parse_ocr_lines(lines, file_name="stamped_total.png")
        self.assertEqual(res.date, "2024-05-18")
        self.assertEqual(res.time, "19:05")
        self.assertIsNone(res.total)
        self.assertEqual(res.fare, 28.0)
        self.assertEqual(res.status, "needs_review")

    def test_only_dropoff_time_visible_leaves_time_blank(self) -> None:
        lines = [
            "日期 2024-06-01",
            "等候 00:04",
            "下车 11:30",
            "实收金额 45.00",
        ]
        res = parse_ocr_lines(lines, file_name="cropped_top.jpg")
        self.assertEqual(res.date, "2024-06-01")
        self.assertEqual(res.time, "")
        self.assertEqual(res.total, 45.0)
        self.assertEqual(res.status, "needs_review")

    def test_two_column_line_with_fare_and_total(self) -> None:
        lines = [
            "日期 2024-07-02 时间 22:10-22:35",
            "实收金额 52.00 金额 50.00",
        ]
        res = parse_ocr_lines(lines, file_name="two_col.jpeg")
        self.assertEqual(res.date, "2024-07-02")
        self.assertEqual(res.time, "22:10")
        self.assertEqual(res.total, 52.0)

    def test_group_ocr_boxes_clusters_rows_and_filters_low_confidence(self) -> None:
        items = [
            ([[10, 40], [80, 40], [80, 60], [10, 60]], "实收金额", 0.95),
            ([[120, 42], [180, 42], [180, 62], [120, 62]], "36.00", 0.92),
            ([[10, 10], [70, 10], [70, 30], [10, 30]], "日期", 0.96),
            ([[120, 12], [220, 12], [220, 32], [120, 32]], "2024-08-09", 0.94),
            ([[50, 40], [90, 40], [90, 55], [50, 55]], "STAMP_NOISE", 0.20),
        ]
        lines = group_ocr_boxes_into_lines(items, min_score=0.45)
        self.assertEqual(lines, ["日期 2024-08-09", "实收金额 36.00"])

    def test_rejects_zero_total_and_non_total_next_line(self) -> None:
        lines = [
            "车号 京B12345 2017-10-21",
            "10:32",
            "下车 10:55",
            "金额 28.00",
            "实收金额",
            "燃油附加 0.00",
        ]
        res = parse_ocr_lines(lines, file_name="zero_guard.jpg")
        self.assertEqual(res.date, "2017-10-21")
        self.assertEqual(res.time, "10:32")
        self.assertIsNone(res.total)
        self.assertEqual(res.fare, 28.0)

    def test_sequential_unlabeled_times_and_ocr_total_label_variant(self) -> None:
        lines = [
            "2017-10-2118:02",
            "18:24",
            "实收全额 17.56",
        ]
        res = parse_ocr_lines(lines, file_name="taxi_0018.jpg")
        self.assertEqual(res.date, "2017-10-21")
        self.assertEqual(res.time, "18:02")
        self.assertEqual(res.total, 17.56)
        self.assertEqual(res.status, "ok")

    def test_hong_kong_taxi_receipt_uses_total_fare_not_distance(self) -> None:
        lines = [
            "車號 TAXI NO. WD3654",
            "上車 START 11/11/2025 22:42",
            "下車 END 11/11/2025 22:57",
            "總公里 TOTAL KM 11.86",
            "收費公里 PAID KM 11.84",
            "收費分鐘 PAID MIN 1.08",
            "附加費(含 EXTRA HK$50.00",
            "總車費 TOTAL FARE HK$174.90",
        ]
        res = parse_ocr_lines(lines, file_name="taxi_0020.jpg")
        self.assertEqual(res.date, "2025-11-11")
        self.assertEqual(res.time, "22:42")
        self.assertEqual(res.total, 174.9)
        self.assertIsNone(res.fare)
        self.assertEqual(res.status, "ok")

    def test_amount_before_merged_total_label_is_used(self) -> None:
        lines = [
            "日期 2017-01-12",
            "时间 16:16-16:27",
            "金额 ¥18.80",
            "Call service surcharge19.00 实收金额",
        ]
        res = parse_ocr_lines(lines, file_name="taxi_0001.jpg")
        self.assertEqual(res.total, 19.0)
        self.assertEqual(res.fare, 18.8)

    def test_total_far_from_fare_is_rejected(self) -> None:
        lines = [
            "日期 2017-06-26",
            "时间 19:34-19:41",
            "金额 ¥16.50",
            "实收金额 1.00",
        ]
        res = parse_ocr_lines(lines, file_name="taxi_0025.jpg")
        self.assertIsNone(res.total)
        self.assertEqual(res.fare, 16.5)
        self.assertEqual(res.status, "needs_review")


if __name__ == "__main__":
    unittest.main()
