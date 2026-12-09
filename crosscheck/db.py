"""The database: one SQLite file, database/crosscheck.db in the data folder.

SQLite is a database that lives in a single file and comes with Python, so
there is nothing to install or run. Everything here is plain SQL kept in small
named functions, so the rest of the code never writes SQL itself.

Tables for files and imports (Phase 0):

  imports    one row per drop: its progress, state and final result
  files      one row per file received, including duplicates and unusable files
  documents  one row per distinct content (two identical files share one document)
  pages      one row per page of a document: where it is in the text, readable or not
  customers  one row per customer name found

Tables for obligations (Phase 1):

  extractions         every raw model reply, one row per section of a document read. Never edited
  obligations         one row per obligation: who must do what, with check and review status
  timing              the deadline or period of an obligation, when it has one
  locations           one row per region an obligation allows or forbids
  evidence            one row per supporting passage, with its position in the document
  obligation_history  every change to an obligation: who, what, when. Only ever added to
  review_items        the queue of things a person should look at
  obligation_runs     which version of the extraction each document's obligations came from

Tables for review (Phase 2):

  finding_reviews     a person's verdict on a comparison finding
  review_items also records who resolved an item, when, and why

Contract sets and standard terms (Phase 3):

  documents gains     role (agreement, dpa, schedule, amendment ...), signed status
                      (executed, draft, unknown), effective date, which document it
                      amends, and the quotes that show each of these
  document_history    every change to those document details. Only ever added to
  supersessions       pairs "this amendment's obligation may replace that older
                      obligation", and what a person decided about each pair
  baselines           our standard terms, versioned, with who approved each version

Questionnaire drafting (Phase 5):

  passages            every document cut into paragraphs, for keyword search
  passage_index       SQLite's built-in full-text index over those paragraphs
  questionnaires      a questionnaire a customer sent us, with its text and file
  questionnaire_items one row per question found in it (or added by a person)
  drafts              every drafted answer: the model's reply untouched, what code
                      kept of it, its status and why, and what was searched. Only ever added to
  draft_sources       the quotes a draft relies on, copied from the documents by code
  answer_decisions    a person's approvals, blanks and reopenings. Only ever added to

Consistency checking (Phase 6):

  consistency_checks  each run of the contract-vs-answers comparison for a
                      questionnaire, with its findings. Only ever added to

Everything is kept in the data folder (config.DATA_DIR), apart from the code:
  database/crosscheck.db     this database
  documents/<fingerprint>    original files, never changed (contracts, policies, questionnaires)
  processing/uploads/<id>/   dropped files until their import finishes
Paths stored in the database are relative to the data folder, and documents are
identified by their SHA-256 fingerprint, so the folder can be moved or restored
on another machine without breaking a link.
"""
import contextlib
import datetime
import hashlib
import json
import os
import pathlib
import re
import shutil
import sqlite3

from . import config
from . import contracts
from . import ingest
from . import evidence
from . import drafting

WORK = config.DATA_DIR      # tests and the benchmark point this at a throwaway folder


def database_file():
    return WORK / "database" / "crosscheck.db"


def documents_dir():
    return WORK / "documents"


def uploads_dir(import_id):
    return WORK / "processing" / "uploads" / str(import_id)


def stored_file(stored_path):
    """The full path of a file the database refers to (relative to the data folder)."""
    path = pathlib.Path(stored_path)
    return path if path.is_absolute() else WORK / path


def relative(path):
    return path.relative_to(WORK).as_posix()

SCHEMA = """
create table if not exists imports (
    id          integer primary key,
    started_at  text not null,
    finished_at text,
    state       text not null,              -- running, done, error
    stage       text not null default 'Waiting to start',
    done        integer not null default 0, -- progress: steps finished ...
    total       integer not null default 1, -- ... out of this many
    uploads     text not null,              -- JSON list of {name, path}: what was dropped
    result      text,                       -- JSON: what the page shows when finished
    error       text
);
create table if not exists customers (
    id   integer primary key,
    slug text not null unique,              -- short form, e.g. "quillpad-software"
    name text not null
);
create table if not exists documents (
    id             integer primary key,
    sha256         text not null unique,    -- fingerprint of the original bytes
    stored_path    text not null,           -- where the original file is kept
    size           integer not null,
    text           text not null,           -- the text read from the file
    parser_version text not null,
    first_seen_at  text not null,
    label          text,                    -- contract, dpa, questionnaire, policy, other
    customer_id    integer references customers(id),
    sort_status    text not null default 'pending',  -- pending, done, failed
    extract_status text not null default 'pending',  -- pending, done, failed, not_needed
    note           text                     -- why sorting or extraction failed, if it did
);
create table if not exists pages (
    document_id integer not null references documents(id),
    page        integer not null,
    start_pos   integer not null,           -- position in documents.text
    end_pos     integer not null,
    readable    integer not null,           -- 0 when the page had no text (a scan?)
    primary key (document_id, page)
);
create table if not exists files (
    id          integer primary key,
    import_id   integer not null references imports(id),
    name        text not null,              -- where it came from: "zip name > folder/file"
    sha256      text,
    size        integer,
    outcome     text not null,              -- stored, duplicate, unsupported, unreadable, too_large, damaged
    reason      text,
    document_id integer references documents(id)
);
create table if not exists extractions (
    id             integer primary key,
    document_id    integer not null references documents(id),
    section        integer not null,        -- long documents are read in sections; short ones have one
    start_pos      integer not null,
    end_pos        integer not null,
    cache_key      text not null,           -- fingerprint of pipeline version + model + whole prompt
    model          text not null,
    schema_version text not null,
    parser_version text not null,
    status         text not null,           -- done, failed
    raw            text,                    -- the model's reply as JSON, untouched
    error          text,
    created_at     text not null
);
create table if not exists obligation_runs (
    document_id integer primary key references documents(id),
    run_key     text not null,              -- changes when the model, prompt, schema or text changes
    at          text not null
);
create table if not exists obligations (
    id                integer primary key,
    document_id       integer not null references documents(id),
    customer_id       integer references customers(id),
    extraction_id     integer references extractions(id),
    type              text not null,        -- breach_notification, data_location, retention, ...
    responsible_party text not null,        -- us, customer, both, unknown
    party_wording     text,                 -- the word the clause uses for that party
    action            text,
    scope             text,
    conditions        text,
    exceptions        text,
    details           text not null,        -- JSON: the fields that only this type has
    proposal          text not null,        -- JSON: exactly what the model proposed, never changed
    check_status      text not null,        -- passed, failed  (set by code, never by the model)
    check_reasons     text not null,        -- JSON list of what failed
    review_status     text not null default 'unreviewed',   -- unreviewed, confirmed, corrected, rejected
    standing          text not null default 'current',      -- current, possibly_superseded, superseded
    nonstandard       text not null default 'unresolved',   -- yes, no, unresolved
    baseline_version  text,
    created_at        text not null
);
create table if not exists timing (
    obligation_id integer primary key references obligations(id),
    value         integer,                  -- 24
    unit          text,                     -- hours, days, weeks, months, years
    calendar      text,                     -- calendar, business, unknown
    operator      text,                     -- at_most, at_least, exactly
    trigger_text  text,                     -- what starts the clock, in the document's words
    wording       text                      -- "without undue delay" when there is no number
);
create table if not exists locations (
    obligation_id integer not null references obligations(id),
    region        text not null,            -- EU, US, UK, or a name as written
    rule          text not null,            -- allowed, prohibited
    primary key (obligation_id, region, rule)
);
create table if not exists evidence (
    id            integer primary key,
    obligation_id integer not null references obligations(id),
    document_id   integer not null references documents(id),
    role          text not null,            -- main, exception, condition, definition, cross_reference
    ref           text,
    start_pos     integer not null,
    end_pos       integer not null,
    page          integer,
    quote         text not null             -- copied from the stored text by code
);
create table if not exists obligation_history (
    id            integer primary key,
    obligation_id integer not null,
    at            text not null,
    actor         text not null,            -- "model: <name>", "code", or a person's name
    action        text not null,            -- proposed, checked, confirmed, corrected, rejected, ...
    detail        text                      -- JSON
);
create table if not exists review_items (
    id            integer primary key,
    kind          text not null,            -- schema, check_failed, possible_miss, extraction_failed, reextraction_differs
    document_id   integer references documents(id),
    obligation_id integer,
    problem       text not null,
    detail        text,
    status        text not null default 'open',
    created_at    text not null
);
create table if not exists finding_reviews (
    finding_id text primary key,
    status     text not null,               -- confirmed, wrong
    reviewer   text,
    at         text not null
);
create table if not exists document_history (
    id          integer primary key,
    document_id integer not null references documents(id),
    at          text not null,
    actor       text not null,              -- "model: <name>", "code", or a person's name
    action      text not null,              -- proposed, checked, linked, confirmed, corrected
    detail      text                        -- JSON
);
create table if not exists supersessions (
    id          integer primary key,
    newer_id    integer not null,           -- the obligation in the amendment
    older_id    integer not null,           -- the obligation it may replace
    status      text not null default 'open',  -- open, replaces, both_apply, void (no longer applies)
    decided_by  text,
    decided_at  text,
    note        text,
    retired_decision text,                  -- the decision it had when it stopped applying, kept for the record
    created_at  text not null,
    unique (newer_id, older_id)
);
create table if not exists baselines (
    version     integer primary key,
    terms       text not null,              -- JSON, the shape of data/standard_terms.json
    source      text not null,              -- where the terms came from
    created_at  text not null,
    created_by  text not null,
    approved_by text,
    approved_at text,
    note        text
);
create table if not exists passages (
    id          integer primary key,
    document_id integer not null references documents(id),
    start_pos   integer not null,           -- position in documents.text
    end_pos     integer not null
);
create virtual table if not exists passage_index using fts5(text, tokenize = 'porter unicode61');
create table if not exists questionnaires (
    id             integer primary key,
    name           text not null,           -- the file name as loaded
    customer_id    integer references customers(id),   -- who sent it; null when not chosen
    sha256         text not null,
    stored_path    text not null,           -- the original file, kept
    text           text not null,
    loaded_by      text not null,
    loaded_at      text not null,
    split_key      text,                    -- which model reading listed the questions
    split_model    text,
    split_proposal text,                    -- JSON: the model's list, untouched
    split_problems text,                    -- JSON: what the model listed that code could not use
    possible_misses text                    -- JSON: lines that look like questions but were not listed
);
create table if not exists questionnaire_items (
    id               integer primary key,
    questionnaire_id integer not null references questionnaires(id),
    ref              text,                  -- "2.1" as written, or null
    text             text not null,         -- copied from the file by code (or typed by a person)
    start_pos        integer,               -- null when a person added a question not in the file
    end_pos          integer,
    added_by         text not null,         -- "model, checked by code" or a person's name
    added_at         text not null
);
create table if not exists drafts (
    id          integer primary key,
    item_id     integer not null references questionnaire_items(id),
    draft_key   text,                       -- fingerprint of the prompt; null when nothing was found to send
    model       text,
    search      text not null,              -- JSON: words, what was and was not searched, passages offered
    proposal    text not null,              -- JSON: the model's reply, untouched
    outcome     text,                       -- what the model said: answered, partial, conflict, not_found
    answer      text,                       -- what code kept (null when left blank)
    status      text not null,              -- supported, ambiguous, conflicting, not_found (set by code)
    reasons     text not null,              -- JSON list: why that status
    created_at  text not null
);
create table if not exists draft_sources (
    id          integer primary key,
    draft_id    integer not null references drafts(id),
    document_id integer references documents(id),    -- the document quoted, or
    answer_id   integer references kb_answers(id),   -- the approved answer quoted
    kind        text not null,              -- a Knowledge Base kind, approved answer, or contract
    start_pos   integer not null,
    end_pos     integer not null,
    quote       text not null               -- copied from the stored text by code
);
create table if not exists answer_decisions (
    id          integer primary key,
    item_id     integer not null references questionnaire_items(id),
    draft_id    integer references drafts(id),   -- the draft the person was looking at
    action      text not null,              -- approved, left_blank, reopened
    answer      text,                       -- the approved wording
    edited      integer not null default 0, -- 1 when it differs from the draft
    reviewer    text not null,
    note        text,
    at          text not null
);
create table if not exists consistency_checks (
    id               integer primary key,
    questionnaire_id integer not null references questionnaires(id),
    rules_version    text not null,         -- evidence.RULES_VERSION used
    result           text not null,         -- JSON: findings, not comparable, problems, what was compared
    created_at       text not null
);
-- The Knowledge Base: what questionnaire answers are drafted from. Nothing is in
-- it until a person approves it; entries are retired, never deleted.
create table if not exists kb_entries (
    id           integer primary key,
    document_id  integer not null references documents(id),
    kind         text not null,             -- policy, procedure, product documentation, implementation evidence
    product      text,                      -- comma lists; empty means it applies to all
    deployment   text,
    region       text,
    approved_by  text not null,
    approved_at  text not null,
    note         text,
    retired_by   text,
    retired_at   text,
    retired_note text
);
create table if not exists kb_answers (
    id                integer primary key,
    question          text not null,
    answer            text not null,
    product           text,
    deployment        text,
    region            text,
    shows_implemented integer not null default 0,   -- 1 when a source is product documentation or evidence
    from_item_id      integer references questionnaire_items(id),
    approved_by       text not null,
    approved_at       text not null,
    note              text,
    retired_by        text,
    retired_at        text,
    retired_note      text
);
create table if not exists kb_answer_sources (
    id               integer primary key,
    answer_id        integer not null references kb_answers(id),
    document_id      integer references documents(id),
    source_answer_id integer references kb_answers(id),
    kind             text not null,
    start_pos        integer not null,
    end_pos          integer not null,
    quote            text not null
);
create virtual table if not exists kb_answer_index using fts5(text, tokenize = 'porter unicode61');
create index if not exists passages_by_document on passages(document_id);
create index if not exists items_by_questionnaire on questionnaire_items(questionnaire_id);
create index if not exists drafts_by_item on drafts(item_id);
create index if not exists decisions_by_item on answer_decisions(item_id);
create index if not exists obligations_by_customer on obligations(customer_id, type);
create index if not exists obligations_by_type on obligations(type, review_status);
create index if not exists obligations_by_document on obligations(document_id);
create index if not exists timing_by_value on timing(unit, value);
create index if not exists locations_by_region on locations(region, rule);
create index if not exists evidence_by_obligation on evidence(obligation_id);
create index if not exists review_items_open on review_items(status, kind);
create index if not exists files_by_import on files(import_id);
create index if not exists files_by_sha on files(sha256);
create index if not exists documents_by_customer on documents(customer_id);
"""


