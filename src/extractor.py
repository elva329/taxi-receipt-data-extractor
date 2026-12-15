"""Extraction backends (Vision LLM + offline RapidOCR) for Beijing taxi receipts."""

from __future__ import annotations

import importlib.util
import json
import os
import re
from collections import Counter
from dataclasses import dataclass
from typing import Any, Optional

import requests

from src.models import ExtractionResult
from src.parser import (
    group_ocr_boxes_into_lines,
    is_plausible_collected_total,
    normalize_amount,
    normalize_date,
    normalize_time,
    parse_ocr_lines,
)
from src.preprocessing import encode_bytes_to_base64, prepare_receipt_images

VALID_MODES = {"offline_ocr", "openai_compatible", "gemini"}

OCR_INSTALL_HINT = (
    "Offline OCR engine (RapidOCR) is not installed in this environment. "
    "Add `rapidocr` and `onnxruntime` to requirements.txt and redeploy, "
    "or set GEMINI_API_KEY / OPENAI_API_KEY in Streamlit secrets to use Vision extraction."
)

VISION_SYSTEM_PROMPT = """You are a conservative data extraction assistant for Beijing taxi receipts.
Your job is to extract structured fields from a single taxi receipt image and return ONLY valid JSON.

CRITICAL RULES:
1. Never guess or extrapolate unreadable, faded, blurry, cropped, or stamp-obscured digits. If uncertain, return null.
2. date: Printed trip/receipt date formatted strictly as "YYYY-MM-DD", or null if unreadable/uncertain.
3. time: Start time of the hire formatted strictly as 24-hour "HH:MM".
   - If the receipt shows a time range (e.g. "08:15-08:42" or "上车 08:15 下车 08:42"), return ONLY the start time ("08:15").
   - If only the drop-off/end time (下车) is visible and start time is missing/unreadable, return null.
4. total: The amount actually collected, labelled "实收金额" or "Total" (or "实收").
   - Pay special attention to distinguishing "金额"/"Fare" from "实收金额"/"Total". If they differ, ALWAYS use "实收金额"/"Total".
   - Return a plain JSON number (e.g., 36.5) with NO currency symbols or thousands separators. Do not convert currencies.
   - If "实收金额"/"Total" is unreadable, stamped over, or cropped off, return null — do NOT substitute "金额"/"Fare".
5. fare: Optional number for "金额"/"Fare" if readable (for audit comparison), otherwise null.
6. notes: Brief English note on image quality issues (e.g., "red stamp over date", "faded ink", "cropped"), or "".

Return strictly one JSON object with keys: "date", "time", "total", "fare", "notes"."""


@dataclass
class ExtractorConfig:
    """Configuration for receipt extraction backend."""

    mode: str = "offline_ocr"  # "offline_ocr", "openai_compatible", "gemini"
    api_key: str = ""
    base_url: str = "https://api.openai.com/v1"
    model: str = "gpt-4o-mini"
    timeout_seconds: int = 45
    rotation_degrees: int = 0

    @classmethod
    def from_env(cls) -> "ExtractorConfig":
        """Build sensible defaults from environment variables or Streamlit secrets if present."""
        gemini_key = os.getenv("GEMINI_API_KEY", "").strip()
        gemini_model = os.getenv("GEMINI_MODEL", "").strip()
        openai_key = os.getenv("OPENAI_API_KEY", "").strip()
        openai_url = os.getenv("OPENAI_BASE_URL", "").strip()
        openai_model = os.getenv("OPENAI_MODEL", "").strip()
        mode_raw = os.getenv("EXTRACTOR_MODE", "").strip().lower()

        try:
            import streamlit as st

            secrets = getattr(st, "secrets", None)
            if secrets is not None:
                gemini_key = gemini_key or str(secrets.get("GEMINI_API_KEY", "") or "").strip()
                gemini_model = gemini_model or str(secrets.get("GEMINI_MODEL", "") or "").strip()
                openai_key = openai_key or str(secrets.get("OPENAI_API_KEY", "") or "").strip()
                openai_url = openai_url or str(secrets.get("OPENAI_BASE_URL", "") or "").strip()
                openai_model = openai_model or str(secrets.get("OPENAI_MODEL", "") or "").strip()
                mode_raw = mode_raw or str(secrets.get("EXTRACTOR_MODE", "") or "").strip().lower()
        except Exception:
            pass

        mode_env = mode_raw if mode_raw in VALID_MODES else ""

        if mode_env == "gemini" or (not mode_env and gemini_key):
            return cls(
                mode="gemini",
                api_key=gemini_key,
                model=gemini_model or "gemini-2.5-flash",
            )
        if mode_env == "openai_compatible" or (not mode_env and openai_key):
            return cls(
                mode="openai_compatible",
                api_key=openai_key,
                base_url=openai_url or "https://api.openai.com/v1",
                model=openai_model or "gpt-4o-mini",
            )
        return cls(mode=mode_env or "offline_ocr")


