"""
GeM EXACT SEARCH BY BID NUMBER  (Task 1 of the Deep Dive pipeline)

What it does, for one tender at a time:
  1. Opens https://bidplus.gem.gov.in/all-bids and waits for the bid cards.
  2. Switches the search-type dropdown from "Contains" to "Exact Search".
  3. Types the full bid number into the same search box ( #searchBid ).
  4. Clicks the Search button ( #searchBidRA ).
  5. Waits for FRESH results (never trusts the old list still on screen).
  6. Reports one of:
        FOUND         - a card whose bid number matches exactly is on screen
        NOT_FOUND     - GeM returned nothing matching (closed / withdrawn / typo),
                        confirmed by a second independent attempt
        SEARCH_ERROR  - GeM showed a message in its search-error box
        FAILED        - page too slow / search never took effect after retries

Test it on its own (opens a visible browser):
    python gem_exact_search.py --bid "GEM/2026/B/1234567"

It saves a screenshot, the result card's HTML and a result.json into
data/exact_search_test/ - useful for building the download step next.
"""

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright, TimeoutError as PWTimeout

SEARCH_URL = os.environ.get("GEM_START_URL", "https://bidplus.gem.gov.in/all-bids")

# Selectors taken from GeM's own search-box HTML
SEL_INPUT = "#searchBid"
SEL_MODE_BTN = "button.searchtype"          # the "Contains / Exact Search" dropdown button
SEL_MODE_LABEL = "#search_concept"          # text on that button: "Contains" or "Exact Search"
SEL_SEARCH_BTN = "#searchBidRA"
SEL_BID_LINK = ".bid_no_hover"

POLL_SEC = 1
RESULT_TIMEOUT_SEC = int(os.environ.get("GEM_RESULT_TIMEOUT_SEC", 60))
# A blank results area can just mean 'still loading', so only call it NOT_FOUND after it
# has stayed unchanged this many seconds (and a second attempt agrees).
NOT_FOUND_STABLE_POLLS = int(os.environ.get("GEM_NOT_FOUND_WAIT_SEC", 20))
NO_CHANGE_GIVE_UP_POLLS = 15    # list never changed after clicking Search -> retry
MAX_ATTEMPTS = 3


def norm(s):
    """Compare bid numbers ignoring spaces and letter case."""
    return re.sub(r"\s+", "", str(s)).upper()


def read_state(page):
    try:
        return page.evaluate(
            """() => ({
                texts: [...document.querySelectorAll('.bid_no_hover')].map(a => a.innerText.trim()),
                err: ((document.querySelector('#searchError') || {}).innerText || '').trim()
            })"""
        )
    except Exception:
        return {"texts": [], "err": ""}


def set_exact_mode(page):
    """Open the dropdown and pick 'Exact Search'. Returns the label now shown."""
    page.locator(SEL_MODE_BTN).click()
    menu_parent = page.locator(SEL_MODE_BTN).locator("xpath=..")
    menu_parent.locator(".dropdown-menu a", has_text="Exact Search").click()
    try:
        page.wait_for_function(
            "() => /exact/i.test((document.querySelector('#search_concept') || {}).innerText || '')",
            timeout=5000,
        )
    except PWTimeout:
        # Label did not change - call GeM's own function directly as a fallback
        try:
            page.evaluate("searchType('exact')")
        except Exception:
            pass
    return page.locator(SEL_MODE_LABEL).inner_text().strip()


def wait_for_result(page, bid_no, before_sig):
    """Poll until the results for bid_no are on screen. Returns (status, texts, error)."""
    target = norm(bid_no)
    deadline = time.time() + RESULT_TIMEOUT_SEC
    last_sig, stable, texts = None, 0, []

    while time.time() < deadline:
        st = read_state(page)
        texts, err = st["texts"], st["err"]

        if err:
            return "SEARCH_ERROR", texts, err

        sig = "|".join(texts)
        stable = stable + 1 if sig == last_sig else 0
        last_sig = sig
        changed = sig != before_sig
        has_match = any(norm(t) == target for t in texts)

        # Fresh data (differs from the list shown before searching) that holds our bid
        if changed and has_match and stable >= 2:
            return "FOUND", texts, ""

        # Fresh data that settled without our bid (or an empty list)
        if changed and not has_match and stable >= NOT_FOUND_STABLE_POLLS:
            return "NOT_FOUND", texts, ""

        # Search click seems to have done nothing
        if not changed and stable >= NO_CHANGE_GIVE_UP_POLLS:
            return "NO_CHANGE", texts, ""

        time.sleep(POLL_SEC)

    return "TIMEOUT", texts, ""


