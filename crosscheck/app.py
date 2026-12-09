"""Crosscheck web app: an obligations register built from dropped-in contracts.

Run:   python -m crosscheck      then open http://localhost:8000

What happens to a drop (run_job and process, below):
  0. db.new_import()      the dropped files are written to disk and an import
                          row is created, so the work survives a restart      (plain code)
  1. ingest.collect()     read text, skip duplicates, list unreadable files   (plain code)
     db.record_files()    one row per file, originals kept, pages recorded    (plain code)
  2. extract.classify()   label each document and name its customer           (model)
  3. extract.extract_text()  pull out the structured commitments              (model)
  4. evidence.locate() and confirm()  keep a statement only if its quote is in
     the file word for word and its number is written in that quote           (plain code)
  5. evidence.compare()    apply the rules and list the disagreements       (plain code)
  6. count every file: compared, waiting, kept, skipped, failed               (plain code)

For the obligations register, contract documents also go through:
  2b. contracts.describe() and check_details()  role, signed or draft, effective
      date and what it amends, each with a quote checked by code           (model + code)
  3b. obligations.read()     propose obligations, check them in code         (model + code)
  7. db.refresh()            link amendments, mark obligations an amendment may
                             replace, compare with the approved standard terms (plain code)

Questionnaire drafting (Phase 5, see drafting.py): /api/questionnaires loads a
customer's questionnaire and lists its questions (model + code check);
/api/questionnaire-items/<id>/draft drafts one answer from a keyword search
(model + code check); /api/questionnaire-items/<id>/decide records a person's
approval; /api/questionnaires/<id>/export gives a spreadsheet (CSV) in which
only approved answers appear in the "Approved answer" column.

The screen (app.html) is built around the register: /api/register for the table,
/api/obligations/<id> for one record, /api/obligations/<id>/review for a person's
decision, /api/review-queue and /api/coverage for the other views.

The work runs in a background thread. Progress and the result are stored in the
database (see db.py); the page asks /api/job/<id> for them. If the app stops
during an import, the import starts again when the app starts, and model
answers already received are reused rather than asked for again.
"""
import contextlib
import csv
import io
import datetime
import hashlib
import json
import os
import pathlib
import re
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed

from fastapi import Body, FastAPI, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, Response

from . import evidence
from . import db
from . import extract
from . import consistency
from . import contracts
from . import drafting
from . import incidents
from . import ingest
from . import obligations
from . import questions

ROOT = pathlib.Path(__file__).parent
TEMPLATES = ROOT / "templates"
SIDE = {"contract": "contract", "dpa": "contract", "questionnaire": "questionnaire"}
PROMPT_SIDE = {"contract": "contract", "dpa": "data processing agreement",
               "questionnaire": "security questionnaire"}


@contextlib.asynccontextmanager
async def lifespan(app):
    """Runs once when the app starts: make sure the tables exist, then pick up
    any import that was cut off when the app last stopped."""
    db.setup()
    # Loading the model library takes several seconds the first time. Do it now,
    # in the background, so the first import does not sit waiting for it.
    threading.Thread(target=lambda: __import__("anthropic"), daemon=True).start()
    for import_id in db.unfinished_imports():
        threading.Thread(target=run_job, args=(import_id,), daemon=True).start()
    yield


app = FastAPI(title="Crosscheck", lifespan=lifespan)


@app.get("/")
def page():
    return FileResponse(TEMPLATES / "app.html")


@app.post("/api/upload")
async def upload(files: list[UploadFile]):
    if not os.environ.get("ANTHROPIC_API_KEY"):
        raise HTTPException(500, "ANTHROPIC_API_KEY is not set where the server was started.")
    uploads = [(f.filename, await f.read()) for f in files]
    import_id = db.new_import(uploads)
    threading.Thread(target=run_job, args=(import_id,), daemon=True).start()
    return {"job": import_id}


@app.get("/api/job/{import_id}")
def job_status(import_id: int):
    job = db.get_import(import_id)
    if job is None:
        raise HTTPException(404, "no such job")
    return job


@app.get("/api/latest")
def latest():
    """The most recent import, so the page can show it (or its progress) on opening."""
    return {"job": db.latest_import()}


