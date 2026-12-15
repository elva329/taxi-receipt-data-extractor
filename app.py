"""FareSheet — Taxi Receipt to Excel Converter."""

from __future__ import annotations

import math
import os
from dataclasses import dataclass
from typing import Any

import pandas as pd
import streamlit as st

from src.excel_export import export_rows_to_xlsx, sanitize_rows_for_export
from src.extractor import (
    OCR_INSTALL_HINT,
    ExtractorConfig,
    extract_receipt,
    rapidocr_available,
)
from src.models import ExtractionResult

st.set_page_config(
    page_title="FareSheet · Taxi Receipt to Excel Converter",
    page_icon=":material/local_taxi:",
    layout="wide",
)

SUPPORTED_EXTENSIONS = ["png", "jpg", "jpeg", "jfif", "webp", "bmp", "tif", "tiff", "gif"]
SUPPORTED_EXTENSION_SET = set(SUPPORTED_EXTENSIONS)
SUPPORTED_FORMAT_LABEL = "JPG, PNG, WEBP, TIF, GIF"


def _env_megabytes(var_name: str, default_mb: int) -> int:
    """Read a positive MB limit from the environment, falling back to a default."""
    raw = os.environ.get(var_name, "").strip()
    if not raw:
        return default_mb
    try:
        value = int(float(raw))
    except ValueError:
        return default_mb
    return value if value > 0 else default_mb


MAX_FILE_MB = _env_megabytes("FARESHEET_MAX_FILE_MB", 100)
MAX_TOTAL_MB = _env_megabytes("FARESHEET_MAX_UPLOAD_MB", 100)
MAX_FILE_BYTES = MAX_FILE_MB * 1024 * 1024
MAX_TOTAL_BYTES = MAX_TOTAL_MB * 1024 * 1024
MAX_FILE_SIZE_LABEL = f"{MAX_FILE_MB} MB"
MAX_TOTAL_SIZE_LABEL = f"{MAX_TOTAL_MB} MB"


def _is_dark_theme() -> bool:
    """Detect whether the active Streamlit theme is dark."""
    try:
        theme = getattr(st.context, "theme", None)
        base = getattr(theme, "type", None)
        if isinstance(base, str) and base.lower() in {"dark", "light"}:
            return base.lower() == "dark"
    except Exception:
        pass
    return False


