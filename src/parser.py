"""Conservative field normalization and Beijing taxi receipt text parsing."""

from __future__ import annotations

import datetime as dt
import math
import re
from typing import Any, Iterable, Optional

from src.models import ExtractionResult

# Characters that indicate uncertainty or unreadable OCR output.
UNCERTAIN_MARKERS = ("?", "？", "*", "□", "■", "uncertain", "unreadable", "unknown", "n/a", "null", "none")

# Labels that denote waiting duration rather than trip start time.
WAIT_TIME_KEYWORDS = ("等候", "等待", "wait", "时长", "历时")

# Labels that denote drop-off / end time rather than pick-up / start time.
END_TIME_ONLY_KEYWORDS = ("下车", "结束", "到达", "end", "off")

# Labels that denote pick-up / start time (including common OCR character confusions of 上车).
START_TIME_KEYWORDS = ("上车", "上东", "上牛", "上军", "起始", "开始", "start", "from", "on")

# Labels that denote general trip time (often a range like 08:15-08:42).
TIME_LINE_KEYWORDS = ("时间", "time", "乘车时间")

# Labels that denote date (primary trip/receipt date vs secondary invoice print date).
PRIMARY_DATE_KEYWORDS = ("乘车日期", "用车日期", "打车日期", "日期", "trip date", "date")
SECONDARY_DATE_KEYWORDS = ("开票日期", "打印日期")
DATE_LINE_KEYWORDS = PRIMARY_DATE_KEYWORDS + SECONDARY_DATE_KEYWORDS

# Labels to exclude when scanning for dates (invoice codes, plate numbers, phone numbers).
DATE_EXCLUDE_KEYWORDS = ("代码", "号码", "车号", "电话", "tel", "no.", "发票号", "证号")
_DATE_EXCLUDE_SEGMENT_RE = re.compile(
    r"(?:发票代码|发票号码|税号|代码|号码|车号|电话|证号|tel|no\.)\s*[:：]?\s*[A-Za-z0-9·-]+",
    re.IGNORECASE,
)

# Collected amount labels (Total / 实收金额) - highest priority.
TOTAL_LABEL_PATTERNS = (
    re.compile(r"\btotal\s*fare\b", re.IGNORECASE),
    re.compile(r"总\s*车\s*费|總\s*車\s*費|车\s*费|車\s*費", re.IGNORECASE),
    re.compile(r"实\s*[收枚攻放]\s*[金全余]\s*[额领锁]", re.IGNORECASE),
    re.compile(r"[买实]\s*收\s*[金全]\s*[额领]", re.IGNORECASE),
    re.compile(r"实\s*付\s*金\s*额", re.IGNORECASE),
    re.compile(r"实\s*收\s*款", re.IGNORECASE),
    re.compile(r"实\s*付\s*款", re.IGNORECASE),
    re.compile(r"价\s*税\s*合\s*计", re.IGNORECASE),
    re.compile(r"合\s*计\s*金\s*额", re.IGNORECASE),
    re.compile(r"应\s*付\s*金\s*额", re.IGNORECASE),
    re.compile(r"总\s*金\s*额", re.IGNORECASE),
    re.compile(r"实\s*[收枚]\s*(?=[:：\d¥￥元RMB]|$)", re.IGNORECASE),
    re.compile(r"实\s*付", re.IGNORECASE),
    re.compile(r"合\s*计", re.IGNORECASE),
    re.compile(r"\btotal\b", re.IGNORECASE),
)

# Fare / base amount labels (金额 / Fare) - must be distinguished from Total.
FARE_LABEL_PATTERNS = (
    re.compile(r"计\s*价\s*金\s*额", re.IGNORECASE),
    re.compile(r"金\s*额", re.IGNORECASE),
    re.compile(r"\bfare\b", re.IGNORECASE),
)

# Amount patterns that must not be treated as collected Total.
NON_TOTAL_AMOUNT_KEYWORDS = (
    "单价",
    "里程",
    "公里",
    "燃油",
    "附加",
    "空驶",
    "等候",
    "找零",
    "折扣",
    "优惠",
    "卡扣",
    "卡原额",
    "卡余额",
    "余额",
    "补贴",
    "税额",
    "不含税",
    "price",
    "dist",
    "distance",
    "km",
    "paid min",
    "分钟",
    "分鐘",
    "min",
)

