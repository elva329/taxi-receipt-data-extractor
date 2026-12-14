"""Streamlit web app for extracting Beijing taxi receipt data to Excel (.xlsx)."""

from __future__ import annotations

import hashlib
import os
from typing import Any

import pandas as pd
import streamlit as st

from src.excel_export import export_rows_to_xlsx, sanitize_rows_for_export
from src.extractor import ExtractorConfig, extract_receipt
from src.models import OUTPUT_COLUMNS, ExtractionResult
from src.preprocessing import load_image_safely, prepare_receipt_images

st.set_page_config(
    page_title="Taxi receipt extractor",
    page_icon=":material/receipt_long:",
    layout="wide",
)

SUPPORTED_EXTENSIONS = ["png", "jpg", "jpeg", "webp", "bmp", "tif", "tiff"]


def _init_session_state() -> None:
    """Initialize required session state keys once."""
    st.session_state.setdefault("upload_sig", None)
    st.session_state.setdefault("results", None)
    st.session_state.setdefault("rotations", [])
    st.session_state.setdefault("editor_df", None)


def _file_signature(files: list[Any]) -> list[tuple[str, int, str]]:
    """Create a deterministic signature for the current uploaded file batch."""
    sig: list[tuple[str, int, str]] = []
    for f in files:
        raw = f.getvalue()
        digest = hashlib.sha1(raw).hexdigest()[:12]
        sig.append((f.name, len(raw), digest))
    return sig


def _rows_to_dataframe(rows: list[dict[str, Any]]) -> pd.DataFrame:
    """Build a DataFrame with exact column order and nullable numeric Total."""
    df = pd.DataFrame(rows, columns=OUTPUT_COLUMNS)
    df["Date"] = df["Date"].fillna("").astype(str)
    df["Time"] = df["Time"].fillna("").astype(str)
    df["Total"] = pd.to_numeric(df["Total"], errors="coerce")
    df["File Name"] = df["File Name"].astype(str)
    return df


def _results_to_dataframe(results: list[ExtractionResult]) -> pd.DataFrame:
    """Convert ExtractionResult objects into the editable review DataFrame."""
    return _rows_to_dataframe([r.to_row() for r in results])


def _render_settings_popover() -> ExtractorConfig:
    """Render optional extraction engine settings inside a compact top-bar popover."""
    default_env = ExtractorConfig.from_env()
    mode_labels = {
        "offline_ocr": "Offline OCR (no API key)",
        "gemini": "Google Gemini Vision",
        "openai_compatible": "OpenAI / compatible",
    }
    mode_keys = list(mode_labels.keys())
    default_idx = mode_keys.index(default_env.mode) if default_env.mode in mode_keys else 0

    api_key = ""
    base_url = "https://api.openai.com/v1"
    model = ""

    with st.popover("Settings", icon=":material/settings:", width="stretch"):
        selected_mode = st.selectbox(
            "Extraction engine",
            options=mode_keys,
            index=default_idx,
            format_func=lambda k: mode_labels[k],
            key="extraction_mode",
            help="Offline OCR runs locally. Vision API handles heavily stamped or faded receipts best.",
        )

        if selected_mode == "gemini":
            api_key = st.text_input(
                "Gemini API key",
                value=os.getenv("GEMINI_API_KEY", ""),
                type="password",
                key="gemini_api_key",
            )
            model = st.text_input(
                "Gemini model",
                value=os.getenv("GEMINI_MODEL", "gemini-2.5-flash"),
                key="gemini_model",
            )
        elif selected_mode == "openai_compatible":
            base_url = st.text_input(
                "Base URL",
                value=os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1"),
                key="openai_base_url",
            )
            api_key = st.text_input(
                "API key",
                value=os.getenv("OPENAI_API_KEY", ""),
                type="password",
                key="openai_api_key",
            )
            model = st.text_input(
                "Vision model",
                value=os.getenv("OPENAI_MODEL", "gpt-4o-mini"),
                key="openai_model",
            )
        else:
            st.caption("Runs locally on your device without an internet connection or API key.")

    return ExtractorConfig(
        mode=selected_mode,
        api_key=api_key.strip(),
        base_url=base_url.strip(),
        model=model.strip(),
    )


def _format_missing_summary(row: pd.Series) -> list[str]:
    """Build concise, plain-language prompts for any blank or suspicious fields."""
    issues: list[str] = []
    if not str(row["Date"]).strip():
        issues.append("Date is blank — check the receipt date and enter it as YYYY-MM-DD.")
    if not str(row["Time"]).strip():
        issues.append("Time is blank — enter the start time in 24-hour HH:MM format.")
    if pd.isna(row["Total"]):
        issues.append("Total is blank — enter the collected amount (实收金额 / Total).")
    elif float(row["Total"]) == 0.0:
        issues.append("Total is 0.00 — verify the collected amount on the receipt.")
    return issues