def _build_theme_css(dark_mode: bool) -> str:
    """Build light/dark theme CSS with explicit overrides for upload items and top-right delete icons."""
    if dark_mode:
        vars_block = """
        :root, [data-testid="stAppViewContainer"], .stApp {
          --fs-bg: #0e1117;
          --fs-surface: #161b22;
          --fs-surface-subtle: #1e2530;
          --fs-ink: #f3f4f6;
          --fs-muted: #9ca3af;
          --fs-border: rgba(243, 244, 246, 0.16);
          --fs-drop-border: rgba(245, 158, 11, 0.45);
          --fs-drop-hover-bg: rgba(245, 158, 11, 0.12);
          --fs-primary: #f59e0b;
          --fs-primary-hover: #fbbf24;
          --fs-primary-ink: #111827;
          --fs-upload-btn-bg: #f59e0b;
          --fs-upload-btn-hover: #fbbf24;
          --fs-upload-btn-ink: #111827;
          --fs-accent: #f59e0b;
          --fs-accent-strong: #fbbf24;
          --fs-accent-soft: rgba(245, 158, 11, 0.18);
          --fs-danger-bg: #3b1518;
          --fs-danger-ink: #fca5a5;
          --fs-shadow: 0 6px 24px rgba(0, 0, 0, 0.35);
        }
        """
    else:
        vars_block = """
        :root, [data-testid="stAppViewContainer"], .stApp {
          --fs-bg: #f6f7fb;
          --fs-surface: #ffffff;
          --fs-surface-subtle: #f1f5f9;
          --fs-ink: #111827;
          --fs-muted: #4b5563;
          --fs-border: rgba(17, 24, 39, 0.14);
          --fs-drop-border: rgba(30, 41, 59, 0.30);
          --fs-drop-hover-bg: rgba(245, 158, 11, 0.08);
          --fs-primary: #1e293b;
          --fs-primary-hover: #0f172a;
          --fs-primary-ink: #ffffff;
          --fs-upload-btn-bg: #f59e0b;
          --fs-upload-btn-hover: #fbbf24;
          --fs-upload-btn-ink: #111827;
          --fs-accent: #f59e0b;
          --fs-accent-strong: #d97706;
          --fs-accent-soft: rgba(245, 158, 11, 0.16);
          --fs-danger-bg: #fee2e2;
          --fs-danger-ink: #b91c1c;
          --fs-shadow: 0 4px 20px rgba(15, 23, 42, 0.05);
        }

        @media (prefers-color-scheme: dark) {
          :root, [data-testid="stAppViewContainer"], .stApp {
            --fs-bg: #0e1117;
            --fs-surface: #161b22;
            --fs-surface-subtle: #1e2530;
            --fs-ink: #f3f4f6;
            --fs-muted: #9ca3af;
            --fs-border: rgba(243, 244, 246, 0.16);
            --fs-drop-border: rgba(245, 158, 11, 0.45);
            --fs-drop-hover-bg: rgba(245, 158, 11, 0.12);
            --fs-primary: #f59e0b;
            --fs-primary-hover: #fbbf24;
            --fs-primary-ink: #111827;
            --fs-upload-btn-bg: #f59e0b;
            --fs-upload-btn-hover: #fbbf24;
            --fs-upload-btn-ink: #111827;
            --fs-accent: #f59e0b;
            --fs-accent-strong: #fbbf24;
            --fs-accent-soft: rgba(245, 158, 11, 0.18);
            --fs-danger-bg: #3b1518;
            --fs-danger-ink: #fca5a5;
            --fs-shadow: 0 6px 24px rgba(0, 0, 0, 0.35);
          }
        }
        """

    return f"""
<style>
@import url('https://fonts.googleapis.com/css2?family=Plus+Jakarta+Sans:wght@400;500;600;700;800&display=swap');

{vars_block}

.stApp, [data-testid="stAppViewContainer"] {{
  background-color: var(--fs-bg) !important;
  font-family: "Plus Jakarta Sans", -apple-system, BlinkMacSystemFont, "SF Pro Display", sans-serif;
  color: var(--fs-ink) !important;
}}

.block-container {{
  padding-top: 2.25rem;
  padding-bottom: 3rem;
  max-width: 1080px;
}}

.fs-center-shell {{
  max-width: 820px;
  margin: 0 auto;
}}

/* Hide floating dataframe element toolbar */
[data-testid="stElementToolbar"] {{
  display: none !important;
}}

/* Consistent progress bar color */
[data-testid="stProgressBar"] > div > div > div {{
  background: linear-gradient(90deg, var(--fs-accent-strong), var(--fs-accent)) !important;
}}

[data-testid="stProgressBar"] > div > div {{
  background-color: var(--fs-accent-soft) !important;
  border-radius: 999px !important;
}}

/* Grouped card container */
[data-testid="stVerticalBlockBorderWrapper"] {{
  background-color: var(--fs-surface) !important;
  border: 1px solid var(--fs-border) !important;
  border-radius: 18px !important;
  padding: 28px 32px !important;
  box-shadow: var(--fs-shadow);
  color: var(--fs-ink) !important;
}}

/* Large centered dropzone styling */
[data-testid="stFileUploaderDropzone"] {{
  background-color: var(--fs-surface-subtle) !important;
  border: 2px dashed var(--fs-drop-border) !important;
  border-radius: 18px !important;
  min-height: 240px !important;
  padding: 36px 28px !important;
  display: flex !important;
  flex-direction: column !important;
  align-items: center !important;
  justify-content: center !important;
  gap: 12px !important;
  text-align: center !important;
  color: var(--fs-ink) !important;
  transition: border-color 0.16s ease, background-color 0.16s ease;
}}

[data-testid="stFileUploaderDropzone"]:hover {{
  border-color: var(--fs-accent-strong) !important;
  background-color: var(--fs-drop-hover-bg) !important;
}}

/* Helpful prompt above the Upload button */
[data-testid="stFileUploaderDropzone"]::before {{
  content: "Drag and drop taxi receipt images here, or click below to choose files";
  font-size: 15px;
  font-weight: 600;
  color: var(--fs-ink);
  margin-bottom: 2px;
  pointer-events: none;
}}

/* Concise format & batch limit hint below the dropzone content */
[data-testid="stFileUploaderDropzone"]::after {{
  content: "Supports multiple files · Up to 100 MB per upload";
  font-size: 12.5px;
  font-weight: 500;
  color: var(--fs-muted);
  margin-top: 6px;
  pointer-events: none;
}}

/* Permanently hide Streamlit's built-in "200MB per file" limit label.
   Keep this scoped to the dropzone instructions: the per-chip delete control
   is also a <small>, and hiding every <small> in the dropzone removed it. */
[data-testid="stFileUploaderDropzoneInstructions"] small,
[data-testid="stFileUploaderDropzoneInstructions"] span:last-of-type,
[data-testid="stFileUploaderDropzoneInstructions"] > div > span:last-child {{
  display: none !important;
}}

/* Only tint uploader copy, never icon glyphs. Recoloring every descendant made
   the file-type icon the same color as its tile, so uploads appeared as solid
   black squares. */
[data-testid="stFileUploaderDropzoneInstructions"],
[data-testid="stFileUploaderDropzoneInstructions"] span,
[data-testid="stFileUploaderDropzone"] [data-testid="stFileChipName"] {{
  color: var(--fs-ink) !important;
}}

/* Style uploaded receipt chips/rows inside the upload area */
[data-testid="stFileChip"],
[data-testid="stFileUploaderDropzone"] [data-testid="stFileUploaderFile"],
[data-testid="stFileUploaderDropzone"] ul > li,
[data-testid="stFileUploaderDropzone"] [role="listitem"] {{
  position: relative !important;
  background-color: var(--fs-surface) !important;
  border: 1px solid var(--fs-border) !important;
  border-radius: 12px !important;
  padding: 8px 12px !important;
  color: var(--fs-ink) !important;
  overflow: visible !important;
}}

/* Give the file-type icon a readable accent tile (and keep uploaded image
   previews transparent/undisturbed). */
[data-testid="stFileChip"] > div:first-child,
[data-testid="stFileUploaderDropzone"] [data-testid="stFileUploaderFile"] > div:first-child {{
  background-color: var(--fs-accent-soft) !important;
  color: var(--fs-accent-strong) !important;
  border-color: var(--fs-border) !important;
}}

[data-testid="stFileChip"] > div:first-child *,
[data-testid="stFileUploaderDropzone"] [data-testid="stFileUploaderFile"] > div:first-child * {{
  color: var(--fs-accent-strong) !important;
}}

[data-testid="stFileChip"] img,
[data-testid="stFileUploaderDropzone"] img {{
  background-color: transparent !important;
}}

/* Position each uploaded receipt's delete/remove button at the top-right corner */
[data-testid="stFileUploaderDropzone"] [data-testid="stFileUploaderFile"] button,
[data-testid="stFileUploaderDropzone"] ul > li button,
[data-testid="stFileUploaderDropzone"] [role="listitem"] button {{
  position: absolute !important;
  top: -7px !important;
  right: -7px !important;
  width: 22px !important;
  height: 22px !important;
  min-width: 22px !important;
  min-height: 22px !important;
  padding: 0 !important;
  border-radius: 999px !important;
  background-color: var(--fs-danger-bg) !important;
  color: var(--fs-danger-ink) !important;
  border: 1px solid var(--fs-danger-ink) !important;
  display: inline-flex !important;
  align-items: center !important;
  justify-content: center !important;
  box-shadow: 0 2px 6px rgba(0, 0, 0, 0.28) !important;
  opacity: 1 !important;
  cursor: pointer !important;
  z-index: 5 !important;
}}

[data-testid="stFileUploaderDropzone"] [data-testid="stFileUploaderFile"] button *,
[data-testid="stFileUploaderDropzone"] ul > li button *,
[data-testid="stFileUploaderDropzone"] [role="listitem"] button * {{
  color: var(--fs-danger-ink) !important;
  width: 13px !important;
  height: 13px !important;
}}

/* Keep enough room between chips for the corner delete badge */
[data-testid="stFileChips"] {{
  gap: 12px !important;
}}

/* Leave room in each chip for its corner delete control */
[data-testid="stFileChip"] {{
  padding-right: 28px !important;
}}

/* Always show the chip delete control, centered on its top-right corner */
[data-testid="stFileChip"] [data-testid="stFileChipDeleteBtn"] {{
  display: flex !important;
  position: absolute !important;
  top: -11px !important;
  right: -11px !important;
  line-height: 0 !important;
  z-index: 6 !important;
}}

/* Keep only a plain X: no filled circle, border, or shadow */
[data-testid="stFileChip"] [data-testid="stFileChipDeleteBtn"] button {{
  width: 22px !important;
  height: 22px !important;
  min-width: 22px !important;
  min-height: 22px !important;
  padding: 0 !important;
  border: none !important;
  border-radius: 999px !important;
  background-color: transparent !important;
  box-shadow: none !important;
  color: var(--fs-muted) !important;
  display: inline-flex !important;
  align-items: center !important;
  justify-content: center !important;
  opacity: 1 !important;
  cursor: pointer !important;
}}

/* Replace Streamlit's filled "cancel" glyph with a simple X */
[data-testid="stFileChip"] [data-testid="stFileChipDeleteBtn"] button > svg {{
  display: none !important;
}}

[data-testid="stFileChip"] [data-testid="stFileChipDeleteBtn"] button::after {{
  content: "×";
  font-size: 20px;
  font-weight: 400;
  line-height: 1;
  color: var(--fs-muted);
}}

[data-testid="stFileChip"] [data-testid="stFileChipDeleteBtn"] button:hover::after {{
  color: var(--fs-danger-ink);
}}

/* While extraction runs, the uploader is disabled and delete controls are hidden */
[data-testid="stFileUploaderDropzone"][aria-disabled="true"] {{
  cursor: progress !important;
}}

[data-testid="stFileUploaderDropzone"][aria-disabled="true"]:hover {{
  border-color: var(--fs-drop-border) !important;
  background-color: var(--fs-surface-subtle) !important;
}}

[data-testid="stFileUploaderDropzone"][aria-disabled="true"] [data-testid="stFileChip"] {{
  opacity: 0.65;
  cursor: progress !important;
}}

[data-testid="stFileUploaderDropzone"][aria-disabled="true"] [data-testid="stFileChipDeleteBtn"] {{
  visibility: hidden !important;
  pointer-events: none !important;
}}

/* Keep the main Browse / Upload button pill-shaped and centered */
[data-testid="stFileUploaderDropzone"] > section > button,
[data-testid="stFileUploaderDropzone"] > div > button {{
  position: static !important;
  width: auto !important;
  height: auto !important;
  background-color: var(--fs-upload-btn-bg) !important;
  color: var(--fs-upload-btn-ink) !important;
  border: 2px solid var(--fs-accent-strong) !important;
  border-radius: 999px !important;
  font-size: 14.5px !important;
  font-weight: 700 !important;
  padding: 0.65rem 1.75rem !important;
  box-shadow: 0 6px 18px rgba(245, 158, 11, 0.28) !important;
  opacity: 1 !important;
  cursor: pointer !important;
  transition: transform 0.14s ease, background-color 0.15s ease, box-shadow 0.15s ease;
}}

[data-testid="stFileUploaderDropzone"] > section > button:hover,
[data-testid="stFileUploaderDropzone"] > div > button:hover {{
  background-color: var(--fs-upload-btn-hover) !important;
  box-shadow: 0 8px 22px rgba(245, 158, 11, 0.38) !important;
  transform: translateY(-1px);
}}

[data-testid="stFileUploaderDropzone"] > section > button *,
[data-testid="stFileUploaderDropzone"] > div > button * {{
  color: var(--fs-upload-btn-ink) !important;
  fill: var(--fs-upload-btn-ink) !important;
  font-weight: 700 !important;
  width: auto !important;
  height: auto !important;
}}

/* Primary action buttons */
.stButton > button[kind="primary"],
.stDownloadButton > button[kind="primary"] {{
  background-color: var(--fs-primary) !important;
  border: 1px solid rgba(245, 158, 11, 0.45) !important;
  color: var(--fs-primary-ink) !important;
  border-radius: 999px !important;
  font-weight: 600 !important;
  padding: 0.52rem 1.35rem !important;
  box-shadow: 0 3px 10px rgba(15, 23, 42, 0.14) !important;
  transition: transform 0.12s ease, background-color 0.15s ease, border-color 0.15s ease;
}}

.stButton > button[kind="primary"]:hover,
.stDownloadButton > button[kind="primary"]:hover {{
  background-color: var(--fs-primary-hover) !important;
  border-color: var(--fs-accent) !important;
  color: var(--fs-primary-ink) !important;
}}

.stButton > button[kind="primary"] *,
.stDownloadButton > button[kind="primary"] * {{
  color: var(--fs-primary-ink) !important;
}}

.stButton > button[kind="primary"]:disabled,
.stDownloadButton > button[kind="primary"]:disabled {{
  background-color: var(--fs-primary) !important;
  border-color: rgba(245, 158, 11, 0.45) !important;
  color: var(--fs-primary-ink) !important;
  opacity: 0.65 !important;
  cursor: not-allowed !important;
  box-shadow: none !important;
  transform: none !important;
}}

.fs-header {{
  display: flex;
  align-items: center;
  gap: 14px;
  margin-bottom: 24px;
}}

.fs-app-icon {{
  width: 48px;
  height: 48px;
  border-radius: 14px;
  background: linear-gradient(145deg, #1e293b 0%, #0f172a 100%);
  border: 1.5px solid var(--fs-accent);
  display: flex;
  align-items: center;
  justify-content: center;
  box-shadow: 0 6px 16px rgba(15, 23, 42, 0.18);
  flex-shrink: 0;
}}

.fs-title {{
  font-size: 25px;
  font-weight: 800;
  letter-spacing: -0.025em;
  color: var(--fs-ink);
  line-height: 1.2;
  margin: 0;
}}

.fs-subtitle {{
  font-size: 14px;
  font-weight: 500;
  color: var(--fs-muted);
  line-height: 1.35;
  margin-top: 2px;
}}

.fs-card-heading {{
  font-size: 18px;
  font-weight: 700;
  letter-spacing: -0.015em;
  color: var(--fs-ink);
  margin: 0 0 4px 0;
}}

.fs-card-meta {{
  font-size: 13px;
  color: var(--fs-muted);
  margin: 0 0 16px 0;
}}

.fs-count-pill {{
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 13px;
  font-weight: 600;
  color: var(--fs-ink);
  background-color: var(--fs-accent-soft);
  padding: 5px 12px;
  border-radius: 999px;
}}

/* Friendly note above the extracted table, matching the app palette */
.st-key-blank_fields_note [data-testid="stAlertContainer"] {{
  background-color: var(--fs-accent-soft) !important;
  border: 1px solid var(--fs-border) !important;
  border-left: 3px solid var(--fs-accent) !important;
  border-radius: 12px !important;
  padding: 12px 16px !important;
  color: var(--fs-ink) !important;
}}

.st-key-blank_fields_note [data-testid="stAlertContentInfo"],
.st-key-blank_fields_note [data-testid="stAlertTitle"],
.st-key-blank_fields_note [data-testid="stAlertContentInfo"] p {{
  color: var(--fs-ink) !important;
}}

.st-key-blank_fields_note [data-testid="stAlertContentInfo"] p {{
  font-size: 13.5px;
  line-height: 1.55;
}}

.st-key-blank_fields_note [data-testid="stAlertDynamicIcon"] {{
  color: var(--fs-accent-strong) !important;
}}

.fs-footer {{
  text-align: center;
  font-size: 12px;
  color: var(--fs-muted);
  margin-top: 32px;
}}
</style>
"""

