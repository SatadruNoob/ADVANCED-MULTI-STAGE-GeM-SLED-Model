# HANDOFF: GeM Tender Deep Dive project

Paste this as the first message in Claude Code (or save it as `CLAUDE.md` in the project root so it is read every session).

## Who and what
I am Reliance, tender manager at Reliance Storage Energy & Systems Pvt. Ltd. (MSME small unit, West Bengal; brand "RICO"; batteries). I own a Streamlit app that scrapes GeM (bidplus.gem.gov.in) for battery tenders, and I am automating the "deep dive" on shortlisted tenders. I run everything on Windows (venv in the project folder, `start_gem_scraper.bat` launches `launcher.py` -> Streamlit on port 8501). Prior work was done in a Claude chat session; this file carries over its context. Read all the project files before changing anything.

## Standing rules
- Never auto-submit or bid. The final upload to GeM stays manual.
- Deep Dive button only adds a tender to a list; "Run Deep Dive" runs the list, one tender at a time, in one visible browser window.
- A tender is either "Checked" or "Deep Dive", never both. Deep Dive stays until "Mark as Checked"; it can be unmarked.
- Be polite to GeM: one request at a time, pauses between tenders. Never log in to GeM.
- On Windows: do not pass `PLAYWRIGHT_BROWSERS_PATH` from launcher.py into the runner subprocess (it breaks the browser path); .bat files need CRLF; PowerShell needs `.\` prefix.
- Do not hardcode exact phrases where I ask for generic detection (PQ/TQ clauses, brand names).

## Files (project folder)
- `app.py`: Streamlit UI (shortlist table, Mark as Checked, Deep Dive queue, Run/Cancel, Pipeline column).
- `backend_pipeline.py`: scraper session control, checked/deep-dive state, `start_deep_dive`, `cancel_deep_dive`, pipeline status files in `data/`.
- `gem_all_bids_playwright_csv.py`: list scraper (4 parallel sessions; patched for slow pages).
- `gem_exact_search.py`: finds one bid by exact bid number (works for OPEN bids only).
- `gem_download_tender.py`: downloads the tender PDF plus Corrigendum/Representation; `process_tender()`.
- `gem_doc_reader.py` (Task 4): per-page text with OCR fallback, finds PDF hyperlinks, downloads linked docs (ATC, TECH SPECS, BOQ, Integrity Pact, buy-back image), writes `documents.json` and `text/` in each tender folder.
- `gem_deep_dive_runner.py`: background worker; search -> download -> doc reader; writes `data/deep_dive_run.json` and `data/pipeline_status.json`.
- `PQ_TQ_Credentials.xlsx`: my POs and turnover (sheets: Loco POs 8V 450AH, Plante POs, Turnover). I will keep updating it.
- Tender folders: `data/tenders/<bid no>/` with `<bid>_TenderDoc.pdf`, linked docs, `documents.json`, `text/<file>.pages.json`.
- Needs `pymupdf`, `pytesseract`, `Pillow` in requirements.txt and the Tesseract program on Windows.

## Status
DONE and confirmed on my PC: scraper stability fix, launcher/venv fix, exact search, tender PDF download, Deep Dive queue/run/cancel.
DONE, tested only on 4 sample PDFs (GeM-Bidding-9935440 / 9967567 / 9910227 / 9967168), NOT yet confirmed on live GeM: Task 4 (reading, links, linked-doc download). The three skip rules and page reading work on the real PDFs. Linked-doc downloads were only tested against simulated responses, because the cloud sandbox is blocked from gem.gov.in. First thing to verify on my PC: do ATC (fulfilment.gem.gov.in/contract/slafds?...) and TECH SPECS (bidplus.../documentdownload/...) links download with a plain request, or do they need the browser session/cookies? If not, fall back to capturing the download from a browser tab (as `download_tender_doc` does).
Corrigendum/Representation download is untested on a tender that actually has them.
Known bug: End Date parsing in the merge step uses `%d-%b-%Y %I:%M %p` but GeM gives `14-11-2026 4:00 PM`, so dates become NaT. Offered a one-line fix, not applied.

## Task 4 guardrails (links that must NEVER be downloaded)
`OM_No.1_4_2021_PPD_dated_18.05.2023`; "As per GeM Category Specification"; "This Bid is also governed by the General Terms and Conditions" (match on the English text only, Hindi is garbled). Reference websites (BIS, MANAK) are skipped as not documents. A link that fails (login/expired) is recorded, the run continues, and the failure is flagged in the result.

## Remaining tasks (to build, in this order)
**Task 5, Tender card.** Read every page that holds structured data (not just the first few). Fields, each saved with page number and file name: dates, estimated value, EMD, fees, delivery period, MSE exemptions; the Specification / Specification Name / Bid Requirement (Allowed Values) table; Consignees/Reporting Officer and quantity; buy-back details. Note brand names in the tender doc and whether they relate to the tendered item or to buy-back.

**Task 6, Gate 1 Brand.** No fixed brand list: any proper name other than RICO counts as another brand (but purchasers, departments, standards bodies, places are not brands; judge from context). Search all downloaded docs, anywhere including past-experience/reference orders. Only RICO, or RICO alongside others -> PASS. Other brand with "or equivalent", "any other make", "similar" -> ALTERNATIVES ALLOWED. Other brand with no such wording -> BRAND-LOCKED (tender stops). Unclear -> UNSURE (I decide). Every result shows quote, page, file name.

**Task 7, Gate 2 Keywords.** Search all docs for Tubular, IS 1651 (also `IS:1651`, `IS 1651:2013`; must NOT match IS 1652, Plante), VRLA, SMF / Sealed Maintenance Free. Only true-positive hits block (e.g. "VRLA not acceptable" is not a block). Show snippet, page, file for each hit. No true positive -> CLEAR.

**Task 8, Results in the app.** Pipeline Status column; per-tender detail view with each gate's result and evidence quotes; buttons to override a gate and to re-run a tender; optional setting (OFF by default) to auto-mark failed tenders as Checked with a note like `auto: brand-locked, p.4`.

**Task 9, PQ/TQ gate.** Locate the Eligibility/Qualification clauses generically (purchase-order experience and financial criteria; do not rely on fixed phrases). Compare with `PQ_TQ_Credentials.xlsx` using plain arithmetic, not LLM judgement. Startup relaxations do NOT apply to us; MSE (Small unit) relaxations do. Any unmet criterion -> FAIL; all met -> PASS. Workbook caveats: FY 2024-25 turnover is missing; several PO rows are flagged "verify" (show as unverified, do not silently count); PO dates mix text (`19/08/2023`) and real dates; the NLCL PO has no item/quantity.

**Task 10, Submission prep (only if all gates pass).** Determine whether hard copies / EMD / PBG must be sent to an address by a deadline (record address and date). Identify the forms/formats (mostly in the ATC, sometimes Integrity Pact), split each into its own PDF and Word file. I fill them manually for now; auto-fill from my past forms comes later.

## Design intent for gates
Tri-state results (PASS / FAIL-or-LOCKED / UNSURE -> human), always with evidence (quote, page, file). Overrides allowed in the UI. Test on past tenders whose verdict I know.

## Sample data
IMPORTANT: all four sample tenders are well past their due dates. They will most likely NOT be found by exact search, and their linked documents (ATC, TECH SPECS, buy-back image) may no longer be downloadable. A failed download on these four is therefore NOT proof of a bug. Use them to test only what works offline (page reading, OCR, link detection, skip rules, flags). To test real downloads, use a tender that is still open: pick a current bid from the scraper's list, run Deep Dive on it, and check its folder. If Task 5-7 testing needs the linked docs of the four old tenders, ask me for the files and I will download them manually from GeM and place them in the folders.
Four tender PDFs (GeM-Bidding-9935440, 9967567, 9910227, 9967168). Expected links: 9935440 -> buy-back image + ATC; 9967168 -> TECH SPECS + ATC; 9967567 -> ATC as .docx; 9910227 -> only skipped links. These bids are closed; exact search only finds open bids, so test the doc reader directly on folders: `python gem_doc_reader.py --folder data\tenders\<folder>`.

## First thing to do
1. Read the project files and `data/` state. 2. Run `gem_doc_reader.py --no-download` on the four sample tender folders and show me the pages, links and skip results (downloads on closed tenders are expected to fail). 3. Then ask me for one currently open bid to test the real download on my PC. 4. Then build Task 5.
