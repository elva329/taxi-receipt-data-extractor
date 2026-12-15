"""CabLedger — Interactive taxi receipt scanner and trip expense studio."""

from __future__ import annotations

import hashlib
import math
import os
from typing import Any

import pandas as pd
from PIL import ImageOps
import streamlit as st

from src.excel_export import export_rows_to_xlsx, sanitize_rows_for_export
from src.extractor import ExtractorConfig, extract_receipt
from src.models import ExtractionResult
from src.parser import normalize_amount, normalize_date, normalize_time
from src.preprocessing import load_image_safely, prepare_receipt_images
from src.sample_receipts import build_sample_receipts

st.set_page_config(
    page_title="CabLedger · Taxi Receipt Studio",
    page_icon=":material/local_taxi:",
    layout="wide",
)

SUPPORTED_EXTENSIONS = ["png", "jpg", "jpeg", "webp", "bmp", "tif", "tiff"]
ADMIN_PASSWORD = os.getenv("CABLEDG_ADMIN_PW", "letmein")

HERO_BANNER_HTML = """
<style>
/* Enterprise-style top banner */
:root { --brand-bg: #07263b; --brand-accent: #FBBF24; --muted: #DDEAF6; }
.cabledger-hero {
  width: 100%;
  background: linear-gradient(90deg, var(--brand-bg), #042435 120%);
  color: #FFFFFF;
  padding: 16px 24px;
  border-radius: 6px;
  box-shadow: 0 6px 18px rgba(2, 6, 23, 0.08);
  margin-bottom: 18px;
}
.cabledger-hero-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  max-width: 1200px;
  margin: 0 auto;
}
.cabledger-brand { display: flex; align-items: center; gap: 14px; }
.cabledger-icon-box { width: 48px; height: 48px; border-radius: 10px; background: var(--brand-accent); display:flex; align-items:center; justify-content:center; box-shadow: 0 4px 10px rgba(0,0,0,0.08) }
.cabledger-title { font-size:20px; font-weight:800; color:#022029; margin:0 }
.cabledger-sub { font-size:13px; color:var(--muted); margin-top:4px }
.cabledger-actions { display:flex; gap:10px; align-items:center }
.cabledger-action { background: rgba(255,255,255,0.06); color: #E6EEF6; border: 1px solid rgba(230,238,246,0.06); padding:8px 12px; border-radius:10px; font-weight:700 }
.cabledger-deploy { background:#07324a; color:var(--brand-accent); padding:8px 14px; border-radius:10px; font-weight:800; border: none }
.cabledger-nav { display:flex; gap:12px; align-items:center; margin-left:18px }
.cabledger-nav a { color: rgba(255,255,255,0.85); text-decoration:none; font-weight:600; font-size:13px }
</style>
<div class="cabledger-hero">
  <div class="cabledger-hero-row">
    <div style="display:flex; align-items:center; gap:12px">
      <div class="cabledger-brand">
        <div class="cabledger-icon-box" aria-hidden="true">
          <svg width="22" height="22" viewBox="0 0 24 24" fill="none">
            <path d="M5 11L6.6 6.5C7 5.6 7.8 5 8.8 5H15.2C16.2 5 17 5.6 17.4 6.5L19 11" stroke="#042039" stroke-width="1.6" stroke-linecap="round"/>
            <rect x="3" y="11" width="18" height="6.6" rx="1.4" stroke="#042039" stroke-width="1.4"/>
          </svg>
        </div>
        <div>
          <div class="cabledger-title">CabLedger</div>
          <div class="cabledger-sub">Driver & Fleet Expense Studio — receipt scanning & Excel exports</div>
        </div>
      </div>
      <div class="cabledger-nav" role="navigation" aria-label="Main">
        <a href="#">Dashboard</a>
        <a href="#">Trips</a>
        <a href="#">Reports</a>
      </div>
    </div>

    <div class="cabledger-actions">
      <button class="cabledger-action">Admin</button>
      <button class="cabledger-deploy">Deploy</button>
    </div>
  </div>
</div>
"""


def _init_session_state() -> None:
    """Initialize required session state keys in one place."""
    st.session_state.setdefault("upload_sig", None)
    st.session_state.setdefault("results", None)
    st.session_state.setdefault("rotations", [])
    st.session_state.setdefault("editor_base_rows", [])
    st.session_state.setdefault("live_rows", [])
    st.session_state.setdefault("editor_version", 0)
    st.session_state.setdefault("active_filter", "All")
    st.session_state.setdefault("search_query", "")
    st.session_state.setdefault("modal_idx", None)
    st.session_state.setdefault("modal_rev", 0)
    st.session_state.setdefault("demo_files", None)