@app.get("/api/doc/{doc_hash}")
def doc_text(doc_hash: str):
    """The stored text of one document, for the evidence panel."""
    text = db.document_text(doc_hash) if re.fullmatch(r"[0-9a-f]{16}", doc_hash) else None
    if text is None:
        raise HTTPException(404, "no such document")
    return {"text": text}


@app.post("/api/review")
def review_finding(body: dict):
    """A person's verdict on one comparison finding: "confirmed", "wrong", or
    "clear" to undo. Stored in the database, so it survives a re-drop."""
    finding_id, status = str(body.get("id", "")), body.get("status")
    if not re.fullmatch(r"[0-9a-f]{12}", finding_id) or status not in ("confirmed", "wrong", "clear"):
        raise HTTPException(400, "bad review")
    db.set_finding_review(finding_id, status, body.get("reviewer"))
    return {"status": db.finding_reviews().get(finding_id)}


# ---- the obligations register --------------------------------------------------

@app.get("/api/register")
def register(customer: str = "", type: str = "", party: str = "", review: str = "active",
             nonstandard: str = "", q: str = "", standing: str = "", signed: str = "",
             t_op: str = "", t_value: str = "", t_unit: str = "", r_match: str = "", regions: str = ""):
    """The register table. Filters are checked in questions.check_filters; the exact
    ones run in the database query, time and region comparisons in code.
    Rows that cannot be compared with a time or region filter come back in
    "not_comparable" rather than being dropped."""
    raw = {"customer_id": customer, "type": type, "party": party, "review": review, "nonstandard": nonstandard,
           "text": q, "standing": standing, "signed": signed}
    if t_op or t_value or t_unit:
        raw["timing"] = {"operator": t_op, "value": t_value, "unit": t_unit}
    if r_match or regions:
        raw["regions"] = {"match": r_match, "regions": [r for r in regions.split(",") if r.strip()]}
    clean, why = questions.check_filters({k: v for k, v in raw.items() if v not in ("", None)},
                                         db.register_options()["all_customers"])
    if why:
        raise HTTPException(400, why)
    rows, not_comparable = questions.answer(clean)
    count = lambda status: sum(r["review_status"] == status for r in rows)
    return {"rows": rows, "not_comparable": not_comparable, "filters": questions.describe(clean), "counts": {
        "shown": len(rows), "confirmed": count("confirmed"), "corrected": count("corrected"),
        "unreviewed": count("unreviewed"), "rejected": count("rejected"),
        "check_failed": sum(r["check_status"] == "failed" for r in rows),
        "incomplete": sum(r["incomplete"] for r in rows),
        "possibly_superseded": sum(r["standing"] == "possibly_superseded" for r in rows),
        "superseded": sum(r["standing"] == "superseded" for r in rows),
        "draft": sum(r["signed_status"] == "draft" for r in rows),
        "nonstandard": sum(r["nonstandard"] == "yes" for r in rows)}}


@app.post("/api/ask")
def ask(body: dict = Body(...)):
    """The model turns a question into filters; code checks them against the
    question's words. Nothing is searched here: the page shows the filters,
    then asks /api/register with them."""
    if not os.environ.get("ANTHROPIC_API_KEY"):
        raise HTTPException(500, "ANTHROPIC_API_KEY is not set where the server was started.")
    import anthropic
    out = questions.interpret(body.get("question"), db.register_options()["all_customers"], anthropic.Anthropic())
    if "filters" in out:
        out["described"] = questions.describe(out["filters"])
    return out


@app.post("/api/incident")
def incident(body: dict = Body(...)):
    """Breach-notice deadlines for an incident: body {"customer_id", "timezone",
    "times": {"aware", "discovered", "confirmed"}} with local times."""
    try:
        return incidents.incident(body.get("customer_id"), body.get("times"), body.get("timezone"))
    except ValueError as err:
        raise HTTPException(400, str(err))