HEADER_HTML = """
<div class="fs-header">
  <div class="fs-app-icon" aria-hidden="true">
    <svg width="22" height="22" viewBox="0 0 24 24" fill="none">
      <path d="M5 11L6.6 6.5C7 5.6 7.8 5 8.8 5H15.2C16.2 5 17 5.6 17.4 6.5L19 11" stroke="#f59e0b" stroke-width="1.8" stroke-linecap="round"/>
      <rect x="3" y="11" width="18" height="6.6" rx="1.6" stroke="#f59e0b" stroke-width="1.6"/>
      <circle cx="7.5" cy="17.6" r="1.3" fill="#f59e0b"/>
      <circle cx="16.5" cy="17.6" r="1.3" fill="#f59e0b"/>
    </svg>
  </div>
  <div>
    <div class="fs-title">FareSheet</div>
    <div class="fs-subtitle">Taxi Receipt to Excel Converter</div>
  </div>
</div>
"""


def _init_session_state() -> None:
    """Initialize session state keys."""
    st.session_state.setdefault("upload_sig", None)
    st.session_state.setdefault("results", None)
    st.session_state.setdefault("rows", [])
    st.session_state.setdefault("scan_errors", [])
    st.session_state.setdefault("is_extracting", False)


def _start_extraction() -> None:
    """Lock the uploader before the extraction rerun starts."""
    st.session_state["is_extracting"] = True


