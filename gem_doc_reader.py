"""
TASK 4 - READ THE TENDER DOCUMENTS

For one tender folder (data/tenders/<bid no>/) this:
  4.2  reads the tender PDF page by page (OCR for scanned pages) and saves the text with page numbers
  4.3  finds every hyperlink in the tender PDF and downloads the linked documents (BOQ, Technical
       Specification, ATC, Integrity Pact, ...) into the same folder - EXCEPT the links in SKIP_RULES
  4.4  never stops on a bad link: it records why it failed and flags it in the result

Outputs inside the tender folder:
  text/<file>.pages.json   [{page, method, chars, text}]   (method: text | ocr | empty)
  text/<file>.txt          the same text, with "===== PAGE n =====" markers
  documents.json           everything below in one place (the app / later gates read this)

Run by hand (reads only, no download):
    .venv\\Scripts\\python.exe gem_doc_reader.py --folder "data\\tenders\\GEM_2026_B_8155649" --no-download
With download (opens a headless browser just to fetch the links):
    .venv\\Scripts\\python.exe gem_doc_reader.py --folder "data\\tenders\\GEM_2026_B_8155649"
"""

import argparse
import io
import json
import os
import re
import sys
import zipfile
from datetime import datetime
from pathlib import Path
from urllib.parse import urljoin

BASE_DIR = Path(__file__).resolve().parent

# ---------------------------------------------------------------------------------------------
# Links that must NEVER be downloaded. Edit freely - add a line to skip more.
# Matching is loose: the link text, the URL and the words around the link are lower-cased and
# stripped of everything except letters/digits, then searched for these strings. So only the
# English part matters (the Hindi text in GeM PDFs is often garbled when copied).
# ---------------------------------------------------------------------------------------------
SKIP_RULES = [
    ("Public Procurement Policy OM (MSE / Make in India)", "OM_No.1_4_2021_PPD_dated_18.05.2023"),
    ("GeM category specification", "As per GeM Category Specification"),
    ("GeM General Terms and Conditions", "This Bid is also governed by the General Terms and Conditions"),
]

# Reference websites quoted in tenders (status pages, standards look-ups): web pages, not tender documents
INFO_HOSTS = ("manakonline.in", "services.bis.gov.in", "bis.gov.in")

OCR_MIN_CHARS = 25          # a page with fewer text characters than this is treated as scanned
OCR_DPI = 200
DOC_TYPES = ("pdf", "octet-stream", "msword", "officedocument", "zip", "excel", "rar", "image/")


def norm(s):
    return re.sub(r"[^a-z0-9]+", "", (s or "").lower())


def now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def safe_filename(name):
    return re.sub(r"[^A-Za-z0-9._-]+", "_", name).strip("._") or "file"


# ---------------------------------------------------------------------------------------------
# 4.2  page-by-page text with OCR fallback
# ---------------------------------------------------------------------------------------------
def _ocr_available():
    try:
        import pytesseract
        pytesseract.get_tesseract_version()
        return True
    except Exception:
        return False


def _ocr_page(page):
    import pytesseract
    from PIL import Image
    pix = page.get_pixmap(dpi=OCR_DPI)
    img = Image.open(io.BytesIO(pix.tobytes("png")))
    return pytesseract.image_to_string(img, lang=os.environ.get("GEM_OCR_LANG", "eng"))


def read_pdf_pages(pdf_path, ocr=True):
    """Returns (pages, notes). pages = [{page, method, chars, text}]."""
    import fitz
    pages, notes = [], []
    can_ocr = ocr and _ocr_available()
    if ocr and not can_ocr:
        notes.append("OCR engine (Tesseract) not found - scanned pages could not be read")
    doc = fitz.open(str(pdf_path))
    try:
        for i, pg in enumerate(doc, start=1):
            text = (pg.get_text("text") or "").strip()
            method = "text"
            if len(text) < OCR_MIN_CHARS:
                method = "empty"
                if can_ocr:
                    try:
                        ocr_text = (_ocr_page(pg) or "").strip()
                        if len(ocr_text) > len(text):
                            text, method = ocr_text, "ocr"
                    except Exception as e:
                        notes.append(f"page {i}: OCR failed ({type(e).__name__})")
            if method == "empty" and len(text) >= 5:
                method = "text"          # short but genuine page (e.g. a one-line form page)
            pages.append({"page": i, "method": method, "chars": len(text), "text": text})
    finally:
        doc.close()
    return pages, notes