@app.get("/api/register/options")
def register_options():
    """What the filter menus and the correction form need to know."""
    out = db.register_options()
    out["type_info"] = {name: {"label": t["label"], "timing": t["timing"], "details": list(t["details"])}
                        for name, t in obligations.TYPES.items()}
    out["units"], out["calendars"], out["operators"] = list(obligations.UNITS), obligations.CALENDARS, obligations.OPERATORS
    out["parties"] = obligations.STORED_PARTIES
    out["roles"], out["signed"] = contracts.ROLES, contracts.SIGNED
    out["baseline_fields"] = contracts.BASELINE_FIELDS
    return out


@app.get("/api/obligations/{obligation_id}")
def obligation(obligation_id: int):
    item = db.get_obligation(obligation_id)
    if item is None:
        raise HTTPException(404, "no such obligation")
    return item


@app.post("/api/obligations/{obligation_id}/review")
def review_obligation(obligation_id: int, body: dict = Body(...)):
    """A person confirms, corrects or rejects an obligation.
    body: {"action", "reviewer", "note", "changes"} (changes only for "correct")."""
    item = db.get_obligation(obligation_id)
    if item is None:
        raise HTTPException(404, "no such obligation")
    try:
        changes = obligations.check_correction(item["type"], body.get("changes") or {})             if body.get("action") == "correct" else None
        return db.review_obligation(obligation_id, body.get("action"), body.get("reviewer"),
                                    body.get("note"), changes)
    except ValueError as err:
        raise HTTPException(400, str(err))


@app.get("/api/review-queue")
def review_queue():
    return {"items": db.review_queue()}


@app.post("/api/review-items/{item_id}")
def resolve_review_item(item_id: int, body: dict = Body(...)):
    try:
        db.resolve_review_item(item_id, body.get("reviewer"), body.get("outcome"), body.get("note"))
    except ValueError as err:
        raise HTTPException(400, str(err))
    except LookupError as err:
        raise HTTPException(404, str(err))
    return {"ok": True}


@app.get("/api/coverage")
def coverage():
    return db.coverage()


# ---- contract sets and standard terms (Phase 3) ----------------------------------

def person_action(work):
    """Run a person's decision; a refused one becomes a clear 400/404 for the page."""
    try:
        return work()
    except ValueError as err:
        raise HTTPException(400, str(err))
    except LookupError as err:
        raise HTTPException(404, str(err))


@app.get("/api/contract-sets")
def contract_sets():
    return {"sets": db.contract_sets()}


@app.get("/api/documents/{document_id}")
def document(document_id: int):
    item = db.get_document(document_id)
    if item is None:
        raise HTTPException(404, "no such document")
    return item


@app.post("/api/documents/{document_id}/review")
def review_document(document_id: int, body: dict = Body(...)):
    """A person confirms or corrects a document's role, signed status, effective date or amended document."""
    return person_action(lambda: db.review_document(document_id, body.get("action"), body.get("reviewer"),
                                                    body.get("note"), body.get("changes")))


@app.post("/api/supersessions/{pair_id}")
def decide_precedence(pair_id: int, body: dict = Body(...)):
    """A person decides whether an amendment's obligation replaces the older one, or both apply."""
    person_action(lambda: db.decide_precedence(pair_id, body.get("decision"), body.get("reviewer"), body.get("note")))
    return {"ok": True}


@app.get("/api/baselines")
def baselines():
    return {"versions": db.baselines(), "fields": contracts.BASELINE_FIELDS}


@app.post("/api/baselines")
def new_baseline(body: dict = Body(...)):
    """Propose a new version of the standard terms. It starts not approved."""
    return {"version": person_action(lambda: db.new_baseline(body.get("terms"), body.get("reviewer"), body.get("note")))}


@app.post("/api/baselines/{version}/approve")
def approve_baseline(version: int, body: dict = Body(...)):
    person_action(lambda: db.approve_baseline(version, body.get("reviewer"), body.get("note")))
    return {"ok": True}


# ---- questionnaire drafting (Phase 5) ----------------------------------------------

def model_client():
    if not os.environ.get("ANTHROPIC_API_KEY"):
        raise HTTPException(500, "ANTHROPIC_API_KEY is not set where the server was started.")
    import anthropic
    return anthropic.Anthropic()


