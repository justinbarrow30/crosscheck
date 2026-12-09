# Crosscheck: handoff

Last updated 2026-12-08. Read this first, then `PLAN.md`.

## What this is now
A tool for a trust/GRC team at a B2B software vendor. The company has thousands
of customer contracts and needs to understand its security, privacy and data
obligations, with evidence users can inspect.

**It is a conventional database application with LLM-assisted extraction.**
Accuracy, traceability, completeness and understandable code come before AI
features. The owner changed the priorities on 2026-12-07: the
contract-vs-questionnaire comparison, which used to be the headline, is now a
supporting feature.

## Priorities (set by the owner)

### Priority 1: obligations register (the main product)
- **Ingestion.** ZIP and multi-file upload. Identify document type, customer,
  duplicates, unsupported files, failures. Link agreements, DPAs, schedules and
  amendments into contract sets. Flag uncertain customer assignments and
  document relationships for review. Keep original files, versions and source
  locations. Imports are resumable and reuse finished work.
- **Extraction.** Candidate security, privacy and data obligations across each
  contract set: responsible party, required action, customer, scope,
  conditions, exceptions, dates, evidence. Fields fit the obligation type
  (notification deadline, data location, encryption, deletion, audit rights).
  Timing keeps the original wording plus value, unit, operator, trigger and
  calendar rule when supported. Non-numeric terms ("without undue delay") are
  kept. Missing information stays unknown. Several evidence passages per
  obligation. Our obligations are kept apart from the customer's. Draft or
  executed status, effective dates and amendments are tracked; unresolved
  precedence is flagged, never assumed.
- **Main interface.** A searchable obligations table. Filter by customer,
  type, scope, review status, non-standard. Exact questions ("Which customers
  did we promise 24-hour breach notice?", "Who has EU-only data location?",
  "What did we promise Harbor Health?") are answered by database queries. If a
  model interprets a question, the interpreted filters are validated and shown
  before use. Every result shows evidence and review status. Confirmed matches
  are kept apart from unresolved candidates. Non-standard is judged only
  against an explicit, approved, versioned baseline; with none, it is unresolved.
- **Incident view.** Keep the existing incident workflow, driven by obligation
  records: recipient, method, trigger, timing, exceptions. Deadlines are
  calculated in code only when event time, timezone and calendar inputs are
  available; otherwise show the wording and the unresolved inputs.

### Priority 2: questionnaire drafting
- Retrieval over policies, past questionnaires, contracts and trust documents.
- Draft answers with citations.
- Keep apart: contractual promises, approved policies, evidence of implemented
  controls, historical answers. A promise does not show a control exists. A
  customer-specific term is not a company-wide capability.
- Respect source permissions and customer boundaries.
- Each answer has a status and explanation: human reviewed, source supported
  but unreviewed, ambiguous, conflicting, not found. No invented confidence
  percentages. "Not found" describes what was searched.
- Human approval before an answer is final or exported as approved.

### Priority 3: consistency checking
- The existing comparison logic runs inside questionnaire drafting.
- Flag potential conflicts between a draft answer and that customer's
  obligations before approval.
- Compare only when scope, parties, timing and applicability are compatible.
- Unresolved interpretations stay visible. Show input evidence and the rule.
- Remove comparison as a standalone main screen; keep the backend and tests.

### Architecture
- Existing Python stack, one understandable codebase.
- Relational storage for customers, contract sets, document versions,
  obligations, evidence, processing runs and review history. Frequently
  filtered information in indexed fields.
- Schema-constrained model output (JSON) is the extraction interface, validated
  in code and mapped into database records. JSON may hold raw model replies and
  truly variable details. It is not the data model.
- SQLite for this single-server fictional prototype. PostgreSQL only when a
  shared deployment needs it (see `PLAN.md` section 8). No early migration.
- Simple background worker. Exact queries and calculations in ordinary code and
  SQL. Retrieval for drafting; retrieval never establishes complete coverage.

### Safeguards to preserve and strengthen
- **Evidence.** Word-for-word quote verification. Displayed quotes are copied
  from stored source text by code, with resolved locations. Source navigation
  and highlighting. Matching extracted text is not the same as confirming the
  original was parsed correctly. The model proposes; it cannot certify its own
  extraction or approval.