def _file_signature(files: list[Any]) -> tuple[tuple[str, int, str], ...]:
    """Create a deterministic signature for the uploaded file list."""
    return tuple(
        (
            str(getattr(f, "name", "")),
            int(getattr(f, "size", 0) or 0),
            str(getattr(f, "file_id", "")),
        )
        for f in files
    )


def _file_extension(name: str) -> str:
    """Return the lowercase extension without the dot, or '' when missing."""
    _, dot, ext = str(name or "").rpartition(".")
    return ext.lower() if dot else ""


def _format_size(num_bytes: int) -> str:
    """Format a byte count for display."""
    if num_bytes >= 1024 * 1024:
        return f"{num_bytes / (1024 * 1024):.1f} MB"
    if num_bytes >= 1024:
        return f"{num_bytes / 1024:.0f} KB"
    return f"{num_bytes} B"


@dataclass
class UploadBatch:
    """Result of screening the files picked in the uploader."""

    files: list[Any]
    receipts: list[Any]
    skipped: list[Any]
    oversized: list[Any]
    total_bytes: int

    @property
    def over_total_limit(self) -> bool:
        return self.total_bytes > MAX_TOTAL_BYTES

    @property
    def bytes_to_remove(self) -> int:
        return max(0, self.total_bytes - MAX_TOTAL_BYTES)

    @property
    def blocked(self) -> bool:
        return self.over_total_limit or bool(self.oversized)

    @property
    def files_to_remove_hint(self) -> int:
        """Approximate number of files to remove to get back under the limit."""
        if not self.files or not self.over_total_limit:
            return 0
        average = self.total_bytes / len(self.files)
        return max(1, math.ceil(self.bytes_to_remove / average)) if average else 1


