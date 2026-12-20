"""Task 5: extract a reviewable tender card from every page of a tender PDF.

The card deliberately preserves source evidence instead of treating PDF text as authoritative
database fields.  Each value includes its tender file and page, so a reviewer can check it.
"""

import argparse
import json
import re
from datetime import datetime
from pathlib import Path

from gem_doc_reader import find_tender_pdf, read_pdf_pages


CARD_NAME = "tender_card.json"
DATE_RE = re.compile(r"\b\d{1,2}[-/]\d{1,2}[-/]\d{4}(?:\s+\d{1,2}:\d{2}(?::\d{2})?\s*(?:AM|PM)?)?", re.I)
AMOUNT_RE = re.compile(r"(?:₹|Rs\.?|INR)?\s*[\d,]+(?:\.\d+)?\s*(?:Lakh(?:\s*\(s\))?|Crore)?", re.I)


def _now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _compact(text):
    return re.sub(r"\s+", " ", text or "").strip()


def _evidence(file_name, page, quote):
    return {"file": file_name, "page": page, "quote": _compact(quote)[:1500]}


def _lines(text):
    return [_compact(line) for line in (text or "").splitlines() if _compact(line)]


def _near_label(text, labels, value_re=None, lookahead=12):
    """Return evidence for a bilingual/English PDF label without assuming fixed table columns."""
    out = []
    lines = _lines(text)
    for index, line in enumerate(lines):
        if not any(label.lower() in line.lower() for label in labels):
            continue
        # Standard GeM prose says that an estimated value is used as guidance on
        # "EMD amount"; it is not the EMD Amount table row.
        if "emd amount" in (" ".join(labels)).lower() and "estimated bid value" in line.lower():
            continue
        window = " ".join(lines[index:index + lookahead])
        value = value_re.search(window).group(0) if value_re and value_re.search(window) else ""
        out.append((value, window))
    return out


def _dedupe_evidence(items):
    seen, result = set(), []
    for item in items:
        key = (item.get("file"), item.get("page"), item.get("quote"))
        if key not in seen:
            seen.add(key)
            result.append(item)
    return result


def _field(page, file_name, labels, value_re=None, lookahead=12):
    values = []
    for value, quote in _near_label(page["text"], labels, value_re, lookahead):
        entry = _evidence(file_name, page["page"], quote)
        if value:
            entry["value"] = value
        values.append(entry)
    return values


def _section_pages(pages, file_name, labels):
    out = []
    for page in pages:
        text = page["text"]
        if any(label.lower() in text.lower() for label in labels):
            out.append(_evidence(file_name, page["page"], text))
    return out


def _brand_mentions(pages, file_name):
    """Record possible brand evidence only; Task 6 decides whether it is a restrictive brand."""
    mentions = []
    for page in pages:
        lines = _lines(page["text"])
        for index, line in enumerate(lines):
            if not re.search(r"\b(?:brand|make|manufacturer|model)\b", line, re.I):
                continue
            quote = " ".join(lines[max(0, index - 2):index + 5])
            relation = "buyback" if re.search(r"buy[ -]?back", quote, re.I) else "tendered_item"
            mentions.append({**_evidence(file_name, page["page"], quote), "relation": relation})
    return _dedupe_evidence(mentions)


def build_tender_card(folder):
    """Write and return ``tender_card.json`` for a tender folder.

    All tender-PDF pages are read, including pages after the specification table.  Missing
    values are represented by empty evidence arrays rather than guessed values.
    """
    folder = Path(folder)
    tender = find_tender_pdf(folder)
    card = {
        "schema_version": 1,
        "created": _now(),
        "folder": str(folder),
        "tender_file": tender.name if tender else "",
        "fields": {},
        "specification_sections": [],
        "consignees": [],
        "buyback": [],
        "brand_mentions": [],
        "flags": [],
    }
    if not tender:
        card["flags"].append("tender PDF not found in folder")
        (folder / CARD_NAME).write_text(json.dumps(card, indent=2, ensure_ascii=False), encoding="utf-8")
        return card

    try:
        pages, notes = read_pdf_pages(tender)
    except Exception as exc:
        card["flags"].append(f"tender PDF could not be read: {type(exc).__name__}")
        (folder / CARD_NAME).write_text(json.dumps(card, indent=2, ensure_ascii=False), encoding="utf-8")
        return card

    file_name = tender.name
    fields = {
        "bid_end_date_time": [], "bid_opening_date_time": [], "estimated_value": [],
        "emd": [], "tender_fee": [], "delivery_period": [], "mse_exemptions": [],
        "total_quantity": [], "item_category": [],
    }
    labels = {
        "bid_end_date_time": (["Bid End Date/Time", "Bid End Date"], DATE_RE),
        "bid_opening_date_time": (["Bid Opening Date/Time", "Bid Opening"], DATE_RE),
        # The value may be absent from a GeM PDF; retain the labelled evidence instead of
        # mistaking a clause number or a turnover amount for the estimated value.
        "estimated_value": (["Estimated Bid Value"], None),
        "emd": (["EMD Amount"], re.compile(r"\b\d[\d,]*(?:\.\d+)?\b")),
        # Do not treat the standard GTC disclaimer ('asking for any Tender fee') as a fee.
        "tender_fee": (["Tender Fee Details", "Bid Participation Fee Details", "Processing Fee Details"], AMOUNT_RE),
        # Consecutive consignee rows are kept intact below; extracting one neighbouring
        # number here would often select the serial number instead of the delivery period.
        "delivery_period": (["Delivery Period", "Delivery Days"], None),
        "mse_exemptions": (["MSE Relaxation", "EMD EXEMPTION", "MSE Purchase Preference"], None),
        "total_quantity": (["Total Quantity"], re.compile(r"\b\d[\d,]*\b")),
        "item_category": (["Item Category", "Primary product category"], None),
    }
    for page in pages:
        for key, (needles, value_re) in labels.items():
            fields[key].extend(_field(page, file_name, needles, value_re))
    card["fields"] = {key: _dedupe_evidence(value) for key, value in fields.items()}

    # Preserve full table-containing pages: GeM PDFs do not reliably expose table columns in text order.
    card["specification_sections"] = _section_pages(
        pages, file_name, ["Specification Name", "Bid Requirement", "Allowed Values", "Technical Specifications"]
    )
    card["consignees"] = _section_pages(
        pages, file_name, ["Consignees/Reporting Officer and Quantity", "Consignee Reporting/Officer"]
    )
    card["buyback"] = _section_pages(pages, file_name, ["Buyback", "Buy Back"])
    card["brand_mentions"] = _brand_mentions(pages, file_name)
    card["pages_read"] = len(pages)
    card["ocr_pages"] = sum(page["method"] == "ocr" for page in pages)
    card["notes"] = notes
    if not card["specification_sections"]:
        card["flags"].append("No Specification / Bid Requirement table label found; review tender text manually")
    (folder / CARD_NAME).write_text(json.dumps(card, indent=2, ensure_ascii=False), encoding="utf-8")
    return card


def main():
    parser = argparse.ArgumentParser(description="Create the Task 5 tender card for one tender folder")
    parser.add_argument("--folder", required=True)
    args = parser.parse_args()
    card = build_tender_card(args.folder)
    print(json.dumps({"pages_read": card.get("pages_read", 0), "card": str(Path(args.folder) / CARD_NAME),
                      "flags": card["flags"]}, indent=2))


if __name__ == "__main__":
    main()