def _extract_json_object(raw_text: str) -> dict[str, Any]:
    """Parse a JSON object from raw model output, stripping markdown code fences if present."""
    cleaned = raw_text.strip()
    fence_match = re.search(
        r"```(?:json)?\s*(\{.*?\})\s*```", cleaned, re.DOTALL | re.IGNORECASE
    )
    if fence_match:
        cleaned = fence_match.group(1)
    else:
        brace_match = re.search(r"\{.*\}", cleaned, re.DOTALL)
        if brace_match:
            cleaned = brace_match.group(0)
    data = json.loads(cleaned)
    if not isinstance(data, dict):
        raise ValueError("Model response JSON is not an object.")
    return data


def _build_vlm_result(
    payload: dict[str, Any],
    file_name: str,
    backend_name: str,
    raw_text: str,
) -> ExtractionResult:
    """Validate and normalize structured JSON returned by a Vision LLM."""
    date_val = normalize_date(payload.get("date")) or ""
    time_val = normalize_time(payload.get("time")) or ""
    total_val = normalize_amount(payload.get("total"))
    fare_val = normalize_amount(payload.get("fare"))
    notes = str(payload.get("notes") or "").strip()

    warnings: list[str] = []
    if not date_val:
        warnings.append("Date left blank (unreadable or uncertain).")
    if not time_val:
        warnings.append("Start Time left blank (unreadable or uncertain).")
    if total_val is None:
        if fare_val is not None:
            warnings.append(
                f"Detected Fare ({fare_val:.2f}) but 实收金额/Total was unreadable; left Total blank."
            )
        else:
            warnings.append("Total left blank (unreadable or uncertain).")
    elif fare_val is not None and abs(total_val - fare_val) > 1e-6:
        warnings.append(
            f"Collected Total ({total_val:.2f}) differs from Fare ({fare_val:.2f}); used Total."
        )

    if notes:
        warnings.append(f"Model note: {notes}")

    missing_any = (not date_val) or (not time_val) or (total_val is None)
    status = "needs_review" if missing_any else "ok"

    return ExtractionResult(
        file_name=file_name,
        date=date_val,
        time=time_val,
        total=total_val,
        fare=fare_val,
        status=status,
        warnings=warnings,
        raw_text=raw_text,
        backend=backend_name,
    )


def _extract_with_openai_compatible(
    jpeg_bytes: bytes,
    file_name: str,
    config: ExtractorConfig,
) -> ExtractionResult:
    """Call an OpenAI-compatible chat/completions Vision endpoint."""
    if not config.base_url.strip():
        raise ValueError("Base URL is required for OpenAI-compatible Vision mode.")

    base_url = config.base_url.rstrip("/")
    url = f"{base_url}/chat/completions"
    headers = {"Content-Type": "application/json"}
    if config.api_key:
        headers["Authorization"] = f"Bearer {config.api_key}"

    b64 = encode_bytes_to_base64(jpeg_bytes)
    body = {
        "model": config.model,
        "temperature": 0,
        "messages": [
            {"role": "system", "content": VISION_SYSTEM_PROMPT},
            {
                "role": "user",
                "content": [
                    {
                        "type": "text",
                        "text": f"Extract Date, Time, and Total from this receipt ({file_name}). Return JSON only.",
                    },
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:image/jpeg;base64,{b64}"},
                    },
                ],
            },
        ],
    }

    resp = requests.post(url, headers=headers, json=body, timeout=config.timeout_seconds)
    resp.raise_for_status()
    data = resp.json()
    choices = data.get("choices") or []
    if not choices:
        raise ValueError(f"Vision API returned no choices: {data}")
    content = (choices[0].get("message") or {}).get("content") or ""
    parsed = _extract_json_object(content)
    return _build_vlm_result(
        parsed,
        file_name=file_name,
        backend_name=f"vision:{config.model}",
        raw_text=content,
    )


