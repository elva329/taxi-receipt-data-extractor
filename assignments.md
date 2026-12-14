## Project requirements: Taxi Receipt Extraction App

Build a Streamlit web app that extracts data from uploaded Beijing taxi receipt images and exports an Excel file.

### Input
- Allow users to upload **one or more** receipt images in a single run.
- Preserve each uploaded image’s original filename, including its extension.

### Extract for every image
Create exactly one output row per uploaded image, with these columns in this exact order:

1. `Date`
2. `Time`
3. `Total`
4. `File Name`

Apply these rules:

- **Date:** Date printed on the receipt, formatted `YYYY-MM-DD`.
- **Time:** Start time of the hire, formatted `HH:MM` in 24-hour time. If the receipt shows a time range, use only its start time.
- **Total:** Amount actually collected, labelled `实收金额` or `Total`. If it differs from `金额`/Fare, use the collected amount. Output a number without currency symbols or thousands separators. Do not convert currencies.
- **File Name:** The original uploaded filename, unchanged.
- If any value is unreadable or uncertain, leave that field blank—do not guess.
- Do not omit uploaded images or add rows for images that were not submitted.

### Review and export
- Display the extracted rows in the app so users can review and correct them before downloading.
- Export an `.xlsx` file with the exact four headers and one row per uploaded image.
- Provide a download button for the Excel file.
- Ensure `Total` is numeric when readable; blank values should remain blank.

### Quality and deliverables
- Handle faded, stamped, or cropped receipts conservatively.
- Pay special attention to distinguishing Fare from the amount actually collected.
- Include clear upload, extraction, review, and download steps so a classmate can use the app without reading the code.
- Test the app on the provided receipt pack and compare the exported rows with the original images.
- For the assignment report, document the app design, any extraction errors found during review, receipt types checked carefully, and proposed workflow improvements.