def now():
    return datetime.datetime.now().isoformat(timespec="seconds")


@contextlib.contextmanager
def open_db():
    """Open the database, save changes if the block finishes, and always close it.
    Usage:  with db.open_db() as con: con.execute(...)"""
    database_file().parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(database_file(), timeout=30)
    con.row_factory = sqlite3.Row            # rows can be read by column name
    con.execute("pragma foreign_keys = on")
    try:
        with con:
            yield con
    finally:
        con.close()


# Columns added after a table was first created. "create table if not exists"
# does not add columns to a table that is already there, so setup() adds them.
ADDED_COLUMNS = [
    ("review_items", "resolved_by", "text"),
    ("review_items", "resolved_at", "text"),
    ("review_items", "resolution", "text"),
    ("review_items", "supersession_id", "integer"),
    ("obligations", "nonstandard_reason", "text"),
    ("documents", "doc_role", "text"),                   # agreement, dpa, schedule, amendment, order_form, other, unknown
    ("documents", "signed_status", "text"),              # executed, draft, unknown
    ("documents", "effective_date", "text"),             # YYYY-MM-DD, only when the document states it
    ("documents", "amends_wording", "text"),             # what it says it amends, in its own words
    ("documents", "amends_document_id", "integer"),      # the document that is, when code or a person linked it
    ("documents", "link_reason", "text"),                # why it was linked, or why it could not be
    ("documents", "details_status", "text"),             # model, confirmed, corrected (null: not read yet)
    ("documents", "details_key", "text"),                # which reading the details came from
    ("documents", "details_proposal", "text"),           # JSON: the model's reply, untouched
    ("documents", "details_evidence", "text"),           # JSON: [{field, start, end, quote}] found by code
    ("documents", "details_reasons", "text"),            # JSON: what did not hold
    ("documents", "passages_version", "text"),           # which cutting-up the search index holds for it
    ("documents", "customer_name", "text"),              # the customer name as the document itself gives it
    ("questionnaires", "product", "text"),               # what the answers are about: Knowledge Base scope
    ("questionnaires", "deployment", "text"),
    ("questionnaires", "region", "text"),
    ("questionnaires", "use_contracts", "integer"),      # 1: also search this customer's contracts
]

STANDARD_TERMS = pathlib.Path(__file__).parent / "resources" / "standard_terms.json"   # starting values, not approved


def setup():
    """Create the folders and tables if they are not there yet. Safe to call every start."""
    for folder in (documents_dir(), WORK / "processing" / "uploads"):
        folder.mkdir(parents=True, exist_ok=True)
    with open_db() as con:
        con.execute("pragma journal_mode = wal")   # lets the page read while an import writes
        con.executescript(SCHEMA)
        for table, column, kind in ADDED_COLUMNS:
            have = [row["name"] for row in con.execute(f"pragma table_info({table})")]
            if column not in have:
                con.execute(f"alter table {table} add column {column} {kind}")
        # draft_sources once required a document; an approved answer is now a source too.
        cols = {row["name"]: row for row in con.execute("pragma table_info(draft_sources)")}
        if "answer_id" not in cols:
            con.executescript("""
                create table draft_sources_new (
                    id integer primary key, draft_id integer not null references drafts(id),
                    document_id integer references documents(id), answer_id integer references kb_answers(id),
                    kind text not null, start_pos integer not null, end_pos integer not null, quote text not null);
                insert into draft_sources_new (id, draft_id, document_id, kind, start_pos, end_pos, quote)
                    select id, draft_id, document_id, kind, start_pos, end_pos, quote from draft_sources;
                drop table draft_sources;
                alter table draft_sources_new rename to draft_sources;""")
        if con.execute("select count(*) from baselines").fetchone()[0] == 0:
            # Version 1 of the standard terms is the old file, and starts NOT approved.
            con.execute("insert into baselines (version, terms, source, created_at, created_by) values (1, ?, ?, ?, ?)",
                        (json.dumps(json.loads(STANDARD_TERMS.read_text(encoding="utf-8"))),
                         "built-in starting values", now(), "code"))
    old = WORK / "reviews.json"                     # verdicts saved before Phase 2
    if old.exists():
        with open_db() as con:
            for finding_id, v in json.loads(old.read_text(encoding="utf-8")).items():
                con.execute("insert or ignore into finding_reviews values (?, ?, ?, ?)",
                            (finding_id, v["status"], None, v["at"]))
        old.rename(WORK / "reviews.json.moved-to-database")


# ---- imports ---------------------------------------------------------------

def new_import(uploads):
    """Start an import. The dropped files are written to disk first, so the
    import can be finished later even if the app stops in the middle."""
    with open_db() as con:
        import_id = con.execute("insert into imports (started_at, state, uploads) values (?, 'running', '[]')",
                                (now(),)).lastrowid
    folder = uploads_dir(import_id)
    folder.mkdir(parents=True, exist_ok=True)
    saved = []
    for number, (name, data) in enumerate(uploads):
        path = folder / f"{number}.bin"          # the user's file name is not used as a path
        path.write_bytes(data)
        saved.append({"name": name, "path": relative(path)})
    with open_db() as con:
        con.execute("update imports set uploads = ? where id = ?", (json.dumps(saved), import_id))
    return import_id


def read_uploads(import_id):
    """The dropped files of an import, as a list of (name, bytes)."""
    with open_db() as con:
        row = con.execute("select uploads from imports where id = ?", (import_id,)).fetchone()
    return [(u["name"], stored_file(u["path"]).read_bytes()) for u in json.loads(row["uploads"])]


def set_progress(import_id, stage, done, total):
    with open_db() as con:
        con.execute("update imports set stage = ?, done = ?, total = ? where id = ?",
                    (stage, done, total, import_id))


def finish_import(import_id, state, result=None, error=None):
    with open_db() as con:
        con.execute("update imports set state = ?, finished_at = ?, result = ?, error = ? where id = ?",
                    (state, now(), json.dumps(result) if result is not None else None, error, import_id))
    if state == "done":                          # originals are now in documents/
        shutil.rmtree(uploads_dir(import_id), ignore_errors=True)


def get_import(import_id):
    """Progress while running; progress plus the full result when finished."""
    with open_db() as con:
        row = con.execute("select * from imports where id = ?", (import_id,)).fetchone()
    if row is None:
        return None
    out = {k: row[k] for k in ("id", "state", "stage", "done", "total", "error", "started_at", "finished_at")}
    if row["result"]:
        out.update(json.loads(row["result"]))
    return out


def unfinished_imports():
    """Imports that were still running when the app last stopped."""
    with open_db() as con:
        return [r["id"] for r in con.execute("select id from imports where state = 'running' order by id")]


def latest_import():
    with open_db() as con:
        row = con.execute("select max(id) as id from imports").fetchone()
    return row["id"]


# ---- files, documents, pages -----------------------------------------------

def record_files(import_id, docs, skipped, parser_version):
    """Write down every file of an import: one `files` row each, and for readable
    files a `documents` row, its pages, and a copy of the original bytes.

    A document already known from an earlier import (same fingerprint) is not
    stored twice; the new file row simply points at it. Running this again for
    the same import replaces that import's file rows, so a restart cannot
    count a file twice."""
    documents_dir().mkdir(parents=True, exist_ok=True)
    with open_db() as con:
        con.execute("delete from files where import_id = ?", (import_id,))
        for doc in docs:
            stored = documents_dir() / doc["sha256"]
            if not stored.exists():
                stored.write_bytes(doc["data"])
            con.execute("""insert or ignore into documents
                           (sha256, stored_path, size, text, parser_version, first_seen_at)
                           values (?, ?, ?, ?, ?, ?)""",
                        (doc["sha256"], relative(stored), doc["size"], doc["text"], parser_version, now()))
            doc["document_id"] = document_id = con.execute(
                "select id from documents where sha256 = ?", (doc["sha256"],)).fetchone()["id"]
            for page in doc["pages"]:
                con.execute("insert or ignore into pages values (?, ?, ?, ?, ?)",
                            (document_id, page["page"], page["start"], page["end"], int(page["readable"])))
            con.execute("""insert into files (import_id, name, sha256, size, outcome, document_id)
                           values (?, ?, ?, ?, 'stored', ?)""",
                        (import_id, doc["name"], doc["sha256"], doc["size"], document_id))
        for item in skipped:
            # A duplicate keeps its own row and location, and points at the same document.
            match = con.execute("select id from documents where sha256 = ?", (item.get("sha256"),)).fetchone()
            con.execute("""insert into files (import_id, name, sha256, size, outcome, reason, document_id)
                           values (?, ?, ?, ?, ?, ?, ?)""",
                        (import_id, item["name"], item.get("sha256"), item.get("size"), item["kind"],
                         item["reason"], match["id"] if match and item["kind"] == "duplicate" else None))


def record_sorting(doc):
    """Save what sorting decided for one document: its label and customer."""
    with open_db() as con:
        customer_id = None
        if doc.get("customer"):
            doc["slug"] = customer_slug(con, doc["customer"])
            con.execute("insert or ignore into customers (slug, name) values (?, ?)", (doc["slug"], doc["customer"]))
            customer_id = con.execute("select id from customers where slug = ?", (doc["slug"],)).fetchone()["id"]
        failed = doc["status"].startswith("could not be sorted")
        con.execute("""update documents set label = ?, customer_id = ?, customer_name = ?, sort_status = ?, note = ?
                       where id = ?""",
                    (doc["label"], customer_id, doc.get("customer"), "failed" if failed else "done",
                     doc["status"] if failed else None, doc["document_id"]))


def customer_slug(con, name):
    """Which customer a name belongs to. "Quillpad Software" and "Quillpad Software Ltd."
    are one customer, but "Willowmere Payroll GmbH" and "Willowmere Payroll Inc." are two
    companies: a name whose legal form differs from every customer already on file
    with that name gets its own customer (found in the 100-document benchmark)."""
    stem, form = ingest.slug(name), ingest.legal_form(name)
    group = con.execute("select slug, name from customers where slug = ? or slug like ?",
                        (stem, stem + "~%")).fetchall()
    forms = {row["slug"]: ingest.legal_form(row["name"]) for row in group}
    same = [s for s, f in forms.items() if f == form]
    if same:
        return same[0]
    if not group or not form:
        return stem              # new, or no legal form given (flagged afterwards if it is ambiguous)
    if any(f == "" for f in forms.values()) and not any(f and f != form for f in forms.values()):
        return next(s for s, f in forms.items() if f == "")
    return f"{stem}~{form.replace(' ', '-')}"


