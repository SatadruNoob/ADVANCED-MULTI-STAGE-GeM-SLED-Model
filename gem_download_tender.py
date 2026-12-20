"""
GeM TENDER DOWNLOAD  (Task 4 of the Deep Dive pipeline)

For ONE tender (by full bid number) this script:
  1. Finds the tender with the exact search from gem_exact_search.py
  2. Downloads the tender document (the link on the bid number itself) into
        data/tenders/<bid_no>/<bid_no>_TenderDoc.pdf
     - Method A: fetch the link directly using the browser's own session (fast, reliable)
     - Method B: if A does not return a PDF, click the bid number and capture the download
  3. Clicks "View Corrigendum/Representation" on the SAME result card. GeM then shows
     "No details available", or "View Corrigendum" and/or "View Representation".
     Each of those pop-ups is opened, its HTML + screenshot are saved, and every link in it
     that returns a document is downloaded next to the tender document.

Test it (opens a visible browser):
    .venv\\Scripts\\python.exe gem_download_tender.py --bid "GEM/2026/B/8155649"
"""

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path
from urllib.parse import urljoin

from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gem_exact_search as ges  # noqa: E402

DATA_DIR = Path(__file__).resolve().parent / "data" / "tenders"
SEL_BID_LINK = ".bid_no_hover"
DOWNLOAD_TIMEOUT_SEC = 60


def safe_name(bid_no):
    return re.sub(r"[^A-Za-z0-9]+", "_", bid_no.strip()).strip("_")


def internal_id_from_href(href):
    """/showbidDocument/10029327  ->  10029327  (GeM's internal id for the bid)"""
    m = re.search(r"/showbidDocument/(\d+)", href or "")
    return m.group(1) if m else None


def is_pdf(path):
    try:
        with open(path, "rb") as f:
            return f.read(5) == b"%PDF-"
    except OSError:
        return False


def click_and_save_download(page, link, dest):
    """Click a link that triggers a file download (even from a new tab) and save the file."""
    got, popups = [], []

    def on_download(d):
        got.append(d)

    def on_new_page(p):
        popups.append(p)
        p.on("download", on_download)

    page.on("download", on_download)
    page.context.on("page", on_new_page)
    try:
        link.click()
        deadline = time.time() + DOWNLOAD_TIMEOUT_SEC
        while not got and time.time() < deadline:
            page.wait_for_timeout(250)
    finally:
        page.remove_listener("download", on_download)
        page.context.remove_listener("page", on_new_page)
        for p in popups:
            try:
                p.close()
            except Exception:
                pass
    if not got:
        raise RuntimeError("no download started after clicking the bid number")
    got[0].save_as(str(dest))
    return got[0].suggested_filename


def download_tender_doc(page, card, bid_no, out_dir):
    out_dir.mkdir(parents=True, exist_ok=True)
    dest = out_dir / f"{safe_name(bid_no)}_TenderDoc.pdf"
    link = card.locator(SEL_BID_LINK).first
    href = link.get_attribute("href") or ""
    info = {"status": "FAILED", "path": "", "method": "", "bytes": 0,
            "internal_id": internal_id_from_href(href), "href": href, "message": ""}

    # Method A: direct fetch with the browser session's cookies
    if os.environ.get("GEM_FORCE_CLICK_DOWNLOAD") != "1" and href:
        try:
            resp = page.context.request.get(urljoin(page.url, href),
                                            timeout=DOWNLOAD_TIMEOUT_SEC * 1000)
            body = resp.body()
            if resp.ok and body[:5] == b"%PDF-":
                dest.write_bytes(body)
                info.update(status="DOWNLOADED", path=str(dest), method="direct", bytes=len(body))
                return info
            info["message"] = (f"direct fetch: status {resp.status}, type "
                               f"'{resp.headers.get('content-type', '')}' (not a PDF); trying click")
        except Exception as e:
            info["message"] = f"direct fetch failed ({type(e).__name__}); trying click"

    # Method B: click the bid number and capture the browser download
    try:
        original_name = click_and_save_download(page, link, dest)
        ok_pdf = is_pdf(dest)
        info.update(status="DOWNLOADED" if ok_pdf else "DOWNLOADED_NOT_PDF",
                    path=str(dest), method="click", bytes=dest.stat().st_size)
        if not ok_pdf:
            info["message"] += f" | saved file is not a PDF (GeM name: {original_name})"
    except Exception as e:
        info["message"] += f" | click download failed: {type(e).__name__}: {str(e)[:120]}"
    return info