def read_image_pages(path):
    if not _ocr_available():
        return [{"page": 1, "method": "empty", "chars": 0, "text": ""}], ["OCR engine (Tesseract) not found - image could not be read"]
    import pytesseract
    from PIL import Image
    text = (pytesseract.image_to_string(Image.open(path), lang=os.environ.get("GEM_OCR_LANG", "eng")) or "").strip()
    return [{"page": 1, "method": "ocr" if text else "empty", "chars": len(text), "text": text}], ["image file read by OCR, shown as page 1"]


def read_docx_pages(path):
    """A Word file has no fixed pages: the whole text is returned as page 1."""
    with zipfile.ZipFile(path) as z:
        xml = z.read("word/document.xml").decode("utf8", "ignore")
    xml = re.sub(r"</w:p>", "\n", xml)
    text = re.sub(r"<[^>]+>", "", xml)
    text = re.sub(r"&amp;", "&", text).strip()
    return [{"page": 1, "method": "text", "chars": len(text), "text": text}], ["Word file: no page numbers, shown as page 1"]


def save_text(folder, file_name, pages):
    tdir = Path(folder) / "text"
    tdir.mkdir(exist_ok=True)
    stem = Path(file_name).name
    (tdir / f"{stem}.pages.json").write_text(json.dumps(pages, indent=1, ensure_ascii=False), encoding="utf-8")
    with open(tdir / f"{stem}.txt", "w", encoding="utf-8") as f:
        for p in pages:
            f.write(f"\n===== PAGE {p['page']} ({p['method']}) =====\n{p['text']}\n")


# ---------------------------------------------------------------------------------------------
# 4.3  hyperlinks
# ---------------------------------------------------------------------------------------------
URL_RE = re.compile(r"https?://[^\s<>\"')\]]+", re.I)


def extract_links(pdf_path):
    """Every hyperlink in the PDF: [{page, text, context, href}] (clickable links + printed URLs)."""
    import fitz
    out, seen = [], set()
    doc = fitz.open(str(pdf_path))
    try:
        for i, pg in enumerate(doc, start=1):
            for ln in pg.get_links():
                uri = (ln.get("uri") or "").strip()
                if not uri or ln.get("kind") != fitz.LINK_URI:
                    continue
                r = fitz.Rect(ln["from"])
                text = " ".join((pg.get_textbox(r) or "").split())
                wide = fitz.Rect(0, max(r.y0 - 14, 0), pg.rect.width, min(r.y1 + 14, pg.rect.height))
                context = " ".join((pg.get_textbox(wide) or "").split())
                key = (i, uri, text)
                if key in seen:
                    continue
                seen.add(key)
                out.append({"page": i, "text": text, "context": context, "href": uri})
            # printed URLs that are not clickable
            page_text = pg.get_text("text") or ""
            known = {l["href"] for l in out if l["page"] == i}
            for m in URL_RE.finditer(page_text):
                u = m.group(0).rstrip(".,;")
                if u not in known:
                    known.add(u)
                    s = max(m.start() - 120, 0)
                    out.append({"page": i, "text": u, "context": " ".join(page_text[s:m.end() + 60].split()),
                                "href": u})
    finally:
        doc.close()
    return out