def flag_uncertain_customers(document_ids):
    """A document that names a company without its legal form, when several companies
    with that name and different legal forms are on file, goes to a person."""
    if not document_ids:
        return 0
    flagged = 0
    with open_db() as con:
        marks = ",".join("?" * len(document_ids))
        for d in con.execute(f"select id, customer_name from documents where id in ({marks}) and customer_name is not null",
                             document_ids).fetchall():
            if ingest.legal_form(d["customer_name"]):
                continue
            stem = ingest.slug(d["customer_name"])
            names = [r["name"] for r in con.execute("select name from customers where slug = ? or slug like ?",
                                                     (stem, stem + "~%"))]
            if len({ingest.legal_form(n) for n in names}) < 2:
                continue
            if con.execute("select 1 from review_items where kind = 'uncertain_customer' and document_id = ? and status = 'open'",
                           (d["id"],)).fetchone():
                continue
            queue_item(con, "uncertain_customer",
                       f"the document names “{d['customer_name']}”, which could be any of: {', '.join(sorted(names))}. "
                       "It was filed under the first; a person should check.", document_id=d["id"])
            flagged += 1
    return flagged


def record_extraction(doc, status, note=None):
    with open_db() as con:
        con.execute("update documents set extract_status = ?, note = coalesce(?, note) where id = ?",
                    (status, note, doc["document_id"]))


def document_text(short_hash):
    """The stored text of a document, found by the first 16 characters of its fingerprint."""
    with open_db() as con:
        row = con.execute("select text from documents where sha256 like ?", (short_hash + "%",)).fetchone()
    return row["text"] if row else None


# ---- obligations -------------------------------------------------------------

MACHINE_KINDS = ("schema", "check_failed", "possible_miss", "extraction_failed")


def obligations_up_to_date(document_id, run_key):
    """True when this document's obligations already come from this exact
    extraction (same text, model, prompt and schema), so nothing needs storing."""
    with open_db() as con:
        row = con.execute("select run_key from obligation_runs where document_id = ?", (document_id,)).fetchone()
    return row is not None and row["run_key"] == run_key


def identity(item):
    """What makes two proposals "the same obligation": its type, who is
    responsible, and where its main supporting sentence sits in the document."""
    main = next(e for e in item["evidence"] if e["role"] == "main")
    return (item["type"], item["responsible_party"], main["start"], main["end"])


def delete_obligation(con, obligation_id):
    for table in ("timing", "locations", "evidence"):
        con.execute(f"delete from {table} where obligation_id = ?", (obligation_id,))
    con.execute("delete from obligations where id = ?", (obligation_id,))


def save_obligations(document_id, run_key, sections, items, problems, model, schema_version, parser_version):
    """Store the result of reading one document for obligations.

      sections  what was sent to the model: [{section, start, end, cache_key, raw or error}]
      items     obligations that fit the schema, already checked by code, each
                with at least one located "main" evidence passage
      problems  things for the review queue: [{kind, problem, detail}]

    The rule for reading a document again with a newer model, prompt or schema:
      - an obligation nobody has reviewed is replaced by the new proposals;
      - an obligation a person has confirmed, corrected or rejected is NEVER
        changed here. If the model now proposes something different for it, or
        no longer proposes it, that goes to the review queue instead."""
    with open_db() as con:
        customer_id = con.execute("select customer_id from documents where id = ?", (document_id,)).fetchone()[0]

        extraction_ids = {}
        for sec in sections:
            extraction_ids[sec["section"]] = con.execute(
                """insert into extractions (document_id, section, start_pos, end_pos, cache_key, model,
                                            schema_version, parser_version, status, raw, error, created_at)
                   values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (document_id, sec["section"], sec["start"], sec["end"], sec["cache_key"], model, schema_version,
                 parser_version, "failed" if sec.get("error") else "done",
                 json.dumps(sec["raw"]) if sec.get("raw") is not None else None, sec.get("error"), now())).lastrowid

        # Old machine-made review items for this document are replaced by the new ones.
        marks = ",".join("?" * len(MACHINE_KINDS))
        con.execute(f"delete from review_items where document_id = ? and status = 'open' and kind in ({marks})",
                    (document_id, *MACHINE_KINDS))

        reviewed = {}                                 # identity -> row, for obligations a person has touched
        for row in con.execute("select * from obligations where document_id = ?", (document_id,)).fetchall():
            if row["review_status"] == "unreviewed":
                delete_obligation(con, row["id"])
            else:
                main = con.execute("select start_pos, end_pos from evidence where obligation_id = ? and role = 'main' "
                                   "order by id limit 1", (row["id"],)).fetchone()
                reviewed[(row["type"], json.loads(row["proposal"])["responsible_party"],
                          main["start_pos"], main["end_pos"])] = row

        def queue(kind, problem, detail=None, obligation_id=None):
            con.execute("""insert into review_items (kind, document_id, obligation_id, problem, detail, created_at)
                           values (?, ?, ?, ?, ?, ?)""", (kind, document_id, obligation_id, problem, detail, now()))

        proposed_again = set()
        for item in items:
            proposal = json.dumps(item["proposal"], sort_keys=True)
            kept = reviewed.get(identity(item))
            if kept is not None:
                proposed_again.add(kept["id"])
                if kept["proposal"] != proposal:
                    queue("reextraction_differs", "A newer reading of the document proposes something different "
                          "from what was reviewed. The reviewed record was left as it is.", proposal, kept["id"])
                continue
            obligation_id = con.execute(
                """insert into obligations (document_id, customer_id, extraction_id, type, responsible_party,
                       party_wording, action, scope, conditions, exceptions, details, proposal,
                       check_status, check_reasons, created_at)
                   values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (document_id, customer_id, extraction_ids.get(item.get("section", 1)), item["type"],
                 {"vendor": "us"}.get(item["responsible_party"], item["responsible_party"]),
                 item["party_wording"], item["action"], item["scope"], item["conditions"], item["exceptions"],
                 json.dumps(item["details"]), proposal, item["check_status"],
                 json.dumps(item["check_reasons"]), now())).lastrowid
            t = item["timing"]
            if t:
                con.execute("insert into timing values (?, ?, ?, ?, ?, ?, ?)",
                            (obligation_id, t["value"], t["unit"], t["calendar"], t["operator"], t["trigger"], t["wording"]))
            for rule in ("allowed", "prohibited"):
                for region in (item["locations"] or {}).get(rule, []):
                    con.execute("insert or ignore into locations values (?, ?, ?)", (obligation_id, region, rule))
            for e in item["evidence"]:
                con.execute("""insert into evidence (obligation_id, document_id, role, ref, start_pos, end_pos, page, quote)
                               values (?, ?, ?, ?, ?, ?, ?, ?)""",
                            (obligation_id, document_id, e["role"], e["ref"], e["start"], e["end"], e["page"], e["quote"]))
            for actor, action, detail in (
                    (f"model: {model}", "proposed", {"extraction_id": extraction_ids.get(item.get("section", 1))}),
                    ("code", "checked", {"result": item["check_status"], "reasons": item["check_reasons"]})):
                con.execute("insert into obligation_history (obligation_id, at, actor, action, detail) values (?, ?, ?, ?, ?)",
                            (obligation_id, now(), actor, action, json.dumps(detail)))
            if item["check_status"] == "failed":
                queue("check_failed", "; ".join(item["check_reasons"]), None, obligation_id)

        for row in reviewed.values():
            if row["id"] not in proposed_again:
                queue("reextraction_differs", "A newer reading of the document no longer proposes this reviewed "
                      "obligation. The reviewed record was left as it is.", None, row["id"])
        for p in problems:
            queue(p["kind"], p["problem"], p.get("detail"))

        con.execute("insert or replace into obligation_runs values (?, ?, ?)", (document_id, run_key, now()))


def obligation_counts(document_ids):
    """How many obligations these documents have, by check result."""
    if not document_ids:
        return {"extracted": 0, "passed": 0, "failed": 0, "review_items": 0}
    marks = ",".join("?" * len(document_ids))
    with open_db() as con:
        rows = dict(con.execute(f"select check_status, count(*) from obligations where document_id in ({marks}) "
                                "group by 1", document_ids).fetchall())
        queued = con.execute(f"select count(*) from review_items where status = 'open' and document_id in ({marks})",
                             document_ids).fetchone()[0]
    return {"extracted": sum(rows.values()), "passed": rows.get("passed", 0), "failed": rows.get("failed", 0),
            "review_items": queued}


def list_obligations(where="", args=()):
    """Obligations with their timing, regions and evidence, as plain dictionaries."""
    with open_db() as con:
        out = []
        for row in con.execute(f"""
                select o.*, c.name as customer, d.sha256, d.doc_role, d.signed_status, d.effective_date,
                       (select name from files f where f.document_id = o.document_id and f.outcome = 'stored'
                        order by f.id limit 1) as document_name,
                       (select count(*) from pages p where p.document_id = o.document_id and p.readable = 0)
                           as unreadable_pages,
                       (select count(*) from review_items r where r.document_id = o.document_id
                        and r.status = 'open' and r.kind = 'extraction_failed') as failed_sections
                from obligations o
                left join customers c on c.id = o.customer_id
                join documents d on d.id = o.document_id {where}
                order by c.name, o.type, o.id""", args).fetchall():
            item = dict(row)
            for field in ("details", "proposal", "check_reasons"):
                item[field] = json.loads(item[field])
            t = con.execute("select * from timing where obligation_id = ?", (row["id"],)).fetchone()
            item["timing"] = dict(t) if t else None
            item["locations"] = [dict(r) for r in con.execute(
                "select region, rule from locations where obligation_id = ?", (row["id"],))]
            item["evidence"] = [dict(r) for r in con.execute(
                "select * from evidence where obligation_id = ? order by id", (row["id"],))]
            # The source document could not be read in full, so this record may be missing something.
            item["incomplete"] = bool(item["unreadable_pages"] or item["failed_sections"])
            out.append(item)
    return out


# ---- the register: search, one record, review --------------------------------

def search_obligations(customer_id=None, type=None, party=None, review="active", nonstandard=None, text=None,
                       standing=None, signed=None):
    """The register's filters as one database query. Every filter is optional.
    review: "active" (everything except rejected), "all", or one review status.
    standing: current, possibly_superseded, superseded. signed: executed, draft, unknown.
    text: words to look for in the customer name, the action, scope,
    conditions, exceptions and the evidence quotes."""
    clauses, args = [], []
    if customer_id:
        clauses.append("o.customer_id = ?"); args.append(int(customer_id))
    if type:
        clauses.append("o.type = ?"); args.append(type)
    if party:
        clauses.append("o.responsible_party = ?"); args.append(party)
    if review == "active":
        clauses.append("o.review_status != 'rejected'")
    elif review and review != "all":
        clauses.append("o.review_status = ?"); args.append(review)
    if nonstandard:
        clauses.append("o.nonstandard = ?"); args.append(nonstandard)
    if standing:
        clauses.append("o.standing = ?"); args.append(standing)
    if signed:
        clauses.append("coalesce(d.signed_status, 'unknown') = ?"); args.append(signed)
    if text:
        like = f"%{text.strip()}%"
        clauses.append("""(c.name like ? or o.action like ? or o.scope like ? or o.conditions like ?
                           or o.exceptions like ? or exists (select 1 from evidence e
                           where e.obligation_id = o.id and e.quote like ?))""")
        args += [like] * 6
    return list_obligations("where " + " and ".join(clauses) if clauses else "", args)


def get_obligation(obligation_id):
    """One obligation with everything the side panel shows: fields, evidence,
    history and review items."""
    found = list_obligations("where o.id = ?", (obligation_id,))
    if not found:
        return None
    item = found[0]
    with open_db() as con:
        item["history"] = [dict(r) | {"detail": json.loads(r["detail"]) if r["detail"] else None}
                           for r in con.execute("select * from obligation_history where obligation_id = ? order by id",
                                                (obligation_id,))]
        item["review_items"] = [dict(r) for r in con.execute(
            "select * from review_items where obligation_id = ? order by id", (obligation_id,))]
        # Amendment links: obligations this one may replace, and ones that may replace it.
        item["supersessions"] = [pair_summary(con, r) for r in con.execute(
            "select * from supersessions where (newer_id = ? or older_id = ?) and status != 'void' order by id",
            (obligation_id, obligation_id))]
        item["document"] = document_summary(con, item["document_id"])
        # Which version of the source this is: its fingerprint, when it was first
        # received, the text reader used, and every file name it arrived under.
        v = con.execute("select sha256, size, first_seen_at, parser_version from documents where id = ?",
                        (item["document_id"],)).fetchone()
        item["document_version"] = dict(v) | {"received_as": [dict(r) for r in con.execute(
            "select name, import_id, outcome from files where document_id = ? order by id", (item["document_id"],))]}
    return item