@app.get("/api/questionnaires")
def questionnaires():
    return {"questionnaires": db.list_questionnaires(), "statuses": db.STATUS_WORDS}


@app.post("/api/questionnaires")
async def load_questionnaire(file: UploadFile, customer_id: str = Form(""), reviewer: str = Form(""),
                             product: str = Form(""), deployment: str = Form(""), region: str = Form(""),
                             use_contracts: str = Form("")):
    """Load a questionnaire a customer sent. The model lists its questions; code
    keeps only those found word for word in the file and lists lines that look
    like questions but were not picked up."""
    if not reviewer.strip():
        raise HTTPException(400, "type your name first: every questionnaire records who loaded it")
    client = model_client()
    data = await file.read()
    docs, skipped = ingest.collect([(file.filename, data)])
    if not docs:
        raise HTTPException(400, "could not read this file: " + (skipped[0]["reason"] if skipped else "no text"))
    text = docs[0]["text"]
    try:
        key, reply = drafting.split(text, client)
        questions_found, problems, misses = drafting.check_split(reply, text)
    except Exception as err:
        raise HTTPException(502, f"could not list the questions: {err}")
    if docs[0].get("blank_pages"):
        problems.append(f"page(s) {', '.join(map(str, docs[0]['blank_pages']))} had no readable text, "
                        "so questions on them may be missing")
    return {"id": person_action(lambda: db.save_questionnaire(
        file.filename, data, text, int(customer_id) if customer_id else None, reviewer, key, reply,
        questions_found, problems, misses, {"product": product, "deployment": deployment, "region": region},
        use_contracts in ("1", "true", "on")))}


@app.post("/api/questionnaires/{questionnaire_id}/scope")
def questionnaire_scope(questionnaire_id: int, body: dict = Body(...)):
    """Which Knowledge Base entries apply, and whether this customer's contracts are searched."""
    person_action(lambda: db.set_questionnaire_scope(questionnaire_id, body.get("reviewer"), body.get("scope") or {},
                                                     bool(body.get("use_contracts"))))
    return db.get_questionnaire(questionnaire_id)


@app.get("/api/questionnaires/{questionnaire_id}")
def questionnaire(questionnaire_id: int):
    q = db.get_questionnaire(questionnaire_id)
    if q is None:
        raise HTTPException(404, "no such questionnaire")
    return q


@app.post("/api/questionnaires/{questionnaire_id}/items")
def add_question(questionnaire_id: int, body: dict = Body(...)):
    """A person adds a question that the split missed."""
    item_id = person_action(lambda: db.add_question(questionnaire_id, body.get("text"), body.get("ref"), body.get("reviewer")))
    return db.get_item(item_id)


def draft_item(item_id, client, stats=None):
    """Search, draft and check one answer, and store the draft."""
    item = db.get_item(item_id)
    if item is None:
        raise LookupError("no such question")
    if item["status"] == "human_reviewed":
        raise ValueError("this answer was approved by a person; reopen it before drafting again")
    words = drafting.search_words(item["text"], item["customer"])
    passages, searched = db.search_passages(words, item["customer_id"], item["scope"], item["use_contracts"])
    key, reply = drafting.draft(item["text"], item["ref"], item["customer"], passages, client, stats)
    checked = drafting.check_draft(reply, passages, item["customer"])
    db.save_draft(item_id, key, searched, reply, checked)
    return db.get_item(item_id)


@app.post("/api/questionnaire-items/{item_id}/draft")
def draft_answer(item_id: int):
    client = model_client()
    try:
        return person_action(lambda: draft_item(item_id, client))
    except HTTPException:
        raise
    except Exception as err:                # the model call or its reply failed: say so, store nothing
        raise HTTPException(502, f"could not draft this answer: {err}")


@app.post("/api/questionnaire-items/{item_id}/decide")
def decide_answer(item_id: int, body: dict = Body(...)):
    """A person approves (as drafted or edited), leaves blank on purpose, or reopens."""
    return person_action(lambda: db.decide_answer(item_id, body.get("action"), body.get("reviewer"),
                                                  body.get("answer"), body.get("note")))


