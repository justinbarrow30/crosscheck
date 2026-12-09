"""Checks for the database and for restarting an interrupted import.

Needs no API key: a stand-in for the model answers the sorting questions with
simple rules and counts how often it is asked. Everything is written to a
temporary folder, so the real workspace and saved model answers are untouched.

Run: python -m tests.test_db
"""
import hashlib
import json
import pathlib
import re
import tempfile
import threading
import types

from crosscheck import app
from crosscheck import db
from crosscheck import extract

ROOT = pathlib.Path(__file__).parent / "fixtures"


class Crash(BaseException):
    """Stands in for the app being killed in the middle of an import."""


class FakeModel:
    """Looks enough like the real client for extract.cached_call()."""

    def __init__(self, stop_after=None):
        self.answered, self.stop_after = [], stop_after
        self.lock = threading.Lock()           # four documents are processed at once
        self.messages = types.SimpleNamespace(create=self.create)

    def create(self, model, max_tokens, messages):
        prompt = messages[0]["content"]
        with self.lock:
            if self.stop_after is not None and len(self.answered) >= self.stop_after:
                raise Crash()
            self.answered.append(prompt)
        if prompt.startswith("Below is the start of a document"):
            text = " ".join(prompt.split("<document>")[1].split())
            label = ("questionnaire" if "QUESTIONNAIRE" in text else "dpa" if "ADDENDUM" in text
                     else "policy" if "POLICY" in text else "other")
            who = re.search(r'and (.+?) \("Customer"\)|Requested by: (.+?) Completed by', text)
            reply = json.dumps({"label": label, "customer": (who.group(1) or who.group(2)) if who else None})
        elif prompt.startswith("You are reading one contract document"):
            reply = json.dumps({"role": "dpa", "role_quote": "ADDENDUM", "signed_status": "unknown",
                                "signed_quote": None, "effective_date": None, "date_quote": None,
                                "amends": None, "amends_quote": None})
        else:
            reply = "[]"                       # extraction: no statements, which is enough here
        return types.SimpleNamespace(content=[types.SimpleNamespace(type="text", text=reply)],
                                     usage=types.SimpleNamespace(input_tokens=1, output_tokens=1))


def rows(sql, *args):
    with db.open_db() as con:
        return con.execute(sql, args).fetchall()


with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
    db.WORK = pathlib.Path(folder)                     # a throwaway database and file store
    extract.CACHE = pathlib.Path(folder) / "cache"     # and throwaway saved answers
    db.setup()
    loose = (ROOT / "customers/quillpad/contract.txt").read_bytes()   # same bytes as a file inside the zip
    uploads = [("sample_drop.zip", (ROOT / "sample_drop.zip").read_bytes()),
               ("desktop/loose copy.txt", loose)]

    # --- 1. The app stops in the middle of an import -------------------------
    import_id = db.new_import(uploads)
    first = FakeModel(stop_after=5)
    try:
        app.run_job(import_id, first)
        raise SystemExit("the simulated crash did not happen")
    except Crash:
        pass
    assert db.get_import(import_id)["state"] == "running", "a cut-off import must still count as running"
    assert db.unfinished_imports() == [import_id], "the cut-off import was not found for restart"
    assert len(first.answered) == 5

    # --- 2. The app starts again and finishes it -----------------------------
    second = FakeModel()
    app.run_job(import_id, second)
    job = db.get_import(import_id)
    assert job["state"] == "done", job.get("error")
    assert not set(first.answered) & set(second.answered), "a finished model call was repeated after restart"
    # 14 sorting + 13 statement extraction + 7 obligation readings (one per contract; added in Phase 1)
    # + 7 document-details readings (one per contract; added in Phase 3)
    assert len(first.answered) + len(second.answered) == 41, len(first.answered) + len(second.answered)
    counted = {k: job["model"][k] for k in ("calls", "reused", "tokens")}   # by_model (cost breakdown) added 2026-12-08
    assert counted == {"calls": 36, "reused": 5, "tokens": 72}, job["model"]
    details = rows("select doc_role, details_status from documents where label in ('contract', 'dpa')")
    assert [tuple(d) for d in details] == [("dpa", "model")] * 7, [tuple(d) for d in details]
    assert db.unfinished_imports() == []
    assert not (db.WORK / "uploads" / str(import_id)).exists(), "temporary upload copies were not removed"

    # --- 3. Every file received has a row, and the counts add up -------------
    files = rows("select * from files where import_id = ?", import_id)
    outcomes = {}
    for f in files:
        outcomes[f["outcome"]] = outcomes.get(f["outcome"], 0) + 1
    assert len(files) == 18 == job["coverage"]["received"], "files rows do not match files received"
    assert outcomes == {"stored": 14, "duplicate": 2, "unsupported": 1, "unreadable": 1}, outcomes

    # --- 4. A duplicate keeps its own location and points at the same document
    for f in [f for f in files if f["outcome"] == "duplicate"]:
        original = rows("select * from files where import_id = ? and sha256 = ? and outcome = 'stored'",
                        import_id, f["sha256"])
        assert len(original) == 1 and original[0]["document_id"] == f["document_id"], f["name"]
        assert original[0]["name"] != f["name"], "the duplicate lost its own location"
    assert any(f["name"] == "desktop/loose copy.txt" and f["outcome"] == "duplicate" for f in files)

    # --- 5. Originals are kept unchanged; pages and customers are recorded ---
    documents = rows("select * from documents")
    assert len(documents) == 14
    for d in documents:
        assert not pathlib.Path(d["stored_path"]).is_absolute(), "a stored path depends on this machine"
        kept = db.stored_file(d["stored_path"]).read_bytes()
        assert hashlib.sha256(kept).hexdigest() == d["sha256"], "a stored original does not match its fingerprint"
        pages = rows("select * from pages where document_id = ? order by page", d["id"])
        assert pages and pages[-1]["end_pos"] == len(d["text"]), "pages do not cover the whole text"
        assert d["sort_status"] == "done" and d["extract_status"] in ("done", "not_needed")
        assert db.document_text(d["sha256"][:16]) == d["text"]
    assert len(rows("select * from customers")) == 7
    assert len(rows("select * from documents where customer_id is null")) == 1    # the policy

    # --- 6. Doing it again does not double anything --------------------------
    app.run_job(import_id, FakeModel(stop_after=0))        # would crash if it asked the model anything
    assert len(rows("select * from files where import_id = ?", import_id)) == 18
    again = db.new_import(uploads)                          # the same files dropped a second time
    app.run_job(again, FakeModel(stop_after=0))
    assert db.get_import(again)["state"] == "done"
    assert len(rows("select * from documents")) == 14, "the same content was stored twice"
    assert len(rows("select * from files")) == 36
    assert db.latest_import() == again

print("ok: interrupted import finished without repeating model calls; 18 files accounted for;",
      "duplicates keep their location; originals kept unchanged")