def _screen_uploads(files: list[Any]) -> UploadBatch:
    """Classify uploads by supported type and per-file size."""
    receipts: list[Any] = []
    skipped: list[Any] = []
    oversized: list[Any] = []
    total_bytes = 0
    for f in files:
        size = int(getattr(f, "size", 0) or 0)
        total_bytes += size
        if _file_extension(getattr(f, "name", "")) not in SUPPORTED_EXTENSION_SET:
            skipped.append(f)
        elif size > MAX_FILE_BYTES:
            oversized.append(f)
        else:
            receipts.append(f)
    return UploadBatch(
        files=list(files),
        receipts=receipts,
        skipped=skipped,
        oversized=oversized,
        total_bytes=total_bytes,
    )


def _clean_total(val: Any) -> float | None:
    """Normalize numeric total or return None when blank/NaN/None."""
    if val is None:
        return None
    if isinstance(val, str) and val.strip().lower() in {"", "none", "nan", "null"}:
        return None
    if isinstance(val, float) and math.isnan(val):
        return None
    try:
        num = float(val)
        return None if math.isnan(num) else num
    except (TypeError, ValueError):
        return None


def _scan_batch(files: list[Any], config: ExtractorConfig) -> None:
    """Extract required fields for each uploaded receipt image."""
    new_results: list[ExtractionResult] = []
    scan_errors: list[str] = []
    progress = st.progress(0.0, text="Extracting receipt data...")

    for idx, file_obj in enumerate(files):
        progress.progress(
            idx / len(files),
            text=f"Extracting {idx + 1} of {len(files)}...",
        )
        row_cfg = ExtractorConfig(
            mode=config.mode,
            api_key=config.api_key,
            base_url=config.base_url,
            model=config.model,
            timeout_seconds=config.timeout_seconds,
            rotation_degrees=0,
        )
        res = extract_receipt(
            file_obj.getvalue(),
            file_name=file_obj.name,
            config=row_cfg,
        )
        new_results.append(res)
        if res.status == "error":
            detail = "; ".join(res.warnings) if res.warnings else "Unknown extraction error"
            scan_errors.append(f"{file_obj.name}: {detail}")

    progress.empty()

    extracted_rows: list[dict[str, Any]] = []
    for file_obj, res in zip(files, new_results):
        row = res.to_row()
        raw_date = str(row.get("Date") or "").strip()
        raw_time = str(row.get("Time") or "").strip()
        extracted_rows.append(
            {
                "Date": "" if raw_date.lower() in {"none", "nan", "null"} else raw_date,
                "Time": "" if raw_time.lower() in {"none", "nan", "null"} else raw_time,
                "Total": _clean_total(row.get("Total")),
                "File Name": file_obj.name,
            }
        )

    st.session_state["results"] = new_results
    st.session_state["rows"] = extracted_rows
    st.session_state["scan_errors"] = scan_errors


