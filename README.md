# Crosscheck

**Your contracts and company knowledge, ready to answer.** Crosscheck turns customer contracts
into a searchable database of security, privacy and data commitments, each linked to the exact
passage it came from. It also drafts security questionnaire answers from approved company
knowledge, with sources attached, for a person to review and approve.

Showcase page: [`docs/index.html`](docs/index.html) (published with GitHub Pages).

**Everything here is fictional.** "Larkspur Inference" and every customer are invented, and every
document says so. **Built with AI help:** the code, tests and documents were written with Claude
(Anthropic). The app itself uses Claude models to read documents.

## The idea

The model proposes, code checks, a person decides.

- The model sorts documents, extracts obligations, turns questions into filters, and drafts answers.
- Code finds every quote word for word in the stored document and checks numbers and structure.
  A match shows the words are there. It does not prove the clause was understood, so records stay
  "AI-extracted, not reviewed" until a person confirms them.
- A named person confirms, corrects or rejects records and approves answers. Decisions are kept.

## Three areas

- **Register.** Every extracted obligation by customer, type, timing and source. Ask in plain
  English or filter. Click a record to see the original document with the passage highlighted.
- **Questionnaires.** Load a questionnaire, draft answers, check them against that customer's
  contract, approve, export to CSV. Only approved answers go in the "Approved answer" column.
- **Knowledge Base.** What answers are drafted from: company policies, procedures, product
  documentation and implementation evidence that a person approved, plus approved reusable answers.
  - Contracts stay in the register and are never general sources. A customer's own contracts are
    used only for that customer, when switched on, and always for the consistency check.
  - Each answer shows its basis: *policy requirement*, *implemented capability*, or *contractual
    promise*. An answer that says a control is in place needs product documentation or evidence;
    a policy or contract alone leaves it "ambiguous".
  - Approving an answer never adds it to the Knowledge Base. Saving it as a reusable answer is a
    separate, named step, refused for answers that rely on a contract, name the customer, or were
    not fully supported.

## Running it

Needs Python 3.12 and an Anthropic API key in `ANTHROPIC_API_KEY`.

```powershell
pip install -r requirements.txt
python -m uvicorn app:app --port 8000
```

Open http://localhost:8000, then:

1. **Knowledge Base:** drop `samples/sample_drop.zip` plus the four `samples/larkspur ...` files.
   Approve the company documents into the Knowledge Base (choose policy, product documentation or
   implementation evidence).
2. **Register:** ask "Which customers must we notify of a breach within 24 hours?" and click a row.
3. **Questionnaires:** load `samples/meridian incoming questionnaire.txt`, choose Meridian Bank
   Europe S.A., draft all, approve, export.

Data lives in `workspace/` (set `CROSSCHECK_WORKSPACE` to move it). Saved model answers live in
`extracted/cache/` (`CROSSCHECK_CACHE`), so re-importing the same text costs nothing.

Offline tests (no model calls):

```powershell
foreach ($t in "test_crosscheck","test_ingest","test_db","test_obligations","test_register","test_contract_sets","test_questions","test_drafting","test_consistency","test_parse_reply","test_customers","test_obligation_extraction") { python "$t.py" }
```

`test_adversarial.py` and the `*_live.py` tests call the model and compare against hand-written answers in `eval/`.

## Measured performance

One laptop (i7-12700H, 20 threads), 100 generated fictional files: 96 unique documents, 1.16 MB of
text, 30 customers. Run with `bench/run_bench.py`; results in `bench/results_*.json`.

| | First import | Re-import (saved results) |
|---|---|---|
| Total time | 224 s | 20 s |
| First results visible | 106 s | 14 s |
| Model calls | 311 (96 Haiku, 215 Sonnet) | 2 |
| Model cost | $1.84 | about $0.01 |

- 257 obligations extracted, 37 of them with source text not matched (shown as such).
- Against the generator's answer key: 227 of 227 planted clauses found after fixes.
  Customers were assigned 82 of 82 correctly, and documents sorted 93 of 96. The three misses were
  an NDA, an order form and a statement of work, each labelled "contract".
- Register filters took 12–52 ms (medians, both runs), and plain-English questions about 1 s.
  Peak memory was 163 MB.
- This is contract processing on the workload tested. It is not a questionnaire time, a capacity
  limit or an accuracy claim. A 1,000-document run was not done.

## Known limitations

- No OCR: scanned PDFs are reported as unreadable.
- Knowledge Base retrieval is keyword search (SQLite FTS5), not embeddings or a vector database,
  so "not found" can mean different wording.
- "More than 30 days" style questions are refused: the model's "31" is not in the question.
- Scope matching (product, deployment, region) is exact text, so use the suggested values.
- One user, no logins: the reviewer types a name.
- Recorded videos were dropped in favour of screenshots: Chrome's tab recording was unreliable on this machine.

## Deployment path (proposed, not built)

Today the app and its SQLite database run locally; extracted document text is sent to the hosted
Claude API. For a shared deployment, keep the design and change the plumbing:

1. **Hosting and storage.** Managed hosting; original documents in encrypted object storage;
   shared records in managed PostgreSQL.
2. **Processing.** A durable queue feeding background workers that scale separately from
   interactive queries, with rate-limit-aware retries. People keep searching existing results while
   new documents are processed. Speed depends on document complexity, worker count and model
   throughput.
3. **Sign-in and permissions.** Single sign-on; roles for reviewers, approvers and read-only users;
   per-customer access so a contract is visible only to those allowed to see it.
4. **Monitoring.** Import failures, unmatched quotes, model errors, cost and queue depth, with alerts.
5. **Backups.** Scheduled database backups and object-storage versioning, with a tested restore.
6. **Governance.** Agreed data-retention terms with the model provider; the live tests and
   benchmark rerun on every prompt or model change.

## Backlog (optional improvements)

- OCR for scanned PDFs.
- Hybrid (keyword plus semantic) retrieval for the Knowledge Base.
- Scope matching that tolerates spelling variants of product, deployment and region.
- Flag reusable answers and obligations when a source document is retired or replaced.
- Question assignment and deadlines for questionnaires.
- A 1,000-document benchmark.

## Where things are

| | |
|---|---|
| `app.py`, `app.html` | the web app (FastAPI) and its single page |
| `ingest.py`, `extract.py` | reading files; model calls and saved answers |
| `obligations.py`, `contracts.py` | obligation extraction and checks; contract sets |
| `questions.py`, `incidents.py` | questions to filters; incident deadlines |
| `drafting.py`, `consistency.py` | questionnaire drafting; checking answers against contracts |
| `db.py` | the database, including the Knowledge Base |
| `bench/` | benchmark generator, runner, results |
| `demo/screenshots.py` | captures the showcase screenshots from the running app (ports 8770 demo, 8771 benchmark) |
| `docs/` | the GitHub Pages showcase |
| `HANDOFF.md`, `PLAN.md` | detailed status, decisions and history |