DOC_TYPES = ("pdf", "octet-stream", "msword", "officedocument", "zip", "excel", "rar", "image/")


def safe_filename(name):
    return re.sub(r"[^A-Za-z0-9._-]+", "_", name).strip("._") or "file"


def filename_from_response(headers, url, body):
    m = re.search(r'filename\*?=(?:UTF-8\'\')?"?([^";]+)"?', headers.get("content-disposition", "") or "", re.I)
    name = m.group(1) if m else url.split("?")[0].rstrip("/").split("/")[-1]
    if "." not in name:
        name += ".pdf" if body[:5] == b"%PDF-" else ""
    return safe_filename(name)


def download_links(page, links, prefix, out_dir):
    """Best effort: save every link that really returns a document. Others are listed, not guessed at."""
    saved, skipped, seen = [], [], set()
    for ln in links:
        href = (ln.get("href") or "").strip()
        if not href or href.startswith("#") or href.lower().startswith("javascript"):
            skipped.append({**ln, "reason": "no direct link (JavaScript-driven)"})
            continue
        url = urljoin(page.url, href)
        if url in seen:
            continue
        seen.add(url)
        try:
            resp = page.context.request.get(url, timeout=60_000)
            body, ctype = resp.body(), (resp.headers.get("content-type", "") or "").lower()
            if resp.ok and (body[:5] == b"%PDF-" or any(t in ctype for t in DOC_TYPES)):
                name = filename_from_response(resp.headers, url, body)
                dest = out_dir / f"{prefix}_{len(saved) + 1}_{name}"
                dest.write_bytes(body)
                saved.append({"text": ln.get("text", ""), "href": href, "path": str(dest), "bytes": len(body)})
            else:
                skipped.append({**ln, "reason": f"status {resp.status}, type '{ctype}' - not a document"})
        except Exception as e:
            skipped.append({**ln, "reason": f"{type(e).__name__}"})
    return saved, skipped


def poll(page, js, timeout_s):
    end = time.time() + timeout_s
    while time.time() < end:
        try:
            v = page.evaluate(js)
        except Exception:
            v = None
        if v:
            return v
        page.wait_for_timeout(500)
    return None


DETAILS_READY_JS = """(id) => {
    const el = document.getElementById('other-details-' + id);
    if (!el) return '';
    const t = (el.innerText || '').trim();
    if (/No details available/i.test(t)) return 'NONE';
    const corr = !!el.querySelector('span[onclick*="view_corrigendum_modal"]');
    const rep  = !!el.querySelector('span[onclick*="view_representation_modal"]');
    return (corr || rep) ? (corr ? 'C' : '') + (rep ? 'R' : '') : '';
}"""

CORR_READY_JS = """() => {
    const b = document.getElementById('atcBody');
    if (b && b.innerText.trim().length > 0) return 'content';
    const bb = document.querySelector('.bootbox .bootbox-body');
    if (bb && /No corrigendum/i.test(bb.innerText)) return 'empty';
    return '';
}"""

REP_READY_JS = """() => {
    const b = document.querySelector('#representation_modal_ajax .modal-body');
    return (b && b.innerText.trim().length > 0) ? 'content' : '';
}"""

LINKS_JS = """(sel) => [...document.querySelectorAll(sel + ' a')].map(a => ({
    text: a.innerText.trim().slice(0, 150),
    href: a.getAttribute('href') || '',
    onclick: a.getAttribute('onclick') || ''
}))"""


def _handle_modal(page, kind, safe, internal_id, out_dir):
    """Open the Corrigendum or Representation pop-up, save its HTML/screenshot, download its documents."""
    if kind == "corrigendum":
        trigger, ready_js, body_sel = 'span[onclick*="view_corrigendum_modal"]', CORR_READY_JS, "#atcBody"
    else:
        trigger, ready_js, body_sel = 'span[onclick*="view_representation_modal"]', REP_READY_JS, "#representation_modal_ajax .modal-body"

    out = {"status": "FAILED", "files": [], "skipped": [], "links": []}
    page.locator(f"#other-details-{internal_id}").locator(trigger).first.click()
    state = poll(page, ready_js, 30)
    if state != "content":
        out["status"] = "EMPTY" if state == "empty" else "TIMEOUT"
        return out

    page.wait_for_timeout(1000)
    out["links"] = page.evaluate(LINKS_JS, body_sel)
    try:
        (out_dir / f"{safe}_{kind}_modal.html").write_text(
            page.locator(body_sel).first.evaluate("el => el.innerHTML"), encoding="utf-8")
        page.screenshot(path=str(out_dir / f"{safe}_{kind}_modal.png"), full_page=True)
    except Exception:
        pass
    saved, skipped = download_links(page, out["links"], f"{safe}_{kind.capitalize()}", out_dir)
    out.update(status="DOWNLOADED" if saved else "NO_DOWNLOADABLE_LINKS",
               files=[s["path"] for s in saved], skipped=skipped)
    try:
        page.keyboard.press("Escape")
        page.wait_for_timeout(500)
    except Exception:
        pass
    return out


