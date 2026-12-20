"""Task 6: evidence-first brand gate for one downloaded tender folder.

This intentionally has no catalogue of brands.  It looks for a name only where the
document itself places it in a product-brand context (make, brand, OEM, manufacturer,
or a named-make requirement).  That keeps purchasers, places, standards and ordinary
capitalised prose out of the automatic lock decision.  A doubtful candidate is retained
as evidence and makes the result UNSURE instead of silently failing the tender.
"""

import argparse
import csv
import json
import re
from datetime import datetime
from pathlib import Path

from gem_doc_reader import read_docx_pages, read_image_pages, read_pdf_pages


GATE_NAME = "brand_gate.json"
OWNER_BRAND = "RICO"
ALTERNATIVE_RE = re.compile(
    r"\b(?:or\s+equivalent|equivalent\s+or|any\s+other\s+make|other\s+make|similar(?:\s+make|\s+product|\s+item)?)\b",
    re.I,
)
CONTEXT_RE = re.compile(
    r"\b(?:brand|make|manufacturer|oem|original\s+equipment\s+manufacturer|"
    r"approved\s+(?:make|brand)|preferred\s+(?:make|brand)|proprietary)\b",
    re.I,
)
# Values following a context label.  The value is later filtered rather than matched
# against a hard-coded brand list.
LABEL_VALUE_RE = re.compile(
    r"\b(?:brand|make|manufacturer|oem)\b\s*(?:name\b\s*)?[:\-–—]\s*"
    r"([A-Za-z][A-Za-z0-9&._'/-]*(?:\s+[A-Za-z][A-Za-z0-9&._'/-]*){0,4})",
    re.I,
)
OF_MAKE_RE = re.compile(
    r"\b(?:of|from|by)\s+([A-Z][A-Za-z0-9&._'/-]*(?:\s+[A-Z][A-Za-z0-9&._'/-]*)?)\s+"
    r"(?:make|brand|manufacturer|oem)\b",
)
NAMED_MAKE_RE = re.compile(
    r"\b([A-Z][A-Za-z0-9&._'/-]*(?:\s+[A-Z][A-Za-z0-9&._'/-]*)?"
    r"(?:\s*(?:,|/|\bor\b|\band\b)\s*[A-Z][A-Za-z0-9&._'/-]*(?:\s+[A-Z][A-Za-z0-9&._'/-]*)?){1,8})\s+"
    r"(?:make|brand|manufacturer|oem)\b",
)
NAME_MAKE_RE = re.compile(
    r"\b([A-Z][A-Za-z0-9&._'/-]*(?:\s+[A-Z][A-Za-z0-9&._'/-]*)?)\s+"
    r"(?:make|brand|manufacturer|oem)\b",
)

# These are generic label/table words, not a brand list.  Their presence means the
# extracted token cannot be accepted as a proper-name candidate without review.
NON_NAME_WORDS = {
    "brand", "make", "manufacturer", "oem", "model", "name", "details", "specified",
    "offered", "any", "other", "same", "approved", "preferred", "indian", "foreign",
    "product", "products", "item", "items", "battery", "batteries", "required", "as per",
    "or equivalent", "not applicable", "not mentioned", "yes", "no", "na", "n/a",
    "in-india", "in india", "original equipment", "final acceptance", "commissioning final acceptance",
}
STOP_WORDS = {"the", "a", "an", "of", "and", "or", "with", "for", "to", "in", "as", "per", "is", "are"}
READABLE_SUFFIXES = {".pdf", ".docx", ".jpg", ".jpeg", ".png", ".tif", ".tiff", ".bmp", ".csv", ".txt"}
GENERATED_FILES = {GATE_NAME, "keyword_gate.json", "tender_card.json", "documents.json"}


def _now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _compact(value):
    return re.sub(r"\s+", " ", value or "").strip()


def _quote_around(text, start, end, radius=280):
    return _compact(text[max(0, start - radius):min(len(text), end + radius)])[:1500]


def _clean_candidate(value):
    value = _compact(value).strip(" ,;:.-()[]{}")
    value = re.sub(r"^(?:m\s*/\s*)?s\.\s*", "", value, flags=re.I)
    # Label regex can absorb the first words of the next clause.  Keep a compact name
    # and stop when a generic qualifier begins.
    words = value.split()
    while words and words[0].lower().strip(".,;:") in STOP_WORDS:
        words.pop(0)
    kept = []
    for word in words:
        if word.lower().strip(".,;:") in STOP_WORDS and kept:
            break
        kept.append(word)
    value = " ".join(kept).strip(" ,;:.-()[]{}")
    lowered = value.lower()
    if (not value or lowered in NON_NAME_WORDS or
            all(part.lower() in NON_NAME_WORDS or part.lower() in STOP_WORDS for part in value.split())):
        return ""
    if any(part.lower() in {"oem", "manufacturer", "make", "brand"} for part in value.split()):
        return ""
    if len(value) < 2 or len(value) > 80 or not re.search(r"[A-Za-z]", value):
        return ""
    return value


