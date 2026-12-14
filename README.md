# Beijing Taxi Receipt Data Extractor

A Streamlit web app that extracts structured trip expense fields (`Date`, `Time`, `Total`, `File Name`) from uploaded Beijing taxi receipt images, lets you review and edit every row side-by-side against the receipt image, and exports a clean `.xlsx` file.

## Features & Rules Enforced

- **Multi-image batch upload** preserving each file's exact original `File Name` (including extension).
- **1-to-1 row guarantee**: Every uploaded image produces exactly one row in the exact column order:
  1. `Date` (`YYYY-MM-DD`)
  2. `Time` (`HH:MM` 24-hour **start time**; if a time range is shown, only the start time is used)
  3. `Total` (`实收金额` / `Total` actually collected, separated from `金额` / `Fare`; numeric without currency symbols or thousands separators)
  4. `File Name` (original uploaded filename, unchanged)
- **Conservative handling**: Faded, stamped, or cropped fields that cannot be read reliably are left blank (`None`) rather than guessed.
- **Two extraction modes**:
  - **Vision API** (Google Gemini or any OpenAI-compatible Vision endpoint including local Ollama) — recommended for stamped/faded thermal receipts.
  - **Offline OCR (RapidOCR)** — runs locally without API keys using three views per receipt: original, red-stamp suppressed (red-channel extraction), and contrast-enhanced.
- **Side-by-side Review Inspector**: View original or stamp-suppressed images, rotate sideways photos 90° CW and re-extract a single receipt, inspect `Fare` vs `Total` warnings, and edit values before exporting.

## Setup & Run

Requires **Python 3.10+** (verified on Python 3.10 – 3.13).

### macOS / Linux (`zsh` / `bash`)

```bash
# 1. Create and activate a virtual environment (Python 3.10+)
python3 -m venv .venv
source .venv/bin/activate

# 2. Upgrade pip (optional) and install dependencies
python -m pip install --upgrade pip
pip install -r requirements.txt

# 3. (Optional) Set an API key for Vision LLM mode
# export GEMINI_API_KEY="your-key-here"
# or for OpenAI-compatible:
export OPENAI_API_KEY="f4a9cfea16ce480aaa9253aff69662f8"

# 4. Launch the Streamlit app
streamlit run app.py
```

### Windows (`PowerShell`)

```powershell
# 1. Create and activate a virtual environment (Python 3.10+)
py -3 -m venv .venv
.\.venv\Scripts\Activate.ps1

# 2. Upgrade pip (optional) and install dependencies
python -m pip install --upgrade pip
pip install -r requirements.txt

# 3. (Optional) Set an API key for Vision LLM mode
$env:GEMINI_API_KEY="your-key-here"
# or for OpenAI-compatible:
# $env:OPENAI_API_KEY="your-key-here"

# 4. Launch the Streamlit app
streamlit run app.py
```

## How to Use (4 Steps)

1. **Upload Receipt Images**: Drag and drop one or more receipt images (`.png`, `.jpg`, `.jpeg`, `.webp`, `.bmp`, `.tif`, `.tiff`).
2. **Extract Data**: Choose an extraction engine in the sidebar (Offline OCR or Vision API) and click **Run Extraction**.
3. **Review & Correct**: Check any highlighted warnings in the Receipt Inspector, compare against the original/red-stamp-suppressed image, rotate & re-extract if sideways, and edit cells directly in the table.
4. **Download Excel**: Click **Download Excel (.xlsx)** to save `taxi_receipts_extracted.xlsx` with numeric `Total` values and true blank cells for missing fields.

## Running Unit Tests

```bash
python -m unittest discover -s tests -t . -v
```