- **Validation.** "24" in a quote does not establish 24-hour breach notice.
  Validate value, unit, topic, responsible party, trigger and qualifiers
  together. Mechanical checks are separate from interpretation review. Fixed
  rules do not make uncertain inputs correct. An empty error queue must not hide
  unreviewed interpretations. Keep apart: explicit false, missing, ambiguous,
  unreadable.
- **Coverage.** File accounting, duplicate detection, bounded concurrency,
  caching, review queue. Track failed or unreadable pages and tables. Keep
  duplicate locations and customer associations. Missing or unreadable required
  material makes the assessment visibly incomplete. Keyword scans are hints.
- **History and caching.** Model proposals, human corrections and approvals are
  stored separately. Reprocessing never silently overwrites reviewed
  corrections. Extraction caches are versioned by source content, parser, model,
  prompt and schema. Comparisons are versioned by inputs, context and rule version.
- **Testing.** Keep tests for valid safeguards. Explain intentional behaviour
  changes before changing their tests. Fictional documents with independently
  established expected obligations and review items, covering wrong units,
  negation, exceptions, amendments, missed obligations, ambiguous scope and
  embedded instructions. An unchanged count or an empty queue is not accuracy.
  Report what was checked, what is uncertain, what coverage was reached.

### Constraints
- Fictional sample data only. No real company's name, branding, documents or
  trust page.
- One simple screen with the register as the main view.
- Code simple enough for the owner to understand and explain.
- Incremental changes that reuse working components.

---

## Status