def _looks_like_name(value):
    """A proper-name signal, without maintaining a brand-name allow/deny list."""
    tokens = re.findall(r"[A-Za-z][A-Za-z0-9]*", value)
    if not tokens:
        return False
    return any(token.isupper() and len(token) >= 2 for token in tokens) or any(
        token[:1].isupper() and token[1:].islower() for token in tokens
    ) or any(re.search(r"\d", token) for token in tokens)


def _candidate_matches(text):
    """Yield (candidate, quote, confidence) only from explicit brand contexts."""
    for match in LABEL_VALUE_RE.finditer(text):
        candidate = _clean_candidate(match.group(1))
        if candidate:
            quote = _quote_around(text, match.start(), match.end())
            metadata = re.search(r"\b(?:buyer|purchaser|consignee|department|ministry|organisation|organization|address)\b", quote, re.I)
            yield candidate, quote, "strong" if _looks_like_name(candidate) and not metadata else "uncertain"
    for match in OF_MAKE_RE.finditer(text):
        candidate = _clean_candidate(match.group(1))
        if candidate:
            quote = _quote_around(text, match.start(), match.end())
            metadata = re.search(r"\b(?:buyer|purchaser|consignee|department|ministry|organisation|organization|address)\b", quote, re.I)
            yield candidate, quote, "strong" if _looks_like_name(candidate) and not metadata else "uncertain"
    for match in NAMED_MAKE_RE.finditer(text):
        candidates = re.split(r"\s*(?:,|/|\bor\b|\band\b)\s*", match.group(1), flags=re.I)
        for raw in candidates:
            candidate = _clean_candidate(raw)
            if candidate:
                quote = _quote_around(text, match.start(), match.end())
                metadata = re.search(r"\b(?:buyer|purchaser|consignee|department|ministry|organisation|organization|address)\b", quote, re.I)
                yield candidate, quote, "strong" if _looks_like_name(candidate) and not metadata else "uncertain"
    for match in NAME_MAKE_RE.finditer(text):
        candidate = _clean_candidate(match.group(1))
        if candidate:
            quote = _quote_around(text, match.start(), match.end())
            metadata = re.search(r"\b(?:buyer|purchaser|consignee|department|ministry|organisation|organization|address)\b", quote, re.I)
            yield candidate, quote, "strong" if _looks_like_name(candidate) and not metadata else "uncertain"


def _read_csv_pages(path):
    # BOQ CSVs do not have PDF pages.  Calling their single logical sheet "page 1"
    # keeps every gate evidence record structurally consistent.
    for encoding in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
        try:
            with open(path, "r", encoding=encoding, newline="") as f:
                rows = list(csv.reader(f))
            return [{"page": 1, "method": "text", "chars": sum(len(x) for r in rows for x in r),
                     "text": "\n".join(" | ".join(row) for row in rows)}], []
        except UnicodeDecodeError:
            continue
    raise ValueError("CSV could not be decoded")


def _read_pages(path):
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        return read_pdf_pages(path)
    if suffix == ".docx":
        return read_docx_pages(path)
    if suffix in {".jpg", ".jpeg", ".png", ".tif", ".tiff", ".bmp"}:
        return read_image_pages(path)
    if suffix == ".csv":
        return _read_csv_pages(path)
    if suffix == ".txt":
        text = path.read_text(encoding="utf-8", errors="replace")
        return [{"page": 1, "method": "text", "chars": len(text), "text": text}], []
    raise ValueError(f"unsupported file type {suffix or '(none)'}")


def _source_files(folder):
    """Downloaded tender files, excluding generated analysis and cached text."""
    result = []
    for path in sorted(Path(folder).iterdir()):
        if (not path.is_file() or path.name in GENERATED_FILES or path.name.endswith("_download_result.json")
                or path.name.endswith("_details_after_click.png")):
            continue
        result.append(path)
    return result