CURRENCY_AND_SPACE_RE = re.compile(r"[¥￥$元\s]|RMB|CNY", re.IGNORECASE)
THOUSANDS_COMMA_RE = re.compile(r"^\d{1,3}(,\d{3})+(\.\d+)?$")
PLAIN_NUMBER_RE = re.compile(r"^\d+(\.\d+)?$")


def _contains_uncertainty(text: str) -> bool:
    lowered = text.strip().lower()
    if not lowered:
        return True
    return any(marker in lowered for marker in UNCERTAIN_MARKERS)


def normalize_date(value: Any, *, allow_compact_yyyymmdd: bool = False) -> str:
    """
    Validate and normalize a date value to 'YYYY-MM-DD'.

    Returns '' if the input is blank, malformed, ambiguous, or not a valid calendar date.
    """
    if value is None:
        return ""
    if isinstance(value, dt.datetime):
        return value.date().strftime("%Y-%m-%d")
    if isinstance(value, dt.date):
        return value.strftime("%Y-%m-%d")

    text = str(value).strip()
    if not text or _contains_uncertainty(text):
        return ""

    # Standardize full-width digits/punctuation if present.
    text = text.translate(str.maketrans("０１２３４５６７８９／．－，＿", "0123456789/.-,_"))

    trailing_boundary = r"(?=(?:\s*(?:[01]?\d|2[0-3])\s*[:：;][0-5]\d)|\D|$)"

    # Match 4-digit year formats: YYYY-MM-DD, YYYY/MM/DD, YYYY.MM.DD, YYYY年M月D日
    m4 = re.search(
        rf"(?<!\d)(20\d{{2}}|19\d{{2}})\s*[-/.·_,年]\s*(0?[1-9]|1[0-2])\s*[-/.·_,月]\s*(0?[1-9]|[12]\d|3[01])\s*日?{trailing_boundary}",
        text,
    )
    if m4:
        year, month, day = int(m4.group(1)), int(m4.group(2)), int(m4.group(3))
    else:
        # Match space-separated 4-digit year date when punctuation faded out: YYYY MM DD
        m4_space = re.search(
            rf"(?<!\d)(20\d{{2}})\s+(0?[1-9]|1[0-2])\s+(0?[1-9]|[12]\d|3[01]){trailing_boundary}",
            text,
        )
        if m4_space:
            year, month, day = int(m4_space.group(1)), int(m4_space.group(2)), int(m4_space.group(3))
        else:
            # Match unambiguous 2-digit year format on Chinese receipts: YY-MM-DD, YY/MM/DD, YY.MM.DD
            m2 = re.search(
                rf"(?<!\d)(\d{{2}})\s*[-/.·年]\s*(0?[1-9]|1[0-2])\s*[-/.·月]\s*(0?[1-9]|[12]\d|3[01])\s*日?{trailing_boundary}",
                text,
            )
            if m2:
                yy = int(m2.group(1))
                # Reject clearly non-year prefixes; Beijing taxi receipts are 2000-2039.
                if yy > 39:
                    return ""
                year = 2000 + yy
                month, day = int(m2.group(2)), int(m2.group(3))
            else:
                # Match trailing-year formats used by Hong Kong receipts: DD/MM/YYYY.
                m_dmy = re.search(
                    r"(?<!\d)(\d{1,2})\s*[-/.]\s*(\d{1,2})\s*[-/.]\s*(20\d{2}|19\d{2})(?!\d)",
                    text,
                )
                if m_dmy:
                    first, second = int(m_dmy.group(1)), int(m_dmy.group(2))
                    year = int(m_dmy.group(3))
                    if first > 12 and second <= 12:
                        day, month = first, second
                    elif second > 12 and first <= 12:
                        month, day = first, second
                    else:
                        # Hong Kong receipts use DD/MM/YYYY; prefer day-first when ambiguous.
                        day, month = first, second
                elif allow_compact_yyyymmdd:
                    m8 = re.search(
                        rf"(?<!\d)(20[0-3]\d)(0[1-9]|1[0-2])(0[1-9]|[12]\d|3[01]){trailing_boundary}",
                        text,
                    )
                    if not m8:
                        return ""
                    year, month, day = int(m8.group(1)), int(m8.group(2)), int(m8.group(3))
                else:
                    return ""

    try:
        parsed = dt.date(year, month, day)
    except ValueError:
        return ""

    if parsed.year < 1995 or parsed.year > 2039:
        return ""
    return parsed.strftime("%Y-%m-%d")


