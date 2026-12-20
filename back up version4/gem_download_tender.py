"""
GeM TENDER DOWNLOAD  (Task 4 of the Deep Dive pipeline)

For ONE tender (by full bid number) this script:
  1. Finds the tender with the exact search from gem_exact_search.py
  2. Downloads the tender document (the link on the bid number itself) into
        data/tenders/<bid_no>/<bid_no>_TenderDoc.pdf
     - Method A: fetch the link directly using the browser's own session (fast, reliable)
     - Method B: if A does not return a PDF, click the bid number and capture the download
  3. Clicks "View Corrigendum/Representation" on the SAME result card and saves what
     appears (screenshot + HTML + list of links). Corrigendum downloading itself is the
     next step - it needs one look at what GeM shows after that click.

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


def probe_corrigendum(page, bid_no, internal_id, out_dir):
    """Click 'View Corrigendum/Representation' on the result card and record what appears."""
    safe = safe_name(bid_no)
    card = ges.get_card(page, bid_no)
    scope = card if card is not None else page

    ctrl = page.locator(f"#other-details-{internal_id}") if internal_id else scope.locator("p.otherDetails")
    if ctrl.count() == 0:
        ctrl = scope.locator("p.otherDetails")
    if ctrl.count() == 0:
        return {"status": "CONTROL_NOT_FOUND",
                "message": "no 'View Corrigendum/Representation' control found on the card"}

    new_tabs = []
    page.context.on("page", lambda p: new_tabs.append(p))
    before_len = len(page.content())
    ctrl.first.click()

    # let GeM load whatever it loads
    try:
        page.wait_for_load_state("networkidle", timeout=10_000)
    except Exception:
        pass
    deadline = time.time() + 10
    while time.time() < deadline and len(page.content()) == before_len:
        page.wait_for_timeout(500)
    page.wait_for_timeout(1500)

    result = {"status": "CLICKED", "page_changed": len(page.content()) != before_len,
              "new_tabs": [], "links": []}
    try:
        page.screenshot(path=str(out_dir / f"{safe}_corrigendum_click.png"), full_page=True)
        (out_dir / f"{safe}_corrigendum_page.html").write_text(page.content(), encoding="utf-8")
        card_after = ges.get_card(page, bid_no)
        if card_after is not None:
            (out_dir / f"{safe}_corrigendum_card.html").write_text(
                card_after.evaluate("el => el.outerHTML"), encoding="utf-8")
        # every link inside the card and inside any visible dialog/modal
        result["links"] = page.evaluate("""() => {
            const roots = [...document.querySelectorAll('div.card, .modal.in, .modal.show, [role=dialog]')];
            const out = [];
            roots.forEach(r => r.querySelectorAll('a').forEach(a => out.push({
                text: a.innerText.trim().slice(0, 120),
                href: a.getAttribute('href') || '',
                onclick: a.getAttribute('onclick') || ''
            })));
            return out;
        }""")
    except Exception as e:
        result["message"] = f"could not save some dumps: {type(e).__name__}"
    for t in new_tabs:
        try:
            result["new_tabs"].append(t.url)
            t.close()
        except Exception:
            pass
    return result


def main():
    ap = argparse.ArgumentParser(description="Download one GeM tender by bid number")
    ap.add_argument("--bid", required=True, help="Full bid number, e.g. GEM/2026/B/8155649")
    ap.add_argument("--headless", action="store_true")
    ap.add_argument("--no-pause", action="store_true")
    ap.add_argument("--skip-corrigendum", action="store_true")
    args = ap.parse_args()

    bid_no = args.bid.strip()
    out_dir = DATA_DIR / safe_name(bid_no)
    out_dir.mkdir(parents=True, exist_ok=True)

    summary = {"bid_no": bid_no, "folder": str(out_dir)}
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=args.headless)
        page = browser.new_page()
        page.set_default_timeout(30_000)

        search = ges.open_tender(page, bid_no)
        summary["search"] = {k: search[k] for k in ("status", "cards", "message")}

        if search["status"] == "FOUND":
            card = ges.get_card(page, bid_no)
            summary["tender_doc"] = download_tender_doc(page, card, bid_no, out_dir)
            if not args.skip_corrigendum:
                summary["corrigendum_probe"] = probe_corrigendum(
                    page, bid_no, summary["tender_doc"]["internal_id"], out_dir)

        (out_dir / f"{safe_name(bid_no)}_download_result.json").write_text(
            json.dumps(summary, indent=2), encoding="utf-8")
        print(json.dumps(summary, indent=2))
        print(f"\nSaved to: {out_dir}")

        if not args.headless and not args.no_pause:
            input("\nPress Enter to close the browser...")
        browser.close()


if __name__ == "__main__":
    main()