def _file_signature(files: list[Any]) -> list[tuple[str, int, str]]:
    """Create a deterministic signature for the current file batch."""
    sig: list[tuple[str, int, str]] = []
    for f in files:
        raw = f.getvalue()
        digest = hashlib.sha1(raw).hexdigest()[:12]
        sig.append((f.name, len(raw), digest))
    return sig


def _row_needs_check(row: dict[str, Any]) -> bool:
    """Return True when Date, Time, or Total is missing or suspicious (0.00)."""
    if not str(row.get("Date") or "").strip():
        return True
    if not str(row.get("Time") or "").strip():
        return True
    total = row.get("Total")
    if total is None:
        return True
    if isinstance(total, float) and math.isnan(total):
        return True
    return float(total) <= 0.0


def _missing_field_hints(row: dict[str, Any]) -> list[str]:
    """Build concise, plain-language prompts for any blank or suspicious fields."""
    hints: list[str] = []
    if not str(row.get("Date") or "").strip():
        hints.append("Enter the trip date as YYYY-MM-DD.")
    if not str(row.get("Time") or "").strip():
        hints.append("Enter the start time in 24-hour HH:MM format.")
    total = row.get("Total")
    is_missing_total = total is None or (isinstance(total, float) and math.isnan(total))
    if is_missing_total:
        hints.append("Enter the collected amount (实收金额 / Total).")
    elif float(total) <= 0.0:
        hints.append("Total is 0.00 — check the collected amount on the receipt.")
    return hints


def _build_editor_dataframe(rows: list[dict[str, Any]], indices: list[int]) -> pd.DataFrame:
    """Build the interactive DataFrame with Status, editable fields, File Name, and View action."""
    records = []
    for idx in indices:
        row = rows[idx]
        total_val = row.get("Total")
        numeric_total = (
            None
            if (total_val is None or (isinstance(total_val, float) and math.isnan(total_val)))
            else float(total_val)
        )
        records.append(
            {
                "Status": "Needs check" if _row_needs_check(row) else "Ready",
                "Date": str(row.get("Date") or ""),
                "Time": str(row.get("Time") or ""),
                "Total": numeric_total,
                "File Name": str(row.get("File Name") or ""),
                "Photo": ":material/visibility: View",
            }
        )
    df = pd.DataFrame(records, columns=["Status", "Date", "Time", "Total", "File Name", "Photo"])
    df["Total"] = pd.to_numeric(df["Total"], errors="coerce")
    return df


def _commit_snapshot_to_base() -> None:
    """Persist live table edits into editor_base_rows and mount a fresh editor version."""
    st.session_state["editor_base_rows"] = [dict(r) for r in st.session_state["live_rows"]]
    st.session_state["editor_version"] += 1


def _clear_modal() -> None:
    st.session_state["modal_idx"] = None


def _on_view_click(displayed_indices: list[int], click_key: str) -> None:
    """Open the receipt review modal for the clicked table row."""
    click = st.session_state.get(click_key)
    if not click:
        return
    pos = click["row"] if isinstance(click, dict) else click.row
    if 0 <= pos < len(displayed_indices):
        _commit_snapshot_to_base()
        st.session_state["modal_idx"] = displayed_indices[pos]
        st.session_state["modal_rev"] += 1


def _scan_batch(files: list[Any], config: ExtractorConfig) -> None:
    """Scan all receipt images in a batch and populate session state."""
    new_results: list[ExtractionResult] = []
    progress = st.progress(0.0, text="Scanning receipts...")
    rotations = [0] * len(files)

    for idx, file_obj in enumerate(files):
        progress.progress(
            idx / len(files),
            text=f"Scanning {idx + 1} of {len(files)}: {file_obj.name}",
        )
        row_cfg = ExtractorConfig(
            mode=config.mode,
            api_key=config.api_key,
            base_url=config.base_url,
            model=config.model,
            timeout_seconds=config.timeout_seconds,
            rotation_degrees=0,
        )
        res = extract_receipt(file_obj.getvalue(), file_name=file_obj.name, config=row_cfg)
        rotations[idx] = res.rotation_degrees
        new_results.append(res)

    progress.empty()
    rows = [r.to_row() for r in new_results]
    st.session_state["results"] = new_results
    st.session_state["rotations"] = rotations
    st.session_state["editor_base_rows"] = [dict(r) for r in rows]
    st.session_state["live_rows"] = [dict(r) for r in rows]
    st.session_state["editor_version"] += 1
    st.session_state["modal_idx"] = None


