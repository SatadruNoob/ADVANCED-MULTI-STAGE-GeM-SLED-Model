"""Task 7: Gate 2 keyword check with page/file evidence.

The gate deliberately matches only the battery terms specified by the tender manager.
It records an explicit exclusion (for example, ``VRLA not acceptable``) separately so
that it cannot incorrectly block an otherwise suitable tender.
"""

import argparse
import json
import re
from datetime import datetime
from pathlib import Path

from gem_brand_gate import _compact, _read_pages, _source_files, READABLE_SUFFIXES


GATE_NAME = "keyword_gate.json"
KEYWORDS = {
    "Tubular": re.compile(r"\btubular\b", re.I),
    # The final boundary is essential: IS 1652 and IS 16510 must not match.
    "IS 1651": re.compile(r"\bIS\s*:?\s*1651\b(?:\s*:\s*\d{4}\b)?", re.I),
    "VRLA": re.compile(r"\bVRLA\b", re.I),
    "SMF": re.compile(r"\bSMF\b", re.I),
    "Sealed Maintenance Free": re.compile(r"\bsealed[\s-]+maintenance[\s-]+free\b", re.I),
}
NEGATIVE_RE = re.compile(
    r"\b(?:non[\s-]+(?:vrla|smf)|not\s+(?:acceptable|allowed|permitted|required|eligible|admissible|applicable)|"
    r"(?:shall|must|should|will|is|are|be)\s+not\b|prohibited|disallowed|excluded|"
    r"not\s+to\s+be\s+used|without\s+(?:using\s+)?)\b",
    re.I,
)


def _now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _sentence(text, start, end):
    """Return the containing clause, giving negation enough context to be meaningful."""
    left = max(text.rfind(".", 0, start), text.rfind(";", 0, start), text.rfind("\n", 0, start)) + 1
    stops = [p for p in (text.find(".", end), text.find(";", end), text.find("\n", end)) if p != -1]
    right = min(stops) if stops else len(text)
    return _compact(text[left:right])


def _quote(text, start, end):
    return _compact(text[max(0, start - 260):min(len(text), end + 260)])[:1500]


def _is_explicitly_excluded(clause, keyword):
    """True only for clear negative language in the same clause as the hit."""
    if re.search(rf"\b(?:no|not|without|exclude(?:d|))\b.{{0,80}}{keyword.pattern}", clause, re.I):
        return True
    return bool(NEGATIVE_RE.search(clause))


def evaluate_keyword_gate(folder):
    """Scan all downloaded readable documents and write ``keyword_gate.json``.

    ``BLOCKED`` means at least one true-positive restricted keyword.  ``CLEAR`` means
    none was found.  ``UNSURE`` retains the evidence but requires review because some
    downloaded content could not be read.
    """
    folder = Path(folder)
    gate = {
        "schema_version": 1,
        "created": _now(),
        "folder": str(folder),
        "gate": "Gate 2 Keywords",
        "verdict": "UNSURE",
        "evidence": [],
        "excluded_evidence": [],
        "scan_coverage": [],
        "flags": [],
    }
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
                for label, pattern in KEYWORDS.items():
                    for match in pattern.finditer(text):
                        clause = _sentence(text, match.start(), match.end())
                        item = {
                            "keyword": label,
                            "matched_text": match.group(0),
                            "file": path.name,
                            "page": page.get("page", 1),
                            "quote": _quote(text, match.start(), match.end()),
                        }
                        if _is_explicitly_excluded(clause, pattern):
                            item["reason"] = "explicitly excluded in the same clause"
                            gate["excluded_evidence"].append(item)
                        else:
                            gate["evidence"].append(item)
        except Exception as exc:
            gate["flags"].append(f"{path.name}: could not be read ({type(exc).__name__})")
            gate["scan_coverage"].append({"file": path.name, "status": "ERROR", "pages": 0})

    # Repeated PDF table content can contain identical hits.  Preserve separate files/pages.
    for field in ("evidence", "excluded_evidence"):
        seen, unique = set(), []
        for item in gate[field]:
            key = (item["keyword"], item["file"], item["page"], item["quote"])
            if key not in seen:
                seen.add(key)
                unique.append(item)
        gate[field] = unique

    if gate["flags"]:
        gate["verdict"] = "UNSURE"
        gate["reason"] = "Downloaded document/page could not be read; review is required"
    elif gate["evidence"]:
        gate["verdict"] = "BLOCKED"
        gate["reason"] = "Restricted battery keyword found"
    else:
        gate["verdict"] = "CLEAR"
        gate["reason"] = "No true-positive restricted keyword found"

    gate["summary"] = {
        "files_found": len(sources),
        "files_read": sum(x["status"] == "READ" for x in gate["scan_coverage"]),
        "pages_read": sum(x.get("pages", 0) for x in gate["scan_coverage"]),
        "true_positive_hits": len(gate["evidence"]),
        "excluded_hits": len(gate["excluded_evidence"]),
    }
    (folder / GATE_NAME).write_text(json.dumps(gate, indent=2, ensure_ascii=False), encoding="utf-8")
    return gate


def main():
    parser = argparse.ArgumentParser(description="Run Task 7 Gate 2 Keywords for one tender folder")
    parser.add_argument("--folder", required=True)
    args = parser.parse_args()
    gate = evaluate_keyword_gate(args.folder)
    print(json.dumps({"verdict": gate["verdict"], "reason": gate["reason"], "evidence": gate["evidence"],
                      "excluded_evidence": gate["excluded_evidence"], "flags": gate["flags"],
                      "output": str(Path(args.folder) / GATE_NAME)}, indent=2))


if __name__ == "__main__":
    main()