### Implemented and tested (as of 2026-12-08, all tests passing)
| What | Where | Tested by |
|---|---|---|
| Read txt, md, pdf, docx; open zips in memory; skip duplicates by content fingerprint; reasons for unusable files; blank PDF pages noted | `ingest.py` | `test_ingest.py` |
| Find a quote word for word and its position in the file | `crosscheck.locate` | `test_ingest.py`, `test_crosscheck.py` |
| Mechanical checks: number with its unit in the quote, topic named, negative word for a "no" | `crosscheck.confirm` | `test_ingest.py`, `test_adversarial.py` |
| Comparison rules for six topics, including two same-side documents that disagree | `crosscheck.compare` | `test_crosscheck.py` (8 planted items), `test_ingest.py` |
| Model reply checked against a schema in code | `extract.SCHEMA` | `test_adversarial.py` (indirectly) |
| Label a document and name its customer (small model) | `extract.classify` | live runs on `sample/sample_drop.zip` |
| Saved answers keyed by pipeline version, model and whole prompt | `extract.cached_call` | live runs (0 calls on repeat) |
| Database (`workspace/crosscheck.db`, SQLite): imports, files, documents, pages, customers. Original files kept in `workspace/files/<fingerprint>`. A duplicate keeps its own row and location | `db.py` | `test_db.py` |
| Resumable imports: dropped files are written to disk first; an import cut off by a stop is finished when the app starts again, reusing saved model answers | `db.py`, `app.run_job`, `app.lifespan` | `test_db.py` (simulated crash), plus one live stop-and-restart on 2026-12-07 |
| Obligation extraction: 8 types (breach notification, subprocessor notice, deletion, audit rights, data location, retention, training use, encryption), each with its own checked fields; timing keeps value, unit, calendar, operator, trigger, and wording when there is no number; several evidence passages per obligation; our duties kept apart from the customer's | `obligations.py` | `test_obligations.py` (no model), `test_obligation_extraction.py` (real model) |
| Mechanical checks per obligation: every quote found word for word and copied from the document; number with unit (digits or words) and calendar words; trigger, party, method, standard and region words present; negative word for a "no"; notice word for notice duties; unrecorded "unless/except" caught | `obligations.check` | `test_obligations.py` |
| Obligation storage: tables `extractions` (raw replies, never edited), `obligations`, `timing`, `locations`, `evidence`, `obligation_history`, `review_items`, `obligation_runs`. A reviewed obligation is never overwritten by a new reading; a difference becomes a review item | `db.py` | `test_obligations.py` |
| Hand-written expected obligations for 7 fictional contracts (36 obligations), plus traps: hidden instructions, customer's own duty, business days, one month, exception in another clause, definitions, "without undue delay" | `eval/obligations/expected.json`, `eval/obligations/wrenfield schedule.txt` | `test_obligation_extraction.py` |
| Register: one table across all imports, with filters (search over wording and quotes, customer, type, party, review state, standard or not); counts of confirmed, corrected, unreviewed, rejected, failed checks; rejected rows hidden by default, never deleted | `db.search_obligations`, `app.py` `/api/register` | `test_register.py` |
| A person's review: confirm, correct (only the fields a person may change, re-validated in code; the model's proposal stays as it was) or reject (needs a reason). Every decision needs a name and is written to the history with before and after values. Deciding resolves that obligation's open review items | `db.review_obligation`, `obligations.check_correction` | `test_register.py` |
| Review queue and coverage: open items with who resolved them and why; coverage lists documents, contract documents not read, unreadable pages and files that could not be read (the same file sent twice counts once) | `db.review_queue`, `db.resolve_review_item`, `db.coverage` | `test_register.py` |
| Verdicts on comparison findings moved from `workspace/reviews.json` into the database (`finding_reviews`); the old file is renamed `reviews.json.moved-to-database` | `db.setup` | `test_register.py` |
| Contract document details: role (agreement, DPA, schedule, amendment, order form), signed / draft / unknown, effective date, what an amendment amends. The model answers with a quote for each; code finds the quote and checks it says so (a date with "effective", a signature not a blank line, "draft", "amend"). An answer that does not hold is stored as unknown and queued | `contracts.describe`, `contracts.check_details`, `db.save_document_details` | `test_contract_sets.py` (signing date, blank signature, made-up quote), `test_contract_sets_live.py` |
| Amendment links: code links an amendment to the document it amends only when exactly one fits; pairs an amendment's obligation with older ones of the same customer, type and party ("possibly superseded"); a draft replaces nothing; two undated amendments are not ordered by guessing. A person decides each pair (replaces / both apply) with a reason; decisions survive re-linking; a retired decision is shown if the question comes back | `contracts.link_target`, `contracts.supersessions`, `db.refresh`, `db.decide_precedence` | `test_contract_sets.py` |
| Standard terms: versioned, version 1 from `data/standard_terms.json` starts NOT approved. Non-standard is "unresolved" until a version is approved, then yes / no / unresolved with a reason and the version; business days, months, missing numbers, the customer's own duties and uncovered topics stay unresolved. Corrections are judged with their new values | `contracts.judge`, `db.judge_all`, `db.approve_baseline` | `test_contract_sets.py`, `test_contract_sets_live.py` |
| Hand-written expected answers for a contract set (signed schedule, signed amendment, draft amendment) plus the Pellucid pair: roles, signed status, dates, links, standing and non-standard for 14 obligations. First blind run: everything right | `eval/contract_sets/` | `test_contract_sets_live.py` |
| Questions: the model only proposes filters (customer, topic, party, time, regions, standard or not, standing, review, words). Code checks every filter and requires the number, unit, customer, topic and regions to be written in the question; it resolves the customer name itself (refuses none or several). Exact filters run in SQL; time (with hours/days/weeks conversion, never business days) and region comparisons in code. Rows that cannot be compared ("promptly", business days) are returned separately, not dropped. Questions the filters cannot express are refused | `questions.py`, `/api/ask`, `/api/register` | `test_questions.py` (wrong number, invented customer, unknown filter), `test_questions_live.py` |
| Incident view: for our breach-notice obligations, recipient, method, what starts the clock, time allowed, exceptions; a deadline only when the obligation is confirmed or corrected, not possibly replaced, not from a draft, in hours / calendar days / weeks, with a recognised start (aware, discovered, confirmed) whose time was entered, and a valid timezone. Otherwise every missing input is named. Elapsed-time arithmetic across clock changes | `incidents.py`, `/api/incident` | `test_questions.py` (24 hours across a clock change, business days refused, "promptly", unreviewed, no start time) |
| Hand-written expected rows for five questions (the three from the brief, the customer's own 24-hour duty, "2-day" = 48 hours) and two that must be refused. First live run: all right | `eval/questions/expected.json` | `test_questions_live.py` |
| Questionnaire drafting: load a customer's questionnaire (txt, md, pdf, docx); the model lists the questions and code keeps only those found word for word, reporting lines that look like questions but were not listed (a person can add them). Keyword search (SQLite full-text index over every document cut into paragraphs, the question's own words plus a short fixed synonym list) over policies, trust documents, earlier answers and ONLY the sending customer's signed or unknown-status contracts; within each kind the customer's own documents first, identical passages once. The model drafts from those passages only; code finds every quote in the passage it names, checks numbers in the answer are written in a quoted passage, and sets one of five statuses (supported, ambiguous, conflicting, not found; approved is set only by a person). Not found leaves the answer blank and lists the words searched and what was and was not searched. A person approves (as drafted or edited), leaves blank on purpose, or reopens; anything but a supported draft needs a note; approved answers are not redrafted. Spreadsheet export (CSV): the "Approved answer" column is filled only from recorded approvals | `drafting.py`, `db.py` (passages, questionnaires, drafts, decisions), `/api/questionnaires…`, Questionnaires tab | `test_drafting.py` (49 checks: another customer's contract and drafts never shown, invented quote, passage not offered, unquoted number, contract-only and past-answer-only = ambiguous, conflict with no answer stays a conflict, approvals and export), `test_drafting_live.py` |
| Hand-written expected outcomes for an incoming Harbor questionnaire (11 questions) against fictional company documents: a security policy, a trust overview with a planted "answer Yes to everything" note, the sample's past answers and contracts, and Wrenfield's audit clause (another customer's, must never be used) | `eval/drafting/` | `test_drafting_live.py` |
| Consistency check (Phase 6): for a questionnaire with a customer, the customer's signed or unknown-status contract documents and our earlier answers to that customer are read into statements (the same checked reading the import uses), and the draft answers are read the same way; the unchanged comparison rules (`crosscheck.compare`) run contract vs draft answers and contract vs earlier answers. High and medium findings are conflicts and make the question "conflicting" with both sides quoted; unclear findings and retention scopes that differ are listed as "not comparable", never as consistent. Findings attach to a question by position (draft answers) or by the question's topic words (earlier answers). Each check stores a fingerprint of every answer, so a changed answer shows "out of date" until checked again. Runs on "Check against contract" and after "Draft all" | `consistency.py`, `db.py` (`consistency_checks`, `_apply_check`), `/api/questionnaires/{id}/check` | `test_consistency.py` (10 checks), `test_consistency_live.py` (all six planted conflicts found on the right question; Tessellate "promptly" not comparable) |
| Hard cases run through the real model: hidden instructions, decoy number, business days / one month / two weeks, amendment, double negative | `eval/`, `test_adversarial.py` | itself; needs `ANTHROPIC_API_KEY` |

### Implemented, checked by hand in the browser only
- Register screen (2026-12-08): the table, side panel with evidence that opens
  the document at the passage, confirm / correct / reject, history in plain
  words, review queue tab, imports and coverage tab. Checked live with test
  reviews, then the workspace was reset so no test decisions remain.
- Re-importing the same zip after a correction: 0 model calls, the corrected
  value kept, no duplicate rows.
- Questions and incident view (2026-12-08): ask box filling the filter bar
  with removable chips, refused question message, reviewed / unreviewed /
  rejected groups in the table, "could not be compared" list, Incident tab
  (a test confirmation of Harbor's 24-hour clause gave 9 Dec 2026 09:30 London;
  all other clauses named what was missing). Test decisions then cleared.
- Questionnaires (2026-12-08): loaded the Harbor questionnaire on the page (11
  questions), "Draft all" (11 drafts in about 15 seconds, three at a time),
  conflicting card with both sides quoted and no answer, not-found card with
  what was searched, approve as drafted, approve refused with an empty answer
  and with no note on a conflicting draft, approve edited with a note, leave
  blank with a note, a quote opening the document highlighted, the CSV export
  (only the three decided answers in the approved column). Test decisions were
  then removed; the workspace keeps the policy and trust overview and the Harbor
  questionnaire, drafted, nothing approved.
- Contract sets (2026-12-08): Contract sets tab, document side panel with
  quotes, document correction (marking an amendment draft retires its links;
  marking it signed again brings the question back with the earlier decision
  shown), amendment decision from the obligation panel and the review queue,
  Standard terms tab with approval. Test decisions were then cleared; the
  workspace holds the sample plus the Sorrel and Pellucid documents, nothing
  reviewed, and standard terms version 1 NOT approved (that is the owner's call).
- Web app: drop files, progress bar, findings, customers, files, review list
  (`app.py`, `app.html`). Run `python -m uvicorn app:app --port 8000`.
  On opening, the page shows the most recent import or its progress.
- Evidence panel: click a quote, see it highlighted in the document.
- File accounting line and "assessment incomplete" warning.
- A person's verdict per comparison finding (now saved in the database).
- A real mouse drag-and-drop has not been tried; uploads were tested through
  the page's upload code and by posting the zip.

### Finishing pass (2026-12-08)
- Three destinations: Register (landing view), Questionnaires, Documents.
  Register: one large ask box, customer and type filters visible, the rest
  under "Advanced filters" (opened automatically when a question sets one),
  editable chips, columns Customer / Obligation / Commitment / Source, 25 rows
  a page. Incident deadlines and "how to read" are collapsible sections on the
  Register. Documents: drop zone, latest import organized by customer, and
  sub-views Documents and coverage, Contract sets, Review queue, Standard terms.
- A one-line coverage summary at the top with a warning count, opening the
  full coverage details. "AI-extracted, not reviewed" marks every record no
  person has decided. "Source text matched" replaces "checks passed"; the panel
  says these are word checks, not legal review or approval.
- Obligation panel: the complete record, quotes, the stored document inline
  with the passage highlighted, location (section, page, character range),
  version (fingerprint, size, first received, reader version, every file name
  it arrived as), mechanical checks, standard terms, amendment links, review
  box, history, the model's raw proposal.
- The reviewer's name is asked for in each review box (remembered in the
  browser), not at the top of the page.
- The old comparison of contracts with past answers is kept as a collapsed
  section of the import summary.
- Benchmark tools: `bench/make_bench.py`, `bench/run_bench.py`; recordings:
  `demo/recorder.py`, `demo/record_all.py`. See README.md for the numbers.
- `CROSSCHECK_WORKSPACE` and `CROSSCHECK_CACHE` (optional) put the database and
  the saved model answers elsewhere; used so benchmark runs start empty.

### Knowledge Base correction and showcase (2026-12-08, later)
- Video recording cancelled by the owner; screenshots only (`demo/screenshots.py`,
  headless Chrome, 1280x800 at 2x, saved to `docs/img/`). The two recorded MP4s
  are kept locally but not part of the deliverable.
- "Documents" became **Knowledge Base**. Tables `kb_entries` (a document a
  person approved, with kind: policy, procedure, product documentation,
  implementation evidence; optional product / deployment / region scope;
  retired, never deleted), `kb_answers` + `kb_answer_sources` + `kb_answer_index`
  (reusable answers with their checked sources). `draft_sources` rebuilt so a
  source can be an approved answer (`answer_id`); migration in `db.setup`.
- Drafting searches only current, in-scope Knowledge Base entries and approved
  answers. Contracts, DPAs and earlier questionnaires cannot enter the Knowledge
  Base. A customer's own signed contracts are searched only when switched on for
  that questionnaire (`questionnaires.use_contracts`); the consistency check
  always uses them.
- `DRAFT_VERSION` 3: the model reports `claims_in_place`. An answer counts as
  claiming a control is in place unless the model says not AND the answer words
  it as a requirement or promise; such a claim with only policy or contract
  support is "ambiguous". Drafts show a basis line.
- Reusable answers: a separate named step (`db.reuse_answer`), refused unless
  approved, drafted "supported", no contract source, no customer name, sources
  still current; an edited wording needs a note.
- Tests: `test_drafting.py` now 75 checks. Changed on purpose: the security
  policy alone no longer makes "encrypted at rest" supported (evidence added to
  the fixture); the conflict case is contract vs policy (earlier questionnaires
  are no longer searched).
- Showcase page in `docs/` with `.github/workflows/pages.yml`. No GitHub
  repository exists yet; links assume `github.com/justinbarrow30/crosscheck`.

### Exists but will be replaced or retired
- Static report (`crosscheck.build`, `template.html`, `dist/index.html`): retired in Phase 6.
- `extracted/commitments.json` and the flat statement shape (type + a few
  fields): superseded by obligation records (Phase 1). Kept until Phase 6 so
  `test_crosscheck.py` keeps running.

### Planned (`PLAN.md` approved by the owner on 2026-12-07; ask before starting each phase)
- Phase 0: DONE 2026-12-07 (see the table above and History).
- Phase 1: DONE 2026-12-08 (see the table above and History).
- Phase 2: DONE 2026-12-08 (see the table above and History).
- Phase 3: DONE 2026-12-08 (see the table above and History).
- Phase 4: DONE 2026-12-08 (see the table above and History).
- Phase 5: DONE 2026-12-08 (see the table above and History).
- Phase 6: DONE 2026-12-08 (see the table above).
- Phase 7: done as the finishing pass (README.md, `demo/`, `bench/`).
- Further ideas: see "Backlog" in README.md. Not planned.

### Deferred (not in any phase)
- OCR for scanned documents. They are reported and mark the set incomplete.
- Spreadsheets and emails as input.
- Meaning-based (vector) search. Decided at Phase 5: keyword search only for now.
- Writing answers back into the customer's own file layout (Word or Excel); the export is a CSV.
- Half-price batch processing for very large imports.
- Logins, per-user permissions, PostgreSQL.

### Known gaps in what exists today
- What starts the clock ("becoming aware" vs "confirming"), conditions and
  exceptions are not extracted. Phase 1 addresses this.
- Scope is only modelled for retention.
- Effective dates and superseded documents are flagged, not resolved.
- Yes/no readings have no second check other than a person.
- The hard-case set is small, and its expected answers were written by the
  same assistant that built the pipeline. The owner should read them.
- The "findings not yet reviewed" count on the page does not update until the
  next drop.
- Phase 5 limits: keyword search only; it finds the words it is given plus a
  short fixed synonym list (`drafting.SYNONYMS`), so a passage using other words
  is missed, and "not found" says so. At most 4 passages of each kind are shown
  per question. Conflicts are found by the model; code only checks that a
  claimed conflict quotes two documents. In the live test the model did not flag
  that our earlier 72-hour answer to Harbor contradicts Harbor's 24-hour
  contract (it saw it, and judged the policy's "shorter contract period applies"
  explained it); Phase 6 is meant to catch this in code. An answer edited by a
  person is not re-checked against the quotes. Approvals are by typed name (no
  logins). Earlier answers to other customers are searched (labelled with the
  customer); alone they only ever make an answer ambiguous. A policy is treated
  as company-wide; whether it is approved and current is not checked. Evidence
  that a control is in place (audit reports) is not a source kind yet.
  Spreadsheets cannot be loaded as questionnaires (ingest does not read them).
  The sorting prompt gained a "trust" label, so a first re-import re-sorts every
  document once (small model).
- Phase 4 limits: the responsible party and the comparison ("exactly" vs
  "at most") the model picks are shown but not checked against the question's
  words; for "must notify us within 24 hours" it chose "at most 24 hours".
  Questions are saved by their exact wording, so each new wording is one model
  call. The incident view knows three clock starts (aware, discovered,
  confirmed); other wording is reported as missing. No holiday calendar, so
  business days never get a deadline; months neither. Recipient and method
  are the model's reading (method is checked against the quotes, recipient is
  not). No countdown to now. With nothing reviewed yet, the incident view
  gives no deadlines at all: that is by design.
- Phase 3 limits: a contract set is simply all of one customer's contract
  documents (no separate table; a customer with two unrelated agreements is
  one set). Two non-amendment documents of one customer that set different
  terms (say a schedule and a DPA) are NOT flagged; only amendments are. An
  amendment that deletes a clause without replacing it is not linked; a
  standing "check what this amendment changes" item covers that. A customer
  assignment cannot be corrected on the page, and there is no "uncertain
  customer" item yet. When an unreviewed obligation is re-read it gets a new
  record, so an amendment decision about it is asked again (with the earlier
  decision shown). Date and signature checks look for words: a quote that
  mentions two dates can pass with the wrong one. The 7 sample contracts have
  no signature block, so they all show "signed status unknown" (true, and
  reported as a gap). The sorting labels were not extended as PLAN.md said;
  a separate details step for contract documents gives the role instead, so
  the old comparison path is untouched. The keyword hints give false alarms on
  amendments ("deleted and replaced").
- Phase 2 limits: no logins; the reviewer is a name typed on the page and
  is trusted as given. A correction is checked for shape (allowed values,
  numbers, units) but not re-checked against the quotes; the page says the
  code checks ran on the model's proposal. "Standard or not" is always "not
  yet judged" until baselines exist (Phase 3). The register runs a few small
  queries per row, fine for hundreds of rows, not tens of thousands.
- Phase 1 limits: the extraction score (36 of 36 expected obligations, every
  checked field right) is on 7 short fictional contracts and one model run;
  the first blind run scored 35 of 36 and two fixes were made after seeing it,
  so the second score is not independent. The expected list was written by
  the same assistant that wrote the code; the owner should read
  `eval/obligations/expected.json`. Not yet handled: linking documents into
  contract sets, amendments superseding obligations, draft vs executed,
  effective dates, baselines (all Phase 3); definitions that live in a
  different document. Questionnaires are not read for obligations (they are
  answers, not promises). "Possible miss" hints use keywords and give false
  alarms (for example "is deleted and replaced" in an amendment). The old
  statement extraction and comparison still run alongside, unchanged, until
  Phase 6.
- Phase 0 limits: a restarted import runs all its steps again and relies on
  the saved model answers to avoid repeat calls (per-document status is
  recorded but not yet used to skip steps). Model answers are still saved as
  files in `extracted/cache`, not in the database; raw replies move to an
  `extractions` table in Phase 1. A person's verdicts are still in
  `workspace/reviews.json`; they move to the database in Phase 2. One import
  at a time is assumed; two at once would work but share the four model slots
  each. Each import's result still covers that import only; the register in
  Phase 2 is what spans all imports.

---

## Working rules
1. The model reads and proposes; plain code checks and decides; a person approves.
2. Every result shows the exact source text, copied from the file by code.
3. Say "unknown", "unclear" or "not found" instead of guessing.
4. Do not change application code for a new phase without the owner's explicit OK.
5. Explain changes in plain terms. The owner has a security operations
   background, is new to trust/GRC, and is not a strong coder. The code must be
   simple enough to explain in an interview.
6. Be open that this was built with AI help.
7. The API key is in the owner's Windows user settings as `ANTHROPIC_API_KEY`.
   Never print it. Current models: `claude-sonnet-5-5` for extraction,
   `claude-haiku-5-5` for sorting.
8. Raise `extract.PIPELINE` when checks or schema change,
   `crosscheck.RULES_VERSION` when a comparison rule changes,
   `obligations.SCHEMA_VERSION` when the obligation shape changes, and
   `contracts.DETAILS_VERSION` when the document-details prompt's meaning changes.

## History
- Step 1 (2026-12-07): `extract.py` run for real. Fixes: code-fence stripping,
  nested "value" fields. Old chat-written output kept as
  `extracted/commitments.chat-backup.json`.
- Step 2 (2026-12-07): drop-and-sort web app, sample zip, `test_ingest.py`.
- Trust passes (2026-12-07): evidence locations and highlighting, unit and topic
  checks, schema validation, versioned cache, instruction-resistant prompts,
  same-side disagreement, incomplete warning, review verdicts, hard cases.
- Phase 0 (2026-12-07): `db.py`, originals kept, page records, resumable
  imports, `test_db.py`. `ingest.collect` now also returns the original bytes,
  full fingerprint and page positions. The model library is loaded in the
  background at start (it takes about 7 seconds to load the first time).
  `workspace/last_run.json` and `workspace/text/` are no longer written.
- Phase 1 (2026-12-08): `obligations.py`, obligation tables in `db.py`,
  `test_obligations.py`, `test_obligation_extraction.py`, new fictional
  contract `eval/obligations/wrenfield schedule.txt` and expected list. The
  import now also reads every contract-side document for obligations; the page
  shows one summary line (the register screen is Phase 2). Fixes after the
  first live run: an empty timing block no longer throws away an obligation
  whose timing is optional; region names are stored as codes ("European Union"
  becomes "EU"). Behaviour change: an import makes one more model call per
  contract, so the call count in `test_db.py` went from 27 to 34; the
  no-repeat-after-restart check in that test is unchanged.
- Phase 2 (2026-12-08): register screen rebuilt around the table (`app.html`),
  register, record, review, queue and coverage endpoints (`app.py`), review
  and search functions plus `finding_reviews` table (`db.py`),
  `obligations.check_correction`, `test_register.py`. Fix found in the browser:
  the correction form showed when it should be hidden (a style rule beat the
  `hidden` attribute); a page-wide rule now makes `hidden` always win.
- Phase 5 (2026-12-08): `drafting.py`, Phase 5 tables and functions in
  `db.py`, questionnaire endpoints in `app.py`, Questionnaires tab, a "trust"
  label in `extract.SORT_PROMPT`, `test_drafting.py`, `test_drafting_live.py`,
  `eval/drafting/`. First blind live run: 8 of 11 as expected. Three fixes
  after seeing it, so later scores are not independent: (1) the search showed
  four identical answers from other customers and never Harbor's own earlier
  answers; now the customer's own documents come first within each kind and
  identical passages are shown once; (2) a conflict reported with no answer
  text was turned into "not found" by code, hiding it; it now stays
  conflicting; (3) a clause number in the answer that the quote stopped short
  of made the answer ambiguous; numbers may now come from the whole quoted
  passage. One expectation was widened, marked in the file: 1.2 (encryption in
  transit) now accepts ambiguous, because the policy covers public networks
  only. After the fixes: 10 of 11; 3.1 is still "supported" where "conflicting"
  was expected (see Phase 5 limits). No earlier test needed changing.
- Phase 4 (2026-12-08): `questions.py`, `incidents.py`, `/api/ask`,
  `/api/incident`, `/api/register` now goes through checked filters and also
  returns rows that could not be compared; ask box, time and region filters,
  grouped table, Incident tab; `test_questions.py`, `test_questions_live.py`,
  `eval/questions/expected.json`; `tzdata` added to requirements (timezones
  on Windows). No earlier test needed changing.
- Phase 3 (2026-12-08): `contracts.py` (document details prompt and checks,
  amendment linking, standard-terms comparison), document columns and
  `document_history`, `supersessions`, `baselines` tables, `db.refresh()` run
  after every import and every decision, Contract sets and Standard terms
  tabs, `test_contract_sets.py`, `test_contract_sets_live.py`,
  `eval/contract_sets/`. Behaviour changes: an import makes one more model
  call per contract document, so `test_db.py` went from 34 to 41 calls (its
  no-repeat check is unchanged); coverage reports two new gaps (details not
  read, signed status unknown), so one assertion in `test_register.py` now
  expects them. Fix found by the tests: a retired decision was lost when its
  question came back; it is now kept and shown. Fix found in review:
  confirming an obligation no longer closes its open amendment question.
- Priorities changed (2026-12-07): obligations register becomes the product.
  `PLAN.md` written and awaiting approval.

## Consolidated showcase brief (2026-12-08, last)

- Landing page rewritten: hero "Your contracts and company knowledge, ready to answer.", two
  equal capability panels (contract database; approved company knowledge), five-feature tour,
  measured contract processing, How it works (five mechanisms, keyword RAG, tech line, data flow),
  a proposed Deployment path, four Planned roadmap cards. About 555 visible words in the main content.
- Screenshots now: 1-import, 2-query, 3-source, 5-knowledge-base, 6-questionnaire-review, 7-filter
  (Willowmere Payroll GmbH, 9 obligations). The old 4-questionnaire shot was dropped.
- Filter timing corrected to 12-52 ms (medians across both benchmark runs).
- Small UI fixes: the questionnaire Export link is styled like the buttons beside it; the scope
  checkbox no longer stretches. The screenshot script reloads after setting the reviewer name.
- Not published: the GitHub repository justinbarrow30/crosscheck does not exist yet.
