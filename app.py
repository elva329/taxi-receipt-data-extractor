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
    page_title="Beijing Taxi Receipt Extractor",
    page_icon="🚕",
    layout="wide",
)

SUPPORTED_EXTENSIONS = ["png", "jpg", "jpeg", "webp", "bmp", "tif", "tiff"]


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


def _render_sidebar() -> ExtractorConfig:
    """Render extraction backend settings and extraction rules reference."""
    with st.sidebar:
        st.header("Extraction Settings")

        default_env = ExtractorConfig.from_env()
        mode_labels = {
            "offline_ocr": "Offline OCR (RapidOCR — no API key)",
            "gemini": "Vision API (Google Gemini — recommended)",
            "openai_compatible": "Vision API (OpenAI / Compatible / Ollama)",
        }
        mode_keys = list(mode_labels.keys())
        default_idx = mode_keys.index(default_env.mode) if default_env.mode in mode_keys else 0

        selected_mode = st.selectbox(
            "Extraction Engine",
            options=mode_keys,
            index=default_idx,
            format_func=lambda k: mode_labels[k],
            help=(
                "Vision API handles stamped, faded, and varied layouts best. "
                "Offline OCR works locally without internet or API keys."
            ),
        )

        api_key = ""
        base_url = "https://api.openai.com/v1"
        model = ""

        if selected_mode == "gemini":
            api_key = st.text_input(
                "Gemini API Key",
                value=os.getenv("GEMINI_API_KEY", ""),
                type="password",
                help="Reads GEMINI_API_KEY automatically if set in your environment.",
            )
            model = st.text_input(
                "Gemini Model",
                value=os.getenv("GEMINI_MODEL", "gemini-2.5-flash"),
            )
        elif selected_mode == "openai_compatible":
            base_url = st.text_input(
                "Base URL",
                value=os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1"),
                help="Use http://localhost:11434/v1 for a local Ollama vision model.",
            )
            api_key = st.text_input(
                "API Key (optional for local Ollama)",
                value=os.getenv("OPENAI_API_KEY", ""),
                type="password",
            )
            model = st.text_input(
                "Vision Model",
                value=os.getenv("OPENAI_MODEL", "gpt-4o-mini"),
            )
        else:
            st.info(
                "Offline mode runs RapidOCR locally on three views per receipt: "
                "original, red-stamp suppressed, and contrast-enhanced."
            )

        st.divider()
        st.subheader("Extraction Rules")
        st.markdown(
            """
            - **Date:** `YYYY-MM-DD`
            - **Time:** 24-hour `HH:MM` **start time** (if a range is printed, use start time only)
            - **Total:** `实收金额` / `Total` actually collected (distinct from `金额` / `Fare`), plain number
            - **File Name:** Original filename & extension unchanged
            - **Uncertain fields:** Left blank — never guessed
            """
        )

    return ExtractorConfig(
        mode=selected_mode,
        api_key=api_key.strip(),
        base_url=base_url.strip(),
        model=model.strip(),
    )