def obligation_line(con, obligation_id):
    """A one-line description of an obligation, for links between records."""
    row = con.execute("""select o.id, o.type, o.action, o.review_status, o.standing, d.id as document_id,
                                d.doc_role, d.signed_status, d.effective_date,
                                (select name from files f where f.document_id = d.id and f.outcome = 'stored'
                                 order by f.id limit 1) as document_name,
                                t.value, t.unit, t.calendar, t.wording
                         from obligations o join documents d on d.id = o.document_id
                         left join timing t on t.obligation_id = o.id where o.id = ?""", (obligation_id,)).fetchone()
    return dict(row) if row else None


def pair_summary(con, row):
    return dict(row) | {"newer": obligation_line(con, row["newer_id"]), "older": obligation_line(con, row["older_id"])}


def document_summary(con, document_id):
    """A contract document's details, with the quotes that show them."""
    row = con.execute("""select d.id, d.label, d.doc_role, d.signed_status, d.effective_date, d.amends_wording,
                                d.amends_document_id, d.link_reason, d.details_status, d.details_evidence,
                                d.details_reasons, d.details_proposal, d.sha256, d.customer_id, c.name as customer,
                                (select name from files f where f.document_id = d.id and f.outcome = 'stored'
                                 order by f.id limit 1) as name,
                                (select name from files f where f.document_id = d.amends_document_id
                                 and f.outcome = 'stored' order by f.id limit 1) as amends_name
                         from documents d left join customers c on c.id = d.customer_id
                         where d.id = ?""", (document_id,)).fetchone()
    if row is None:
        return None
    out = dict(row)
    for field in ("details_evidence", "details_reasons", "details_proposal"):
        out[field] = json.loads(out[field]) if out[field] else None
    return out


REVIEW_ACTIONS = {"confirm": "confirmed", "correct": "corrected", "reject": "rejected"}


def review_obligation(obligation_id, action, reviewer, note=None, changes=None):
    """A person's decision on one obligation: confirm, correct or reject.

      changes   for "correct": the new values, already checked by
                obligations.check_correction(). Only what changed is written.

    The model's original proposal is never touched, every decision is added to
    the history (nothing is overwritten there), and open review items about
    this obligation are marked resolved by this decision."""
    if action not in REVIEW_ACTIONS:
        raise ValueError("action must be confirm, correct or reject")
    if not (reviewer or "").strip():
        raise ValueError("a reviewer name is needed")
    if action == "reject" and not (note or "").strip():
        raise ValueError("say why the obligation is rejected")
    if action == "correct" and not changes:
        raise ValueError("a correction needs at least one changed value")
    reviewer, at = reviewer.strip(), now()
    with open_db() as con:
        row = con.execute("select * from obligations where id = ?", (obligation_id,)).fetchone()
        if row is None:
            raise LookupError("no such obligation")
        changed = {}
        for field, value in (changes or {}).items():
            if field in ("responsible_party", "action", "scope", "conditions", "exceptions"):
                if row[field] != value:
                    changed[field] = [row[field], value]
                    con.execute(f"update obligations set {field} = ? where id = ?", (value, obligation_id))
            elif field == "details":
                old = json.loads(row["details"])
                if old != value:
                    changed[field] = [old, value]
                    con.execute("update obligations set details = ? where id = ?", (json.dumps(value), obligation_id))
            elif field == "timing":
                old = con.execute("select * from timing where obligation_id = ?", (obligation_id,)).fetchone()
                old = {k: old[k] for k in value} if old else None
                if old != value:
                    changed[field] = [old, value]
                    con.execute("insert or replace into timing values (?, ?, ?, ?, ?, ?, ?)",
                                (obligation_id, value["value"], value["unit"], value["calendar"], value["operator"],
                                 value["trigger_text"], value["wording"]))
            elif field == "locations":
                old = {rule: sorted(r["region"] for r in con.execute(
                    "select region from locations where obligation_id = ? and rule = ?", (obligation_id, rule)))
                       for rule in ("allowed", "prohibited")}
                if old != value:
                    changed[field] = [old, value]
                    con.execute("delete from locations where obligation_id = ?", (obligation_id,))
                    for rule, regions in value.items():
                        for region in regions:
                            con.execute("insert or ignore into locations values (?, ?, ?)", (obligation_id, region, rule))
            else:
                raise ValueError(f"{field} cannot be corrected")
        if action == "correct" and not changed:
            raise ValueError("nothing was different from the current values")
        con.execute("update obligations set review_status = ? where id = ?", (REVIEW_ACTIONS[action], obligation_id))
        con.execute("insert into obligation_history (obligation_id, at, actor, action, detail) values (?, ?, ?, ?, ?)",
                    (obligation_id, at, reviewer, REVIEW_ACTIONS[action],
                     json.dumps({"note": note or None, "changes": changed or None})))
        # An amendment link is a separate question (does the amendment replace it?),
        # so deciding on the obligation's values does not close it.
        con.execute("""update review_items set status = 'resolved', resolved_by = ?, resolved_at = ?, resolution = ?
                       where obligation_id = ? and status = 'open' and kind != 'precedence'""",
                    (reviewer, at, f"{REVIEW_ACTIONS[action]} the obligation", obligation_id))
    refresh()            # a rejection or correction can change amendment links and the standard-terms result
    return get_obligation(obligation_id)


def review_queue():
    """Open review items, newest last, with the names a person needs to act on them."""
    with open_db() as con:
        items = [dict(r) for r in con.execute("""
            select r.*, c.name as customer, o.type as obligation_type,
                   (select name from files f where f.document_id = r.document_id and f.outcome = 'stored'
                    order by f.id limit 1) as document_name
            from review_items r
            left join documents d on d.id = r.document_id
            left join customers c on c.id = d.customer_id
            left join obligations o on o.id = r.obligation_id
            where r.status = 'open' order by r.id""")]
        for item in items:
            if item["supersession_id"]:
                row = con.execute("select * from supersessions where id = ?", (item["supersession_id"],)).fetchone()
                item["pair"] = pair_summary(con, row) if row else None
    return items


def resolve_review_item(item_id, reviewer, outcome, note=None):
    """Close a review item that is not about one obligation's values, for
    example a keyword hint that turned out to be a false alarm."""
    if outcome not in ("resolved", "dismissed"):
        raise ValueError("outcome must be resolved or dismissed")
    if not (reviewer or "").strip():
        raise ValueError("a reviewer name is needed")
    if not (note or "").strip():
        raise ValueError("say what was done or why it is dismissed")
    with open_db() as con:
        row = con.execute("select kind from review_items where id = ?", (item_id,)).fetchone()
        if row and row["kind"] == "precedence":
            raise ValueError("an amendment link is decided with its own buttons: replaces, or both apply")
        done = con.execute("""update review_items set status = ?, resolved_by = ?, resolved_at = ?, resolution = ?
                              where id = ? and status = 'open'""",
                           (outcome, reviewer.strip(), now(), note.strip(), item_id)).rowcount
    if not done:
        raise LookupError("no such open review item")


# ---- contract sets: document details, amendment links, standard terms (Phase 3) ---------

CONTRACT_LABELS = ("contract", "dpa")


def queue_item(con, kind, problem, document_id=None, obligation_id=None, detail=None, supersession_id=None):
    return con.execute("""insert into review_items (kind, document_id, obligation_id, problem, detail, created_at,
                                                    supersession_id) values (?, ?, ?, ?, ?, ?, ?)""",
                       (kind, document_id, obligation_id, problem, detail, now(), supersession_id)).lastrowid


def close_items(con, where, args, outcome, by, why):
    """Close open review items matching `where`, saying who closed them and why."""
    con.execute(f"""update review_items set status = ?, resolved_by = ?, resolved_at = ?, resolution = ?
                    where status = 'open' and {where}""", (outcome, by, now(), why, *args))


def add_document_history(con, document_id, actor, action, detail):
    con.execute("insert into document_history (document_id, at, actor, action, detail) values (?, ?, ?, ?, ?)",
                (document_id, now(), actor, action, json.dumps(detail)))


def add_obligation_history(con, obligation_id, actor, action, detail):
    con.execute("insert into obligation_history (obligation_id, at, actor, action, detail) values (?, ?, ?, ?, ?)",
                (obligation_id, now(), actor, action, json.dumps(detail)))


def details_up_to_date(document_id, key):
    """True when this document's details already come from this exact reading."""
    with open_db() as con:
        row = con.execute("select details_key from documents where id = ?", (document_id,)).fetchone()
    return row is not None and row["details_key"] == key


def save_document_details(document_id, key, reply, checked, model):
    """Store what the model said about one contract document (role, signed or
    draft, effective date, what it amends) and what code made of it.

    `checked` comes from contracts.check_details(): an answer whose quote did not
    hold is already "unknown" there, and the reasons go to the review queue.
    Details a person has confirmed or corrected are never changed here; if a newer
    reading differs, that goes to the review queue instead."""
    values = {"doc_role": checked["role"], "signed_status": checked["signed_status"],
              "effective_date": checked["effective_date"], "amends_wording": checked["amends_wording"]}
    with open_db() as con:
        row = con.execute("select * from documents where id = ?", (document_id,)).fetchone()
        if row["details_status"] in ("confirmed", "corrected"):
            con.execute("update documents set details_key = ? where id = ?", (key, document_id))
            differs = {field: [row[field], value] for field, value in values.items() if row[field] != value}
            if differs:
                queue_item(con, "reextraction_differs", "A newer reading of this document's details differs from "
                           "what a person reviewed. The reviewed details were left as they are.",
                           document_id, detail=json.dumps(differs))
            return
        close_items(con, "document_id = ? and kind = 'uncertain_document'", (document_id,),
                    "dismissed", "code", "replaced by a newer reading of the document")
        con.execute("""update documents set doc_role = ?, signed_status = ?, effective_date = ?, amends_wording = ?,
                              details_status = 'model', details_key = ?, details_proposal = ?, details_evidence = ?,
                              details_reasons = ? where id = ?""",
                    (*values.values(), key, json.dumps(reply), json.dumps(checked["evidence"]),
                     json.dumps(checked["reasons"]), document_id))
        add_document_history(con, document_id, f"model: {model}", "proposed", {"reply": reply})
        add_document_history(con, document_id, "code", "checked", {"values": values, "reasons": checked["reasons"]})
        if checked["reasons"]:
            queue_item(con, "uncertain_document", "; ".join(checked["reasons"]), document_id)


def review_document(document_id, action, reviewer, note=None, changes=None):
    """A person confirms or corrects a contract document's details.
    changes may hold: doc_role, signed_status, effective_date (YYYY-MM-DD or empty),
    amends_document_id (another contract document of the same customer, or empty)."""
    if action not in ("confirm", "correct"):
        raise ValueError("action must be confirm or correct")
    if not (reviewer or "").strip():
        raise ValueError("a reviewer name is needed")
    reviewer = reviewer.strip()
    with open_db() as con:
        row = con.execute("select * from documents where id = ?", (document_id,)).fetchone()
        if row is None:
            raise LookupError("no such document")
        if row["label"] not in CONTRACT_LABELS:
            raise ValueError("only contract documents have these details")
        changed = {}
        for field, value in (changes or {}).items():
            value = value if value not in ("", None) else None
            if field == "doc_role" and value not in contracts.ROLES:
                raise ValueError(f"role must be one of {', '.join(contracts.ROLES)}")
            if field == "signed_status" and value not in contracts.SIGNED:
                raise ValueError("signed status must be executed, draft or unknown")
            if field == "effective_date" and value is not None:
                try:
                    value = datetime.date.fromisoformat(value).isoformat()
                except (TypeError, ValueError):
                    raise ValueError("the effective date must be written as YYYY-MM-DD") from None
            if field == "amends_document_id" and value is not None:
                value = int(value)
                target = con.execute("select customer_id, label from documents where id = ?", (value,)).fetchone()
                if (target is None or value == document_id or target["customer_id"] != row["customer_id"]
                        or target["label"] not in CONTRACT_LABELS):
                    raise ValueError("an amendment can only amend another contract document of the same customer")
            if field not in ("doc_role", "signed_status", "effective_date", "amends_document_id"):
                raise ValueError(f"{field} cannot be corrected")
            if row[field] != value:
                changed[field] = [row[field], value]
                con.execute(f"update documents set {field} = ? where id = ?", (value, document_id))
        if action == "correct" and not changed:
            raise ValueError("nothing was different from the current values")
        if "amends_document_id" in changed:
            con.execute("update documents set link_reason = ? where id = ?", (f"set by {reviewer}", document_id))
        status = "corrected" if changed else "confirmed"
        con.execute("update documents set details_status = ? where id = ?", (status, document_id))
        add_document_history(con, document_id, reviewer, status, {"note": note or None, "changes": changed or None})
        close_items(con, "document_id = ? and obligation_id is null and kind in "
                         "('uncertain_document', 'uncertain_link', 'reextraction_differs')",
                    (document_id,), "resolved", reviewer, f"{status} the document details")
    refresh(reviewer, note)       # the role, signed status or date can change which obligations an amendment replaces
    return get_document(document_id)