def _render_settings_popover() -> ExtractorConfig:
    """Render optional scan mode settings inside a compact popover."""
    default_env = ExtractorConfig.from_env()
    mode_labels = {
        "offline_ocr": "Standard (offline)",
        "gemini": "AI Vision (Gemini)",
        "openai_compatible": "AI Vision (OpenAI / custom)",
    }
    mode_keys = list(mode_labels.keys())
    default_idx = mode_keys.index(default_env.mode) if default_env.mode in mode_keys else 0

    api_key = ""
    base_url = "https://api.openai.com/v1"
    model = ""

    with st.popover("Scan settings", icon=":material/tune:", width="content"):
        selected_mode = st.selectbox(
            "Scan mode",
            options=mode_keys,
            index=default_idx,
            format_func=lambda k: mode_labels[k],
            key="extraction_mode",
            help="Standard runs locally without internet. AI Vision handles heavily stamped or faded receipts best.",
        )

        if selected_mode == "gemini":
            api_key = st.text_input(
                "Gemini API key",
                value=os.getenv("GEMINI_API_KEY", ""),
                type="password",
                key="gemini_api_key",
            )
            model = st.text_input(
                "Model",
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
                "Model",
                value=os.getenv("OPENAI_MODEL", "gpt-4o-mini"),
                key="openai_model",
            )
        else:
            st.caption("Receipts stay on your device — no internet or API key required.")

    return ExtractorConfig(
        mode=selected_mode,
        api_key=api_key.strip(),
        base_url=base_url.strip(),
        model=model.strip(),
    )


def _render_admin_popover() -> None:
    """Password-protected admin popover exposing hidden scan settings for admins only."""
    with st.popover("Admin settings", icon=":material/lock:", width="content"):
        pw = st.text_input("Enter admin password to view advanced settings", type="password", key="admin_pw")
        if not pw:
            st.caption("Admin-only advanced settings are hidden.")
            return
        if pw != ADMIN_PASSWORD:
            st.error("Incorrect password.")
            return

        st.caption("Advanced scan settings (admin only). These are hidden from normal users.")
        cfg = ExtractorConfig.from_env()
        mode = st.selectbox("Scan mode", options=["offline_ocr", "openai_compatible", "gemini"], index=0 if cfg.mode == "offline_ocr" else 1)
        api_key = st.text_input("API key (optional)", value=cfg.api_key or "", key="admin_api_key")
        model = st.text_input("Model", value=cfg.model or "", key="admin_model")
        if st.button("Save advanced settings"):
            # store admin choices in session for this session
            st.session_state["admin_config"] = ExtractorConfig(mode=mode, api_key=api_key.strip(), model=model.strip())
            st.success("Advanced settings saved for this session.")


