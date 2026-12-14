"""Data models and schema constants for Beijing taxi receipt extraction."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

OUTPUT_COLUMNS = ["Date", "Time", "Total", "File Name"]


@dataclass
class ExtractionResult:
    """Structured extraction output for a single uploaded receipt image."""

    file_name: str
    date: str = ""
    time: str = ""
    total: Optional[float] = None
    fare: Optional[float] = None
    status: str = "ok"  # "ok", "needs_review", "error"
    warnings: list[str] = field(default_factory=list)
    raw_text: str = ""
    backend: str = ""
    rotation_degrees: int = 0

    def to_row(self) -> dict[str, object]:
        """Convert to a dictionary matching the exact required output column order."""
        return {
            "Date": self.date,
            "Time": self.time,
            "Total": self.total,
            "File Name": self.file_name,
        }