@app.post("/api/questionnaire-items/{item_id}/reuse")
def reuse_answer(item_id: int, body: dict = Body(...)):
    """A person saves an approved answer to the Knowledge Base as a general answer (its own step)."""
    person_action(lambda: db.reuse_answer(item_id, body.get("reviewer"), body.get("scope"), body.get("note")))
    return db.get_item(item_id)


# ---- the Knowledge Base -----------------------------------------------------------------

@app.get("/api/kb")
def knowledge_base():
    return db.get_kb()


@app.post("/api/kb/documents")
def kb_add(body: dict = Body(...)):
    person_action(lambda: db.add_kb_entry(int(body.get("document_id") or 0), body.get("kind"), body.get("reviewer"),
                                          body.get("scope"), body.get("note"), body.get("replaces")))
    return db.get_kb()


@app.post("/api/kb/documents/{entry_id}/retire")
def kb_retire(entry_id: int, body: dict = Body(...)):
    person_action(lambda: db.retire_kb_entry(entry_id, body.get("reviewer"), body.get("note")))
    return db.get_kb()


@app.get("/api/kb/answers/{answer_id}")
def kb_answer(answer_id: int):
    a = db.get_kb_answer(answer_id)
    if a is None:
        raise HTTPException(404, "no such answer")
    return a


@app.post("/api/kb/answers/{answer_id}/retire")
def kb_answer_retire(answer_id: int, body: dict = Body(...)):
    person_action(lambda: db.retire_kb_entry(answer_id, body.get("reviewer"), body.get("note"), table="kb_answers"))
    return db.get_kb()


@app.post("/api/questionnaires/{questionnaire_id}/check")
def check_questionnaire(questionnaire_id: int):
    """Compare the current answers, and earlier answers to this customer, with
    the customer's contract (Phase 6). Contract readings are reused from import."""
    client = model_client()
    try:
        return person_action(lambda: consistency.check_questionnaire(questionnaire_id, client))
    except HTTPException:
        raise
    except Exception as err:
        raise HTTPException(502, f"could not run the consistency check: {err}")