def search_once(page, bid_no):
    page.goto(SEARCH_URL, timeout=90_000)
    page.wait_for_selector("div.card", timeout=60_000)
    before_sig = "|".join(read_state(page)["texts"])

    label = set_exact_mode(page)

    box = page.locator(SEL_INPUT)
    box.click()
    box.fill("")
    box.type(bid_no, delay=40)
    if box.input_value().strip() != bid_no.strip():
        box.fill(bid_no)          # typing was garbled - paste instead

    page.locator(SEL_SEARCH_BTN).click()
    status, texts, err = wait_for_result(page, bid_no, before_sig)
    return status, texts, err, label


def get_card(page, bid_no):
    """The result card whose bid number matches exactly (used by the download step)."""
    target = norm(bid_no)
    cards = page.locator("div.card").filter(has=page.locator(SEL_BID_LINK))
    for i in range(cards.count()):
        card = cards.nth(i)
        if norm(card.locator(SEL_BID_LINK).first.inner_text()) == target:
            return card
    return None


def open_tender(page, bid_no, log=print):
    """Find one tender by exact bid number. Leaves the browser on the result page when FOUND."""
    bid_no = bid_no.strip()
    result = {"bid_no": bid_no, "status": "FAILED", "mode_label": "",
              "cards": 0, "texts": [], "message": ""}
    not_found_seen = 0

    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            status, texts, err, label = search_once(page, bid_no)
        except Exception as e:
            status, texts, err, label = "ERROR", [], f"{type(e).__name__}: {str(e)[:150]}", ""

        result.update(mode_label=label, texts=texts, cards=len(texts))
        log(f"[{bid_no}] attempt {attempt}/{MAX_ATTEMPTS}: {status} "
            f"(mode='{label}', cards={len(texts)}) {err}".rstrip())

        if status == "FOUND":
            result.update(status="FOUND", message="")
            return result
        if status == "SEARCH_ERROR":
            result.update(status="SEARCH_ERROR", message=err)
            return result
        if status == "NOT_FOUND":
            not_found_seen += 1
            if not_found_seen >= 2:
                result.update(status="NOT_FOUND",
                              message="GeM returned no matching tender (confirmed twice)")
                return result
        else:
            result["message"] = f"{status} {err}".strip()
        time.sleep(3 * attempt)

    if not_found_seen:
        result.update(status="NOT_FOUND",
                      message="No match seen once; later attempts failed to re-confirm")
    return result


def main():
    ap = argparse.ArgumentParser(description="Test GeM exact search by bid number")
    ap.add_argument("--bid", required=True, help="Full bid number, e.g. GEM/2026/B/1234567")
    ap.add_argument("--headless", action="store_true", help="Hide the browser window")
    ap.add_argument("--no-pause", action="store_true", help="Close the browser immediately")
    args = ap.parse_args()

    out_dir = Path(__file__).resolve().parent / "data" / "exact_search_test"
    out_dir.mkdir(parents=True, exist_ok=True)
    safe = re.sub(r"[^A-Za-z0-9]+", "_", args.bid.strip()).strip("_")

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=args.headless)
        page = browser.new_page()
        page.set_default_timeout(30_000)

        result = open_tender(page, args.bid)

        try:
            page.screenshot(path=str(out_dir / f"{safe}.png"), full_page=True)
            if result["status"] == "FOUND":
                card = get_card(page, args.bid)
                if card is not None:
                    (out_dir / f"{safe}_card.html").write_text(
                        card.evaluate("el => el.outerHTML"), encoding="utf-8")
        except Exception as e:
            print(f"(could not save screenshot/card html: {e})")

        (out_dir / f"{safe}_result.json").write_text(
            json.dumps(result, indent=2), encoding="utf-8")
        print(json.dumps(result, indent=2))
        print(f"\nSaved to: {out_dir}")

        if not args.headless and not args.no_pause:
            input("\nPress Enter to close the browser...")
        browser.close()


if __name__ == "__main__":
    main()