def fetch_corrigendum_and_representation(page, bid_no, internal_id, out_dir):
    """
    GeM flow (from its own page script):
      click 'View Corrigendum/Representation'  ->  GeM loads the details and shows ONE OF:
         'No details available'   |  'View Corrigendum'  |  'View Representation'  |  both
      each of the two links opens its own pop-up with the documents.
    """
    safe = safe_name(bid_no)
    result = {"status": "NONE", "corrigendum": None, "representation": None}
    if not internal_id:
        return {"status": "ERROR", "message": "internal bid id unknown"}

    ctrl = page.locator(f"#other-details-{internal_id}")
    if ctrl.count() == 0:
        return {"status": "CONTROL_NOT_FOUND",
                "message": "no 'View Corrigendum/Representation' control on the card"}

    ctrl.first.click()
    state = poll_arg(page, DETAILS_READY_JS, internal_id, 40)
    try:
        page.screenshot(path=str(out_dir / f"{safe}_details_after_click.png"), full_page=True)
    except Exception:
        pass
    if state is None:
        return {"status": "TIMEOUT", "message": "GeM did not finish loading the corrigendum details"}
    if state == "NONE":
        return result                      # genuinely nothing published

    if "C" in state:
        result["corrigendum"] = _handle_modal(page, "corrigendum", safe, internal_id, out_dir)
    if "R" in state:
        result["representation"] = _handle_modal(page, "representation", safe, internal_id, out_dir)
    got = [m for m in (result["corrigendum"], result["representation"]) if m]
    result["status"] = "DOWNLOADED" if any(m["status"] == "DOWNLOADED" for m in got) else "CHECK_FILES"
    return result


def poll_arg(page, js, arg, timeout_s):
    end = time.time() + timeout_s
    while time.time() < end:
        try:
            v = page.evaluate(js, arg)
        except Exception:
            v = None
        if v:
            return v
        page.wait_for_timeout(500)
    return None


def process_tender(page, bid_no, out_dir=None, skip_corrigendum=False):
    """Everything for one tender: exact search -> download tender doc -> corrigendum/representation."""
    bid_no = bid_no.strip()
    out_dir = Path(out_dir) if out_dir else DATA_DIR / safe_name(bid_no)
    out_dir.mkdir(parents=True, exist_ok=True)

    summary = {"bid_no": bid_no, "folder": str(out_dir)}
    search = ges.open_tender(page, bid_no)
    summary["search"] = {k: search[k] for k in ("status", "cards", "message")}

    if search["status"] == "FOUND":
        card = ges.get_card(page, bid_no)
        summary["tender_doc"] = download_tender_doc(page, card, bid_no, out_dir)
        if not skip_corrigendum:
            try:
                summary["corrigendum_representation"] = fetch_corrigendum_and_representation(
                    page, bid_no, summary["tender_doc"]["internal_id"], out_dir)
            except Exception as e:
                summary["corrigendum_representation"] = {
                    "status": "ERROR", "message": f"{type(e).__name__}: {str(e)[:150]}"}

    (out_dir / f"{safe_name(bid_no)}_download_result.json").write_text(
        json.dumps(summary, indent=2), encoding="utf-8")
    return summary


def main():
    ap = argparse.ArgumentParser(description="Download one GeM tender by bid number")
    ap.add_argument("--bid", required=True, help="Full bid number, e.g. GEM/2026/B/8155649")
    ap.add_argument("--headless", action="store_true")
    ap.add_argument("--no-pause", action="store_true")
    ap.add_argument("--skip-corrigendum", action="store_true")
    args = ap.parse_args()

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=args.headless)
        page = browser.new_page()
        page.set_default_timeout(30_000)

        summary = process_tender(page, args.bid, skip_corrigendum=args.skip_corrigendum)

        print(json.dumps(summary, indent=2))
        print(f"\nSaved to: {summary['folder']}")

        if not args.headless and not args.no_pause:
            input("\nPress Enter to close the browser...")
        browser.close()


if __name__ == "__main__":
    main()
