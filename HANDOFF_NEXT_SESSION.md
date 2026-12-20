# Handoff — GeM Tender Deep Dive (after Task 7)

This document is the current continuation brief. Start by reading `HANDOFF.md` for
the original project rules, then read this file; it supersedes its task-status section.

## Workspace and commands

- Project root: `C:\Users\biswa\Downloads\GeM Portal Scraper-20260920T074128Z-1-001\GeM Portal Scraper`
- Windows / PowerShell / project virtual environment: `.venv`
- Focused verification command:

  ```powershell
  & .\.venv\Scripts\python.exe -m py_compile gem_brand_gate.py gem_keyword_gate.py gem_deep_dive_runner.py
  & .\.venv\Scripts\python.exe -m unittest -v test_brand_gate.py test_keyword_gate.py
  ```

  The latest run passed all 11 tests. A `fitz` FutureWarning may appear but is not a test failure.

## Non-negotiable project rules

- Never submit or bid on GeM automatically; the final upload is manual.
- Do not log into GeM.
- A tender must be either **Checked** or **Deep Dive**, never both.
- Deep Dive adds to a queue; **Run Deep Dive** processes queued tenders one at a time in one visible browser window.
- Be polite to GeM: one request at a time and pauses between tenders.
- On Windows, do not pass `PLAYWRIGHT_BROWSERS_PATH` from `launcher.py` into the runner subprocess.

## Completed work

Tasks 1–5 were already completed before this handoff. Task 6 and Task 7 are now implemented and wired into the deep-dive runner.

### Task 6 — Gate 1 Brand

New files:

- `gem_brand_gate.py`
- `test_brand_gate.py`

The gate scans every downloaded top-level tender document (PDF, DOCX, supported image, CSV, TXT), including linked/reference documents. It skips generated analysis files and the scraper screenshot. It uses the existing document readers/OCR from `gem_doc_reader.py`.

Output: `data/tenders/<bid>/brand_gate.json`

Each evidence item contains `brand`, `file`, `page`, `quote`, `confidence`, `relation`, and `alternatives_wording`.

Verdicts:

- `PASS`: no non-RICO brand requirement found, or RICO is explicitly listed alongside another named make.
- `ALTERNATIVES ALLOWED`: another named brand appears with wording such as “or equivalent”, “any other make”, or “similar”.
- `BRAND-LOCKED`: another named brand appears as a requirement without alternatives wording.
- `UNSURE`: a source/page cannot be read or brand context is ambiguous.

Brands used only in compatibility references to existing installed equipment are recorded as `referenced_equipment`, not treated as tender-item brand locks.

### Task 7 — Gate 2 Keywords

New files:

- `gem_keyword_gate.py`
- `test_keyword_gate.py`

Output: `data/tenders/<bid>/keyword_gate.json`

The gate scans the same documents for true-positive occurrences of:

- `Tubular`
- `IS 1651`, including `IS:1651` and `IS 1651:2013`
- `VRLA`
- `SMF`
- `Sealed Maintenance Free`

The expression deliberately does not match `IS 1652`, `IS 16510`, or `Plante`. Explicit exclusions in the same clause (for example, “VRLA not acceptable”) are saved in `excluded_evidence` and do not block the tender.

Verdicts:

- `BLOCKED`: at least one true-positive restricted keyword.
- `CLEAR`: none found and all downloaded content was readable.
- `UNSURE`: one or more downloaded documents/pages could not be read.

Every hit records `keyword`, `matched_text`, `file`, `page`, and `quote`.

### Runner integration

`gem_deep_dive_runner.py` now imports both gates. After download and document processing it:

1. builds the Task 5 tender card;
2. runs Gate 1;
3. runs Gate 2 only if Gate 1 is neither `BRAND-LOCKED` nor `UNSURE`;
4. writes gate paths and verdicts to `data/pipeline_status.json`.

The runner status fields are `brand_gate`, `brand_verdict`, `keyword_gate`, and `keyword_verdict`. Gate findings are also appended to the existing per-bid status message.

## Confirmed real-tender result

For `data/tenders/GEM_2026_B_8302553/`:

- `brand_gate.json`: `PASS`. Numeric and Fuji occur only in an existing-UPS compatibility reference (Buyback ATC, page 37), so they are correctly classified as `referenced_equipment`.
- `keyword_gate.json`: `BLOCKED`, with 165 deduplicated true-positive evidence entries across four readable source files / 57 pages. The BOQ specifies VRLA/SMF batteries. This result is expected.

## Tests covered

`test_brand_gate.py` covers:

- purchaser name is not automatically locked;
- existing equipment brand is not a tender-item lock;
- another make with equivalent wording is allowed;
- another make without alternatives is locked;
- RICO alongside another named make passes;
- unread downloaded file yields `UNSURE`.

`test_keyword_gate.py` covers:

- every restricted keyword blocks;
- `IS 1652` and Plante do not match;
- explicit VRLA/SMF rejection does not block;
- CSV is scanned;
- unread file yields `UNSURE`.

## Next task: Task 8 — results in the Streamlit app

Implement the user-facing results layer:

1. Upgrade the existing **Pipeline** column in `app.py` to show Gate 1 and Gate 2 results from `pipeline_status.json`.
2. Add a per-tender detail view that reads `tender_card.json`, `brand_gate.json`, and `keyword_gate.json`, showing verdicts, reasons, file/page references, quotes, excluded keyword hits, and unread/coverage flags.
3. Add auditable gate overrides. Prefer a dedicated persistent JSON file such as `data/gate_overrides.json`; retain the original gate JSON untouched, store the chosen replacement verdict, reason, timestamp, and tender/bid identity.
4. Add a **Re-run this tender** action that safely invokes the existing deep-dive runner for only the chosen tender. Do not interfere with an already running deep-dive process.
5. Add an opt-in setting, **off by default**, to auto-mark effective failed tenders as Checked. Gate 1 failure is `BRAND-LOCKED`; Gate 2 failure is `BLOCKED`. The Checked note should cite the gate and first evidence page, e.g. `auto: brand-locked, p.4`. Because Checked and Deep Dive are mutually exclusive, use the established backend helpers rather than editing list files directly.

No Task 8 UI code has been written yet.

Useful places to inspect before implementation:

- `app.py`: imports near the top; `describe_pipeline()` around line 176; Pipeline dataframe column around line 622; Deep Dive UI around line 847.
- `backend_pipeline.py`: existing checked/deep-dive persistence and run/cancel helpers.
- `gem_deep_dive_runner.py`: actual pipeline-status schema and state transitions.

## Later tasks (not started)

- Task 9: generic PQ/TQ eligibility gate using `PQ_TQ_Credentials.xlsx`; MSE relaxations apply, startup relaxations do not.
- Task 10: submission preparation only if all gates pass; identify hard copy/EMD/PBG requirements and split forms into PDF/Word files.

## Cautions

- Preserve user/worktree changes. Do not use destructive git commands.
- Existing `HANDOFF.md` still labels Tasks 5–7 as remaining; that is stale. Do not redo them.
- Gate outputs are derived artifacts in tender folders. Their original content must remain available even when the UI records an override.
- Current tests are focused unit tests. The Streamlit UI has not yet been visually verified after Task 8 because Task 8 is not started.