def get_document(document_id):
    """A contract document's details, history, open items, and the customer's
    other contract documents (for choosing what an amendment amends)."""
    with open_db() as con:
        out = document_summary(con, document_id)
        if out is None:
            return None
        out["history"] = [dict(r) | {"detail": json.loads(r["detail"]) if r["detail"] else None}
                          for r in con.execute("select * from document_history where document_id = ? order by id",
                                               (document_id,))]
        out["review_items"] = [dict(r) for r in con.execute(
            "select * from review_items where document_id = ? and obligation_id is null and status = 'open' "
            "order by id", (document_id,))]
        out["others"] = [document_summary(con, r["id"]) for r in con.execute(
            "select id from documents where customer_id = ? and id != ? and label in ('contract', 'dpa') order by id",
            (out["customer_id"], document_id))] if out["customer_id"] else []
    return out


def decide_precedence(supersession_id, decision, reviewer, note):
    """A person decides an amendment link: the newer obligation "replaces" the
    older one, or "both_apply". This is a legal reading, so it needs a name
    and a note. Code never makes this decision."""
    if decision not in ("replaces", "both_apply"):
        raise ValueError("decision must be replaces or both_apply")
    if not (reviewer or "").strip():
        raise ValueError("a reviewer name is needed")
    if not (note or "").strip():
        raise ValueError("say why (for example which clause of the amendment)")
    reviewer, note = reviewer.strip(), note.strip()
    words = {"replaces": "the amendment replaces the older obligation", "both_apply": "both obligations apply"}
    with open_db() as con:
        row = con.execute("select * from supersessions where id = ?", (supersession_id,)).fetchone()
        if row is None or row["status"] == "void":
            raise LookupError("no such amendment link")
        con.execute("update supersessions set status = ?, decided_by = ?, decided_at = ?, note = ? where id = ?",
                    (decision, reviewer, now(), note, supersession_id))
        close_items(con, "supersession_id = ?", (supersession_id,), "resolved", reviewer, f"{words[decision]}: {note}")
        for obligation_id in (row["newer_id"], row["older_id"]):
            add_obligation_history(con, obligation_id, reviewer, "amendment link decided",
                                   {"decision": words[decision], "note": note,
                                    "newer": row["newer_id"], "older": row["older_id"]})
    refresh(reviewer, note)


def refresh(actor="code", note=None):
    """Work out again everything code derives from documents and obligations:
    which document each amendment amends, which obligations an amendment may
    replace, each obligation's standing, and its standard-terms result.
    Safe to run at any time; a person's decisions are kept."""
    with open_db() as con:
        link_amendments(con)
        link_obligations(con, actor, note)
        judge_all(con)


def link_amendments(con):
    """For each amendment, find the document it amends (only when exactly one
    fits; a person's choice is never changed), and remind a person to check
    what it changes."""
    docs = [dict(r) for r in con.execute(
        "select * from documents where label in ('contract', 'dpa') and customer_id is not null")]
    for d in docs:
        person_set = d["details_status"] in ("confirmed", "corrected")
        if d["doc_role"] != "amendment":
            if d["amends_document_id"] is not None and not person_set:
                con.execute("update documents set amends_document_id = null, link_reason = null where id = ?", (d["id"],))
            continue
        if not person_set:
            candidates = [{"id": o["id"], "role": o["doc_role"], "effective_date": o["effective_date"]}
                          for o in docs if o["customer_id"] == d["customer_id"] and o["id"] != d["id"]
                          and o["doc_role"] != "amendment"]
            target, reason = contracts.link_target(d["amends_wording"], candidates)
            if target != d["amends_document_id"]:
                add_document_history(con, d["id"], "code", "linked", {"amends_document_id": target, "reason": reason})
            con.execute("update documents set amends_document_id = ?, link_reason = ? where id = ?",
                        (target, reason, d["id"]))
            waiting = con.execute("select 1 from review_items where document_id = ? and kind = 'uncertain_link' "
                                  "and status = 'open'", (d["id"],)).fetchone()
            if target is None and not waiting:
                queue_item(con, "uncertain_link", f"Which document does this amendment amend? Not linked: {reason}.",
                           d["id"])
            elif target is not None and waiting:
                close_items(con, "document_id = ? and kind = 'uncertain_link'", (d["id"],), "dismissed", "code",
                            f"linked: {reason}")
        reminded = con.execute("select 1 from review_items where document_id = ? and kind = 'amendment_check'",
                               (d["id"],)).fetchone()
        if not reminded and d["signed_status"] != "draft":
            queue_item(con, "amendment_check", "Check what this amendment changes. Code only links an amendment's "
                       "obligations to older ones of the same type and party; a deleted clause, or a change to "
                       "anything else, is not linked.", d["id"])


def link_obligations(con, actor="code", note=None):
    """Pair amendment obligations with older ones they may replace (rules in
    contracts.supersessions), open a review item for each new pair, retire
    pairs that no longer apply, and set every obligation's standing:
      superseded           a person decided an amendment replaces it
      possibly_superseded  an amendment may replace it; nobody has decided yet
      current              otherwise"""
    documents = {r["id"]: {"customer_id": r["customer_id"], "role": r["doc_role"] or "unknown",
                           "signed_status": r["signed_status"] or "unknown", "effective_date": r["effective_date"]}
                 for r in con.execute("select * from documents where label in ('contract', 'dpa')")}
    obs = [dict(r) for r in con.execute(
        "select id, document_id, customer_id, type, responsible_party, review_status, standing from obligations")]
    wanted = set(contracts.supersessions(documents, obs))
    live = {(r["newer_id"], r["older_id"]): r for r in con.execute("select * from supersessions where status != 'void'")}
    newer_document = {o["id"]: o["document_id"] for o in obs}
    for pair in sorted(wanted - live.keys()):
        earlier = con.execute("select * from supersessions where newer_id = ? and older_id = ?", pair).fetchone()
        detail = None
        if earlier:                       # the same pair was retired before and now applies again
            if earlier["retired_decision"]:
                detail = json.dumps({"earlier_decision": earlier["retired_decision"], "by": earlier["decided_by"],
                                     "note": earlier["note"]})
            con.execute("update supersessions set status = 'open', decided_by = null, decided_at = null, note = null "
                        "where id = ?", (earlier["id"],))
            pair_id = earlier["id"]
        else:
            pair_id = con.execute("insert into supersessions (newer_id, older_id, created_at) values (?, ?, ?)",
                                  (*pair, now())).lastrowid
        queue_item(con, "precedence", "An amendment has an obligation of the same type for the same party. "
                   "Does it replace the older one, or do both apply?", newer_document[pair[0]], pair[1],
                   detail, pair_id)
    for pair, row in live.items():
        if pair not in wanted:
            con.execute("update supersessions set status = 'void', retired_decision = case when status = 'open' "
                        "then retired_decision else status end where id = ?", (row["id"],))
            close_items(con, "supersession_id = ?", (row["id"],), "dismissed", "code",
                        "no longer applies: an obligation was re-read or rejected, or a document's details changed")
    for ob in obs:
        statuses = {r[0] for r in con.execute("select status from supersessions where older_id = ? and status != 'void'",
                                              (ob["id"],))}
        standing = ("superseded" if "replaces" in statuses else
                    "possibly_superseded" if "open" in statuses else "current")
        if standing != ob["standing"]:
            con.execute("update obligations set standing = ? where id = ?", (standing, ob["id"]))
            add_obligation_history(con, ob["id"], actor, "standing changed",
                                   {"from": ob["standing"], "to": standing, "note": note})


def approved_baseline(con):
    return con.execute("select * from baselines where approved_at is not null order by version desc limit 1").fetchone()


def judge_all(con):
    """Compare every obligation with the newest APPROVED standard terms. With
    none approved, every result is "unresolved". A change of result is written
    to the obligation's history."""
    baseline = approved_baseline(con)
    terms = json.loads(baseline["terms"]) if baseline else None
    for row in con.execute("select * from obligations").fetchall():
        if terms is None:
            result, reason, version = "unresolved", "no standard terms have been approved yet", None
        else:
            timing = con.execute("select * from timing where obligation_id = ?", (row["id"],)).fetchone()
            ob = {"type": row["type"], "responsible_party": row["responsible_party"],
                  "details": json.loads(row["details"]), "timing": dict(timing) if timing else None,
                  "locations": [dict(r) for r in con.execute("select region, rule from locations where obligation_id = ?",
                                                             (row["id"],))]}
            (result, reason), version = contracts.judge(ob, terms), str(baseline["version"])
        if (result, reason, version) != (row["nonstandard"], row["nonstandard_reason"], row["baseline_version"]):
            con.execute("update obligations set nonstandard = ?, nonstandard_reason = ?, baseline_version = ? where id = ?",
                        (result, reason, version, row["id"]))
            if (result, version) != (row["nonstandard"], row["baseline_version"]):
                add_obligation_history(con, row["id"], "code", "compared with standard terms",
                                       {"result": result, "reason": reason, "baseline_version": version})


def baselines():
    with open_db() as con:
        return [dict(r) | {"terms": json.loads(r["terms"])} for r in con.execute("select * from baselines order by version")]


def new_baseline(terms, reviewer, note=None):
    """Propose a new version of the standard terms. It starts NOT approved."""
    if not (reviewer or "").strip():
        raise ValueError("a reviewer name is needed")
    clean = contracts.check_terms(terms)
    with open_db() as con:
        version = con.execute("select coalesce(max(version), 0) + 1 from baselines").fetchone()[0]
        con.execute("insert into baselines (version, terms, source, created_at, created_by, note) values (?, ?, ?, ?, ?, ?)",
                    (version, json.dumps(clean), "entered on the page", now(), reviewer.strip(), note))
    return version


def approve_baseline(version, reviewer, note=None):
    """A person approves one version of the standard terms. From then on,
    obligations are judged against the newest approved version."""
    if not (reviewer or "").strip():
        raise ValueError("a reviewer name is needed")
    with open_db() as con:
        row = con.execute("select * from baselines where version = ?", (version,)).fetchone()
        if row is None:
            raise LookupError("no such version of the standard terms")
        if row["approved_at"]:
            raise ValueError("this version is already approved")
        con.execute("update baselines set approved_by = ?, approved_at = ?, note = coalesce(?, note) where version = ?",
                    (reviewer.strip(), now(), note or None, version))
    refresh()


def contract_sets():
    """Each customer's contract documents in date order, with their details and open items."""
    with open_db() as con:
        out = []
        for c in con.execute("""select distinct c.id, c.name from customers c join documents d on d.customer_id = c.id
                                where d.label in ('contract', 'dpa') order by c.name""").fetchall():
            documents = []
            for r in con.execute("""select id from documents where customer_id = ? and label in ('contract', 'dpa')
                                    order by coalesce(effective_date, '9999'), id""", (c["id"],)).fetchall():
                d = document_summary(con, r["id"])
                d["obligations"] = con.execute("select count(*) from obligations where document_id = ?", (r["id"],)).fetchone()[0]
                d["open_items"] = con.execute("select count(*) from review_items where document_id = ? and status = 'open'",
                                              (r["id"],)).fetchone()[0]
                documents.append(d)
            undecided = con.execute("""select count(*) from supersessions s join obligations o on o.id = s.older_id
                                       where o.customer_id = ? and s.status = 'open'""", (c["id"],)).fetchone()[0]
            out.append({"customer_id": c["id"], "customer": c["name"], "documents": documents,
                        "undecided_links": undecided})
    return out


def register_options():
    """Values for the register's filter menus: only what is actually in the database."""
    with open_db() as con:
        return {"customers": [dict(r) for r in con.execute(
                    "select distinct c.id, c.name from customers c join obligations o on o.customer_id = c.id "
                    "order by c.name")],
                "types": [r[0] for r in con.execute("select distinct type from obligations order by type")],
                "all_customers": [dict(r) for r in con.execute("select id, name from customers order by name")]}


