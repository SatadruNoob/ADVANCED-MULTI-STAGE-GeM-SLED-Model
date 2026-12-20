# ADVANCED MULTI STAGE **GeM-SLED** (**G**eM **S**crape, **L**oad, **E**xtract, **D**ecide) Model

An extensible GeM tender-processing application that turns portal listings and tender documents into structured, searchable decision data.

## What GeM-SLED does

GeM-SLED is organized as a multi-stage workflow:

1. **Scrape** — collect GeM bid and tender listings with Playwright-based browser automation.
2. **Load** — persist raw results and run state for repeatable, resumable processing.
3. **Extract** — read tender documents, normalize fields, and assemble bid/tender cards.
4. **Decide** — apply keyword, brand, and PQ/TQ eligibility gates to identify relevant opportunities.

The repository also contains a Streamlit dashboard, focused search utilities, document readers, tender download helpers, and regression tests for the decision gates.

## Main capabilities

- Battery-tender discovery and exact/keyword search workflows
- Playwright-powered GeM listing and document collection
- Tender-document extraction and structured tender cards
- Keyword, brand, and PQ/TQ qualification gates
- Resumable deep-dive and pipeline runners
- Streamlit dashboard and bid analysis helpers
- CSV/Excel-oriented processing through the local runtime data directory

## Repository layout

| Path | Purpose |
| --- | --- |
| `app.py` | Streamlit application entry point |
| `backend_pipeline.py` | Core pipeline orchestration |
| `gem_all_bids_playwright_csv.py` | GeM listing collection |
| `gem_download_tender.py` / `gem_doc_reader.py` | Tender download and document extraction |
| `gem_keyword_gate.py` / `gem_brand_gate.py` | Decision-stage filters |
| `gem_deep_dive_runner.py` | Multi-stage deep-dive execution |
| `gem_tender_card.py` | Structured tender-card generation |
| `test_*.py` | Gate and workflow tests |
| `requirements.txt` | Python dependencies |

The `back up version*` folders preserve earlier working versions for comparison and recovery.

## Quick start

Use Python 3.12 or a compatible version.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
streamlit run app.py
```

On Windows, the included launch helpers can also be used after the environment is prepared:

```powershell
.\start_gem_scraper.bat
```

## Testing

Run the focused decision-gate tests with:

```powershell
pytest test_brand_gate.py test_keyword_gate.py
```

## Data and credentials

Runtime outputs, downloaded tender documents, logs, local virtual environments, and credential workbooks are intentionally excluded from version control. Keep any supplier or qualification workbook on the local machine and provide it to the application through the expected local configuration/data flow.

Before running browser automation, review the target site’s terms, access rules, and applicable procurement requirements.

## Project status

This is an actively evolving research and operations tool. Validate extracted values and eligibility decisions against the original tender documents before using them in a submission or procurement decision.