def normalize_time(value: Any) -> str:
    """
    Validate and normalize a time or time-range value to 24-hour 'HH:MM' start time.

    If a time range is provided (e.g. '14:20-14:45' or '14:20~14:45'), only the start
    time is returned. Returns '' if unreadable or invalid.
    """
    if value is None:
        return ""
    if isinstance(value, dt.datetime):
        return value.strftime("%H:%M")
    if isinstance(value, dt.time):
        return value.strftime("%H:%M")

    text = str(value).strip()
    if not text or _contains_uncertainty(text):
        return ""

    text = text.translate(str.maketrans("０１２３４５６７８９：～—–－；", "0123456789:~---;"))
    # Strip a leading printed date (even without separating space, e.g. '2017-10-2118:02')
    text = re.sub(r"^\s*(?:20\d{2}|19\d{2}|\d{2})\s*[-/.·年]\s*\d{1,2}\s*[-/.·月]\s*\d{1,2}\s*日?\s*", " ", text)
    # Normalize semicolon OCR misread inside HH;MM
    text = re.sub(r"(?<!\d)([01]?\d|2[0-3])\s*;\s*([0-5]\d)(?!\d)", r"\1:\2", text)

    # Reject ambiguous 12-hour strings lacking explicit 24h clarity unless no AM/PM conflict.
    if re.search(r"\b(am|pm)\b", text, re.IGNORECASE):
        return ""

    # Prefer explicit time range first so we clearly extract the start time.
    range_match = re.search(
        r"(?<!\d)([01]?\d|2[0-3])\s*:\s*([0-5]\d)(?:\s*:\s*[0-5]\d)?\s*[-~至到/]\s*(?:[01]?\d|2[0-3])\s*:\s*[0-5]\d",
        text,
    )
    if range_match:
        hour = int(range_match.group(1))
        minute = int(range_match.group(2))
        return f"{hour:02d}:{minute:02d}"

    # Otherwise match a single valid HH:MM (with optional :SS).
    single_matches = re.findall(
        r"(?<!\d)([01]?\d|2[0-3])\s*:\s*([0-5]\d)(?:\s*:\s*[0-5]\d)?(?!\d)",
        text,
    )
    if len(single_matches) == 1:
        hour = int(single_matches[0][0])
        minute = int(single_matches[0][1])
        return f"{hour:02d}:{minute:02d}"

    # If multiple disconnected times appear on one line without a range separator, do not guess.
    if len(single_matches) > 1:
        # Exception: if start-time keyword appears directly before the first time.
        start_match = re.search(
            r"(?:上车|开始|起|start|from)\s*[:：]?\s*([01]?\d|2[0-3])\s*:\s*([0-5]\d)",
            text,
            re.IGNORECASE,
        )
        if start_match:
            return f"{int(start_match.group(1)):02d}:{int(start_match.group(2)):02d}"
        return ""

    return ""


def is_plausible_collected_total(total: Optional[float], fare: Optional[float]) -> bool:
    """Check that a collected Total is close to the printed Fare.

    Beijing taxi meters round the fare to the nearest yuan and add small
    surcharges, so a genuine 实收金额 stays within a couple of yuan of 金额.
    A number far away (e.g. a distance or card balance misread) is rejected.
    """
    if total is None or fare is None:
        return True
    return abs(total - fare) <= max(2.0, abs(fare) * 0.05)


def normalize_amount(value: Any) -> Optional[float]:
    """
    Validate and normalize a monetary total to a plain float without currency symbols.

    Returns None when blank, unreadable, negative, non-finite, or ambiguous.
    """
    if value is None:
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        num = float(value)
        if not math.isfinite(num) or num < 0:
            return None
        return round(num, 2)

    text = str(value).strip()
    if not text or _contains_uncertainty(text):
        return None

    text = text.translate(str.maketrans("０１２３４５６７８９．，", "0123456789.,"))
    cleaned = CURRENCY_AND_SPACE_RE.sub("", text).strip()
    if not cleaned:
        return None

    if THOUSANDS_COMMA_RE.match(cleaned):
        cleaned = cleaned.replace(",", "")
    elif "," in cleaned:
        # Reject ambiguous comma usage like "12,5" or "12,34"
        return None

    if not PLAIN_NUMBER_RE.match(cleaned):
        return None

    try:
        num = float(cleaned)
    except ValueError:
        return None

    if not math.isfinite(num) or num < 0:
        return None
    return round(num, 2)