def main() -> None:
    st.title("🚕 Beijing Taxi Receipt Data Extractor")
    st.caption(
        "Follow the 4 steps below to upload taxi receipt images, extract Date / Time / Total, "
        "review against the original images, and download a clean `.xlsx` file."
    )

    config = _render_sidebar()

    # ------------------------------------------------------------------
    # Step 1: Upload
    # ------------------------------------------------------------------
    st.header("Step 1. Upload Receipt Images")
    uploaded_files = st.file_uploader(
        "Select one or more Beijing taxi receipt images",
        type=SUPPORTED_EXTENSIONS,
        accept_multiple_files=True,
        help="Original filenames (including extensions) are preserved verbatim in the output.",
    )

    if not uploaded_files:
        st.session_state.pop("upload_sig", None)
        st.session_state.pop("results", None)
        st.session_state.pop("rotations", None)
        st.session_state.pop("editor_df", None)
        st.info("Upload one or more receipt images above to get started.")
        return

    current_sig = _file_signature(uploaded_files)
    if st.session_state.get("upload_sig") != current_sig:
        st.session_state["upload_sig"] = current_sig
        st.session_state["results"] = None
        st.session_state["rotations"] = [0] * len(uploaded_files)
        st.session_state["editor_df"] = None

    st.success(f"{len(uploaded_files)} image(s) ready: " + ", ".join(f"`{f.name}`" for f in uploaded_files))

    # ------------------------------------------------------------------
    # Step 2: Extract
    # ------------------------------------------------------------------
    st.header("Step 2. Extract Data")
    col_btn, col_note = st.columns([1, 3])
    with col_btn:
        run_extraction = st.button("Run Extraction", type="primary", use_container_width=True)
    with col_note:
        st.caption(
            "Every uploaded image produces exactly one output row. "
            "Fields that are faded, stamped over, or cropped are left blank for manual review."
        )

    if run_extraction:
        if config.mode == "gemini" and not config.api_key:
            st.error("Please enter a Gemini API Key in the sidebar or switch to Offline OCR.")
            return

        results: list[ExtractionResult] = []
        progress = st.progress(0, text="Starting extraction...")
        rotations = st.session_state.get("rotations", [0] * len(uploaded_files))

        for idx, file_obj in enumerate(uploaded_files):
            progress.progress(
                idx / len(uploaded_files),
                text=f"Extracting ({idx + 1}/{len(uploaded_files)}): {file_obj.name}",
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
            results.append(res)

        progress.progress(1.0, text="Extraction complete.")
        st.session_state["results"] = results
        st.session_state["editor_df"] = _results_to_dataframe(results)

    results: list[ExtractionResult] | None = st.session_state.get("results")
    if results is None:
        st.info("Click **Run Extraction** in Step 2 to process the uploaded images.")
        return

    # Summary metrics
    ok_count = sum(1 for r in results if r.status == "ok")
    review_count = len(results) - ok_count
    m1, m2, m3 = st.columns(3)
    m1.metric("Uploaded Images", len(results))
    m2.metric("Complete Rows", ok_count)
    m3.metric("Needs Review / Blank Fields", review_count)

    # ------------------------------------------------------------------
    # Step 3: Review & Correct
    # ------------------------------------------------------------------
    st.header("Step 3. Review and Correct Extracted Rows")
    st.caption(
        "Edit any cell directly in the table below (`File Name` is locked to preserve original filenames). "
        "Clear a cell to leave it blank. Use the Receipt Inspector underneath to compare against the original image."
    )

    editor_df: pd.DataFrame = st.session_state["editor_df"]
    edited_df = st.data_editor(
        editor_df,
        key="receipt_data_editor",
        num_rows="fixed",
        use_container_width=True,
        hide_index=False,
        disabled=["File Name"],
        column_config={
            "Date": st.column_config.TextColumn(
                "Date",
                help="Receipt date in YYYY-MM-DD format (leave blank if unreadable).",
            ),
            "Time": st.column_config.TextColumn(
                "Time",
                help="Start time of hire in 24-hour HH:MM format (leave blank if unreadable).",
            ),
            "Total": st.column_config.NumberColumn(
                "Total",
                help="Amount actually collected (实收金额 / Total), numeric without currency symbol.",
                min_value=0.0,
                step=0.01,
                format="%.2f",
            ),
            "File Name": st.column_config.TextColumn(
                "File Name",
                help="Original uploaded filename, preserved unchanged.",
            ),
        },
    )

    # Receipt-by-receipt visual inspector
    with st.expander("Inspect Receipt Images & Extraction Warnings", expanded=True):
        filter_review_only = st.checkbox(
            "Show only receipts needing review",
            value=False,
            disabled=(review_count == 0),
        )
        candidate_indices = [
            i for i, r in enumerate(results) if (not filter_review_only or r.status != "ok")
        ]
        if not candidate_indices:
            st.success("All receipts passed initial extraction checks.")
        else:
            selected_idx = st.selectbox(
                "Select a receipt to inspect",
                options=candidate_indices,
                format_func=lambda i: (
                    f"Row {i} — {results[i].file_name} "
                    f"({'Review' if results[i].status != 'ok' else 'OK'})"
                ),
            )

            selected_file = uploaded_files[selected_idx]
            selected_res = results[selected_idx]
            rotations = st.session_state["rotations"]
            current_rot = rotations[selected_idx]

            left_col, right_col = st.columns([1.2, 1.0])
            with left_col:
                view_mode = st.radio(
                    "Image View",
                    options=["Original", "Red-Stamp Suppressed", "Contrast Enhanced"],
                    horizontal=True,
                    key=f"view_mode_{selected_idx}",
                )
                prepared = prepare_receipt_images(selected_file.getvalue(), rotation_degrees=current_rot)
                if view_mode == "Original":
                    img_to_show = load_image_safely(selected_file.getvalue(), rotation_degrees=current_rot)
                elif view_mode == "Red-Stamp Suppressed":
                    img_to_show = prepared.ocr_variants[1][1]
                else:
                    img_to_show = prepared.ocr_variants[2][1]

                st.image(img_to_show, caption=f"{selected_file.name} (rotated {current_rot}°)", use_container_width=True)

                rot_col1, rot_col2 = st.columns(2)
                with rot_col1:
                    if st.button("Rotate 90° CW", key=f"rot_btn_{selected_idx}", use_container_width=True):
                        rotations[selected_idx] = (current_rot + 90) % 360
                        st.session_state["editor_df"] = edited_df.copy()
                        st.rerun()
                with rot_col2:
                    if st.button("Re-extract This Receipt", key=f"reextract_{selected_idx}", use_container_width=True):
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
                        # Update only this row in editor_df so other manual edits remain intact.
                        current_rows = edited_df[OUTPUT_COLUMNS].to_dict(orient="records")
                        current_rows[selected_idx] = updated_res.to_row()
                        st.session_state["editor_df"] = _rows_to_dataframe(current_rows)
                        st.rerun()

            with right_col:
                st.subheader("Extraction Details")
                current_row = edited_df.iloc[selected_idx]
                st.write(
                    {
                        "Date": current_row["Date"] if str(current_row["Date"]).strip() else "(blank)",
                        "Time": current_row["Time"] if str(current_row["Time"]).strip() else "(blank)",
                        "Total": (
                            None
                            if pd.isna(current_row["Total"])
                            else float(current_row["Total"])
                        ),
                        "File Name": current_row["File Name"],
                        "Detected Fare (金额, audit only)": selected_res.fare,
                        "Backend": selected_res.backend,
                    }
                )

                if selected_res.warnings:
                    for warn in selected_res.warnings:
                        st.warning(warn)
                else:
                    st.success("All fields extracted without warnings.")

                if selected_res.raw_text:
                    with st.expander("Raw OCR / Model Output"):
                        st.code(selected_res.raw_text, language="text")

    # ------------------------------------------------------------------
    # Step 4: Download Excel
    # ------------------------------------------------------------------
    st.header("Step 4. Export & Download Excel")
    rows_for_export = edited_df[OUTPUT_COLUMNS].to_dict(orient="records")
    sanitized_rows, export_warnings = sanitize_rows_for_export(rows_for_export)

    for warn in export_warnings:
        st.warning(warn)

    assert len(sanitized_rows) == len(uploaded_files), "Output row count must equal uploaded image count."
    xlsx_bytes = export_rows_to_xlsx(sanitized_rows)

    st.download_button(
        label="Download Excel (.xlsx)",
        data=xlsx_bytes,
        file_name="taxi_receipts_extracted.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        type="primary",
    )


if __name__ == "__main__":
    main()
