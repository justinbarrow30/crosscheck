"""Ingest step: turn whatever the user dropped in into a clean list of documents.

Plain code only, no model. For every file (zips are opened first) it:
  - reads the text (txt, md, pdf, docx),
  - fingerprints the content so the same document is never processed twice,
  - records a reason for anything it could not use.

collect() returns two lists: documents to process, and files that were skipped.
"""
import hashlib
import io
import pathlib
import re
import zipfile

MAX_BYTES = 20_000_000          # ignore any single file larger than 20 MB
PARSER = "1"                  # raise this when read_text() changes how text is produced
SUFFIXES = {"inc", "ltd", "llc", "corp", "corporation", "co", "company",
            "limited", "gmbh", "plc", "sa", "bv", "ag"}


def read_text(name, data):
    """Return the text inside one file, or raise ValueError saying why not."""
    kind = pathlib.PurePosixPath(name).suffix.lower()
    if kind in (".txt", ".md"):
        try:
            return data.decode("utf-8-sig")
        except UnicodeDecodeError:
            return data.decode("cp1252", errors="replace")
    if kind == ".pdf":
        from pypdf import PdfReader
        pages = PdfReader(io.BytesIO(data)).pages
        # "\f" (form feed) marks each page break, so a quote can be traced to its page.
        return "\f".join(page.extract_text() or "" for page in pages)
    if kind == ".docx":
        import docx
        doc = docx.Document(io.BytesIO(data))
        parts = [p.text for p in doc.paragraphs]
        for table in doc.tables:
            for row in table.rows:
                parts.append(" | ".join(cell.text for cell in row.cells))
        return "\n".join(parts)
    raise ValueError(f"file type {kind or '(none)'} is not supported")


def skip(skipped, name, kind, reason, data=None):
    """Record a file that will not be processed. Every file received ends up
    either as a document or here, so nothing disappears without a reason.
    kind is one of: duplicate, unsupported, unreadable, too_large, damaged."""
    entry = {"name": name, "kind": kind, "reason": reason}
    if data is not None:
        entry["sha256"], entry["size"] = hashlib.sha256(data).hexdigest(), len(data)
    skipped.append(entry)


def unpack(uploads, skipped):
    """Yield (name, bytes) for every real file, looking inside zips.
    Zips are read in memory. A file inside a zip is named "zip name > path"."""
    for name, data in uploads:
        if not name.lower().endswith(".zip"):
            yield name, data
            continue
        try:
            archive = zipfile.ZipFile(io.BytesIO(data))
        except zipfile.BadZipFile:
            skip(skipped, name, "damaged", "zip file is damaged", data)
            continue
        for info in archive.infolist():
            base = pathlib.PurePosixPath(info.filename).name
            if info.is_dir() or base.startswith(".") or info.filename.startswith("__MACOSX/"):
                continue                      # folders and hidden system files
            inner = f"{name} > {info.filename}"
            if info.file_size > MAX_BYTES:
                skip(skipped, inner, "too_large", "larger than 20 MB")
                continue
            try:
                yield inner, archive.read(info)
            except Exception as err:          # password-protected or corrupt entry
                skip(skipped, inner, "damaged", f"could not open: {err}")


def collect(uploads):
    """uploads is a list of (file name, bytes).
    Returns (docs, skipped).
    Each doc is {"name", "sha256", "hash", "size", "data", "text", "pages"}:
      sha256  the full fingerprint of the original bytes
      hash    its first 16 characters, used as a short id
      data    the original bytes, so the original file can be kept
      pages   one entry per page: where it starts and ends in the text and
              whether anything readable was found on it"""
    docs, skipped, seen = [], [], {}
    for name, data in unpack(uploads, skipped):
        if len(data) > MAX_BYTES:
            skip(skipped, name, "too_large", "larger than 20 MB")
            continue
        sha256 = hashlib.sha256(data).hexdigest()
        if sha256 in seen:
            skip(skipped, name, "duplicate", f"duplicate of {seen[sha256]}", data)
            continue
        try:
            text = read_text(name, data)
        except ValueError as err:
            skip(skipped, name, "unsupported", str(err), data)
            continue
        except Exception as err:              # a damaged pdf or docx
            skip(skipped, name, "unreadable", f"could not read: {type(err).__name__}", data)
            continue
        if len(text.strip()) < 20:
            skip(skipped, name, "unreadable", "no readable text (scanned image?)", data)
            continue
        seen[sha256] = name
        doc = {"name": name, "sha256": sha256, "hash": sha256[:16], "size": len(data),
               "data": data, "text": text, "pages": page_spans(name, text)}
        doc["blank_pages"] = [p["page"] for p in doc["pages"] if not p["readable"]]
        docs.append(doc)
    return docs, skipped


def page_spans(name, text):
    """Where each page starts and ends in the text. Only PDFs have real pages
    (marked by "\f"); any other file counts as one page."""
    parts = text.split("\f") if name.lower().endswith(".pdf") else [text]
    spans, start = [], 0
    for number, part in enumerate(parts, 1):
        spans.append({"page": number, "start": start, "end": start + len(part),
                      "readable": bool(part.strip())})
        start += len(part) + 1                # + 1 for the page-break character
    return spans


def legal_form(customer):
    """'Willowmere Payroll GmbH' -> 'gmbh'; 'Willowmere Payroll' -> ''."""
    words, form = re.findall(r"[a-z0-9]+", customer.lower()), []
    while len(words) > 1 and words[-1] in SUFFIXES:
        form.insert(0, words.pop())
    return " ".join(form)


def slug(customer):
    """'Quillpad Software Ltd.' -> 'quillpad-software', so the same customer
    groups together even when one document drops the 'Ltd.'."""
    words = re.findall(r"[a-z0-9]+", customer.lower())
    while len(words) > 1 and words[-1] in SUFFIXES:
        words.pop()
    return "-".join(words)
