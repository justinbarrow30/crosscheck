# Crosscheck technical guide

This guide is for the engineer who installs, maintains or deploys Crosscheck 1.0. Sections 1–5
describe what is implemented today. Sections 6–7 describe deployment options; anything marked
**proposed** is not built. Section 8 lists the current limits.

Crosscheck was built with AI assistance (Claude). All companies and documents in the
repository's tests and sample data are fictional.

---

## 1. System overview

Crosscheck is one Python web application (FastAPI) with a single-page interface. It keeps its
records in SQLite and its original documents in a folder on disk, and calls the hosted Claude API
to read documents and draft text.

```
  Browser ──HTTP (localhost)──▶ Crosscheck app (FastAPI, Python 3.12)          IMPLEMENTED
                                  │   background import thread, 4 model calls at a time
                                  ├──▶ data folder (CROSSCHECK_DATA_DIR)
                                  │     ├─ database/crosscheck.db   SQLite: records, evidence,
                                  │     │                           reviews, history, FTS5 indexes
                                  │     ├─ documents/<sha256>       original files, never changed
                                  │     └─ processing/              upload staging, model-result cache
                                  └──▶ Anthropic API (hosted)        extracted document TEXT is sent here
```

**What happens when documents are dropped in** (`crosscheck/app.py`, `run_job`):

1. The files are written to `processing/uploads/<import>/` and an import row is created, so the
   work survives a restart.
2. `ingest.py` reads text from `.txt`, `.md`, `.pdf` (text layer) and `.docx`, including files
   inside `.zip` archives. Each distinct content gets a SHA-256 fingerprint; identical files share
   one document. Unreadable, empty and unsupported files are listed with a reason.
3. A small model (`claude-haiku-5-5`) sorts each document (contract, questionnaire, policy, …)
   and names its customer. Code then matches customer names, flagging look-alikes for a person.
4. A stronger model (`claude-sonnet-5-5`) reads contract documents and proposes structured
   records: document details (role, signed status, effective date, what it amends) and
   obligations. Code checks every proposal before it is stored (section 4).
5. `db.refresh()` links amendments to what they amend, marks obligations an amendment may
   replace, and compares each obligation with the company's approved standard terms.

**Questionnaires** are loaded separately. The model splits the text into questions (code checks
each one appears in the file), then drafts each answer from passages that keyword retrieval found
in the approved Knowledge Base (section 3). A person approves each answer; only approved answers
are exported to CSV.

**Code map**

| Module | Responsibility |
|---|---|
| `app.py` | HTTP routes, the import job, startup and resume |
| `config.py` | settings and the data-folder location |
| `db.py` | schema, all SQL, file storage paths, Knowledge Base and history |
| `ingest.py` | reading files, fingerprints, duplicates, pages |
| `extract.py` | model calls, the result cache, document sorting |
| `obligations.py`, `contracts.py` | obligation and document-detail extraction with code checks |
| `evidence.py` | quote location and number checks; rule-based comparisons |
| `questions.py` | plain-English questions to validated filters |
| `drafting.py` | questionnaire splitting, retrieval, drafting, draft checks |
| `consistency.py` | comparing questionnaire answers with the customer's contract |
| `incidents.py` | breach-notice deadlines from reviewed terms |
| `templates/app.html` | the whole interface |

---

## 2. Data model

All tables are created by `db.setup()` on every start (safe to repeat). Records are linked by
integer keys; documents are identified by their SHA-256 fingerprint.

```
customers ─┬─< documents >── document_history          (role, signed status, effective date, amends)
           │      │  └──< pages, passages (+ FTS5 passage_index)
           │      └──< extractions (raw model replies, never edited)
           ├─< obligations ──< evidence (document, start/end position, quote)
           │      ├──< timing, locations
           │      ├──< obligation_history (every confirm / correct / reject, who and when)
           │      └──< supersessions (amendment may replace older obligation; a person decides)
           └─< questionnaires ──< questionnaire_items ──< drafts ──< draft_sources
                                                        └──< answer_decisions (approvals, reopenings)
imports ──< files ──> documents         baselines (standard terms, versioned, approver recorded)
kb_entries ──> documents                kb_answers ──< kb_answer_sources (+ FTS5 kb_answer_index)
review_items, finding_reviews, consistency_checks
```

- **Contract sets and versions.** A customer has several documents. `documents.role`,
  `signed_status`, `effective_date` and `amends_document_id` describe how they fit together, each
  backed by a quote. A draft amendment never replaces anything; an executed amendment's
  obligations are marked as *possibly* replacing older ones until a person decides.
- **Obligations and evidence.** An obligation records who must do what, its scope, conditions
  and timing. Each has one or more `evidence` rows: the exact character positions of the
  supporting quote in the stored document text. That is what lets the interface open the
  original document with the passage highlighted.
- **Approvals and history.** Reviews, approvals and corrections are separate rows that are only
  ever added to (`obligation_history`, `answer_decisions`, `document_history`). A later
  re-extraction does not overwrite an obligation a person has confirmed or corrected.