def coverage():
    """Everything the "Imports and coverage" view shows, counted across all imports."""
    with open_db() as con:
        one = lambda sql, *a: con.execute(sql, a).fetchone()[0]
        out = {
            "files_by_outcome": dict(con.execute("select outcome, count(*) from files group by 1").fetchall()),
            "documents": one("select count(*) from documents"),
            "documents_by_label": dict(con.execute(
                "select coalesce(label, 'not sorted'), count(*) from documents group by 1").fetchall()),
            "contract_documents": one("select count(*) from documents where label in ('contract', 'dpa')"),
            "contract_documents_read": one("select count(*) from documents d where label in ('contract', 'dpa') "
                                           "and exists (select 1 from obligation_runs r where r.document_id = d.id)"),
            "contract_documents_no_customer": one(
                "select count(*) from documents where label in ('contract', 'dpa') and customer_id is null"),
            "sort_failed": one("select count(*) from documents where sort_status = 'failed'"),
            "details_not_read": one("select count(*) from documents where label in ('contract', 'dpa') "
                                    "and customer_id is not null and details_status is null"),
            "signed_unknown": one("select count(*) from documents where label in ('contract', 'dpa') "
                                  "and coalesce(signed_status, 'unknown') = 'unknown'"),
            "unreadable_pages": [dict(r) for r in con.execute("""
                select p.page, (select name from files f where f.document_id = p.document_id and f.outcome = 'stored'
                                order by f.id limit 1) as document_name
                from pages p where p.readable = 0""")],
            "extraction_failed": one("select count(*) from review_items where status = 'open' and kind = 'extraction_failed'"),
            "obligations_by_check": dict(con.execute("select check_status, count(*) from obligations group by 1").fetchall()),
            "obligations_by_review": dict(con.execute("select review_status, count(*) from obligations group by 1").fetchall()),
            "open_review_items": dict(con.execute(
                "select kind, count(*) from review_items where status = 'open' group by 1").fetchall()),
            "imports": [dict(r) for r in con.execute("""
                select i.id, i.started_at, i.finished_at, i.state, i.error,
                       (select count(*) from files f where f.import_id = i.id) as files
                from imports i order by i.id desc""")],
            "documents_list": [dict(r) for r in con.execute("""
                select d.id, d.label, c.name as customer, d.sort_status, d.extract_status, d.size,
                       (select name from files f where f.document_id = d.id and f.outcome = 'stored'
                        order by f.id limit 1) as name,
                       (select count(*) from files f where f.document_id = d.id) as copies,
                       (select count(*) from pages p where p.document_id = d.id) as pages,
                       (select count(*) from pages p where p.document_id = d.id and p.readable = 0) as unreadable_pages,
                       (select count(*) from obligations o where o.document_id = d.id) as obligations,
                       exists (select 1 from obligation_runs r where r.document_id = d.id) as read_for_obligations
                from documents d left join customers c on c.id = d.customer_id
                order by c.name, d.label""")],
            "not_read_files": [dict(r) for r in con.execute("""
                -- the same file received in several imports is listed once
                select name, outcome, reason, count(*) as times_received from files
                where outcome in ('unsupported', 'unreadable', 'damaged', 'too_large')
                group by coalesce(sha256, name), outcome order by min(id)""")],
        }
    # Reasons the register may not cover everything that was received.
    gaps = []
    if out["not_read_files"]:
        gaps.append(f"{len(out['not_read_files'])} received file(s) could not be read. If any of them is a "
                    "contract, its obligations are missing from the register.")
    if out["unreadable_pages"]:
        gaps.append(f"{len(out['unreadable_pages'])} page(s) had no readable text (scans?) and were not checked.")
    if out["contract_documents_no_customer"]:
        gaps.append(f"{out['contract_documents_no_customer']} contract document(s) have no customer assigned.")
    if out["sort_failed"]:
        gaps.append(f"{out['sort_failed']} document(s) could not be sorted.")
    if out["extraction_failed"]:
        gaps.append(f"{out['extraction_failed']} section(s) of contract documents could not be read by the model.")
    unread = out["contract_documents"] - out["contract_documents_read"]
    if unread:
        gaps.append(f"{unread} contract document(s) have not been read for obligations yet.")
    if out["details_not_read"]:
        gaps.append(f"{out['details_not_read']} contract document(s) have not been read for their role, signed "
                    "status and dates, so amendments involving them are not linked.")
    if out["signed_unknown"]:
        gaps.append(f"{out['signed_unknown']} contract document(s) do not show whether they were signed. "
                    "Their obligations may not be in force.")
    if out["open_review_items"].get("uncertain_link"):
        gaps.append(f"{out['open_review_items']['uncertain_link']} amendment(s) are not linked to the document they amend.")
    if out["open_review_items"].get("precedence"):
        gaps.append(f"{out['open_review_items']['precedence']} obligation(s) may be replaced by an amendment; "
                    "nobody has decided yet.")
    out["gaps"] = gaps
    return out


def finding_reviews():
    with open_db() as con:
        return {r["finding_id"]: r["status"] for r in con.execute("select * from finding_reviews")}


def set_finding_review(finding_id, status, reviewer=None):
    with open_db() as con:
        if status == "clear":
            con.execute("delete from finding_reviews where finding_id = ?", (finding_id,))
        else:
            con.execute("insert or replace into finding_reviews values (?, ?, ?, ?)", (finding_id, status, reviewer, now()))

# ---- questionnaire drafting (Phase 5) ------------------------------------------------

PASSAGE_VERSION = "1"      # raise when passage_spans() cuts documents differently


def passage_spans(text, limit=600):
    """Cut a document into passages for searching: paragraphs (separated by a blank
    line or a page break); a paragraph longer than `limit` is cut at line ends."""
    spans, start = [], 0
    for brk in list(re.finditer(r"\n[ \t]*\n|\f", text)) + [None]:
        end = brk.start() if brk else len(text)
        s = start
        while s < end:
            e = end
            if e - s > limit:
                cut = text.rfind("\n", s, s + limit)
                e = cut if cut > s else end
            piece = text[s:e]
            if piece.strip():
                spans.append((s + len(piece) - len(piece.lstrip()), s + len(piece.rstrip())))
            s = e + 1
        start = brk.end() if brk else len(text)
    return spans


def index_passages(con):
    """Put every document not yet indexed (or indexed by an older version) into the search index."""
    for d in con.execute("select id, text from documents where coalesce(passages_version, '') != ?",
                         (PASSAGE_VERSION,)).fetchall():
        for old in con.execute("select id from passages where document_id = ?", (d["id"],)).fetchall():
            con.execute("delete from passage_index where rowid = ?", (old["id"],))
        con.execute("delete from passages where document_id = ?", (d["id"],))
        for start, end in passage_spans(d["text"]):
            pid = con.execute("insert into passages (document_id, start_pos, end_pos) values (?, ?, ?)",
                              (d["id"], start, end)).lastrowid
            con.execute("insert into passage_index (rowid, text) values (?, ?)", (pid, d["text"][start:end]))
        con.execute("update documents set passages_version = ? where id = ?", (PASSAGE_VERSION, d["id"]))


DOC_NAME = "(select name from files f where f.document_id = d.id and f.outcome = 'stored' order by f.id limit 1)"
# This customer's signed (or unknown-status) contracts: searched only when switched on
# for the questionnaire. Other customers' contracts and draft contracts never are.
CUSTOMER_CONTRACT = """d.label in ('contract', 'dpa') and d.customer_id = :customer
                       and coalesce(d.signed_status, 'unknown') != 'draft'"""
SCOPE_FIELDS = ("product", "deployment", "region")


def scope_values(text):
    return {x.strip().lower() for x in (text or "").split(",") if x.strip()}


def in_scope(entry, scope):
    """An entry applies unless both it and the questionnaire name a product (or
    deployment, or region) and they share none. Empty means "applies to all"."""
    for field in SCOPE_FIELDS:
        want, have = scope_values((scope or {}).get(field)), scope_values(entry[field])
        if want and have and not want & have:
            return False
    return True


def answer_text(a):
    return f"Question: {a['question']}\nApproved answer: {a['answer']}"


def search_passages(words, customer_id, scope=None, use_contracts=False):
    """Keyword search for drafting. Returns (passages, searched): the best
    passages of each kind, numbered for the prompt, and a record of what was
    and was not searched (kept with every draft, shown in full when nothing is found).
    Only the Knowledge Base is searched: documents a person approved into it and
    approved answers, current and in scope. This customer's contracts are added
    only when use_contracts is on. This is set here in code; the model never
    chooses what it is shown."""
    scope = {f: (scope or {}).get(f) or None for f in SCOPE_FIELDS}
    contracts = bool(use_contracts and customer_id)
    args = {"customer": customer_id}
    with open_db() as con:
        index_passages(con)
        one = lambda sql: con.execute(sql, args).fetchone()[0]
        customer = con.execute("select name from customers where id = :customer", args).fetchone()
        entries = [dict(r) for r in con.execute("select * from kb_entries where retired_at is null")]
        kb = {e["document_id"]: e for e in entries if in_scope(e, scope)}
        answers = [dict(r) for r in con.execute("select * from kb_answers where retired_at is null")]
        usable = {a["id"]: a for a in answers if in_scope(a, scope)}
        kinds = {k: sum(e["kind"] == k for e in kb.values()) for k in drafting.KB_KINDS}
        kinds["approved answer"] = len(usable)
        kinds["contract"] = one(f"select count(*) from documents d where {CUSTOMER_CONTRACT}") if contracts else 0
        searched = {
            "words": words, "customer": customer["name"] if customer else None, "scope": scope, "contracts": contracts,
            "kinds": kinds,
            "not_searched": {
                "documents not approved into the Knowledge Base": one(
                    """select count(*) from documents d where d.sort_status = 'done' and d.label not in ('contract', 'dpa')
                       and not exists (select 1 from kb_entries k where k.document_id = d.id and k.retired_at is null)"""),
                "Knowledge Base entries for another product, deployment or region": len(entries) - len(kb) + len(answers) - len(usable),
                "retired Knowledge Base entries": one("select count(*) from kb_entries where retired_at is not null")
                    + one("select count(*) from kb_answers where retired_at is not null"),
                "contract documents of this customer (not switched on for this questionnaire)":
                    0 if contracts or not customer_id else one(f"select count(*) from documents d where {CUSTOMER_CONTRACT}"),
                "contract documents of other customers": one(
                    "select count(*) from documents where label in ('contract', 'dpa') and customer_id is not :customer"),
                "draft contract documents of this customer": one(
                    "select count(*) from documents where label in ('contract', 'dpa') and customer_id = :customer "
                    "and signed_status = 'draft'"),
                "documents that could not be sorted": one("select count(*) from documents where sort_status = 'failed'")},
        }
        query = drafting.fts_query(words)
        rows = con.execute(f"""
            select p.id, p.document_id, p.start_pos, p.end_pos, d.label, d.customer_id, c.name as customer,
                   {DOC_NAME} as document_name, d.text
            from passage_index join passages p on p.id = passage_index.rowid
            join documents d on d.id = p.document_id left join customers c on c.id = d.customer_id
            where passage_index match :query and d.sort_status = 'done'
              and (d.id in (select value from json_each(:kb)) or (:contracts and {CUSTOMER_CONTRACT}))
            order by bm25(passage_index) limit 400""",
            {**args, "query": query, "kb": json.dumps(list(kb)), "contracts": int(contracts)}).fetchall() if words else []
        hits = [r[0] for r in con.execute(
            """select rowid from kb_answer_index where kb_answer_index match :query
               and rowid in (select value from json_each(:ids)) order by bm25(kb_answer_index) limit 50""",
            {"query": query, "ids": json.dumps(list(usable))})] if words and usable else []
    # Approved answers first, then documents, best matches first. A passage word
    # for word the same as one already chosen is shown once.
    candidates = [{"answer_id": a, "kind": "approved answer", "customer": None, "document_id": None,
                   "document_name": f"approved answer #{a}", "start": 0, "end": len(answer_text(usable[a])),
                   "text": answer_text(usable[a]), "shows_implemented": bool(usable[a]["shows_implemented"])} for a in hits]
    candidates += [{"passage_id": r["id"], "document_id": r["document_id"], "answer_id": None,
                    "kind": kb[r["document_id"]]["kind"] if r["document_id"] in kb else "contract",
                    "customer": r["customer"], "document_name": r["document_name"] or "document",
                    "start": r["start_pos"], "end": r["end_pos"], "text": r["text"][r["start_pos"]:r["end_pos"]]} for r in rows]
    per_kind, passages, seen = {}, [], set()
    for c in candidates:
        same = " ".join(c["text"].split()).lower()
        if per_kind.get(c["kind"], 0) >= drafting.PER_KIND or same in seen:
            continue
        seen.add(same)
        per_kind[c["kind"]] = per_kind.get(c["kind"], 0) + 1
        passages.append({"n": len(passages) + 1, **c})
    searched["offered"] = len(passages)
    searched["passages"] = [p.get("passage_id") or f"answer {p['answer_id']}" for p in passages]
    return passages, searched


