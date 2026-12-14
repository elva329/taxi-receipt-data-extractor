# Assignment Report Notes Template

Use this checklist when completing your assignment report after testing on the provided receipt pack.

## 1. App Design
- **Architecture**: Modular Python package (`src/preprocessing.py`, `src/parser.py`, `src/extractor.py`, `src/excel_export.py`, `src/models.py`) behind a 4-step Streamlit UI (`app.py`).
- **Domain-Specific Preprocessing**: EXIF auto-orientation, manual 90° rotation, red-channel extraction to suppress red tax/company stamps, and local autocontrast/sharpening for faded thermal print.
- **Conservative Parsing & Validation**:
  - Strict calendar validation (`YYYY-MM-DD`) and 24-hour start-time extraction (`HH:MM`, ignoring waiting duration and end-time-only receipts).
  - Explicit separation of `金额`/`Fare` from `实收金额`/`Total`; never silently substitutes `Fare` when `Total` is unreadable.
  - Multi-variant OCR consensus leaves conflicting readings blank for human review.
- **Strict Excel Export**: Uses `openpyxl` directly to guarantee exact column order (`Date`, `Time`, `Total`, `File Name`), plain numeric `Total` (`0.00`, no currency symbol or thousands separator), and true empty cells (`None`) for blanks.

## 2. Receipt Types Checked Carefully (Fill In After Testing Receipt Pack)
| Receipt File | Condition (Faded / Stamped / Cropped / Time Range / Fare vs Total) | Extracted Result | Manual Correction Needed? | Notes |
| --- | --- | --- | --- | --- |
| _example.jpg_ | _Red stamp over 实收金额; Fare=35.00, Total=36.00_ | _Date/Time OK, Total=36.00_ | _No_ | _Verified against image_ |

## 3. Extraction Errors Found During Review
- Document any misread digits, missed dates/times, or blanked fields observed on the provided receipt pack and whether Vision API vs Offline OCR differed.

## 4. Proposed Workflow Improvements
- Batch auto-deskew / perspective rectification for angled phone photos.
- Confidence-colored cell highlighting in the review table and keyboard-driven Next/Prev navigation for large packs.
- Automated benchmark evaluation script comparing extracted `.xlsx` against a ground-truth CSV/XLSX for regression testing.