def skip_reason(link):
    """None if the link may be downloaded, else the reason it must not be."""
    href = link.get("href", "")
    if not href.lower().startswith(("http://", "https://")):
        return "not a web link"
    if any(h in href.lower().split("/")[2] for h in INFO_HOSTS):
        return "reference website, not a tender document"
    # judge by the link's own text and URL first; surrounding words only when the link text is empty/short
    hay = norm(link.get("text", "")) + "|" + norm(href)
    if len(norm(link.get("text", ""))) < 12:
        hay += "|" + norm(link.get("context", ""))
    for label, phrase in SKIP_RULES:
        if norm(phrase) and norm(phrase) in hay:
            return f"skipped by rule: {label}"
    return None


def doc_label(link):
    hay = (link.get("context", "") + " " + link.get("text", "")).lower() + " " + link.get("href", "").lower()
    if "buyback" in hay or "buy-back" in hay or "buy back" in hay:
        return "Buyback"
    if "atc" in hay.split("document")[0][-60:] or "buyer uploaded atc" in hay or "bid specific atc" in hay:
        return "ATC"
    if "tech spec" in hay:
        return "TechSpec"
    if "boq" in hay:
        return "BOQ"
    if "integrity" in hay:
        return "IntegrityPact"
    return "Linked"


def _fname_from_response(headers, url, body):
    m = re.search(r'filename\*?=(?:UTF-8\'\')?"?([^";]+)"?', headers.get("content-disposition", "") or "", re.I)
    name = m.group(1) if m else url.split("?")[0].rstrip("/").split("/")[-1]
    if not m:
        q = re.search(r"fileDownloadPath=([^&]+)", url)       # GeM 'slafds' links keep the real name here
        if q:
            name = q.group(1).rstrip("/").split("/")[-1]
    if "." not in name:
        name += ".pdf" if body[:5] == b"%PDF-" else ""
    return safe_filename(name)


def download_linked_docs(request_ctx, links, folder, log=print):
    """request_ctx = playwright `context.request`. Returns a record per distinct link."""
    folder = Path(folder)
    records, done_urls = [], {}
    n_saved = 0
    for ln in links:
        rec = {"page": ln["page"], "text": ln["text"], "href": ln["href"]}
        why = skip_reason(ln)
        if why:
            rec.update(action="SKIPPED_RULE" if why.startswith("skipped by rule") else "SKIPPED", reason=why)
            records.append(rec)
            continue
        if ln["href"] in done_urls:
            rec.update(action=done_urls[ln["href"]]["action"], reason="same link as earlier one",
                       saved_path=done_urls[ln["href"]].get("saved_path", ""))
            records.append(rec)
            continue
        try:
            resp = request_ctx.get(ln["href"], timeout=60_000)
            body = resp.body()
            ctype = (resp.headers.get("content-type", "") or "").lower()
            if resp.ok and (body[:5] == b"%PDF-" or (any(t in ctype for t in DOC_TYPES))):
                n_saved += 1
                name = _fname_from_response(resp.headers, ln["href"], body)
                dest = folder / f"{doc_label(ln)}_{n_saved}_{name}"
                dest.write_bytes(body)
                rec.update(action="DOWNLOADED", saved_path=str(dest), bytes=len(body))
                log(f"  downloaded {dest.name} ({len(body)} bytes)")
            elif resp.ok and "html" in ctype:
                rec.update(action="FAILED", reason="returned a web page, not a document (login required or link expired?)")
            else:
                rec.update(action="FAILED", reason=f"HTTP {resp.status}, type '{ctype}'")
        except Exception as e:
            rec.update(action="FAILED", reason=f"{type(e).__name__}: {str(e)[:100]}")
        done_urls[ln["href"]] = rec
        records.append(rec)
    return records


# ---------------------------------------------------------------------------------------------
# Whole folder
# ---------------------------------------------------------------------------------------------
def find_tender_pdf(folder):
    c = sorted(Path(folder).glob("*_TenderDoc.pdf")) or sorted(Path(folder).glob("*TenderDoc*.pdf"))
    return c[0] if c else None