def save_questionnaire(name, data, text, customer_id, loaded_by, split_key, reply, questions, problems, misses,
                       scope=None, use_contracts=False):
    """Store a loaded questionnaire, its original file, and the questions code kept.
    scope ({product, deployment, region}) says which Knowledge Base entries apply;
    use_contracts adds this customer's own contracts to the search."""
    if not (loaded_by or "").strip():
        raise ValueError("type your name first: every questionnaire records who loaded it")
    sha = hashlib.sha256(data).hexdigest()
    documents_dir().mkdir(parents=True, exist_ok=True)
    stored = documents_dir() / sha
    if not stored.exists():
        stored.write_bytes(data)
    with open_db() as con:
        if customer_id is not None and con.execute("select 1 from customers where id = ?", (customer_id,)).fetchone() is None:
            raise ValueError("no such customer")
        scope = {f: ((scope or {}).get(f) or "").strip() or None for f in SCOPE_FIELDS}
        qid = con.execute("""insert into questionnaires (name, customer_id, sha256, stored_path, text, loaded_by, loaded_at,
                             split_key, split_model, split_proposal, split_problems, possible_misses,
                             product, deployment, region, use_contracts)
                             values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                          (name, customer_id, sha, relative(stored), text, loaded_by.strip(), now(), split_key, drafting.MODEL,
                           json.dumps(reply), json.dumps(problems), json.dumps(misses),
                           scope["product"], scope["deployment"], scope["region"],
                           int(bool(use_contracts and customer_id)))).lastrowid
        for q in questions:
            con.execute("""insert into questionnaire_items (questionnaire_id, ref, text, start_pos, end_pos, added_by, added_at)
                           values (?, ?, ?, ?, ?, 'model, checked by code', ?)""",
                        (qid, q["ref"], q["text"], q["start"], q["end"], now()))
    return qid


def add_question(questionnaire_id, text, ref, reviewer):
    """A person adds a question the split missed. If its words are in the file,
    the text is copied from the file; otherwise it is kept as typed."""
    if not (reviewer or "").strip():
        raise ValueError("type your name first")
    if not (text or "").strip():
        raise ValueError("the question is empty")
    with open_db() as con:
        q = con.execute("select text from questionnaires where id = ?", (questionnaire_id,)).fetchone()
        if q is None:
            raise LookupError("no such questionnaire")
        spot = evidence.locate(text, q["text"])
        return con.execute("""insert into questionnaire_items (questionnaire_id, ref, text, start_pos, end_pos, added_by, added_at)
                              values (?, ?, ?, ?, ?, ?, ?)""",
                           (questionnaire_id, (ref or "").strip() or None,
                            q["text"][spot[0]:spot[1]] if spot else text.strip(),
                            spot[0] if spot else None, spot[1] if spot else None, reviewer.strip(), now())).lastrowid


def _source(con, row):
    out = {"document_id": row["document_id"], "answer_id": row["answer_id"], "kind": row["kind"], "quote": row["quote"],
           "start": row["start_pos"], "end": row["end_pos"], "hash": None, "doc": f"approved answer #{row['answer_id']}"}
    if row["document_id"] is not None:
        d = con.execute(f"select d.sha256, {DOC_NAME} as name from documents d where d.id = ?", (row["document_id"],)).fetchone()
        out.update(hash=d["sha256"][:16], doc=d["name"] or "document")
    return out


DECISION_WORDS = {"approved": "approved", "left_blank": "left blank on purpose", "reopened": "reopened"}


def _item(con, row):
    """One question with its current answer, status, sources and full history."""
    drafts = con.execute("select * from drafts where item_id = ? order by id", (row["id"],)).fetchall()
    decisions = con.execute("select * from answer_decisions where item_id = ? order by id", (row["id"],)).fetchall()
    latest = drafts[-1] if drafts else None
    decided = decisions[-1] if decisions and decisions[-1]["action"] in ("approved", "left_blank") else None
    draft = None
    if latest:
        draft = {"id": latest["id"], "status": latest["status"], "answer": latest["answer"], "outcome": latest["outcome"],
                 "reasons": json.loads(latest["reasons"]), "created_at": latest["created_at"],
                 "searched": drafting.describe_search(json.loads(latest["search"])),
                 "proposal": json.loads(latest["proposal"]),
                 "sources": [_source(con, s) for s in con.execute(
                     "select * from draft_sources where draft_id = ? order by id", (latest["id"],))]}
    history = [{"at": d["created_at"], "who": f"model: {d['model']}" if d["model"] else "code",
                "what": "drafted: " + d["status"].replace("_", " ")} for d in drafts]
    history += [{"at": d["at"], "who": d["reviewer"],
                 "what": DECISION_WORDS[d["action"]] + (" (edited)" if d["edited"] else "") +
                         (f": {d['note']}" if d["note"] else "")} for d in decisions]
    reused = [dict(a) for a in con.execute("select * from kb_answers where from_item_id = ? order by id", (row["id"],))]
    history += [{"at": a["approved_at"], "who": a["approved_by"],
                 "what": f"saved to the Knowledge Base as reusable answer #{a['id']}"} for a in reused]
    history += [{"at": a["retired_at"], "who": a["retired_by"], "what": f"retired reusable answer #{a['id']}"}
                for a in reused if a["retired_at"]]
    if draft:
        draft["basis"] = list(dict.fromkeys(drafting.BASIS.get(s["kind"], s["kind"]) for s in draft["sources"]))
    return {"id": row["id"], "ref": row["ref"], "text": row["text"], "added_by": row["added_by"],
            "in_file": row["start_pos"] is not None,
            "status": "human_reviewed" if decided else (latest["status"] if latest else "not_drafted"),
            "answer": decided["answer"] if decided else (latest["answer"] if latest else None),
            "approved": dict(decided) if decided else None, "draft": draft,
            "reusable": next(({"id": a["id"], "by": a["approved_by"], "at": a["approved_at"]}
                              for a in reused if not a["retired_at"]), None),
            "history": sorted(history, key=lambda h: h["at"])}


ITEM_ORDER = "order by coalesce(start_pos, 1e12), id"     # file order; added questions last


def answer_hash(item):
    """Fingerprint of the answer a consistency check looked at, to tell when it is out of date."""
    answer = (item["approved"] or {}).get("answer") if item["approved"] else (item["draft"] or {}).get("answer")
    return hashlib.sha256((answer or "").encode()).hexdigest()[:16]


def _latest_check(con, questionnaire_id):
    row = con.execute("select * from consistency_checks where questionnaire_id = ? order by id desc limit 1",
                      (questionnaire_id,)).fetchone()
    return {**json.loads(row["result"]), "id": row["id"], "created_at": row["created_at"]} if row else None


def _apply_check(item, check):
    """Attach the latest consistency check to one question. A conflict with the
    customer's contract turns an unapproved draft's status into "conflicting";
    a question not yet drafted is flagged too (an earlier answer to this customer
    already conflicts); an approved answer keeps its approval but still shows the finding."""
    if check is None:
        item["consistency"] = {"state": "not_checked"}
        return item
    stale = check["answer_hashes"].get(str(item["id"])) != answer_hash(item)
    mine = lambda rows: [f for f in rows if item["id"] in f["item_ids"]]
    found, unclear = mine(check["findings"]), mine(check["not_comparable"])
    item["consistency"] = {"state": "out_of_date" if stale else ("conflict" if found else "checked"),
                           "findings": found, "not_comparable": unclear, "at": check["created_at"],
                           "note": check.get("note")}
    if found and not stale and item["status"] != "human_reviewed":
        item["status"] = "conflicting"
        if item["draft"]:
            item["draft"]["reasons"] = [f"Consistency check: {f['title']}" for f in found] + item["draft"]["reasons"]
    return item


def customer_documents(customer_id):
    """A customer's signed (or unknown-status) contract documents and the
    questionnaires we answered for them, for the consistency check."""
    with open_db() as con:
        return [dict(r) for r in con.execute(f"""
            select d.id, d.label, d.text, d.sha256, {DOC_NAME} as name from documents d
            where d.customer_id = ? and d.sort_status = 'done' and (d.label = 'questionnaire'
                  or (d.label in ('contract', 'dpa') and coalesce(d.signed_status, 'unknown') != 'draft'))
            order by d.id""", (customer_id,))]


def save_consistency_check(questionnaire_id, result):
    with open_db() as con:
        con.execute("insert into consistency_checks (questionnaire_id, rules_version, result, created_at) values (?, ?, ?, ?)",
                    (questionnaire_id, result["rules_version"], json.dumps(result), now()))
        return _latest_check(con, questionnaire_id)


def get_item(item_id):
    with open_db() as con:
        row = con.execute("select * from questionnaire_items where id = ?", (item_id,)).fetchone()
        if row is None:
            return None
        out = _apply_check(_item(con, row), _latest_check(con, row["questionnaire_id"]))
        q = con.execute("""select q.customer_id, c.name as customer, q.product, q.deployment, q.region, q.use_contracts
                           from questionnaires q left join customers c on c.id = q.customer_id where q.id = ?""",
                        (row["questionnaire_id"],)).fetchone()
        out.update(customer_id=q["customer_id"], customer=q["customer"], questionnaire_id=row["questionnaire_id"],
                   scope={f: q[f] for f in SCOPE_FIELDS}, use_contracts=bool(q["use_contracts"]))
        return out


def _counts(items):
    counts = {s: 0 for s in drafting.STATUSES + ("not_drafted",)}
    for i in items:
        counts[i["status"]] += 1
    return counts


def list_questionnaires():
    with open_db() as con:
        out = []
        for q in con.execute("""select q.id, q.name, q.loaded_by, q.loaded_at, c.name as customer from questionnaires q
                                left join customers c on c.id = q.customer_id order by q.id desc""").fetchall():
            check = _latest_check(con, q["id"])
            items = [_apply_check(_item(con, r), check) for r in con.execute(
                f"select * from questionnaire_items where questionnaire_id = ? {ITEM_ORDER}", (q["id"],))]
            out.append({**dict(q), "questions": len(items), "counts": _counts(items)})
        return out


def get_questionnaire(questionnaire_id):
    with open_db() as con:
        q = con.execute("""select q.*, c.name as customer from questionnaires q left join customers c on c.id = q.customer_id
                           where q.id = ?""", (questionnaire_id,)).fetchone()
        if q is None:
            return None
        check = _latest_check(con, questionnaire_id)
        items = [_apply_check(_item(con, r), check) for r in con.execute(
            f"select * from questionnaire_items where questionnaire_id = ? {ITEM_ORDER}", (questionnaire_id,))]
        return {"id": q["id"], "name": q["name"], "customer": q["customer"], "customer_id": q["customer_id"],
                "scope": {f: q[f] for f in SCOPE_FIELDS}, "use_contracts": bool(q["use_contracts"]),
                "consistency": check,
                "loaded_by": q["loaded_by"], "loaded_at": q["loaded_at"],
                "problems": json.loads(q["split_problems"] or "[]"),
                "possible_misses": json.loads(q["possible_misses"] or "[]"),
                "items": items, "counts": _counts(items)}


def save_draft(item_id, key, searched, reply, checked):
    """Store a new draft. An approved answer is never redrafted: reopen it first."""
    with open_db() as con:
        last = con.execute("select action from answer_decisions where item_id = ? order by id desc limit 1",
                           (item_id,)).fetchone()
        if last and last["action"] in ("approved", "left_blank"):
            raise ValueError("this answer was approved by a person; reopen it before drafting again")
        draft_id = con.execute("""insert into drafts (item_id, draft_key, model, search, proposal, outcome, answer, status,
                                  reasons, created_at) values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                               (item_id, key, drafting.MODEL if key else None, json.dumps(searched), json.dumps(reply),
                                checked["outcome"], checked["answer"], checked["status"], json.dumps(checked["reasons"]),
                                now())).lastrowid
        for s in checked["sources"]:
            con.execute("""insert into draft_sources (draft_id, document_id, answer_id, kind, start_pos, end_pos, quote)
                           values (?, ?, ?, ?, ?, ?, ?)""",
                        (draft_id, s["document_id"], s.get("answer_id"), s["kind"], s["start"], s["end"], s["quote"]))
    return draft_id