@app.get("/api/questionnaires/{questionnaire_id}/export")
def export_questionnaire(questionnaire_id: int):
    """A spreadsheet (CSV, opens in Excel). Only answers a person approved are in
    the "Approved answer" column; drafts are in a column marked NOT approved."""
    q, rows = db.export_rows(questionnaire_id)
    if q is None:
        raise HTTPException(404, "no such questionnaire")
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=list(rows[0]) if rows else ["Ref", "Question"])
    writer.writeheader()
    writer.writerows(rows)
    name = re.sub(r"[^A-Za-z0-9 ._-]", "", pathlib.Path(q["name"]).stem)[:60] or "questionnaire"
    return Response(("\ufeff" + out.getvalue()).encode("utf-8"), media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="{name} - answers.csv"'})


def run_job(import_id, client=None):
    """Do one import from start to finish. Safe to run again for the same
    import: file rows are replaced, not added twice, and saved model answers
    are reused."""
    job = {"import_id": import_id}
    try:
        if client is None:
            import anthropic
            client = anthropic.Anthropic()
        process(job, db.read_uploads(import_id), client)
        result = {k: job[k] for k in ("files", "customers", "findings", "skipped", "review",
                                      "checks", "coverage", "model", "obligations")}
        db.finish_import(import_id, "done", result)
    except Exception as err:               # show the problem on the page, not only in the console
        db.finish_import(import_id, "error", error=f"{type(err).__name__}: {err}")


def set_stage(job, stage, done, total):
    """Move the progress bar. For a real import the progress is also saved."""
    job.update(stage=stage, done=done, total=total)
    if "import_id" in job:
        db.set_progress(job["import_id"], stage, done, total)


def each(job, stage, items, work):
    """Run work(item) for every item, four at a time, moving the progress bar.
    Returns the results in the same order as the items."""
    set_stage(job, stage, 0, max(len(items), 1))

    def one(item):
        try:
            return work(item)
        except Exception as err:
            return err                     # one bad document must not stop the rest

    results = [None] * len(items)
    with ThreadPoolExecutor(max_workers=4) as pool:
        position = {pool.submit(one, item): n for n, item in enumerate(items)}
        for finished in as_completed(position):
            results[position[finished]] = finished.result()
            set_stage(job, stage, job["done"] + 1, job["total"])
    return results


def process(job, uploads, client, save=True):
    """The whole pipeline for one drop. `job` collects progress and results.
    With save=False nothing is written to the database (used by tests)."""
    stats = {}                             # model calls made, and calls saved by the cache
    store = save and "import_id" in job    # a real import: keep records in the database

    # 1. Read, fingerprint and de-duplicate. No model involved.
    set_stage(job, "Reading files", 0, 1)
    docs, skipped = ingest.collect(uploads)
    job["skipped"] = [{"name": s["name"], "reason": s["reason"]} for s in skipped]
    if store:
        db.record_files(job["import_id"], docs, skipped, ingest.PARSER)

    # 2. Sort: what kind of document is it, and which customer is it about?
    sorted_docs = each(job, "Sorting documents", docs,
                       lambda d: extract.classify(d["text"], client, stats))
    for doc, result in zip(docs, sorted_docs):
        if isinstance(result, Exception):
            doc.update(label="other", customer=None, outcome="failed",
                       status=f"could not be sorted: {result}")
        elif result["label"] not in SIDE:
            doc.update(result, outcome="kept", status="kept for questions; not compared")
        elif not result["customer"]:
            doc.update(result, outcome="failed", status="customer not found in document")
        else:
            doc.update(result, outcome="todo", status="sorted")
        doc["slug"] = ingest.slug(doc["customer"]) if doc.get("customer") else None
        if store:
            db.record_sorting(doc)          # may give a different slug: same name, other legal form
    if store:
        db.flag_uncertain_customers([d["document_id"] for d in docs if d.get("customer")])

    # 3. Extract commitments from the documents that carry them.
    todo = [d for d in docs if d["outcome"] == "todo"]
    extracted = each(job, "Reading commitments", todo,
                     lambda d: extract.extract_text(d["text"], PROMPT_SIDE[d["label"]], client, stats))

    # 3b. Obligations register: read every contract-side document for obligations,
    #     check them in code and store them (see obligations.py and db.save_obligations).
    contract_docs = [d for d in docs if d.get("label") in ("contract", "dpa") and d.get("customer")]

    # 2b. What each contract document is: role, signed or draft, effective date, what it amends.
    def read_details(doc):
        key, reply = contracts.describe(doc["text"], client, stats)
        if store and not db.details_up_to_date(doc["document_id"], key):
            db.save_document_details(doc["document_id"], key, reply, contracts.check_details(reply, doc["text"]),
                                     contracts.MODEL)

    details = each(job, "Reading document details", contract_docs, read_details)
    failed_detail_reads = [d["name"] for d, r in zip(contract_docs, details) if isinstance(r, Exception)]

    def read_obligations(doc):
        run_key, sections, items, problems = obligations.read(
            doc["text"], PROMPT_SIDE[doc["label"]], client, stats, doc["name"].lower().endswith(".pdf"))
        if store and not db.obligations_up_to_date(doc["document_id"], run_key):
            db.save_obligations(doc["document_id"], run_key, sections, items, problems,
                                obligations.MODEL, obligations.SCHEMA_VERSION, ingest.PARSER)
        return items

    read = each(job, "Reading obligations", contract_docs, read_obligations)
    failed_obligation_reads = [d["name"] for d, r in zip(contract_docs, read) if isinstance(r, Exception)]

    # 4. Check the model's work in plain code. A statement is kept only if its
    #    quote is in the document word for word and its number is in that quote.
    #    Anything else goes on the review list instead of into a finding.
    set_stage(job, "Checking quotes and comparing", 0, 1)
    customers, review = {}, []
    if store:
        for doc in docs:
            if doc["outcome"] != "todo":
                db.record_extraction(doc, "not_needed")
    for doc, statements in zip(todo, extracted):
        if isinstance(statements, Exception):
            doc.update(outcome="failed", status=f"could not be read by the model: {statements}")
            if store:
                db.record_extraction(doc, "failed", doc["status"])
            continue
        if store:
            db.record_extraction(doc, "done")
        slug = doc.get("slug") or ingest.slug(doc["customer"])
        cust = customers.setdefault(slug, {"slug": slug, "customer": doc["customer"],
                                           "contract": [], "questionnaire": []})
        for page in doc.get("blank_pages", []):
            review.append({"doc": doc["name"], "ref": f"page {page}", "quote": "",
                           "problem": "this page has no readable text (a scan?), so it was not checked"})
        kept, problems = consistency.check_statements(statements, doc["text"], doc["name"], doc["hash"],
                                                      doc["name"].lower().endswith(".pdf"))
        review += [{**p, "doc": doc["name"]} for p in problems]
        cust[SIDE[doc["label"]]] += kept
        returned = [st for st in statements if st.get("type") in evidence.TYPE_LABEL]
        for topic in evidence.missed_topics(doc["text"], returned):
            review.append({"doc": doc["name"], "ref": "", "quote": "",
                           "problem": f"the file seems to mention {evidence.TYPE_LABEL[topic].lower()}"
                                      ", but no statement was extracted for it"})
        doc["status"] = f"{len(kept)} statements"

    # 5. Compare. Only customers with both sides on file can be compared.
    complete = [c for c in customers.values() if c["contract"] and c["questionnaire"]]
    std = json.loads(db.STANDARD_TERMS.read_text(encoding="utf-8"))
    findings, incidents, checks = evidence.compare(std, complete)
    done_slugs = {c["slug"] for c in complete}
    for doc in todo:
        if doc["outcome"] == "todo":
            compared = (doc.get("slug") or ingest.slug(doc["customer"])) in done_slugs
            doc["outcome"] = "compared" if compared else "waiting"
            if not compared:
                doc["status"] += "; not compared, the other side is missing"

    # Give each finding a stable id built from its evidence and rule, and attach
    # any verdict a person has already recorded for it.
    reviews = db.finding_reviews()
    for f in findings:
        parts = [f["type"], f["rule"], f["rules_version"]]
        for side in (f["contract"], f["answer"]):
            parts += [side["hash"], str(side["start"]), str(side["end"])] if side else ["none"]
        f["id"] = hashlib.sha256("|".join(parts).encode()).hexdigest()[:12]
        f["review"] = reviews.get(f["id"])

    # 6. Account for every file received, so it is clear what the findings cover.
    coverage = {"received": len(docs) + len(skipped), "skipped": len(skipped)}
    for outcome in ("compared", "waiting", "kept", "failed"):
        coverage[outcome] = sum(d["outcome"] == outcome for d in docs)
    assert coverage["received"] == sum(coverage.values()) - coverage["received"], "a file is unaccounted for"
    # Files that should have been part of the assessment but were not.
    duplicates = sum(s["reason"].startswith("duplicate of") for s in skipped)
    coverage["duplicates"] = duplicates
    coverage["left_out"] = coverage["skipped"] - duplicates + coverage["failed"] + coverage["waiting"]

    job["files"] = [{k: d[k] for k in ("name", "hash", "label", "customer", "outcome", "status")}
                    for d in docs]
    job["customers"] = [{
        "customer": c["customer"],
        "contract": len(c["contract"]), "questionnaire": len(c["questionnaire"]),
        "note": "" if c in complete else
                "no questionnaire on file" if c["contract"] else "no contract on file",
    } for c in sorted(customers.values(), key=lambda c: c["customer"])]
    # 7. Link amendments to what they may replace, and compare with the approved standard terms.
    if store:
        db.refresh()
    set_stage(job, "Finished", 1, 1)
    obligation_summary = db.obligation_counts([d["document_id"] for d in contract_docs]) if store else {}
    obligation_summary.update(documents=len(contract_docs), failed_documents=failed_obligation_reads,
                              failed_detail_reads=failed_detail_reads)
    job.update(findings=findings, incidents=incidents, checks=checks, review=review,
               coverage=coverage, obligations=obligation_summary,
               model={"calls": stats.get("calls", 0), "reused": stats.get("reused", 0), "by_model": stats.get("by_model", {}),
                      "tokens": stats.get("tokens", 0)})

