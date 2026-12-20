"""
DEEP DIVE RUNNER - background worker started by the app's "Run Deep Dive" button.

For every bid number in the queue file it (one tender at a time, one browser window):
    1. finds the tender on GeM with Exact Search
    2. downloads the tender document
    3. downloads Corrigendum / Representation documents if GeM lists any
and records the outcome per tender in data/pipeline_status.json, plus overall progress in
data/deep_dive_run.json (the app reads both and shows them).

Started by the app; you normally never run this by hand. For a manual run:
    .venv\\Scripts\\python.exe gem_deep_dive_runner.py --bids-file data\\deep_dive_queue.json
"""

import argparse
import json
import os
import sys
import time
import traceback
from datetime import datetime
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE_DIR))
import gem_download_tender as gdt  # noqa: E402
import gem_doc_reader as gdr  # noqa: E402
import gem_tender_card as gtc  # noqa: E402
import gem_brand_gate as gbg  # noqa: E402
import gem_keyword_gate as gkg  # noqa: E402

DATA_DIR = BASE_DIR / "data"
PIPELINE_STATUS_FILE = DATA_DIR / "pipeline_status.json"
RUN_FILE = DATA_DIR / "deep_dive_run.json"

HEADLESS = os.environ.get("GEM_HEADLESS", "0") == "1"
PAUSE_BETWEEN_TENDERS_SEC = int(os.environ.get("GEM_PAUSE_BETWEEN_SEC", 3))


def now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def say(msg):
    print(f"[{now()}] {msg}", flush=True)


def read_json(path, default):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def write_json(path, data):
    tmp = str(path) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp, path)


def update_run(**fields):
    run = read_json(RUN_FILE, {})
    run.update(fields)
    write_json(RUN_FILE, run)


def update_bid(bid_no, **fields):
    status = read_json(PIPELINE_STATUS_FILE, {})
    entry = status.get(bid_no, {})
    entry.update(fields)
    entry["updated"] = now()
    status[bid_no] = entry
    write_json(PIPELINE_STATUS_FILE, status)


def was_cancelled():
    return read_json(RUN_FILE, {}).get("status") == "CANCELLED"


def derive_outcome(summary):
    """Turn one tender's full result into (state, corrigendum_label, message)."""
    search = summary.get("search", {})
    if search.get("status") == "NOT_FOUND":
        return ("NOT_FOUND", "",
                "Not in GeM's ongoing bids: closed/cancelled, published in the last ~15 min, or mistyped")
    if search.get("status") != "FOUND":
        return "SEARCH_FAILED", "", f"{search.get('status', '')}: {search.get('message', '')}".strip(": ")

    doc = summary.get("tender_doc", {})
    if doc.get("status") != "DOWNLOADED":
        return "DOWNLOAD_FAILED", "", doc.get("message", "") or "tender document was not saved"

    corr = summary.get("corrigendum_representation")
    if not corr:
        label = ""
    else:
        label = {"NONE": "NONE", "DOWNLOADED": "DOWNLOADED",
                 "CHECK_FILES": "CHECK_FILES"}.get(corr.get("status"), "UNKNOWN")
    msg = ""
    if label == "UNKNOWN":
        msg = f"corrigendum check: {corr.get('status')} {corr.get('message', '')}".strip()
    return "DOWNLOADED", label, msg


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bids-file", required=True)
    args = ap.parse_args()

    bids = [str(b).strip() for b in read_json(args.bids_file, []) if str(b).strip()]
    DATA_DIR.mkdir(exist_ok=True)
    update_run(status="RUNNING", pid=os.getpid(), total=len(bids), done=0, current="",
               started=now(), finished="", message="")
    for b in bids:
        update_bid(b, state="QUEUED", message="")
    say(f"Deep Dive started: {len(bids)} tender(s)")

    done = 0
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=HEADLESS)
            page = browser.new_page()
            page.set_default_timeout(30_000)

            for bid in bids:
                if was_cancelled():
                    say("Cancelled - stopping.")
                    break
                update_run(current=bid, done=done)
                update_bid(bid, state="RUNNING", started=now(), message="")
                say(f"[{bid}] starting")
                try:
                    summary = gdt.process_tender(page, bid)
                    state, corr, msg = derive_outcome(summary)
                    document_result = None
                    brand_gate = None
                    keyword_gate = None
                    if state == "DOWNLOADED":
                        # Reuse the same browser session/cookies that found the tender.
                        # This is important for GeM-hosted ATC and technical-specification links.
                        document_result = gdr.process_folder(
                            summary["folder"], request_ctx=page.context.request, download=True, log=say
                        )
                        doc_summary = document_result.get("summary", {})
                        if doc_summary.get("links_failed", 0):
                            msg = (msg + " " if msg else "") + (
                                f"{doc_summary['links_failed']} linked document(s) failed; check tender folder"
                            )
                        tender_card = gtc.build_tender_card(summary["folder"])
                        brand_gate = gbg.evaluate_brand_gate(summary["folder"])
                        gate_verdict = brand_gate.get("verdict", "UNSURE")
                        if gate_verdict == "BRAND-LOCKED":
                            msg = (msg + " " if msg else "") + "Gate 1: brand-locked; review evidence"
                        elif gate_verdict == "UNSURE":
                            msg = (msg + " " if msg else "") + "Gate 1: brand review needed"
                        else:
                            keyword_gate = gkg.evaluate_keyword_gate(summary["folder"])
                            keyword_verdict = keyword_gate.get("verdict", "UNSURE")
                            if keyword_verdict == "BLOCKED":
                                msg = (msg + " " if msg else "") + "Gate 2: restricted keyword found; review evidence"
                            elif keyword_verdict == "UNSURE":
                                msg = (msg + " " if msg else "") + "Gate 2: keyword review needed"
                    update_bid(bid, state=state, corrigendum=corr, message=msg,
                               folder=summary.get("folder", ""),
                               tender_doc=summary.get("tender_doc", {}).get("path", ""),
                               document_summary=(document_result or {}).get("summary", {}),
                               tender_card=str(Path(summary["folder"]) / gtc.CARD_NAME) if state == "DOWNLOADED" else "",
                               brand_gate=str(Path(summary["folder"]) / gbg.GATE_NAME) if state == "DOWNLOADED" else "",
                               brand_verdict=(brand_gate or {}).get("verdict", "") if state == "DOWNLOADED" else "",
                               keyword_gate=str(Path(summary["folder"]) / gkg.GATE_NAME) if keyword_gate else "",
                               keyword_verdict=(keyword_gate or {}).get("verdict", ""))
                    say(f"[{bid}] {state} {('(corrigendum: ' + corr + ')') if corr else ''} {msg}".rstrip())
                except Exception as e:
                    update_bid(bid, state="ERROR", message=f"{type(e).__name__}: {str(e)[:200]}")
                    say(f"[{bid}] ERROR {type(e).__name__}: {str(e)[:200]}")
                    say(traceback.format_exc())
                    try:        # start the next tender on a fresh tab
                        page.close()
                    except Exception:
                        pass
                    page = browser.new_page()
                    page.set_default_timeout(30_000)
                done += 1
                update_run(done=done, current="")
                time.sleep(PAUSE_BETWEEN_TENDERS_SEC)

            browser.close()
        if not was_cancelled():
            update_run(status="COMPLETED", finished=now(), done=done, current="")
            say("Deep Dive finished.")
    except Exception as e:
        update_run(status="FAILED", finished=now(), message=f"{type(e).__name__}: {str(e)[:200]}")
        say(f"Runner failed: {traceback.format_exc()}")
        sys.exit(1)


if __name__ == "__main__":
    main()
