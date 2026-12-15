# Beijing Taxi Receipt Data Extractor

A Streamlit web app that extracts structured trip expense fields (`Date`, `Time`, `Total`, `File Name`) from uploaded taxi receipt images, lets you review and edit every row before export, and exports a clean `.xlsx` file.

## Features & Rules Enforced

- **Multi-image batch upload** preserving each file's exact original `File Name` (including extension).
- **1-to-1 row guarantee**: Every uploaded image produces exactly one row in the exact column order:
  1. `Date` (`YYYY-MM-DD`)
  2. `Time` (`HH:MM` 24-hour **start time**; if a time range is shown, only the start time is used)
  3. `Total` (`实收金额` / `Total` actually collected, separated from `金额` / `Fare`; numeric without currency symbols or thousands separators)
  4. `File Name` (original uploaded filename, unchanged)
- **Conservative handling**: Faded, stamped, or cropped fields that cannot be read reliably are left blank (`None`) rather than guessed.
- **Receipt formats**: Beijing taxi invoices (including OCR labels split across adjacent rows) and Hong Kong urban-taxi receipts (`START DD/MM/YYYY HH:MM`, `TOTAL FARE HK$…`). Distance and waiting-time numbers are never mistaken for the fare.
- **Two extraction modes**:
  - **Vision API** (Google Gemini or any OpenAI-compatible Vision endpoint including local Ollama) — recommended for stamped/faded thermal receipts.
  - **Offline OCR (RapidOCR)** — runs locally without API keys. A fast pass uses three views (original, red-stamp suppressed, contrast-enhanced); if fields are still missing, two local-contrast (CLAHE) views are added to recover faint thermal print.
- **Editable review table**: Blank or incorrect cells can be corrected in the app, and the Excel download always reflects the edited values.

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
# export OPENAI_API_KEY="your-key-here"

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

## Deploying to Streamlit Community Cloud

- `requirements.txt` **must include the OCR engine**. Streamlit Cloud only installs that file, so
  `rapidocr` and `onnxruntime` are listed there; without them the deployed app cannot extract
  receipts in the default offline mode.
- No API key is required for the default **Offline OCR** mode.
- To use Vision extraction instead, add secrets in the Streamlit Cloud app settings
  (*Settings → Secrets*):

  ```toml
  GEMINI_API_KEY = "your-gemini-key"
  # or
  OPENAI_API_KEY = "your-openai-key"
  OPENAI_MODEL = "gpt-4o-mini"
  ```

- Reboot the app after changing `requirements.txt` or secrets.

## How to Use (4 Steps)

1. **Upload Receipt Images**: Drag and drop one or more receipt images (`.png`, `.jpg`, `.jpeg`, `.jfif`, `.webp`, `.bmp`, `.tif`, `.tiff`, `.gif`). The picker no longer filters by extension, so every selected file is uploaded and screened by the app. Files that are not supported images are listed as **skipped** (with their names) instead of disappearing silently; use the **×** on a file chip to remove any file before extracting.
2. **Extract Data**: Upload one or more receipt images and click **Extract Receipts**. Offline OCR is used by default; Vision API is used automatically when an API key is configured in the environment or Streamlit secrets.
3. **Review & Correct**: Blank or incorrect cells can be edited directly in the results table. The download always uses the edited values, so stamp-obscured totals can be completed manually.
4. **Download Excel**: Click **Download Excel (.xlsx)** to save `taxi_receipts_extracted.xlsx` with numeric `Total` values and true blank cells for missing fields.

## Upload Limits

Default limits are **100 MB per file** and **200 MB per upload** (all selected files combined). Both are enforced by the app, which shows the current usage, the largest files, and an estimate of how many files to remove. **Extract Receipts** stays disabled until the selection is back under the limit.

Override the defaults with environment variables (integer megabytes):

```bash
export FARESHEET_MAX_FILE_MB=100     # per-file limit
export FARESHEET_MAX_UPLOAD_MB=200   # combined limit for one upload
```

If you raise `FARESHEET_MAX_FILE_MB` above Streamlit's own `server.maxUploadSize` (200 MB by default), also raise that setting in `.streamlit/config.toml`; otherwise the browser rejects the file before the app can show its message:

```toml
[server]
maxUploadSize = 300
```

## Running Unit Tests

```bash
python -m unittest discover -s tests -t . -v
```
