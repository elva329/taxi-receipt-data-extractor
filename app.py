"""FareSheet — Taxi Receipt to Excel Converter."""

from __future__ import annotations

import hashlib
import math
from typing import Any

import pandas as pd
import streamlit as st

from src.excel_export import export_rows_to_xlsx, sanitize_rows_for_export
from src.extractor import ExtractorConfig, extract_receipt
from src.models import ExtractionResult

st.set_page_config(
    page_title="FareSheet · Taxi Receipt to Excel Converter",
    page_icon=":material/local_taxi:",
    layout="wide",
)

SUPPORTED_EXTENSIONS = ["png", "jpg", "jpeg", "webp", "bmp", "tif", "tiff"]
MAX_FILE_BYTES = 50 * 1024 * 1024

PAGE_STYLES = """
<style>
.block-container {
  padding-top: 2rem;
  padding-bottom: 2.5rem;
  max-width: 1140px;
}
[data-testid="stFileUploaderFileList"] {
  display: none;
}
[data-testid="stElementToolbar"] {
  display: none !important;
}
.faresheet-header {
  display: flex;
  align-items: center;
  gap: 14px;
  padding: 8px 0 18px 0;
  border-bottom: 1px solid rgba(15, 23, 42, 0.10);
  margin-bottom: 24px;
}
.faresheet-logo {
  width: 44px;
  height: 44px;
  border-radius: 10px;
  background: #0f172a;
  display: flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
}
.faresheet-title {
  font-size: 24px;
  font-weight: 800;
  color: #0f172a;
  line-height: 1.25;
  margin: 0;
}
.faresheet-subtitle {
  font-size: 13px;
  color: #64748b;
  line-height: 1.4;
  margin-top: 2px;
}
.faresheet-upload-hero {
  display: flex;
  align-items: center;
  gap: 18px;
  margin-bottom: 14px;
}
.faresheet-upload-title {
  font-size: 19px;
  font-weight: 700;
  color: #0f172a;
  line-height: 1.3;
  margin: 0 0 4px 0;
}
.faresheet-upload-desc {
  font-size: 14px;
  color: #64748b;
  line-height: 1.4;
  margin: 0;
}
.faresheet-results-title {
  font-size: 19px;
  font-weight: 700;
  color: #0f172a;
  line-height: 1.3;
  margin: 0;
}
.faresheet-count-label {
  font-size: 14px;
  font-weight: 600;
  color: #475569;
  margin-bottom: 10px;
}
.faresheet-footer {
  text-align: center;
  color: #94a3b8;
  font-size: 12px;
  margin-top: 32px;
}
</style>
"""

HEADER_HTML = """
<div class="faresheet-header">
  <div class="faresheet-logo" aria-hidden="true">
    <svg width="22" height="22" viewBox="0 0 24 24" fill="none">
      <path d="M5 11L6.6 6.5C7 5.6 7.8 5 8.8 5H15.2C16.2 5 17 5.6 17.4 6.5L19 11" stroke="#fbbf24" stroke-width="1.8" stroke-linecap="round"/>
      <rect x="3" y="11" width="18" height="6.6" rx="1.6" stroke="#fbbf24" stroke-width="1.6"/>
      <circle cx="7.5" cy="17.6" r="1.3" fill="#fbbf24"/>
      <circle cx="16.5" cy="17.6" r="1.3" fill="#fbbf24"/>
    </svg>
  </div>
  <div>
    <div class="faresheet-title">FareSheet</div>
    <div class="faresheet-subtitle">Taxi Receipt to Excel Converter</div>
  </div>
</div>
"""

UPLOAD_HERO_HTML = """
<div class="faresheet-upload-hero">
  <div aria-hidden="true" style="flex-shrink:0;">
    <svg width="56" height="56" viewBox="0 0 64 64" fill="none">
      <rect x="10" y="8" width="28" height="38" rx="4" fill="#f8fafc" stroke="#0f172a" stroke-width="2"/>
      <line x1="16" y1="16" x2="32" y2="16" stroke="#94a3b8" stroke-width="2" stroke-linecap="round"/>
      <line x1="16" y1="22" x2="28" y2="22" stroke="#94a3b8" stroke-width="2" stroke-linecap="round"/>
      <line x1="16" y1="28" x2="30" y2="28" stroke="#94a3b8" stroke-width="2" stroke-linecap="round"/>
      <rect x="30" y="28" width="24" height="24" rx="4" fill="#fef3c7" stroke="#0f172a" stroke-width="2"/>
      <line x1="30" y1="36" x2="54" y2="36" stroke="#0f172a" stroke-width="1.8"/>
      <line x1="38" y1="36" x2="38" y2="52" stroke="#0f172a" stroke-width="1.8"/>
      <line x1="46" y1="36" x2="46" y2="52" stroke="#0f172a" stroke-width="1.8"/>
    </svg>
  </div>
  <div>
    <div class="faresheet-upload-title">Upload Taxi Receipts</div>
    <div class="faresheet-upload-desc">Drag and drop one or multiple taxi receipt photos (JPG, PNG, WEBP, TIF) or click to browse</div>
  </div>
</div>
"""