def main() -> None:
    _init_session_state()

    header_col, settings_col = st.columns([5, 1], vertical_alignment="center")
    with header_col:
        st.title("Taxi receipt extractor")
        st.caption("Upload taxi receipt photos, review extracted details, and download an Excel file.")
    with settings_col:
        config = _render_settings_popover()

    # ------------------------------------------------------------------
    # Step 1: Upload & Extract
    # ------------------------------------------------------------------
    with st.container(border=True):
        st.subheader("1. Upload receipts")
        uploaded_files = st.file_uploader(
            "Select receipt images",
            type=SUPPORTED_EXTENSIONS,
            accept_multiple_files=True,
            label_visibility="collapsed",
            key="receipt_uploader",
            help="Supports PNG, JPG, JPEG, WEBP, BMP, TIF, and TIFF.",
        )

        if not uploaded_files:
            st.session_state["upload_sig"] = None
            st.session_state["results"] = None
            st.session_state["rotations"] = []
            st.session_state["editor_df"] = None
            st.caption("Add one or more receipt images to get started.")
            return

        current_sig = _file_signature(uploaded_files)
        if st.session_state["upload_sig"] != current_sig:
            st.session_state["upload_sig"] = current_sig
            st.session_state["results"] = None
            st.session_state["rotations"] = [0] * len(uploaded_files)
            st.session_state["editor_df"] = None

        with st.container(horizontal=True, vertical_alignment="center"):
            run_extraction = st.button(
                "Extract receipts",
                type="primary",
                icon=":material/document_scanner:",
                key="run_extraction_btn",
            )
            st.caption(f"{len(uploaded_files)} receipt(s) ready")

    if run_extraction:
        if config.mode == "gemini" and not config.api_key:
            st.error("Please add a Gemini API key in Settings or switch to Offline OCR.", title="API key required")
            return

        results: list[ExtractionResult] = []
        progress = st.progress(0.0, text="Extracting receipts...")
        rotations = st.session_state["rotations"]

        for idx, file_obj in enumerate(uploaded_files):
            progress.progress(
                idx / len(uploaded_files),
                text=f"Reading {idx + 1} of {len(uploaded_files)}: {file_obj.name}",
            )
            row_cfg = ExtractorConfig(
                mode=config.mode,
                api_key=config.api_key,
                base_url=config.base_url,
                model=config.model,
                timeout_seconds=config.timeout_seconds,
                rotation_degrees=rotations[idx] if idx < len(rotations) else 0,
            )
            res = extract_receipt(file_obj.getvalue(), file_name=file_obj.name, config=row_cfg)
            if idx < len(rotations):
                rotations[idx] = res.rotation_degrees
            results.append(res)

        progress.empty()
        st.session_state["results"] = results
        st.session_state["editor_df"] = _results_to_dataframe(results)

    results: list[ExtractionResult] | None = st.session_state["results"]
    if results is None:
        return

    # ------------------------------------------------------------------
    # Summary & Step 2: Review & Download
    # ------------------------------------------------------------------
    editor_df: pd.DataFrame = st.session_state["editor_df"]
    summary_slot = st.empty()
    st.space("small")

    header_left, download_right = st.columns([3, 1], vertical_alignment="bottom")
    with header_left:
        st.subheader("2. Review & download")
        st.caption("Click any Date, Time, or Total cell to edit before downloading.")
    with download_right:
        download_slot = st.empty()

    edited_df = st.data_editor(
        editor_df,
        key="receipt_data_editor",
        num_rows="fixed",
        width="stretch",
        hide_index=True,
        disabled=["File Name"],
        alt="Extracted taxi receipt table with Date, Time, Total, and File Name columns",
        column_config={
            "Date": st.column_config.TextColumn(
                "Date",
                help="Format: YYYY-MM-DD",
            ),
            "Time": st.column_config.TextColumn(
                "Time",
                help="Start time in 24-hour HH:MM format",
            ),
            "Total": st.column_config.NumberColumn(
                "Total",
                help="Collected amount (实收金额 / Total)",
                min_value=0.0,
                step=0.01,
                format="%.2f",
            ),
            "File Name": st.column_config.TextColumn(
                "File Name",
                help="Original filename",
            ),
        },
    )

    review_flags = [bool(_format_missing_summary(edited_df.iloc[i])) for i in range(len(edited_df))]
    review_count = sum(review_flags)
    ok_count = len(results) - review_count

    with summary_slot.container():
        m1, m2, m3 = st.columns(3)
        m1.metric("Receipts", len(results), border=True, height="stretch")
        m2.metric("Complete", ok_count, border=True, height="stretch")
        m3.metric("Needs review", review_count, border=True, height="stretch")

    rows_for_export = edited_df[OUTPUT_COLUMNS].to_dict(orient="records")
    sanitized_rows, export_warnings = sanitize_rows_for_export(rows_for_export)
    xlsx_bytes = export_rows_to_xlsx(sanitized_rows)

    download_slot.download_button(
        label="Download Excel (.xlsx)",
        data=xlsx_bytes,
        file_name="taxi_receipts_extracted.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        type="primary",
        icon=":material/download:",
        width="stretch",
        key="download_xlsx_btn",
    )

    if export_warnings:
        for warn in export_warnings:
            st.warning(warn, icon=":material/warning:")

    # ------------------------------------------------------------------
    # Optional visual receipt checker for missing/unclear rows
    # ------------------------------------------------------------------
    with st.expander("Check receipt photos", expanded=(review_count > 0), icon=":material/image_search:"):
        sel_col, toggle_col = st.columns([3, 1], vertical_alignment="bottom")
        with toggle_col:
            filter_review_only = st.toggle(
                "Needs review only",
                value=(review_count > 0),
                disabled=(review_count == 0),
                key="filter_review_only",
            )

        candidate_indices = [
            i for i in range(len(results)) if (not filter_review_only or review_flags[i])
        ]

        if not candidate_indices:
            st.success("All receipts have complete Date, Time, and Total.", icon=":material/check_circle:")
            return

        with sel_col:
            selected_idx = st.selectbox(
                "Receipt",
                options=candidate_indices,
                key="selected_receipt_idx",
                format_func=lambda i: (
                    f"{results[i].file_name} — {'Needs review' if review_flags[i] else 'Complete'}"
                ),
            )

        selected_file = uploaded_files[selected_idx]
        selected_res = results[selected_idx]
        rotations = st.session_state["rotations"]
        current_rot = rotations[selected_idx]

        img_col, info_col = st.columns([1.2, 1.0])
        with img_col:
            view_mode = st.segmented_control(
                "Image view",
                options=["Original", "Stamp-free", "High contrast"],
                default="Original",
                key=f"view_mode_{selected_idx}",
                label_visibility="collapsed",
            )
            if not view_mode:
                view_mode = "Original"

            prepared = prepare_receipt_images(selected_file.getvalue(), rotation_degrees=current_rot)
            if view_mode == "Original":
                img_to_show = load_image_safely(selected_file.getvalue(), rotation_degrees=current_rot)
            elif view_mode == "Stamp-free":
                img_to_show = prepared.ocr_variants[1][1]
            else:
                img_to_show = prepared.ocr_variants[2][1]

            st.image(
                img_to_show,
                caption=selected_file.name,
                width="stretch",
                alt=f"Receipt photo for {selected_file.name}",
            )

            with st.container(horizontal=True):
                if st.button("Rotate 90°", icon=":material/rotate_right:", key=f"rot_btn_{selected_idx}"):
                    rotations[selected_idx] = (current_rot + 90) % 360
                    st.session_state["editor_df"] = edited_df.copy()
                    st.rerun()
                if st.button("Re-extract", icon=":material/refresh:", key=f"reextract_{selected_idx}"):
                    row_cfg = ExtractorConfig(
                        mode=config.mode,
                        api_key=config.api_key,
                        base_url=config.base_url,
                        model=config.model,
                        timeout_seconds=config.timeout_seconds,
                        rotation_degrees=rotations[selected_idx],
                    )
                    updated_res = extract_receipt(
                        selected_file.getvalue(),
                        file_name=selected_file.name,
                        config=row_cfg,
                    )
                    results[selected_idx] = updated_res
                    current_rows = edited_df[OUTPUT_COLUMNS].to_dict(orient="records")
                    current_rows[selected_idx] = updated_res.to_row()
                    st.session_state["editor_df"] = _rows_to_dataframe(current_rows)
                    st.rerun()

        with info_col:
            current_row = edited_df.iloc[selected_idx]
            with st.container(border=True):
                st.markdown(f"**{current_row['File Name']}**")
                c1, c2, c3 = st.columns(3)
                c1.metric("Date", str(current_row["Date"]).strip() or "—")
                c2.metric("Time", str(current_row["Time"]).strip() or "—")
                total_display = "—" if pd.isna(current_row["Total"]) else f"{float(current_row['Total']):.2f}"
                c3.metric("Total", total_display)

            missing_notes = _format_missing_summary(current_row)
            if missing_notes:
                st.warning("\n".join(f"- {note}" for note in missing_notes), title="Missing or unclear fields")
            else:
                st.success("All fields look complete.", icon=":material/check_circle:")

            if selected_res.fare is not None and (
                pd.isna(current_row["Total"]) or abs(float(current_row["Total"]) - selected_res.fare) > 1e-6
            ):
                st.info(
                    f"Receipt also shows base Fare (金额): {selected_res.fare:.2f}",
                    icon=":material/info:",
                )


if __name__ == "__main__":
    main()