def _extract_amounts_from_text(text: str) -> list[float]:
    """Extract clean monetary numbers from a single line of receipt text."""
    normalized = text.translate(str.maketrans("０１２３４５６７８９．，", "0123456789.,"))
    normalized = re.sub(r"(\d)\s*\.\s*(\d{1,2})", r"\1.\2", normalized)
    candidates = re.findall(r"(?:[¥￥]|RMB|CNY)?\s*(\d{1,3}(?:,\d{3})*(?:\.\d{1,2})?|\d+(?:\.\d{1,2})?)\s*元?", normalized, re.IGNORECASE)
    results: list[float] = []
    for raw in candidates:
        val = normalize_amount(raw)
        if val is not None:
            results.append(val)
    return results


def _has_any_keyword(text: str, keywords: tuple[str, ...]) -> bool:
    lowered = text.lower()
    for kw in keywords:
        if kw.isascii():
            # Require word boundary at start so e.g. 'on' does not match 'station' or 'phone'.
            if re.search(rf"(?<![a-z]){re.escape(kw)}(?![a-z])", lowered):
                return True
        elif kw in lowered:
            return True
    return False


def _match_any_pattern(text: str, patterns: tuple[re.Pattern[str], ...]) -> Optional[re.Match[str]]:
    for pattern in patterns:
        m = pattern.search(text)
        if m:
            return m
    return None


def _slice_until_next_label(text: str) -> str:
    """Stop reading after a Total label if another unrelated field label appears on the same line."""
    stop_patterns = FARE_LABEL_PATTERNS + tuple(
        re.compile(re.escape(kw), re.IGNORECASE) for kw in NON_TOTAL_AMOUNT_KEYWORDS
    )
    earliest = len(text)
    for pattern in stop_patterns:
        m = pattern.search(text)
        if m and m.start() < earliest:
            earliest = m.start()
    return text[:earliest]


def group_ocr_boxes_into_lines(
    items: Iterable[tuple[Any, str, float]],
    min_score: float = 0.45,
) -> list[str]:
    """
    Cluster OCR detections [(polygon, text, confidence), ...] into visual lines top-to-bottom.

    Filtering low-confidence detections prevents noisy stamp fragments from corrupting fields.
    """
    entries: list[tuple[float, float, float, str]] = []
    for item in items:
        if len(item) < 2:
            continue
        box = item[0]
        text = str(item[1]).strip()
        score = float(item[2]) if len(item) >= 3 and item[2] is not None else 1.0
        if not text or score < min_score:
            continue
        try:
            ys = [float(pt[1]) for pt in box]
            xs = [float(pt[0]) for pt in box]
            y_center = sum(ys) / len(ys)
            x_left = min(xs)
            height = max(1.0, max(ys) - min(ys))
        except (TypeError, ValueError, ZeroDivisionError):
            entries.append((float(len(entries)), 0.0, 10.0, text))
            continue
        entries.append((y_center, x_left, height, text))

    if not entries:
        return []

    entries.sort(key=lambda e: (e[0], e[1]))
    lines: list[list[tuple[float, float, float, str]]] = []
    for entry in entries:
        y_center, _, height, _ = entry
        if not lines:
            lines.append([entry])
            continue
        prev_group = lines[-1]
        avg_y = sum(e[0] for e in prev_group) / len(prev_group)
        avg_h = sum(e[2] for e in prev_group) / len(prev_group)
        tolerance = max(8.0, min(height, avg_h) * 0.6)
        if abs(y_center - avg_y) <= tolerance:
            prev_group.append(entry)
        else:
            lines.append([entry])

    return [" ".join(e[3] for e in sorted(group, key=lambda e: e[1])) for group in lines]