def evaluate_brand_gate(folder):
    """Scan every downloaded readable document and write ``brand_gate.json``.

    Verdicts are PASS, ALTERNATIVES ALLOWED, BRAND-LOCKED, or UNSURE.  Any unread
    downloaded file prevents a PASS/lock from looking definitive and is surfaced as
    UNSURE for the tender manager.
    """
    folder = Path(folder)
    gate = {
        "schema_version": 1,
        "created": _now(),
        "folder": str(folder),
        "gate": "Gate 1 Brand",
        "verdict": "UNSURE",
        "evidence": [],
        "scan_coverage": [],
        "flags": [],
    }
    candidates = []
    sources = _source_files(folder)
    if not sources:
        gate["flags"].append("No downloaded tender documents found")

    for path in sources:
        if path.suffix.lower() not in READABLE_SUFFIXES:
            gate["flags"].append(f"{path.name}: not read ({path.suffix or 'unknown type'})")
            gate["scan_coverage"].append({"file": path.name, "status": "NOT_READ", "pages": 0})
            continue
        try:
            pages, notes = _read_pages(path)
            gate["scan_coverage"].append({"file": path.name, "status": "READ", "pages": len(pages), "notes": notes})
            empty_pages = [str(page.get("page", "?")) for page in pages if not _compact(page.get("text", ""))]
            if empty_pages:
                gate["flags"].append(f"{path.name}: unreadable page(s) {', '.join(empty_pages)}")
            for page in pages:
                text = page.get("text", "")
                for candidate, quote, confidence in _candidate_matches(text):
                    # A make named only to describe equipment already installed is a
                    # compatibility reference, not a required make for the tendered item.
                    compatibility_reference = bool(re.search(
                        r"\bcompatib(?:le|ility)\b.{0,160}\b(?:existing|installed)\b", quote, re.I
                    ))
                    entry = {
                        "brand": candidate,
                        "file": path.name,
                        "page": page.get("page", 1),
                        "quote": quote,
                        "confidence": confidence,
                        "relation": "referenced_equipment" if compatibility_reference else "brand_requirement",
                        "alternatives_wording": bool(ALTERNATIVE_RE.search(quote)),
                    }
                    candidates.append(entry)
        except Exception as exc:
            gate["flags"].append(f"{path.name}: could not be read ({type(exc).__name__})")
            gate["scan_coverage"].append({"file": path.name, "status": "ERROR", "pages": 0})

    # Deduplicate repeated table rows without hiding evidence from different pages/files.
    seen, unique = set(), []
    for item in candidates:
        # A table can expose the same name through both a list matcher and a
        # single-name matcher.  One source quote for that name/page is enough.
        key = (item["brand"].casefold(), item["file"], item["page"], item["relation"])
        if key not in seen:
            seen.add(key)
            unique.append(item)
    gate["evidence"] = unique

    requirements = [e for e in unique if e["relation"] == "brand_requirement"]
    strong_other = [e for e in requirements if e["confidence"] == "strong" and e["brand"].casefold() != OWNER_BRAND.casefold()]
    uncertain_other = [e for e in requirements if e["confidence"] != "strong" and e["brand"].casefold() != OWNER_BRAND.casefold()]
    rico_present = any(e["brand"].casefold() == OWNER_BRAND.casefold() for e in requirements)

    if gate["flags"] or uncertain_other:
        gate["verdict"] = "UNSURE"
        gate["reason"] = "Unread document/page or ambiguous brand-context text needs human review"
    elif rico_present and strong_other:
        gate["verdict"] = "PASS"
        gate["reason"] = "RICO is explicitly among the named makes/brands"
    elif strong_other and any(e["alternatives_wording"] for e in strong_other):
        gate["verdict"] = "ALTERNATIVES ALLOWED"
        gate["reason"] = "Another named brand appears with alternatives wording"
    elif strong_other:
        gate["verdict"] = "BRAND-LOCKED"
        gate["reason"] = "Another named brand appears without alternatives wording"
    else:
        gate["verdict"] = "PASS"
        gate["reason"] = "No non-RICO named brand found in the readable downloaded documents"

    gate["summary"] = {
        "files_found": len(sources),
        "files_read": sum(x["status"] == "READ" for x in gate["scan_coverage"]),
        "pages_read": sum(x.get("pages", 0) for x in gate["scan_coverage"]),
        "brand_evidence": len(unique),
    }
    (folder / GATE_NAME).write_text(json.dumps(gate, indent=2, ensure_ascii=False), encoding="utf-8")
    return gate


def main():
    parser = argparse.ArgumentParser(description="Run Task 6 Gate 1 Brand for one tender folder")
    parser.add_argument("--folder", required=True)
    args = parser.parse_args()
    gate = evaluate_brand_gate(args.folder)
    print(json.dumps({"verdict": gate["verdict"], "reason": gate["reason"], "evidence": gate["evidence"],
                      "flags": gate["flags"], "output": str(Path(args.folder) / GATE_NAME)}, indent=2))


if __name__ == "__main__":
    main()