def _build_display_dataframe(rows: list[dict[str, Any]]) -> pd.DataFrame:
    """Build DataFrame with exact required column order and clean blank cells."""
    records = []
    for r in rows:
        total_val = _clean_total(r.get("Total"))
        records.append(
            {
                "Date": str(r.get("Date") or ""),
                "Time": str(r.get("Time") or ""),
                "Total": "" if total_val is None else f"{total_val:.2f}",
                "File Name": str(r.get("File Name") or ""),
            }
        )
    return pd.DataFrame(records, columns=["Date", "Time", "Total", "File Name"])


def main() -> None:
    _init_session_state()
    extracting = bool(st.session_state.get("is_extracting"))

    st.markdown(_build_theme_css(_is_dark_theme()), unsafe_allow_html=True)
    st.markdown(HEADER_HTML, unsafe_allow_html=True)

    config = ExtractorConfig.from_env()

    ocr_missing = config.mode == "offline_ocr" and not rapidocr_available()
    if ocr_missing:
        st.error(
            "**Extraction engine unavailable in this deployment.** "
            f"{OCR_INSTALL_HINT}",
            icon=":material/error:",
        )

    st.markdown('<div class="fs-center-shell">', unsafe_allow_html=True)
    with st.container(border=True):
        st.markdown(
            '<div class="fs-card-heading">Upload Taxi Receipts</div>',
            unsafe_allow_html=True,
        )
        st.markdown(
            f'<div class="fs-card-meta">{SUPPORTED_FORMAT_LABEL} · Max {MAX_TOTAL_SIZE_LABEL} per upload</div>',
            unsafe_allow_html=True,
        )

        uploaded_files = st.file_uploader(
            "Upload Taxi Receipts",
            accept_multiple_files=True,
            label_visibility="collapsed",
            key="receipt_uploader",
            help=(
                "You can select any file type; receipt images "
                f"({SUPPORTED_FORMAT_LABEL}) are processed, other files are listed "
                "as skipped. Limits: "
                f"{MAX_FILE_SIZE_LABEL} per file, {MAX_TOTAL_SIZE_LABEL} per upload."
            ),
            disabled=extracting,
        )

        if not uploaded_files:
            st.session_state["upload_sig"] = None
            st.session_state["results"] = None
            st.session_state["rows"] = []
            st.session_state["scan_errors"] = []
            st.session_state["is_extracting"] = False
        else:
            batch = _screen_uploads(uploaded_files)
            current_sig = _file_signature(uploaded_files)
            if st.session_state["upload_sig"] != current_sig:
                st.session_state["upload_sig"] = current_sig
                st.session_state["results"] = None
                st.session_state["rows"] = []
                st.session_state["scan_errors"] = []

            if batch.over_total_limit:
                st.error(
                    f"**Upload is over the {MAX_TOTAL_SIZE_LABEL} limit.** "
                    f"You selected {len(batch.files)} files totaling "
                    f"{_format_size(batch.total_bytes)}. Remove about "
                    f"{batch.files_to_remove_hint} file(s) "
                    f"(at least {_format_size(batch.bytes_to_remove)}) and try again.",
                    icon=":material/error:",
                )

            if batch.oversized:
                names = ", ".join(
                    f"{f.name} ({_format_size(int(getattr(f, 'size', 0) or 0))})"
                    for f in batch.oversized
                )
                st.error(
                    f"**File too large.** The per-file limit is "
                    f"{MAX_FILE_SIZE_LABEL}: {names}. Remove or split these files "
                    "to continue.",
                    icon=":material/error:",
                )

            if batch.skipped:
                names = ", ".join(str(getattr(f, "name", "file")) for f in batch.skipped)
                st.warning(
                    f"**{len(batch.skipped)} selected file(s) will be skipped** "
                    f"because they are not supported receipt images "
                    f"({SUPPORTED_FORMAT_LABEL}): {names}. Convert them to JPG or "
                    "PNG and re-upload to include them.",
                    icon=":material/warning:",
                )

            if not batch.receipts:
                st.error(
                    "No supported receipt images in this selection. Add a "
                    f"{SUPPORTED_FORMAT_LABEL} image to extract data.",
                    icon=":material/error:",
                )

            st.markdown("<div style='height: 12px'></div>", unsafe_allow_html=True)
            btn_col, info_col = st.columns([1.8, 4.2], vertical_alignment="center")
            can_extract = bool(batch.receipts) and not batch.blocked
            with btn_col:
                st.button(
                    "Extracting..." if extracting else "Extract Receipts",
                    type="primary",
                    icon=(
                        ":material/hourglass_top:"
                        if extracting
                        else ":material/auto_awesome:"
                    ),
                    key="extract_btn",
                    use_container_width=True,
                    disabled=not can_extract or extracting,
                    on_click=_start_extraction,
                )
            with info_col:
                if extracting:
                    status = "Extraction in progress · files are locked"
                else:
                    status = (
                        f"{len(batch.receipts)} of {len(batch.files)} file(s) ready · "
                        f"{_format_size(batch.total_bytes)} of {MAX_TOTAL_SIZE_LABEL} used"
                    )
                    if batch.blocked:
                        status += " · remove files to continue"
                    elif ocr_missing:
                        status += " · OCR engine unavailable"
                st.caption(status)

            if extracting:
                # Clear the flag now so an interrupted run cannot stay locked or
                # restart automatically. This run's UI has already rendered as
                # busy, and the rerun below restores the normal controls.
                st.session_state["is_extracting"] = False
                if can_extract:
                    _scan_batch(batch.receipts, config)
                    st.rerun()
                else:
                    st.rerun()
    st.markdown("</div>", unsafe_allow_html=True)

    scan_errors: list[str] = st.session_state.get("scan_errors") or []
    results: list[ExtractionResult] = st.session_state.get("results") or []
    if scan_errors:
        all_failed = bool(results) and all(r.status == "error" for r in results)
        details = "\n".join(f"- {err}" for err in scan_errors[:5])
        if all_failed:
            st.error(
                "No receipt could be extracted. Please check the error details below, "
                "or add a Vision API key in Streamlit secrets.\n\n" + details
            )
        else:
            st.warning(
                "Some receipts encountered extraction issues:\n" + details
            )

    rows: list[dict[str, Any]] = st.session_state["rows"]
    if st.session_state["results"] is not None:
        sanitized_rows, _ = sanitize_rows_for_export(rows)
        display_df = _build_display_dataframe(sanitized_rows)
        try:
            xlsx_bytes = export_rows_to_xlsx(sanitized_rows)
            export_error = None
        except ImportError:
            xlsx_bytes = None
            export_error = (
                "Excel export requires `openpyxl`. Install it with `pip install openpyxl` "
                "and restart the app."
            )

        st.markdown("<div style='height: 18px'></div>", unsafe_allow_html=True)
        with st.container(border=True):
            st.markdown(
                '<div class="fs-card-heading">Extracted Receipts</div>',
                unsafe_allow_html=True,
            )

            top_left, top_right = st.columns([3.8, 1.8], vertical_alignment="center")
            with top_left:
                st.markdown(
                    f'<div class="fs-count-pill">Total extracted receipts: {len(display_df)}</div>',
                    unsafe_allow_html=True,
                )
            with top_right:
                if xlsx_bytes is not None:
                    st.download_button(
                        label="Download Excel (.xlsx)",
                        data=xlsx_bytes,
                        file_name="taxi_receipts.xlsx",
                        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        type="primary",
                        icon=":material/download:",
                        key="download_excel_btn",
                        use_container_width=True,
                    )

            if export_error:
                st.error(export_error, icon=":material/error:")

            has_blank_fields = any(
                not str(row.get(field) or "").strip()
                for row in sanitized_rows
                for field in ("Date", "Time", "Total")
            )
            if has_blank_fields:
                with st.container(key="blank_fields_note"):
                    st.info(
                        "This usually happens when the date, time, or total is faded, "
                        "stamped over, blurry, or cut off in the photo. FareSheet "
                        "leaves values it cannot read reliably blank instead of guessing.",
                        title="Why some fields may be blank",
                        icon=":material/info:",
                    )

            st.dataframe(
                display_df,
                use_container_width=True,
                hide_index=True,
                column_config={
                    "Date": st.column_config.TextColumn("Date"),
                    "Time": st.column_config.TextColumn("Time"),
                    "Total": st.column_config.TextColumn("Total"),
                    "File Name": st.column_config.TextColumn("File Name"),
                },
            )

    st.markdown(
        '<div class="fs-footer">FareSheet · Taxi Receipt to Excel Converter</div>',
        unsafe_allow_html=True,
    )


if __name__ == "__main__":
    main()