- **Knowledge Base.** `kb_entries` point at documents a named person approved as policy,
  procedure, product documentation or implementation evidence, with optional product, deployment
  and region scope. Entries are retired with a note, never deleted. `kb_answers` are approved
  answers saved for reuse, with the sources they relied on.
- **Paths.** Stored paths are relative to the data folder (`documents/<sha256>`), so a data
  folder can be restored on another machine without breaking links.

---

## 3. Two information paths

### 3.1 Structured extraction and SQL (the contract database)

Contracts are turned into rows once, at import time. Afterwards every search is plain SQL over
those rows; no model is involved in filtering.

- Filters (customer, obligation type, party, review state, timing, regions, signed status …) are
  SQL `WHERE` clauses. On the 100-file benchmark the register answered in 12–52 ms (median).
- A plain-English question is sent to the model, which proposes filters in a fixed JSON shape.
  Code accepts a filter only if it is a known field with an allowed value **and** its value is
  written in the question (a number, a customer name, a region). Anything else is refused and
  shown to the user, who can edit the filters. Questions the filters cannot express exactly
  ("more than 30 days") are refused rather than approximated.

### 3.2 Retrieval-augmented generation over approved knowledge (questionnaires)

RAG finds relevant passages in the company knowledge base and supplies them to the AI when
drafting an answer. Source references let a reviewer inspect the supporting evidence.

- **Retrieval is keyword search**: SQLite FTS5 with the Porter stemmer, plus a short fixed list
  of synonyms (`drafting.SYNONYMS`). There are no embeddings, no semantic search and no vector
  database. A question worded differently from the source can come back "not found".
- **What is searched**: current, in-scope Knowledge Base entries and approved reusable answers.
  Retired entries, documents never approved into the Knowledge Base, and entries scoped to
  another product, deployment or region are excluded, and each draft lists what was not searched.
- **Customer promises stay separate.** A customer's contracts are customer-specific promises,
  not company knowledge. They are searched only for that customer's questionnaire and only when a
  person switches them on. Another customer's contracts and draft contracts are never searched.
  An answer that relies on a contract cannot be saved as a general reusable answer.
- **Basis labels.** Each source is labelled *policy requirement*, *implemented capability*,
  *contractual promise (this customer only)* or *approved answer*. An answer that claims a control
  is in place, supported only by a policy or a contract, is marked *ambiguous*: a requirement or
  a promise does not show the control is implemented.
- Every quote in a draft must be found word for word in the passage it cites, or the draft is
  marked unsupported. Drafts are labelled supported, ambiguous, conflicting or not found; a person
  approves, edits or blanks each one.

---

## 4. Engineering practices

**The model proposes, code checks, a person decides.**

| Practice | Where | What it establishes | What it does not |
|---|---|---|---|
| Structured-response validation | `obligations.py`, `contracts.py`, `drafting.py`, `questions.py` | Replies have the required fields, allowed values and consistent numbers/units; misfits are rejected and kept for review | That the model chose the right field values |
| Source matching | `evidence.locate`, `evidence.confirm` | The quoted words exist in the stored document, and a number/unit the model extracted is written in that quote | That the clause was interpreted correctly; that is a person's review |
| Document fingerprints | `ingest.py`, `db.record_files` | Identical files are stored and read once; duplicates keep their own file names | Near-duplicates with different bytes are separate documents |
| Compatible cached results | `extract.cached_call` | A model result is reused only when the pipeline version, model and full prompt (including the document text) are identical | Nothing about correctness; a cached wrong answer stays wrong until the prompt or version changes |
| Resumable imports | `db.new_import`, app startup | An interrupted import restarts on the next start, reusing results already received | Progress inside a single model call |
| Recorded reviews | history tables | Who confirmed, corrected, rejected or approved what, and when; human corrections are never silently overwritten | Whether the reviewer was right |
| Regression tests | `tests/` | 11 offline test files with hand-written expected answers, run with a stand-in model | Live model quality (see `tests/live/`, opt-in and billed) |

Run the offline tests with `python scripts/run_tests.py` (needs `pip install -e ".[test]"`).
`python scripts/run_tests.py --live` adds the tests that call the hosted model; they need an API key
and cost money.

---

## 5. Storage and recovery

- **Original files** belong in persistent file or object storage: `documents/` in the data folder.
  They are never modified, and named by fingerprint, so a file can always be checked against its
  database row.
- **Structured records and evidence references** belong in the database: `database/crosscheck.db`.
  Evidence rows point at a document id and character positions; the document row holds the
  fingerprint and the relative path of the original.
- `processing/` holds upload staging and the model-result cache. It can be rebuilt (losing it only
  costs repeat model calls), but backing it up avoids paying for the same reads again.

**Back up the database and the files it refers to together, from the same moment.** A database
restored without its `documents/` folder has evidence pointing at missing originals; files without
the database have lost every review and approval. The simple consistent method for this edition is:

1. stop the application (so no import is writing);
2. copy the whole data folder (`database/`, `documents/`, `processing/`) to backup storage;
3. start the application again.