def _extract_with_gemini(
    jpeg_bytes: bytes,
    file_name: str,
    config: ExtractorConfig,
) -> ExtractionResult:
    """Call the Google Gemini REST generateContent endpoint with inline image data."""
    if not config.api_key:
        raise ValueError("Gemini API key is required for Gemini mode.")

    model = config.model.strip() or "gemini-2.5-flash"
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    b64 = encode_bytes_to_base64(jpeg_bytes)
    body = {
        "systemInstruction": {"parts": [{"text": VISION_SYSTEM_PROMPT}]},
        "contents": [
            {
                "parts": [
                    {
                        "text": f"Extract Date, Time, and Total from this receipt ({file_name}). Return JSON only."
                    },
                    {"inlineData": {"mimeType": "image/jpeg", "data": b64}},
                ]
            }
        ],
        "generationConfig": {
            "temperature": 0,
            "responseMimeType": "application/json",
        },
    }

    resp = requests.post(
        url,
        headers={"Content-Type": "application/json", "x-goog-api-key": config.api_key},
        json=body,
        timeout=config.timeout_seconds,
    )
    resp.raise_for_status()
    data = resp.json()
    candidates = data.get("candidates") or []
    if not candidates:
        raise ValueError(f"Gemini returned no candidates: {data}")
    parts = (candidates[0].get("content") or {}).get("parts") or []
    content = "".join(part.get("text", "") for part in parts if isinstance(part, dict))
    parsed = _extract_json_object(content)
    return _build_vlm_result(
        parsed,
        file_name=file_name,
        backend_name=f"gemini:{model}",
        raw_text=content,
    )


_RAPID_OCR_INSTANCE: Any = None


def rapidocr_available() -> bool:
    """Return True when a supported RapidOCR package is importable in this environment."""
    return any(
        importlib.util.find_spec(name) is not None
        for name in ("rapidocr", "rapidocr_onnxruntime")
    )


def backend_label(config: ExtractorConfig) -> str:
    """Human-readable name of the active extraction backend for UI display."""
    if config.mode == "gemini":
        return f"Gemini Vision ({config.model})"
    if config.mode == "openai_compatible":
        return f"Vision API ({config.model})"
    if config.mode == "offline_ocr":
        return (
            "Offline OCR (RapidOCR)"
            if rapidocr_available()
            else "Offline OCR (RapidOCR) - not installed"
        )
    return config.mode


def _get_rapidocr() -> Any:
    """Lazily initialize RapidOCR so imports stay fast when unused."""
    global _RAPID_OCR_INSTANCE
    if _RAPID_OCR_INSTANCE is None:
        try:
            from rapidocr_onnxruntime import RapidOCR
        except ImportError:
            try:
                from rapidocr import RapidOCR
            except ImportError as exc:
                raise ImportError(OCR_INSTALL_HINT) from exc
        _RAPID_OCR_INSTANCE = RapidOCR()
    return _RAPID_OCR_INSTANCE


