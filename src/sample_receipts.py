"""In-memory sample Beijing-style taxi receipt generator for interactive app demos."""

from __future__ import annotations

import io
from dataclasses import dataclass

from PIL import Image, ImageDraw, ImageFont


@dataclass(frozen=True)
class SampleReceiptFile:
    """In-memory receipt image mimicking Streamlit's UploadedFile interface."""

    name: str
    data: bytes

    def getvalue(self) -> bytes:
        return self.data


def _render_receipt_png(
    lines: list[str],
    *,
    with_red_stamp: bool = False,
) -> bytes:
    """Render a realistic thermal receipt image with optional red company stamp."""
    width, height = 520, 440
    img = Image.new("RGB", (width, height), (251, 248, 240))
    draw = ImageDraw.Draw(img, "RGBA")

    title_font = ImageFont.load_default(size=24)
    body_font = ImageFont.load_default(size=22)

    # Subtle thermal paper border & header band
    draw.rectangle([18, 18, width - 18, height - 18], outline=(215, 206, 188), width=2)
    draw.rectangle([18, 18, width - 18, 68], fill=(241, 234, 218))
    draw.text((34, 30), "BEIJING TAXI RECEIPT", fill=(24, 24, 27), font=title_font)

    y = 92
    for line in lines:
        draw.text((34, y), line, fill=(32, 34, 38), font=body_font)
        y += 44

    if with_red_stamp:
        # Translucent red company oval stamp overlapping the middle/lower area
        draw.ellipse([235, 165, 465, 325], outline=(215, 45, 45, 165), width=6)
        draw.ellipse([248, 178, 452, 312], outline=(215, 45, 45, 130), width=2)
        draw.text((286, 232), "BEIJING CAB", fill=(215, 45, 45, 165), font=body_font)

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def build_sample_receipts() -> list[SampleReceiptFile]:
    """Generate three sample taxi receipts covering clean, stamped, and review-needed cases."""
    return [
        SampleReceiptFile(
            name="trip_morning_01.png",
            data=_render_receipt_png(
                [
                    "Car No: B-88412",
                    "Date: 2026-12-08",
                    "Time: 08:15-08:42",
                    "Fare: 34.00",
                    "Total: 36.00",
                ]
            ),
        ),
        SampleReceiptFile(
            name="trip_evening_stamp_02.png",
            data=_render_receipt_png(
                [
                    "Car No: B-52190",
                    "Date: 2026-12-09",
                    "Time: 19:20-19:48",
                    "Fare: 42.00",
                    "Total: 45.00",
                ],
                with_red_stamp=True,
            ),
        ),
        SampleReceiptFile(
            name="trip_night_check_03.png",
            data=_render_receipt_png(
                [
                    "Car No: B-30917",
                    "Date: 2026-12-10",
                    "Time: 23:10-23:32",
                    "Fare: 28.00",
                    "Total: ***",
                ]
            ),
        ),
    ]