@st.dialog("Review receipt", width="large", on_dismiss=_clear_modal)
def _render_receipt_modal(idx: int, active_files: list[Any], config: ExtractorConfig) -> None:
    """Focused modal dialog to inspect, rotate, re-scan, and edit a single receipt."""
    results: list[ExtractionResult] = st.session_state["results"]
    live_rows: list[dict[str, Any]] = st.session_state["live_rows"]
    rotations: list[int] = st.session_state["rotations"]

    file_obj = active_files[idx]
    res = results[idx]
    row = live_rows[idx]
    current_rot = rotations[idx] if idx < len(rotations) else 0
    rev = st.session_state["modal_rev"]

    st.caption(f"Trip {idx + 1} of {len(results)} · `{file_obj.name}`")

    img_col, form_col = st.columns([1.2, 1.0], gap="large")
    with img_col:
        view_mode = st.segmented_control(
            "Photo view",
            options=["Original", "Stamp-free", "High contrast"],
            default="Original",
            key=f"modal_view_{idx}_{rev}",
            label_visibility="collapsed",
        )
        if not view_mode:
            view_mode = "Original"

        prepared = prepare_receipt_images(file_obj.getvalue(), rotation_degrees=current_rot)
        if view_mode == "Original":
            img_to_show = load_image_safely(file_obj.getvalue(), rotation_degrees=current_rot)
        elif view_mode == "Stamp-free":
            img_to_show = prepared.ocr_variants[1][1]
        else:
            img_to_show = prepared.ocr_variants[2][1]

        st.image(
            img_to_show,
            width="stretch",
            alt=f"Receipt photo for {file_obj.name}",
        )

        with st.container(horizontal=True):
            if st.button("Rotate 90°", icon=":material/rotate_right:", key=f"modal_rot_{idx}_{rev}"):
                rotations[idx] = (current_rot + 90) % 360
                st.rerun(scope="fragment")
            if st.button("Re-scan", icon=":material/refresh:", key=f"modal_rescan_{idx}_{rev}"):
                row_cfg = ExtractorConfig(
                    mode=config.mode,
                    api_key=config.api_key,
                    base_url=config.base_url,
                    model=config.model,
                    timeout_seconds=config.timeout_seconds,
                    rotation_degrees=rotations[idx],
                )
                updated_res = extract_receipt(
                    file_obj.getvalue(),
                    file_name=file_obj.name,
                    config=row_cfg,
                )
                results[idx] = updated_res
                live_rows[idx] = updated_res.to_row()
                _commit_snapshot_to_base()
                st.session_state["modal_rev"] += 1
                st.rerun()

    with form_col:
        hints = _missing_field_hints(row)
        if hints:
            st.warning("\n".join(f"- {h}" for h in hints), title="Check these fields")
        else:
            st.success("All trip details verified.", icon=":material/check_circle:")

        if res.fare is not None and (
            row.get("Total") is None or abs(float(row["Total"]) - res.fare) > 1e-6
        ):
            st.caption(f"Meter fare (金额) shown on receipt: ¥{res.fare:.2f}")

        date_input = st.text_input(
            "Date",
            value=str(row.get("Date") or ""),
            placeholder="YYYY-MM-DD",
            key=f"modal_date_{idx}_{rev}",
        )
        time_input = st.text_input(
            "Pickup time (24h)",
            value=str(row.get("Time") or ""),
            placeholder="HH:MM",
            key=f"modal_time_{idx}_{rev}",
        )
        raw_total = row.get("Total")
        default_total = (
            None
            if (raw_total is None or (isinstance(raw_total, float) and math.isnan(raw_total)))
            else float(raw_total)
        )
        total_input = st.number_input(
            "Collected total (实收金额)",
            value=default_total,
            min_value=0.0,
            step=0.01,
            format="%.2f",
            placeholder="0.00",
            key=f"modal_total_{idx}_{rev}",
        )

        other_issues = [
            i for i in range(len(live_rows)) if i != idx and _row_needs_check(live_rows[i])
        ]

        def _apply_modal_edits() -> None:
            clean_date = normalize_date(date_input) if date_input.strip() else ""
            clean_time = normalize_time(time_input) if time_input.strip() else ""
            clean_total = normalize_amount(total_input) if total_input is not None else None
            live_rows[idx] = {
                "Date": clean_date if clean_date else date_input.strip(),
                "Time": clean_time if clean_time else time_input.strip(),
                "Total": clean_total,
                "File Name": file_obj.name,
            }
            _commit_snapshot_to_base()

        st.space("small")
        with st.container(horizontal=True, horizontal_alignment="right"):
            if idx > 0 and st.button(
                "Previous",
                icon=":material/arrow_back:",
                key=f"modal_prev_{idx}_{rev}",
            ):
                _apply_modal_edits()
                st.session_state["modal_idx"] = idx - 1
                st.session_state["modal_rev"] += 1
                st.rerun()

            if other_issues and st.button(
                "Save & next issue",
                icon=":material/arrow_forward:",
                key=f"modal_save_next_{idx}_{rev}",
            ):
                _apply_modal_edits()
                st.session_state["modal_idx"] = other_issues[0]
                st.session_state["modal_rev"] += 1
                st.rerun()

            if st.button(
                "Save",
                type="primary",
                icon=":material/check:",
                key=f"modal_save_{idx}_{rev}",
            ):
                _apply_modal_edits()
                st.session_state["modal_idx"] = None
                st.rerun()