def _normalize_rapidocr_output(raw_output: Any) -> list[tuple[Any, str, float]]:
    """Normalize outputs from rapidocr_onnxruntime (tuple) and rapidocr v2/v3 (object)."""
    if raw_output is None:
        return []
    if isinstance(raw_output, tuple):
        return list(raw_output[0] or [])
    if hasattr(raw_output, "boxes") and hasattr(raw_output, "txts"):
        boxes = getattr(raw_output, "boxes", None)
        txts = getattr(raw_output, "txts", None)
        if boxes is None or txts is None:
            return []
        scores = getattr(raw_output, "scores", None)
        if scores is None:
            scores = [1.0] * len(txts)
        return [(box, text, float(score)) for box, text, score in zip(boxes, txts, scores)]
    if isinstance(raw_output, list):
        return raw_output
    return []


def _merge_variant_results(
    variant_results: list[tuple[str, ExtractionResult]],
    file_name: str,
) -> ExtractionResult:
    """
    Conservatively combine OCR extractions across original and enhanced image variants.

    If two variants agree or only one finds a clean reading, keep it.
    If two variants produce conflicting readings for the same field, leave it blank for review.
    """
    warnings: list[str] = []

    def _resolve_field(values: list[tuple[str, Any]], label: str, formatter: Any) -> Any:
        if not values:
            return None
        counts = Counter(val for _, val in values)
        ranked = counts.most_common()
        top_val, top_count = ranked[0]
        if len(ranked) == 1:
            return top_val
        second_count = ranked[1][1]
        if top_count > second_count and top_count >= 2:
            return top_val
        summary = ", ".join(f"{name}={formatter(val)}" for name, val in values)
        warnings.append(f"Conflicting {label} readings ({summary}); left blank.")
        return None

    date_val = (
        _resolve_field(
            [(name, res.date) for name, res in variant_results if res.date],
            "Date",
            str,
        )
        or ""
    )
    time_val = (
        _resolve_field(
            [(name, res.time) for name, res in variant_results if res.time],
            "Time",
            str,
        )
        or ""
    )
    total_val = _resolve_field(
        [(name, res.total) for name, res in variant_results if res.total is not None],
        "Total",
        lambda v: f"{v:.2f}",
    )

    fares = list(dict.fromkeys(res.fare for _, res in variant_results if res.fare is not None))
    fare_val = fares[0] if len(fares) == 1 else None

    if total_val is not None and not is_plausible_collected_total(total_val, fare_val):
        warnings.append(
            f"Read Total ({total_val:.2f}) but it is inconsistent with Fare ({fare_val:.2f}); left Total blank."
        )
        total_val = None

    if not date_val and not any("Conflicting Date" in w for w in warnings):
        warnings.append("Date could not be read reliably.")
    if not time_val and not any("Conflicting Time" in w for w in warnings):
        end_only_warn = next(
            (w for _, res in variant_results for w in res.warnings if "drop-off/end time" in w),
            None,
        )
        warnings.append(end_only_warn or "Start Time could not be read reliably.")
    if total_val is None and not any("Conflicting Total" in w for w in warnings):
        if fare_val is not None:
            warnings.append(
                f"Detected 金额/Fare ({fare_val:.2f}) but could not reliably read 实收金额/Total; left Total blank."
            )
        else:
            warnings.append("实收金额/Total could not be read reliably.")
    elif total_val is not None and fare_val is not None and abs(total_val - fare_val) > 1e-6:
        warnings.append(
            f"Collected Total ({total_val:.2f}) differs from Fare ({fare_val:.2f}); used Total."
        )

    raw_blocks = [f"[{name}]\n{res.raw_text}" for name, res in variant_results if res.raw_text]
    missing_any = (not date_val) or (not time_val) or (total_val is None)
    has_conflict = any("Conflicting" in w for w in warnings)
    status = "needs_review" if (missing_any or has_conflict) else "ok"

    return ExtractionResult(
        file_name=file_name,
        date=date_val,
        time=time_val,
        total=total_val,
        fare=fare_val,
        status=status,
        warnings=warnings,
        raw_text="\n\n".join(raw_blocks),
        backend="rapidocr",
    )


def _field_score(res: ExtractionResult) -> tuple[int, int]:
    """Score completeness of an ExtractionResult for orientation fallback selection."""
    extracted = int(bool(res.date)) + int(bool(res.time)) + int(res.total is not None)
    return (extracted, -len(res.warnings))