def decide_answer(item_id, action, reviewer, answer=None, note=None):
    """A person approves an answer (as drafted or edited), leaves it blank on
    purpose, or reopens it. Approving anything but a supported draft needs a
    note saying why. Decisions are only ever added, never changed."""
    reviewer, note = (reviewer or "").strip(), (note or "").strip() or None
    if not reviewer:
        raise ValueError("type your name first: every decision records who made it")
    item = get_item(item_id)
    if item is None:
        raise LookupError("no such question")
    approved, draft = item["status"] == "human_reviewed", item["draft"]
    if action == "reopen":
        if not approved:
            raise ValueError("only an approved answer can be reopened")
        answer, edited = None, 0
    elif approved:
        raise ValueError("this answer is already approved; reopen it first")
    elif action == "approve":
        answer = (answer or "").strip()
        if not answer:
            raise ValueError("the answer is empty; use “Leave blank” to approve no answer")
        if draft is None and not note:
            raise ValueError("there is no draft: add a note saying where this answer comes from")
        if draft and item["status"] != "supported" and not note:
            raise ValueError(f"the draft is marked {item['status'].replace('_', ' ')}: "
                             "add a note saying why you approve this answer")
        edited = int(answer != (draft["answer"] or "").strip()) if draft else 1
    elif action == "leave_blank":
        if not note:
            raise ValueError("add a note saying why this question is left blank")
        answer, edited = None, 0
    else:
        raise ValueError("unknown action")
    stored = {"approve": "approved", "leave_blank": "left_blank", "reopen": "reopened"}[action]
    with open_db() as con:
        con.execute("""insert into answer_decisions (item_id, draft_id, action, answer, edited, reviewer, note, at)
                       values (?, ?, ?, ?, ?, ?, ?, ?)""",
                    (item_id, draft["id"] if draft else None, stored, answer, edited, reviewer, note, now()))
    return get_item(item_id)


STATUS_WORDS = {"human_reviewed": "Approved by a person", "supported": "Supported by sources, not reviewed",
                "ambiguous": "Ambiguous", "conflicting": "Conflicting sources", "not_found": "Not found",
                "not_drafted": "Not drafted"}


def export_rows(questionnaire_id):
    """Rows for the spreadsheet. The 'Approved answer' column is filled ONLY from
    a person's recorded approval; a draft goes in its own, clearly named column."""
    q = get_questionnaire(questionnaire_id)
    if q is None:
        return None, None
    rows = []
    for i in q["items"]:
        ok, draft = i["approved"], i["draft"] or {}
        rows.append({
            "Ref": i["ref"] or "", "Question": i["text"],
            "Approved answer": (ok["answer"] or "(left blank on purpose)") if ok else "",
            "Approved by": ok["reviewer"] if ok else "", "Approved at": ok["at"] if ok else "",
            "Status": STATUS_WORDS[i["status"]],
            "Draft answer (NOT approved)": "" if ok else (draft.get("answer") or ""),
            "Draft status": STATUS_WORDS.get(draft.get("status"), ""),
            "Sources": "\n".join(f"[{s['kind']}] {s['doc']}: “{s['quote']}”" for s in draft.get("sources", [])),
            "Why this status": " ".join(draft.get("reasons", [])),
            "What was searched": " ".join(draft.get("searched", [])) if draft.get("status") == "not_found" else "",
            "Approval note": (ok["note"] or "") if ok else "",
            "Consistency with contract": {"not_checked": "not checked", "out_of_date": "answer changed since the last check",
                                          "checked": "no conflict found", "conflict": "CONFLICT"}[i["consistency"]["state"]]
                                         + "".join(f" {f['title']}" for f in i["consistency"].get("findings", [])),
        })
    return q, rows


# ---- the Knowledge Base --------------------------------------------------------------
# What questionnaire answers are drafted from. A document enters only when a person
# approves it and says what kind it is; a reusable answer only when a person saves
# an approved, supported, non-customer-specific answer. Entries are retired, never deleted.

def _scope(values):
    return {f: ", ".join(sorted(scope_values((values or {}).get(f)))) or None for f in SCOPE_FIELDS}


def _person(reviewer):
    reviewer = (reviewer or "").strip()
    if not reviewer:
        raise ValueError("type your name first: every Knowledge Base change records who made it")
    return reviewer


def add_kb_entry(document_id, kind, reviewer, scope=None, note=None, replaces=None):
    """A person approves a document into the Knowledge Base as one kind. Contracts,
    DPAs and earlier questionnaires are refused: contracts belong to the register,
    and earlier answers come in only as approved reusable answers."""
    reviewer = _person(reviewer)
    if kind not in drafting.KB_KINDS:
        raise ValueError("choose what kind of source it is: " + ", ".join(drafting.KB_KINDS))
    with open_db() as con:
        d = con.execute("select label, sort_status from documents where id = ?", (document_id,)).fetchone()
        if d is None:
            raise LookupError("no such document")
        if d["label"] in drafting.NOT_FOR_KB:
            raise ValueError({"questionnaire": "an earlier questionnaire is not a source: save its approved answers instead"}
                             .get(d["label"], "a customer contract stays in the obligations register; it cannot show "
                                              "what the company does for everyone, so it is not a Knowledge Base source"))
        if d["sort_status"] != "done":
            raise ValueError("this document has not been sorted yet")
        if con.execute("select 1 from kb_entries where document_id = ? and retired_at is null", (document_id,)).fetchone():
            raise ValueError("this document is already in the Knowledge Base")
        if replaces:
            old = con.execute("select retired_at from kb_entries where id = ?", (replaces,)).fetchone()
            if old is None or old["retired_at"]:
                raise ValueError("the entry it replaces is not a current Knowledge Base entry")
            con.execute("update kb_entries set retired_by = ?, retired_at = ?, retired_note = ? where id = ?",
                        (reviewer, now(), f"replaced by a newer version (document {document_id})", replaces))
        scope = _scope(scope)
        return con.execute("""insert into kb_entries (document_id, kind, product, deployment, region, approved_by, approved_at, note)
                              values (?, ?, ?, ?, ?, ?, ?, ?)""",
                           (document_id, kind, scope["product"], scope["deployment"], scope["region"], reviewer, now(),
                            (note or "").strip() or None)).lastrowid


def retire_kb_entry(entry_id, reviewer, note=None, table="kb_entries"):
    """A person takes a document (or an approved answer) out of use. It stays on record."""
    reviewer = _person(reviewer)
    if not (note or "").strip():
        raise ValueError("add a note saying why it is no longer current")
    with open_db() as con:
        row = con.execute(f"select retired_at from {table} where id = ?", (entry_id,)).fetchone()
        if row is None:
            raise LookupError("no such entry")
        if row["retired_at"]:
            raise ValueError("already retired")
        con.execute(f"update {table} set retired_by = ?, retired_at = ?, retired_note = ? where id = ?",
                    (reviewer, now(), note.strip(), entry_id))


def reuse_answer(item_id, reviewer, scope=None, note=None):
    """Save an approved questionnaire answer as a general, reusable answer. Its own
    step, by a named person: approving an answer for one questionnaire never does
    this. Refused when the answer is customer-specific or not fully supported."""
    reviewer, note = _person(reviewer), (note or "").strip() or None
    item = get_item(item_id)
    if item is None:
        raise LookupError("no such question")
    ok, draft = item["approved"], item["draft"]
    if not ok or not ok["answer"]:
        raise ValueError("only an answer a person approved (with text) can become a reusable answer")
    if item["reusable"]:
        raise ValueError(f"already saved as reusable answer #{item['reusable']['id']}")
    kinds = {s["kind"] for s in (draft or {}).get("sources", [])}
    if "contract" in kinds:
        raise ValueError(f"this answer relies on {item['customer'] or 'a customer'}'s contract: it is customer-specific "
                         "and cannot become a general answer")
    if not draft or draft["status"] != "supported" or draft["id"] != ok["draft_id"]:
        raise ValueError("only an answer whose draft was supported by Knowledge Base sources can become a general answer; "
                         "an ambiguous, conflicting or hand-written answer stays with this questionnaire")
    if kinds - set(drafting.KB_KINDS) - {"approved answer"}:
        raise ValueError("this answer relies on sources from before the Knowledge Base; draft it again from the Knowledge Base first")
    name = (item["customer"] or "").split()
    if name and re.search(rf"\b{re.escape(name[0])}\b", ok["answer"], re.I):
        raise ValueError(f"the answer names {item['customer']}: it is customer-specific and cannot become a general answer")
    if ok["edited"] and not note:
        raise ValueError("the approved wording differs from the checked draft: add a note saying the sources still support it")
    with open_db() as con:
        for s in draft["sources"]:
            current = (con.execute("select 1 from kb_entries where document_id = ? and retired_at is null", (s["document_id"],))
                       if s["document_id"] is not None else
                       con.execute("select 1 from kb_answers where id = ? and retired_at is null", (s["answer_id"],))).fetchone()
            if not current:
                raise ValueError(f"a source ({s['doc']}) is no longer current in the Knowledge Base; draft the answer again")
        shows = any(s["kind"] in drafting.IMPLEMENTED for s in draft["sources"]) or any(
            con.execute("select shows_implemented from kb_answers where id = ?", (s["answer_id"],)).fetchone()[0]
            for s in draft["sources"] if s["answer_id"] is not None)
        scope = _scope(scope if scope is not None else item["scope"])
        aid = con.execute("""insert into kb_answers (question, answer, product, deployment, region, shows_implemented,
                             from_item_id, approved_by, approved_at, note) values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                          (item["text"], ok["answer"], scope["product"], scope["deployment"], scope["region"], int(shows),
                           item_id, reviewer, now(), note)).lastrowid
        for s in draft["sources"]:
            con.execute("""insert into kb_answer_sources (answer_id, document_id, source_answer_id, kind, start_pos, end_pos, quote)
                           values (?, ?, ?, ?, ?, ?, ?)""",
                        (aid, s["document_id"], s["answer_id"], s["kind"], s["start"], s["end"], s["quote"]))
        con.execute("insert into kb_answer_index (rowid, text) values (?, ?)",
                    (aid, answer_text({"question": item["text"], "answer": ok["answer"]})))
    return aid


def _kb_answer(con, a):
    sources = []
    for s in con.execute("select * from kb_answer_sources where answer_id = ? order by id", (a["id"],)):
        out = {"kind": s["kind"], "quote": s["quote"], "start": s["start_pos"], "end": s["end_pos"],
               "document_id": s["document_id"], "answer_id": s["source_answer_id"], "hash": None,
               "doc": f"approved answer #{s['source_answer_id']}"}
        if s["document_id"] is not None:
            d = con.execute(f"select d.sha256, {DOC_NAME} as name from documents d where d.id = ?", (s["document_id"],)).fetchone()
            out.update(hash=d["sha256"][:16], doc=d["name"] or "document")
        sources.append(out)
    origin = con.execute("""select q.name, c.name as customer from questionnaire_items i join questionnaires q on q.id = i.questionnaire_id
                            left join customers c on c.id = q.customer_id where i.id = ?""", (a["from_item_id"],)).fetchone()
    return {**dict(a), "sources": sources, "from": dict(origin) if origin else None,
            "basis": list(dict.fromkeys(drafting.BASIS.get(s["kind"], s["kind"]) for s in sources))}


def get_kb_answer(answer_id):
    with open_db() as con:
        a = con.execute("select * from kb_answers where id = ?", (answer_id,)).fetchone()
        return _kb_answer(con, a) if a else None


def get_kb():
    """Everything the Knowledge Base screen shows: approved documents (current and
    retired), reusable answers, and documents that could be approved into it."""
    with open_db() as con:
        entries = [dict(r) for r in con.execute(f"""
            select k.*, d.label, d.sha256, {DOC_NAME} as name from kb_entries k join documents d on d.id = k.document_id
            order by k.retired_at is not null, k.kind, k.id""")]
        answers = [_kb_answer(con, a) for a in con.execute("select * from kb_answers order by retired_at is not null, id")]
        candidates = [dict(r) for r in con.execute(f"""
            select d.id, d.label, d.sha256, {DOC_NAME} as name, c.name as customer from documents d
            left join customers c on c.id = d.customer_id
            where d.sort_status = 'done' and d.label not in ({",".join("?" * len(drafting.NOT_FOR_KB))})
              and not exists (select 1 from kb_entries k where k.document_id = d.id and k.retired_at is null)
            order by d.label, d.id""", drafting.NOT_FOR_KB)]
        held = dict(con.execute(f"""select label, count(*) from documents where sort_status = 'done'
                                    and label in ({",".join("?" * len(drafting.NOT_FOR_KB))}) group by label""",
                                drafting.NOT_FOR_KB).fetchall())
    return {"entries": entries, "answers": answers, "candidates": candidates, "kinds": list(drafting.KB_KINDS),
            "kept_out": held}


def set_questionnaire_scope(questionnaire_id, reviewer, scope, use_contracts):
    """Change which Knowledge Base entries apply, and whether this customer's
    contracts are searched. Existing drafts keep what they were drafted from."""
    _person(reviewer)
    scope = _scope(scope)
    with open_db() as con:
        q = con.execute("select customer_id from questionnaires where id = ?", (questionnaire_id,)).fetchone()
        if q is None:
            raise LookupError("no such questionnaire")
        if use_contracts and q["customer_id"] is None:
            raise ValueError("choose the customer first: only that customer's contracts can be used")
        con.execute("update questionnaires set product = ?, deployment = ?, region = ?, use_contracts = ? where id = ?",
                    (scope["product"], scope["deployment"], scope["region"], int(bool(use_contracts)), questionnaire_id))