Restore is the reverse: stop, replace the data folder with the backup copy, start. The README
gives the exact commands, which were tested on the release download.

**A persistent volume is not a backup.** The Docker setup keeps data in `./crosscheck-data` so it
survives restarts and container replacement, but deleting that folder, a disk failure, or a bad
change still loses it. Keep copies elsewhere, on a schedule, and test restoring one.

---

## 6. Small deployment (single host)

The release is designed for one person on one computer:

- one container (or one Python process) running the application;
- `./crosscheck-data` on the host's disk, mounted into the container;
- scheduled copies of that folder to other storage (section 5).

The container listens on `127.0.0.1` only. **This edition has no sign-in and no permissions**: the
reviewer types a name, and anyone who can reach the port can read every contract and approve
anything. It is single-user: imports run in a thread inside the web process, and SQLite allows one
writer at a time. Do not expose it on a network as it is. Putting it behind a reverse proxy with
HTTPS and company sign-in (for example an identity-aware proxy) would protect access, but the app
itself would still not know who is who beyond the typed name.

---

## 7. Larger shared deployment (proposed, not built)

Needed when several people use it at once, when access must differ by customer or role, or when
import volume outgrows one process. The number of stored records alone is not a reason: SQLite
handles hundreds of thousands of obligation rows on one machine. What changes the picture is
*processing volume* (documents arriving per hour), *concurrent users* writing reviews, and the need
for access control and operations.

```
  Users ──HTTPS + company sign-in──▶ Managed app hosting (web instances, stateless)     PROPOSED
                                        │        │
                       reads/writes ────┘        └──── enqueue "process document"
                                        ▼                         ▼
                              Managed PostgreSQL           Durable queue
                          (records, evidence, reviews,          │
                           full-text search)                    ▼
                                        ▲              Background workers (scale separately)
                                        └────────────── write results ─┤
                              Object storage ◀─ originals ─────────────┤
                              (versioned, encrypted)                    └──▶ Anthropic API
  Plus: secrets manager for the API key · monitoring and alerts · scheduled database
  backups with point-in-time recovery and object-storage versioning · tested restores
```

- **Managed application hosting** runs stateless web instances; the interface and API stay as they
  are.
- **Object storage** holds originals by fingerprint, with versioning and encryption; the database
  keeps the key instead of a file path.
- **Managed PostgreSQL** replaces SQLite for shared records. The schema is plain SQL; the FTS5
  indexes would move to PostgreSQL full-text search (or a hybrid keyword-plus-semantic index, which
  is on the roadmap, not built).
- **A durable queue and background workers** replace the in-process import thread. Uploads are
  stored, then queued; workers read, call the model and write results. Workers scale independently
  of the web instances, so **people keep searching existing results while new documents are
  processed in the background**: searches only read committed rows, and a document's records
  appear when its processing commits.
- **Throughput** is bounded by the model provider's rate limits for your account, the length and
  complexity of the documents (a long multi-schedule agreement is several model calls), and the
  number of workers. Workers need rate-limit-aware retries with backoff. The benchmark below gives
  one measured data point, not a capacity figure.
- **Storage** grows with the originals (object storage) much more than with the records
  (the 100-file benchmark was 1.16 MB of text and produced 257 obligation records).
- **Company sign-in and access controls**: single sign-on; roles for reviewers, approvers and
  read-only users; per-customer access so contracts are visible only to those allowed.
- **Monitoring, secrets and backups**: import failures, unmatched quotes, model errors, cost and
  queue depth with alerts; the API key in a secrets manager; scheduled backups and tested restores.
- **Governance**: agreed data-retention terms with the model provider; the live tests and
  benchmark rerun on every prompt or model change.

---

## 8. Current limits

- **Benchmark scope.** One laptop (i7-12700H), 100 generated fictional files (96 unique, 1.16 MB of
  text, about 30 customers): first import 224 s and $1.84 in model charges; re-import from cached
  results 20 s; filters 12–52 ms; plain-English questions about 1 s. This measures contract
  processing on that workload only. It is not a questionnaire time, a capacity limit or an
  accuracy claim. A 1,000-document run was not done. Raw results: `docs/benchmark/`.
- **Formats.** `.txt`, `.md`, `.pdf` with a text layer, `.docx`, and `.zip` archives of these. No
  OCR: scanned PDFs are reported as unreadable. Other formats are skipped with a reason.
- **Retrieval.** Keyword-based (SQLite FTS5); different wording can mean "not found". Scope
  matching (product, deployment, region) is exact text.
- **Questions.** Questions the validated filters cannot express exactly are refused.
- **Models.** Anthropic only. The model names are fixed in code (`claude-sonnet-5-5` in
  `extract.py` and `drafting.py`, `claude-haiku-5-5` for sorting); changing them changes the cache
  keys, so earlier results are not reused.
- **Data flow.** The application and database run locally. Extracted document text is sent to the
  hosted AI service, under your own Anthropic account and its data terms.
- **Users.** Single user, no sign-in, localhost only (section 6).