def parse_ocr_lines(
    lines: Iterable[str],
    file_name: str,
    backend: str = "rapidocr",
) -> ExtractionResult:
    """
    Conservatively parse Beijing taxi receipt fields from OCR text lines.

    Rules enforced:
    - Date -> YYYY-MM-DD (or '' if unreadable/ambiguous)
    - Time -> HH:MM 24h start time (or '' if unreadable/only end time visible)
    - Total -> 实收金额 / Total (never silently replaced by 金额 / Fare)
    """
    clean_lines = [line.strip() for line in lines if line and line.strip()]
    raw_text = "\n".join(clean_lines)
    warnings: list[str] = []

    if not clean_lines:
        return ExtractionResult(
            file_name=file_name,
            status="needs_review",
            warnings=["No readable text detected by OCR."],
            raw_text="",
            backend=backend,
        )

    # --- 1. Extract Date ---
    primary_labeled_dates: list[str] = []
    secondary_labeled_dates: list[str] = []
    unlabeled_dates: list[str] = []

    for idx, line in enumerate(clean_lines):
        has_primary_date_kw = _has_any_keyword(line, PRIMARY_DATE_KEYWORDS)
        has_secondary_date_kw = _has_any_keyword(line, SECONDARY_DATE_KEYWORDS)
        has_any_date_kw = has_primary_date_kw or has_secondary_date_kw

        candidate_line = line
        if _has_any_keyword(line, DATE_EXCLUDE_KEYWORDS):
            # Strip excluded tokens/codes (e.g. plate/phone on the same row) without discarding a valid date.
            candidate_line = _DATE_EXCLUDE_SEGMENT_RE.sub(" ", line)

        parsed_date = normalize_date(candidate_line, allow_compact_yyyymmdd=has_any_date_kw)
        if not parsed_date and has_any_date_kw and idx + 1 < len(clean_lines):
            next_line = clean_lines[idx + 1]
            if not _has_any_keyword(next_line, DATE_EXCLUDE_KEYWORDS):
                parsed_date = normalize_date(next_line, allow_compact_yyyymmdd=True)

        if not parsed_date:
            continue

        if has_primary_date_kw:
            primary_labeled_dates.append(parsed_date)
        elif has_secondary_date_kw:
            secondary_labeled_dates.append(parsed_date)
        else:
            unlabeled_dates.append(parsed_date)

    unique_primary_dates = list(dict.fromkeys(primary_labeled_dates))
    unique_secondary_dates = list(dict.fromkeys(secondary_labeled_dates))
    unique_unlabeled_dates = list(dict.fromkeys(unlabeled_dates))

    date_value = ""
    if len(unique_primary_dates) == 1:
        date_value = unique_primary_dates[0]
    elif len(unique_primary_dates) > 1:
        warnings.append(f"Conflicting trip dates found ({', '.join(unique_primary_dates)}); left Date blank.")
    elif len(unique_secondary_dates) == 1 and not unique_unlabeled_dates:
        date_value = unique_secondary_dates[0]
    elif len(unique_unlabeled_dates) == 1:
        date_value = unique_unlabeled_dates[0]
    elif len(unique_unlabeled_dates) > 1:
        warnings.append(f"Multiple candidate dates found ({', '.join(unique_unlabeled_dates)}); left Date blank.")
    elif len(unique_secondary_dates) == 1:
        date_value = unique_secondary_dates[0]
    else:
        warnings.append("Date could not be read reliably.")

    # --- 2. Extract Start Time ---
    start_times: list[str] = []
    range_times: list[str] = []
    labeled_times: list[str] = []
    unlabeled_times: list[tuple[int, str]] = []
    end_time_line_indices: list[int] = []
    saw_end_time_only = False

    for idx, line in enumerate(clean_lines):
        if _has_any_keyword(line, WAIT_TIME_KEYWORDS):
            continue

        has_start_kw = _has_any_keyword(line, START_TIME_KEYWORDS)
        has_end_kw = _has_any_keyword(line, END_TIME_ONLY_KEYWORDS)
        has_time_kw = _has_any_keyword(line, TIME_LINE_KEYWORDS)

        # Check explicit time range on any non-waiting line.
        normalized_line = line.translate(str.maketrans("０１２３４５６７８９：～—–－；", "0123456789:~---;"))
        has_range_syntax = bool(
            re.search(
                r"(?<!\d)(?:[01]?\d|2[0-3])\s*[:;]\s*[0-5]\d(?:\s*:\s*[0-5]\d)?\s*[-~至到/]\s*(?:[01]?\d|2[0-3])\s*[:;]\s*[0-5]\d",
                normalized_line,
            )
        )

        if has_start_kw:
            t = normalize_time(line)
            if not t and idx + 1 < len(clean_lines):
                next_line = clean_lines[idx + 1]
                if not _has_any_keyword(next_line, END_TIME_ONLY_KEYWORDS + WAIT_TIME_KEYWORDS):
                    t = normalize_time(next_line)
            if t:
                start_times.append(t)
            continue

        if has_end_kw and not has_start_kw and not has_range_syntax:
            if normalize_time(line):
                saw_end_time_only = True
                end_time_line_indices.append(idx)
            continue

        if has_range_syntax:
            t = normalize_time(line)
            if t:
                range_times.append(t)
            continue

        if has_time_kw:
            t = normalize_time(line)
            if not t and idx + 1 < len(clean_lines):
                next_line = clean_lines[idx + 1]
                if not _has_any_keyword(next_line, END_TIME_ONLY_KEYWORDS + WAIT_TIME_KEYWORDS):
                    t = normalize_time(next_line)
            if t:
                labeled_times.append(t)
            continue

        # Fallback: capture standalone/date-paired HH:MM (e.g. when 上车/时间 label is faded/stamped).
        t = normalize_time(line)
        if t:
            unlabeled_times.append((idx, t))

    time_value = ""
    if len(dict.fromkeys(start_times)) == 1:
        time_value = start_times[0]
    elif len(dict.fromkeys(range_times)) == 1:
        time_value = range_times[0]
    elif len(dict.fromkeys(labeled_times)) == 1 and not saw_end_time_only:
        time_value = labeled_times[0]
    elif unlabeled_times:
        unique_unlabeled = list(dict.fromkeys(t for _, t in unlabeled_times))
        if saw_end_time_only and end_time_line_indices:
            first_end_idx = min(end_time_line_indices)
            pre_end = list(dict.fromkeys(t for line_idx, t in unlabeled_times if line_idx < first_end_idx))
            if len(pre_end) == 1:
                time_value = pre_end[0]
        elif not saw_end_time_only and len(unique_unlabeled) == 1:
            time_value = unique_unlabeled[0]
        elif not saw_end_time_only and len(unique_unlabeled) == 2:
            # Two sequential unlabeled times (typically 上车 above 下车 when labels are obscured).
            t1_h, t1_m = map(int, unique_unlabeled[0].split(":"))
            t2_h, t2_m = map(int, unique_unlabeled[1].split(":"))
            diff_mins = (t2_h * 60 + t2_m) - (t1_h * 60 + t1_m)
            if 0 < diff_mins <= 360:
                time_value = unique_unlabeled[0]

    if not time_value:
        if saw_end_time_only and not start_times and not range_times:
            warnings.append("Only drop-off/end time was readable; start time left blank.")
        elif len(dict.fromkeys(start_times + range_times + labeled_times)) > 1:
            warnings.append("Multiple conflicting times found; left Time blank.")
        else:
            warnings.append("Start time could not be read reliably.")

    # --- 3. Extract Total (实收金额 / Total) vs Fare (金额 / Fare) ---
    total_candidates: list[float] = []
    fare_candidates: list[float] = []
    saw_zero_total = False

    def _is_pure_amount_line(text: str) -> bool:
        stripped = text.translate(str.maketrans("０１２３４５６７８９．，", "0123456789.,"))
        stripped = CURRENCY_AND_SPACE_RE.sub("", stripped).strip()
        return bool(re.fullmatch(r"\d{1,3}(?:,\d{3})*(?:\.\d{1,2})?|\d+(?:\.\d{1,2})?", stripped))

    for idx, line in enumerate(clean_lines):
        total_match = _match_any_pattern(line, TOTAL_LABEL_PATTERNS)
        if total_match:
            after_label = _slice_until_next_label(line[total_match.end() :])
            vals = _extract_amounts_from_text(after_label)
            if not vals or all(v <= 0 for v in vals):
                # Sometimes the label and its number wrap across adjacent OCR lines.
                if idx + 1 < len(clean_lines):
                    next_line = clean_lines[idx + 1]
                    if (
                        not _match_any_pattern(next_line, FARE_LABEL_PATTERNS)
                        and not _has_any_keyword(next_line, NON_TOTAL_AMOUNT_KEYWORDS + WAIT_TIME_KEYWORDS)
                        and not _match_any_pattern(next_line, TOTAL_LABEL_PATTERNS)
                    ):
                        next_vals = _extract_amounts_from_text(next_line)
                        if any(v > 0 for v in next_vals):
                            vals = next_vals
                if (not vals or all(v <= 0 for v in vals)) and idx - 1 >= 0 and _is_pure_amount_line(clean_lines[idx - 1]):
                    prev_vals = _extract_amounts_from_text(clean_lines[idx - 1])
                    if any(v > 0 for v in prev_vals):
                        vals = prev_vals
                if (not vals or all(v <= 0 for v in vals)) and total_match.start() > 0:
                    # OCR often merges the right-aligned value column onto the label row,
                    # leaving the amount *before* 实收金额/Total.
                    prefix = line[: total_match.start()]
                    if (
                        not _match_any_pattern(prefix, FARE_LABEL_PATTERNS)
                        and not _has_any_keyword(prefix, NON_TOTAL_AMOUNT_KEYWORDS)
                    ):
                        prefix_vals = _extract_amounts_from_text(prefix)
                        if len(prefix_vals) == 1 and prefix_vals[0] > 0:
                            vals = prefix_vals

            positive_vals = [v for v in vals if v > 0]
            if len(positive_vals) == 1:
                total_candidates.append(positive_vals[0])
            elif len(positive_vals) > 1:
                warnings.append("Multiple numbers near Total/实收金额; skipped ambiguous Total.")
            elif vals:
                saw_zero_total = True
            continue

        if _has_any_keyword(line, NON_TOTAL_AMOUNT_KEYWORDS):
            continue

        fare_match = _match_any_pattern(line, FARE_LABEL_PATTERNS)
        if fare_match:
            after_label = line[fare_match.end() :]
            vals = _extract_amounts_from_text(after_label)
            if len(vals) == 1 and vals[0] > 0:
                fare_candidates.append(vals[0])

    total_value: Optional[float] = None
    fare_value: Optional[float] = fare_candidates[0] if len(dict.fromkeys(fare_candidates)) == 1 else None

    unique_totals = list(dict.fromkeys(total_candidates))
    if len(unique_totals) == 1:
        total_value = unique_totals[0]
    elif len(unique_totals) > 1:
        warnings.append(f"Conflicting Total/实收金额 values found ({unique_totals}); left Total blank.")
    else:
        if saw_zero_total and fare_value is not None:
            warnings.append(
                f"Read 0.00 near Total while Fare is {fare_value:.2f}; left Total blank for review."
            )
        elif saw_zero_total:
            warnings.append("Read 0.00 near Total (likely surcharge/change/occluded field); left Total blank.")
        elif fare_value is not None:
            warnings.append(
                f"Detected 金额/Fare ({fare_value:.2f}) but could not reliably read 实收金额/Total; left Total blank."
            )
        else:
            warnings.append("实收金额/Total could not be read reliably.")

    if total_value is not None and fare_value is not None and abs(total_value - fare_value) > 1e-6:
        warnings.append(f"Collected Total ({total_value:.2f}) differs from Fare ({fare_value:.2f}); used Total.")

    if total_value is not None and not is_plausible_collected_total(total_value, fare_value):
        warnings.append(
            f"Read {total_value:.2f} near Total but it is inconsistent with Fare ({fare_value:.2f}); left Total blank."
        )
        total_value = None

    status = "ok" if (date_value and time_value and total_value is not None and not warnings) else "needs_review"
    if date_value and time_value and total_value is not None and len(warnings) == 1 and "differs from Fare" in warnings[0]:
        # Informational note when Fare vs Total distinction succeeded cleanly.
        status = "ok"

    return ExtractionResult(
        file_name=file_name,
        date=date_value,
        time=time_value,
        total=total_value,
        fare=fare_value,
        status=status,
        warnings=warnings,
        raw_text=raw_text,
        backend=backend,
    )