def _init_session_state() -> None:
    """Initialize session state keys."""
    st.session_state.setdefault("upload_sig", None)
    st.session_state.setdefault("results", None)
    st.session_state.setdefault("rows", [])


def _file_signature(files: list[Any]) -> list[tuple[str, int, str]]:
    """Create a deterministic signature for the uploaded file list."""
    sig: list[tuple[str, int, str]] = []
    for f in files:
        raw = f.getvalue()
        digest = hashlib.sha1(raw).hexdigest()[:12]
        sig.append((f.name, len(raw), digest))
    return sig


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
    progress = st.progress(0.0, text="Extracting receipt data...")

    for idx, file_obj in enumerate(files):
        progress.progress(
            idx / len(files),
            text=f"Extracting {idx + 1} of {len(files)}: {file_obj.name}",
        )
        row_cfg = ExtractorConfig(
            mode=config.mode,
            api_key=config.api_key,
            base_url=config.base_url,
            model=config.model,
            timeout_seconds=config.timeout_seconds,
            rotation_degrees=0,
        )
        res = extract_receipt(file_obj.getvalue(),
                              file_name=file_obj.name, config=row_cfg)
        new_results.append(res)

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

    st.markdown(PAGE_STYLES, unsafe_allow_html=True)
    st.markdown(HEADER_HTML, unsafe_allow_html=True)

    config = ExtractorConfig.from_env()

    with st.container(border=True):
        st.markdown(UPLOAD_HERO_HTML, unsafe_allow_html=True)

        uploaded_files = st.file_uploader(
            "Upload Taxi Receipts",
            type=SUPPORTED_EXTENSIONS,
            accept_multiple_files=True,
            label_visibility="collapsed",
            key="receipt_uploader",
        )

        if not uploaded_files:
            st.session_state["upload_sig"] = None
            st.session_state["results"] = None
            st.session_state["rows"] = []
        else:
            current_sig = _file_signature(uploaded_files)
            if st.session_state["upload_sig"] != current_sig:
                st.session_state["upload_sig"] = current_sig
                st.session_state["results"] = None
                st.session_state["rows"] = []

            btn_col, info_col = st.columns(
                [1.8, 4.2], vertical_alignment="center")
            with btn_col:
                extract_clicked = st.button(
                    "Extract Receipts",
                    type="primary",
                    icon=":material/auto_awesome:",
                    key="extract_btn",
                    use_container_width=True,
                )
            with info_col:
                st.caption(f"{len(uploaded_files)} receipt image(s) ready")

            if extract_clicked:
                oversized = []
                for f in uploaded_files:
                    try:
                        size = len(f.getvalue())
                    except Exception:
                        size = 0
                    if size > MAX_FILE_BYTES:
                        oversized.append(f.name)
                if oversized:
                    st.error(f"Files exceeding 50 MB: {', '.join(oversized)}")
                else:
                    _scan_batch(uploaded_files, config)
                    st.rerun()

    rows: list[dict[str, Any]] = st.session_state["rows"]
    if st.session_state["results"] is not None:
        sanitized_rows, _ = sanitize_rows_for_export(rows)
        xlsx_bytes = export_rows_to_xlsx(sanitized_rows)
        display_df = _build_display_dataframe(sanitized_rows)

        st.markdown("<br>", unsafe_allow_html=True)
        with st.container(border=True):
            res_l, res_r = st.columns([4, 1.5], vertical_alignment="center")
            with res_l:
                st.markdown(
                    '<div class="faresheet-results-title">Extracted Receipts</div>',
                    unsafe_allow_html=True,
                )
            with res_r:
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

            st.markdown(
                f'<div class="faresheet-count-label">Total extracted receipts: {len(display_df)}</div>',
                unsafe_allow_html=True,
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
        '<div class="faresheet-footer">FareSheet · Taxi Receipt to Excel Converter</div>',
        unsafe_allow_html=True,
    )


if __name__ == "__main__":
    main()