def _run_rapidocr_pass(
    image_bytes: bytes,
    file_name: str,
    rotation_degrees: int,
    include_extra_variants: bool = False,
) -> ExtractionResult:
    """Run local RapidOCR on original + stamp-suppressed + contrast-enhanced views for one orientation."""
    import numpy as np

    ocr_engine = _get_rapidocr()
    prepared = prepare_receipt_images(image_bytes, rotation_degrees=rotation_degrees)

    variants = list(prepared.ocr_variants)
    if include_extra_variants:
        variants += prepared.ocr_extra_variants

    variant_results: list[tuple[str, ExtractionResult]] = []
    for variant_name, pil_img in variants:
        arr = np.array(pil_img)
        items = _normalize_rapidocr_output(ocr_engine(arr))
        lines = group_ocr_boxes_into_lines(items, min_score=0.35)
        parsed = parse_ocr_lines(
            lines, file_name=file_name, backend=f"rapidocr:{variant_name}"
        )
        variant_results.append((variant_name, parsed))

    merged = _merge_variant_results(variant_results, file_name=file_name)
    merged.rotation_degrees = rotation_degrees
    return merged


def _extract_with_rapidocr(
    image_bytes: bytes,
    file_name: str,
    rotation_degrees: int = 0,
) -> ExtractionResult:
    """Run local RapidOCR, retrying with stronger variants/rotations when fields are missing."""
    best = _run_rapidocr_pass(
        image_bytes, file_name=file_name, rotation_degrees=rotation_degrees
    )

    if _field_score(best)[0] < 3:
        enhanced = _run_rapidocr_pass(
            image_bytes,
            file_name=file_name,
            rotation_degrees=rotation_degrees,
            include_extra_variants=True,
        )
        if _field_score(enhanced) > _field_score(best):
            best = enhanced

    if rotation_degrees != 0 or _field_score(best)[0] >= 2:
        return best

    for candidate_rot in (90, 270, 180):
        candidate = _run_rapidocr_pass(
            image_bytes,
            file_name=file_name,
            rotation_degrees=candidate_rot,
            include_extra_variants=True,
        )
        if _field_score(candidate) > _field_score(best):
            best = candidate
        if _field_score(best)[0] == 3:
            break
    return best


def extract_receipt(
    image_bytes: bytes,
    file_name: str,
    config: Optional[ExtractorConfig] = None,
) -> ExtractionResult:
    """
    Extract Date, Time, Total, and File Name from a single uploaded receipt image.

    Never raises for unreadable images or transient backend errors; instead returns a
    blank row with status='error' or 'needs_review' so no uploaded image is ever omitted.
    """
    cfg = config or ExtractorConfig.from_env()
    try:
        if cfg.mode == "offline_ocr":
            if not rapidocr_available():
                raise ImportError(OCR_INSTALL_HINT)
            return _extract_with_rapidocr(
                image_bytes,
                file_name=file_name,
                rotation_degrees=cfg.rotation_degrees,
            )

        prepared = prepare_receipt_images(
            image_bytes, rotation_degrees=cfg.rotation_degrees
        )
        if cfg.mode == "openai_compatible":
            return _extract_with_openai_compatible(
                prepared.jpeg_bytes_for_vlm,
                file_name=file_name,
                config=cfg,
            )
        if cfg.mode == "gemini":
            return _extract_with_gemini(
                prepared.jpeg_bytes_for_vlm,
                file_name=file_name,
                config=cfg,
            )

        return ExtractionResult(
            file_name=file_name,
            status="error",
            warnings=[f"Unsupported extraction mode: {cfg.mode}"],
            backend=cfg.mode,
        )
    except Exception as exc:
        return ExtractionResult(
            file_name=file_name,
            status="error",
            warnings=[
                f"Extraction failed ({type(exc).__name__}: {exc}). Please fill in manually or retry."
            ],
            backend=cfg.mode,
        )