def _render_analytics_tab(live_rows: list[dict[str, Any]]) -> None:
    """Render interactive ECharts trip spend and pickup-shift visualizations."""
    valid_df = pd.DataFrame(live_rows)
    valid_df["TotalNum"] = pd.to_numeric(valid_df["Total"], errors="coerce")

    col_daily, col_shift = st.columns(2, gap="medium")

    with col_daily:
        with st.container(border=True, height="stretch"):
            st.subheader("Daily trip spend", icon=":material/calendar_month:")
            dated = valid_df[valid_df["Date"].astype(str).str.strip() != ""].copy()
            if dated.empty or dated["TotalNum"].dropna().empty:
                st.caption("Add dates and totals to see daily spend.")
            else:
                daily = (
                    dated.groupby("Date", as_index=False)["TotalNum"]
                    .sum()
                    .rename(columns={"TotalNum": "Spend"})
                    .sort_values("Date")
                )
                event = st.echarts_chart(
                    {
                        "tooltip": {"trigger": "axis", "valueFormatter": "¥%.2f"},
                        "dataset": {"source": daily},
                        "xAxis": {"type": "category"},
                        "yAxis": {"type": "value", "name": "¥"},
                        "series": [
                            {
                                "type": "bar",
                                "name": "Spend",
                                "selectedMode": "single",
                                "encode": {"x": "Date", "y": "Spend"},
                            }
                        ],
                    },
                    height=270,
                    on_select="rerun",
                    key="daily_spend_chart",
                    alt="Bar chart of total taxi spend grouped by trip date",
                )
                selected_dates: list[str] = []
                for group in event.selection.selected:
                    for i in group.get("data_indices", []):
                        if 0 <= i < len(daily):
                            selected_dates.append(str(daily.iloc[i]["Date"]))
                if selected_dates:
                    picked = selected_dates[0]
                    day_trips = valid_df[valid_df["Date"] == picked][["Time", "Total", "File Name"]]
                    st.caption(f"Trips on **{picked}** (click bar again to clear):")
                    st.dataframe(
                        day_trips,
                        hide_index=True,
                        alt=f"Taxi trips recorded on {picked}",
                    )
                else:
                    st.caption("Click any date bar to filter trips for that day.")

    with col_shift:
        with st.container(border=True, height="stretch"):
            st.subheader("Pickup time shifts", icon=":material/schedule:")
            timed = valid_df[valid_df["Time"].astype(str).str.contains(":", na=False)].copy()
            if timed.empty:
                st.caption("Add pickup times to view shift breakdown.")
            else:
                def _shift_bucket(t: str) -> str:
                    try:
                        hour = int(t.split(":")[0])
                    except ValueError:
                        return "Other"
                    if 5 <= hour < 11:
                        return "Morning (05–11)"
                    if 11 <= hour < 17:
                        return "Midday (11–17)"
                    if 17 <= hour < 22:
                        return "Evening (17–22)"
                    return "Night (22–05)"

                shift_order = ["Morning (05–11)", "Midday (11–17)", "Evening (17–22)", "Night (22–05)"]
                timed["Shift"] = timed["Time"].astype(str).map(_shift_bucket)
                counts = (
                    timed.groupby("Shift", as_index=False)
                    .size()
                    .rename(columns={"size": "Trips"})
                )
                counts["Shift"] = pd.Categorical(counts["Shift"], categories=shift_order, ordered=True)
                counts = counts.sort_values("Shift")
                counts["Shift"] = counts["Shift"].astype(str)

                st.echarts_chart(
                    {
                        "tooltip": {"trigger": "axis"},
                        "dataset": {"source": counts},
                        "xAxis": {"type": "category"},
                        "yAxis": {"type": "value", "minInterval": 1},
                        "series": [
                            {
                                "type": "bar",
                                "name": "Trips",
                                "encode": {"x": "Shift", "y": "Trips"},
                            }
                        ],
                    },
                    height=270,
                    alt="Bar chart showing number of taxi pickups across morning, midday, evening, and night shifts",
                )
                st.caption("Distribution of rides across daily driver shifts.")


def _render_photo_wall_tab(active_files: list[Any], live_rows: list[dict[str, Any]], rotations: list[int]) -> None:
    """Render a visual gallery of uploaded receipts with instant modal inspection."""
    grid = st.grid(3, gap="medium")
    for idx, file_obj in enumerate(active_files):
        row = live_rows[idx]
        needs_check = _row_needs_check(row)
        rot = rotations[idx] if idx < len(rotations) else 0
        img = load_image_safely(file_obj.getvalue(), rotation_degrees=rot)
        thumb = ImageOps.fit(img, (480, 320))

        with grid.cell():
            with st.container(border=True, height="stretch"):
                st.image(
                    thumb,
                    width="stretch",
                    alt=f"Receipt thumbnail for {file_obj.name}",
                )
                if needs_check:
                    st.badge("Needs check", icon=":material/warning:", color="orange")
                else:
                    st.badge("Ready", icon=":material/check_circle:", color="green")

                st.markdown(f"**{file_obj.name}**")
                date_str = str(row.get("Date") or "").strip() or "—"
                time_str = str(row.get("Time") or "").strip() or "—"
                raw_total = row.get("Total")
                total_str = (
                    "—"
                    if (raw_total is None or (isinstance(raw_total, float) and math.isnan(raw_total)))
                    else f"¥{float(raw_total):.2f}"
                )
                st.caption(f"{date_str} · {time_str} · {total_str}")
                st.space("stretch")
                if st.button(
                    "Inspect & edit",
                    icon=":material/edit:",
                    key=f"gallery_inspect_{idx}",
                    width="stretch",
                ):
                    _commit_snapshot_to_base()
                    st.session_state["modal_idx"] = idx
                    st.session_state["modal_rev"] += 1
                    st.rerun()