def process_folder(folder, request_ctx=None, download=True, log=print):
    """request_ctx: playwright context.request (needed only when download=True)."""
    folder = Path(folder)
    result = {"folder": str(folder), "processed": now(), "documents": [], "links": [], "flags": []}
    tender = find_tender_pdf(folder)
    if not tender:
        result["flags"].append("tender PDF not found in folder")
        _save(folder, result)
        return result

    # 4.2 - tender document
    def read_one(path, role):
        entry = {"file": path.name, "role": role}
        try:
            if path.suffix.lower() == ".pdf":
                pages, notes = read_pdf_pages(path)
            elif path.suffix.lower() in (".jpg", ".jpeg", ".png", ".tif", ".tiff", ".bmp"):
                pages, notes = read_image_pages(path)
            elif path.suffix.lower() == ".docx":
                pages, notes = read_docx_pages(path)
            else:
                entry.update(status="NOT_READ", note=f"{path.suffix or 'unknown type'} files are saved but not read yet")
                result["flags"].append(f"{path.name}: saved but not read ({path.suffix})")
                return entry
            save_text(folder, path.name, pages)
            n_ocr = sum(p["method"] == "ocr" for p in pages)
            n_empty = sum(p["method"] == "empty" for p in pages)
            entry.update(status="READ", pages=len(pages), ocr_pages=n_ocr, empty_pages=n_empty, notes=notes)
            if n_empty:
                result["flags"].append(f"{path.name}: {n_empty} page(s) have no readable text")
            for nt in notes:
                if "OCR engine" in nt:
                    result["flags"].append(f"{path.name}: {nt}")
        except Exception as e:
            entry.update(status="ERROR", note=f"{type(e).__name__}: {str(e)[:150]}")
            result["flags"].append(f"{path.name}: could not be read ({type(e).__name__})")
        return entry

    log(f"Reading {tender.name}")
    result["documents"].append(read_one(tender, "tender"))

    # 4.3 / 4.4 - links
    try:
        links = extract_links(tender)
    except Exception as e:
        links = []
        result["flags"].append(f"links could not be extracted ({type(e).__name__})")

    if download and request_ctx is not None:
        records = download_linked_docs(request_ctx, links, folder, log=log)
    else:
        records = []
        for ln in links:
            why = skip_reason(ln)
            records.append({"page": ln["page"], "text": ln["text"], "href": ln["href"],
                            "action": ("SKIPPED_RULE" if why and why.startswith("skipped by rule") else
                                       "SKIPPED" if why else "NOT_DOWNLOADED"),
                            "reason": why or "download switched off"})
    result["links"] = records

    for r in records:
        if r["action"] == "FAILED":
            result["flags"].append(f"linked document not downloaded: '{(r['text'] or r['href'])[:80]}' (p.{r['page']}) - {r['reason']}")

    # read what was downloaded
    for r in records:
        if r["action"] == "DOWNLOADED":
            p = Path(r["saved_path"])
            result["documents"].append(read_one(p, p.name.split("_")[0]))

    counts = {k: sum(r["action"] == k for r in records) for k in ("DOWNLOADED", "SKIPPED_RULE", "FAILED")}
    result["summary"] = {
        "pages": sum(d.get("pages", 0) for d in result["documents"]),
        "ocr_pages": sum(d.get("ocr_pages", 0) for d in result["documents"]),
        "links_found": len(records), "links_downloaded": counts["DOWNLOADED"],
        "links_skipped_by_rule": counts["SKIPPED_RULE"], "links_failed": counts["FAILED"],
        "flags": len(result["flags"]),
    }
    _save(folder, result)
    return result


def _save(folder, result):
    (Path(folder) / "documents.json").write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--folder", required=True)
    ap.add_argument("--no-download", action="store_true")
    args = ap.parse_args()
    if args.no_download:
        res = process_folder(args.folder, download=False)
    else:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            ctx = browser.new_context()
            res = process_folder(args.folder, request_ctx=ctx.request, download=True)
            browser.close()
    print(json.dumps(res.get("summary", {}), indent=2))
    for f in res["flags"]:
        print("FLAG:", f)


if __name__ == "__main__":
    main()