def main() -> None:
    _init_session_state()

    st.html(HERO_BANNER_HTML)

    # Previous step bar removed per request — keep header minimal.

    # Right-aligned small Admin button next to the hero using columns for reliable alignment
    left_col, right_col = st.columns([9, 1])
    with right_col:
        if st.button("Admin", key="open_admin"):
            _render_admin_popover()

    # Determine extractor config: prefer admin-config stored in session, otherwise offline default
    config = st.session_state.get("admin_config") or ExtractorConfig(mode="offline_ocr")

    results: list[ExtractionResult] | None = st.session_state["results"]
    has_results = results is not None

    # Make upload area a centered, prominent drop zone when no results; when results exist, show an expander to replace.
    if has_results:
        upload_container = st.expander("Upload or replace receipt photos", expanded=False, icon=":material/photo_library:")
    else:
        upload_container = st.container(key="upload_hero_card")

    with upload_container:
        # Compact centered upload card to reduce visual noise and preserve whitespace
        st.markdown(
            """
            <style>
            .upload-card { max-width: 980px; margin: 12px auto; padding: 22px; border-radius: 14px; background: linear-gradient(180deg,#FFFFFF,#FBFBFC); box-shadow: 0 6px 18px rgba(15,23,42,0.04); border: 1px solid rgba(2,6,23,0.03) }
            .upload-hero { display:flex; gap:16px; align-items:center }
            .upload-hero .muted { color:#64748B; font-size:13px }
            .upload-actions { display:flex; gap:10px; align-items:center }
            .demo-btn { background:#07324a; color:#FBBF24; padding:8px 12px; border-radius:10px; font-weight:700; border:none }
            .upload-note { font-size:13px; color:#475569 }
            </style>
            """,
            unsafe_allow_html=True,
        )

        col_l, col_c, col_r = st.columns([1, 6, 1])
        with col_c:
            st.markdown("<div class='upload-card'>", unsafe_allow_html=True)
            st.markdown("<div class='upload-hero'>", unsafe_allow_html=True)
            st.image(
                "data:image/svg+xml;utf8,<svg xmlns='http://www.w3.org/2000/svg' width='48' height='48'><rect width='48' height='48' rx='10' fill='%23F1F5F9'/><path d='M24 14v12' stroke='%23104766' stroke-width='2.2' stroke-linecap='round'/><path d='M19 20l5-5 5 5' stroke='%23104766' stroke-width='2.2' stroke-linecap='round' stroke-linejoin='round'/></svg>",
                width=48,
            )
            st.markdown("<div style='flex:1'><h3 style='margin:6px 0 4px 0;color:#0F172A'>Upload receipts</h3><div class='upload-note'>Drag & drop one or more receipt images, or click to browse. Supported: PNG, JPG, WEBP, BMP, TIF — Max 50MB each.</div></div>", unsafe_allow_html=True)

            # Add a polished demo button for first-time users
            with st.container(horizontal=True, horizontal_alignment="right"):
                if st.button("Try demo receipts", key="try_demo_btn"):
                    demo = build_sample_receipts()
                    st.session_state["demo_files"] = demo
                    st.session_state["upload_sig"] = _file_signature(demo)
                    st.session_state["results"] = None
                    st.session_state["rotations"] = [0] * len(demo)
                    st.session_state["editor_base_rows"] = []
                    st.session_state["live_rows"] = []
                    st.session_state["editor_version"] += 1
                    st.session_state["modal_idx"] = None
                    # Immediately scan the demo batch to produce visible metrics like a polished demo
                    try:
                        _scan_batch(demo, config)
                        st.success("Demo scan complete — move to Review & Export")
                    except Exception:
                        st.error("Demo scan failed in this environment.")
                    st.experimental_rerun()

            st.markdown("</div>", unsafe_allow_html=True)

            st.markdown("", unsafe_allow_html=True)
            uploaded_files = st.file_uploader(
                "",
                type=SUPPORTED_EXTENSIONS,
                accept_multiple_files=True,
                label_visibility="hidden",
                key="receipt_uploader",
                help="Supports PNG, JPG, JPEG, WEBP, BMP, TIF, and TIFF.",
            )

            # Place action controls on the right of the uploader for compactness
            inner_l, inner_r = st.columns([3, 1])
            with inner_l:
                # show a small note about demo files when no uploads
                if not uploaded_files and st.session_state.get("demo_files"):
                    st.caption("Using demo sample receipts — upload your own to replace.")
            with inner_r:
                run_scan = st.button(
                    "Re-scan all" if has_results else "Scan receipts",
                    type="secondary" if has_results else "primary",
                    icon=":material/document_scanner:",
                    key="run_extraction_btn",
                )

            st.markdown("</div>", unsafe_allow_html=True)

        # Real uploads override demo mode
        if uploaded_files and st.session_state.get("demo_files") is not None:
            st.session_state["demo_files"] = None

        active_files: list[Any] = uploaded_files if uploaded_files else (st.session_state["demo_files"] or [])

        if not active_files:
            st.session_state["upload_sig"] = None
            st.session_state["results"] = None
            st.session_state["rotations"] = []
            st.session_state["editor_base_rows"] = []
            st.session_state["live_rows"] = []
            st.session_state["modal_idx"] = None
        else:
            # Keep upload-focused state handling unchanged
            current_sig = _file_signature(active_files)
            if st.session_state["upload_sig"] != current_sig:
                st.session_state["upload_sig"] = current_sig
                st.session_state["results"] = None
                st.session_state["rotations"] = [0] * len(active_files)
                st.session_state["editor_base_rows"] = []
                st.session_state["live_rows"] = []
                st.session_state["editor_version"] += 1
                st.session_state["modal_idx"] = None
                has_results = False

            if run_scan:
                # Enforce client-side file size check; Streamlit doesn't provide direct limit enforcement.
                oversized = []
                for f in active_files:
                    try:
                        size = len(f.getvalue())
                    except Exception:
                        size = 0
                    if size > 50 * 1024 * 1024:
                        oversized.append(f.name)
                if oversized:
                    st.error(f"The following files exceed 50MB: {', '.join(oversized)}. Please compress and try again.")
                else:
                    _scan_batch(active_files, config)
                    st.success("Scan complete — move to Review & Export")
                    st.experimental_rerun()

    # Empty state feature cards (avoid blank white space before first upload)
    results = st.session_state["results"]
    if results is None:
        st.space("small")
        feat_grid = st.grid(3, gap="medium")
        with feat_grid.cell():
            with st.container(border=True, height="stretch"):
                st.markdown("#### :material/directions_car: Driver-friendly scanning")
                st.caption("Upload phone photos straight from the cab — sideways or rotated receipts are detected and straightened automatically.")
        with feat_grid.cell():
            with st.container(border=True, height="stretch"):
                st.markdown("#### :material/verified: Smart fare vs. total guard")
                st.caption("Separates meter fare (金额) from collected total (实收金额), strips red company stamps, and flags unclear digits.")
        with feat_grid.cell():
            with st.container(border=True, height="stretch"):
                st.markdown("#### :material/insights: Analytics & one-click Excel")
                st.caption("Explore daily trip spend and pickup shifts, fix flagged photos in a popup editor, and download clean `.xlsx` reports.")
        return

    # ------------------------------------------------------------------
    # Active Results Workspace
    # ------------------------------------------------------------------
    summary_slot = st.empty()
    st.space("small")

    tab_trips, tab_analytics, tab_gallery = st.tabs(
        [
            ":material/table_view: Trips & Quick Edit",
            ":material/bar_chart: Trip Analytics",
            ":material/photo_library: Photo Wall",
        ],
        on_change="rerun",
    )

    live_rows: list[dict[str, Any]] = st.session_state["live_rows"]

    with tab_trips:
        with st.container(horizontal=True, vertical_alignment="center"):
            row_filter = st.segmented_control(
                "Filter receipts",
                options=["All", "Needs check", "Ready"],
                default=st.session_state["active_filter"],
                key="row_filter_control",
                label_visibility="collapsed",
            )
            if not row_filter:
                row_filter = "All"

            if row_filter != st.session_state["active_filter"]:
                _commit_snapshot_to_base()
                st.session_state["active_filter"] = row_filter

            search_term = st.text_input(
                "Search trips",
                placeholder="Search file or date...",
                type="search",
                live="300ms",
                label_visibility="collapsed",
                key="search_query",
            )
            check_next_slot = st.empty()
            with st.container(width="stretch", horizontal=True, horizontal_alignment="right"):
                download_slot = st.empty()

        base_rows: list[dict[str, Any]] = st.session_state["editor_base_rows"]
        query_lower = (search_term or "").strip().lower()

        def _matches(row: dict[str, Any]) -> bool:
            needs = _row_needs_check(row)
            if row_filter == "Needs check" and not needs:
                return False
            if row_filter == "Ready" and needs:
                return False
            if query_lower:
                hay = f"{row.get('File Name', '')} {row.get('Date', '')} {row.get('Time', '')}".lower()
                if query_lower not in hay:
                    return False
            return True

        displayed_indices = [i for i, r in enumerate(base_rows) if _matches(r)]
        display_df = _build_editor_dataframe(base_rows, displayed_indices)

        safe_filter_key = row_filter.replace(" ", "_")
        editor_key = f"receipt_data_editor_{safe_filter_key}_{st.session_state['editor_version']}"
        click_key = f"view_receipt_click_{safe_filter_key}_{st.session_state['editor_version']}"

        if display_df.empty:
            st.info("No trips match your current filter.", icon=":material/filter_alt_off:")
            edited_df = display_df
        else:
            edited_df = st.data_editor(
                display_df,
                key=editor_key,
                num_rows="fixed",
                width="stretch",
                hide_index=True,
                disabled=["Status", "File Name"],
                alt="Scanned taxi trips with status, date, pickup time, total, filename, and photo review action",
                column_config={
                    "Status": st.column_config.TextColumn("Status", width="small"),
                    "Date": st.column_config.TextColumn("Date", help="Format: YYYY-MM-DD"),
                    "Time": st.column_config.TextColumn("Pickup time", help="24-hour HH:MM"),
                    "Total": st.column_config.NumberColumn(
                        "Total",
                        help="Collected amount (实收金额 / Total)",
                        min_value=0.0,
                        step=0.01,
                        format="¥%.2f",
                    ),
                    "File Name": st.column_config.TextColumn("File Name"),
                    "Photo": st.column_config.ButtonColumn(
                        "Receipt",
                        width="small",
                        type="tertiary",
                        on_click=_on_view_click,
                        args=(displayed_indices, click_key),
                        key=click_key,
                    ),
                },
            )
            st.caption("Click any cell to edit inline, or click **View** to open the receipt photo and rotate/re-scan.")

        # Sync live edited cells back to live_rows without touching editor_base_rows
        for pos, orig_idx in enumerate(displayed_indices):
            if pos < len(edited_df):
                erow = edited_df.iloc[pos]
                raw_total = erow["Total"]
                live_rows[orig_idx] = {
                    "Date": str(erow["Date"] or "").strip(),
                    "Time": str(erow["Time"] or "").strip(),
                    "Total": None if pd.isna(raw_total) else float(raw_total),
                    "File Name": str(erow["File Name"]),
                }

    # Compute live KPI metrics and Excel bytes from live_rows
    issue_indices = [i for i, r in enumerate(live_rows) if _row_needs_check(r)]
    review_count = len(issue_indices)
    ok_count = len(live_rows) - review_count
    valid_totals = [
        float(r["Total"])
        for r in live_rows
        if r.get("Total") is not None and not (isinstance(r["Total"], float) and math.isnan(r["Total"]))
    ]
    total_sum = sum(valid_totals)
    avg_fare = (total_sum / len(valid_totals)) if valid_totals else 0.0
    ready_pct = (100.0 * ok_count / len(live_rows)) if live_rows else 0.0

    with summary_slot.container():
        kpi_grid = st.grid(4, gap="small")
        kpi_grid.metric(
            "Total trips",
            len(live_rows),
            delta="Batch loaded",
            delta_color="off",
            delta_arrow="off",
            icon=":material/local_taxi:",
            border=True,
            height="stretch",
        )
        kpi_grid.metric(
            "Verified ready",
            ok_count,
            delta=f"{ready_pct:.0f}% complete",
            delta_color="green" if ok_count == len(live_rows) else "off",
            delta_arrow="off",
            icon=":material/check_circle:",
            border=True,
            height="stretch",
        )
        kpi_grid.metric(
            "Needs check",
            review_count,
            delta="Action needed" if review_count > 0 else "All clear",
            delta_color="orange" if review_count > 0 else "green",
            delta_arrow="off",
            icon=":material/rate_review:",
            border=True,
            height="stretch",
        )
        kpi_grid.metric(
            "Collected total",
            f"¥{total_sum:,.2f}",
            delta=f"Avg ¥{avg_fare:.2f}/trip",
            delta_color="off",
            delta_arrow="off",
            chart_data=valid_totals if len(valid_totals) >= 2 else None,
            chart_type="bar",
            icon=":material/payments:",
            border=True,
            height="stretch",
        )

    if review_count > 0:
        if check_next_slot.button(
            f"Check {review_count} issue{'s' if review_count > 1 else ''}",
            icon=":material/rate_review:",
            key="check_next_issue_btn",
        ):
            _commit_snapshot_to_base()
            st.session_state["modal_idx"] = issue_indices[0]
            st.session_state["modal_rev"] += 1

    sanitized_rows, export_warnings = sanitize_rows_for_export(live_rows)
    xlsx_bytes = export_rows_to_xlsx(sanitized_rows)
    download_slot.download_button(
        label="Download Excel",
        data=xlsx_bytes,
        file_name="taxi_receipts_extracted.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        type="primary",
        icon=":material/download:",
        key="download_xlsx_btn",
    )

    if export_warnings:
        with tab_trips:
            for warn in export_warnings:
                st.warning(warn, icon=":material/warning:")

    if tab_analytics.open:
        with tab_analytics:
            _render_analytics_tab(live_rows)

    if tab_gallery.open:
        with tab_gallery:
            _render_photo_wall_tab(active_files, live_rows, st.session_state["rotations"])

    modal_idx = st.session_state.get("modal_idx")
    if modal_idx is not None and 0 <= modal_idx < len(active_files):
        _render_receipt_modal(modal_idx, active_files, config)


if __name__ == "__main__":
    main()
