# Crosscheck

**Your contracts and company knowledge, ready to answer.** Crosscheck turns customer contracts
into a searchable database of security, privacy and data commitments, each linked to the exact
passage it came from. It also drafts security questionnaire answers from approved company
knowledge, with sources attached, for a person to review and approve.

**[Download application (crosscheck-1.0.0.zip)](https://github.com/justinbarrow30/crosscheck/releases/download/v1.0.0/crosscheck-1.0.0.zip)**
· [Release notes and checksum](https://github.com/justinbarrow30/crosscheck/releases/tag/v1.0.0)
· [Showcase](https://justinbarrow30.github.io/crosscheck/)
· [Technical guide](docs/TECHNICAL_GUIDE.md)

The application download contains only what is needed to run it. It starts empty: no customers,
documents or answers. Fictional sample documents are a separate, optional download on the release
page. (GitHub's "Source code" archives on that page are the full repository, for developers.)

**Built with AI help:** the code, tests and documents were written with Claude (Anthropic). The app
itself uses Claude models to read documents. All companies in the tests, samples and screenshots
are fictional.

## What it does

The model proposes, code checks, a person decides.

- **Register.** Every extracted obligation by customer, type, timing and scope. Ask in plain
  English or filter. Click a record to see the original document with the passage highlighted.
- **Knowledge Base.** Company policies, procedures, product documentation and implementation
  evidence that a person approved, plus approved reusable answers. Customer contracts stay in the
  register; a customer's own contracts are used only for that customer, when switched on.
- **Questionnaires.** Load a questionnaire, draft answers with sources, check them against that
  customer's contract, approve, export to CSV. Only approved answers are exported as approved.

Code finds every quote word for word in the stored document and checks numbers and structure. A
match shows the words are there; it does not prove the clause was understood, so records stay
"AI-extracted, not reviewed" until a person confirms them.

## Requirements

- **Docker** with Compose v2 (tested with Docker 29.7 and Compose 5.4), **or Python 3.12+**.
- **Your own Anthropic API key** ([console.anthropic.com](https://console.anthropic.com)).
  Importing documents and drafting answers call the hosted Claude API on your account and incur
  Anthropic's usage charges (the 100-file benchmark below cost $1.84). Browsing, filtering and
  reviewing cost nothing. Anthropic is the only supported provider; the models are
  `claude-sonnet-5-5` (reading, drafting) and `claude-haiku-5-5` (sorting).
- Extracted document text is sent to Anthropic. Check that this is acceptable for your documents.

## Install and run (Docker)

1. Download [crosscheck-1.0.0.zip](https://github.com/justinbarrow30/crosscheck/releases/download/v1.0.0/crosscheck-1.0.0.zip)
   and extract it. Open a terminal in the extracted `crosscheck-1.0.0` folder.
2. Create your settings and add your API key:
   ```powershell
   Copy-Item .env.example .env
   notepad .env
   ```
   (macOS/Linux: `cp .env.example .env`, then edit it.) Set `ANTHROPIC_API_KEY` and
   `CROSSCHECK_COMPANY_NAME`.
3. Start it:
   ```powershell
   docker compose up -d --build
   ```
4. Open **http://localhost:8000**.

Your documents and database are kept in the `crosscheck-data` folder next to `compose.yaml`.

| Task | Command (run in the `crosscheck-1.0.0` folder) |
|---|---|
| Stop | `docker compose stop` |
| Start again | `docker compose start` |
| Restart | `docker compose restart` |
| See logs | `docker compose logs -f` |
| Remove the container (data is kept) | `docker compose down` |

## Install and run (Python, no Docker)

From the extracted `crosscheck-1.0.0` folder:

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install .
Copy-Item .env.example .env
notepad .env
crosscheck
```

(macOS/Linux: `source .venv/bin/activate`, `cp .env.example .env`.) Open http://localhost:8000.
Stop with Ctrl+C; start again with `crosscheck` from the same folder (with `.venv` activated).
With the example settings, data is kept in `crosscheck-data` in that folder.

## Back up, restore and update

A backup is a copy of the whole `crosscheck-data` folder, taken while the app is stopped, so the
database and the original documents it refers to match. A folder that survives restarts is not a
backup: keep copies somewhere else. (Python install: stop with Ctrl+C instead of `docker compose`.)

**Back up**
```powershell
docker compose stop
Compress-Archive -Path crosscheck-data -DestinationPath crosscheck-backup-2026-12-09.zip
docker compose start
```
(macOS/Linux: `tar czf crosscheck-backup-$(date +%F).tgz crosscheck-data`, with `sudo` if needed.)

**Restore**
```powershell
docker compose stop
Rename-Item crosscheck-data crosscheck-data-before-restore
Expand-Archive crosscheck-backup-2026-12-09.zip -DestinationPath .
docker compose start
```
Delete `crosscheck-data-before-restore` once you have checked the restored data.

**Update to a new version.** Back up first. Extract the new release into a new folder, stop the old
one (`docker compose down`), move your `.env` and `crosscheck-data` into the new folder, and run
`docker compose up -d --build` there. The database is upgraded automatically on start.

## Try it with sample data (optional)

Download `crosscheck-sample-data-1.0.0.zip` from the
[release page](https://github.com/justinbarrow30/crosscheck/releases/tag/v1.0.0). It holds a messy
fictional drop of contracts and questionnaires (`sample_drop.zip`), four fictional company
documents and two incoming questionnaires, for the fictional vendor "Larkspur Inference". Set
`CROSSCHECK_COMPANY_NAME=Larkspur Inference`, then follow the `README.txt` inside. Importing it
calls the model; expect well under $1 (the benchmark averaged about 2 cents per document).

## Security

This edition is for one person on one computer. It listens on `127.0.0.1` (this computer only) and
has **no sign-in or permissions**: the reviewer types a name. Do not expose it on a network as it
is. A shared deployment needs, at least, HTTPS, company sign-in, per-customer access control,
secrets management for the API key, monitoring and scheduled, tested backups. See the
[technical guide](docs/TECHNICAL_GUIDE.md), sections 6 and 7.

## Measured performance

One laptop (i7-12700H, 20 threads), 100 generated fictional files: 96 unique documents, 1.16 MB of
text, about 30 customers. Raw results in [`docs/benchmark/`](https://github.com/justinbarrow30/crosscheck/tree/main/docs/benchmark)
(in the repository, not the application download).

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

- Formats: `.txt`, `.md`, `.pdf` with a text layer, `.docx`, and `.zip` archives of these.
  No OCR: scanned PDFs are reported as unreadable.
- Knowledge Base retrieval is keyword search (SQLite FTS5), not embeddings or a vector database,
  so "not found" can mean different wording.
- "More than 30 days" style questions are refused: the model's "31" is not in the question.
- Scope matching (product, deployment, region) is exact text, so use the suggested values.
- One user, no sign-in (see Security).

## Deployment path (proposed, not built)

For shared use: managed hosting, original documents in encrypted object storage, managed
PostgreSQL, a durable queue feeding background workers that scale separately from interactive
queries (people keep searching while new documents are processed), single sign-on with roles and
per-customer access, monitoring and alerts, secrets management, and scheduled backups with tested
restores. Details and trade-offs: [technical guide](docs/TECHNICAL_GUIDE.md), section 7.

## Backlog (optional improvements)

- OCR for scanned PDFs.
- Hybrid (keyword plus semantic) retrieval for the Knowledge Base.
- Scope matching that tolerates spelling variants of product, deployment and region.
- Flag reusable answers and obligations when a source document is retired or replaced.
- Question assignment and deadlines for questionnaires.
- A 1,000-document benchmark.

## For developers

```
crosscheck/            the application package (FastAPI app, modules, templates/, resources/)
tests/                 offline regression tests; fixtures/ holds the fictional test documents
tests/live/            tests that call the hosted model (opt-in, billed)
scripts/               test runner, release builder, sample-data and benchmark generators, screenshots
docs/                  GitHub Pages showcase (index.html, img/), TECHNICAL_GUIDE.md,
                       benchmark/ results, development/ plans and handoff notes
Dockerfile, compose.yaml, pyproject.toml, .env.example
```

```powershell
pip install -e ".[test]"
python scripts/run_tests.py          # offline, no API key, no charges
python scripts/run_tests.py --live   # also calls the model: needs a key, costs money
python scripts/build_release.py      # builds release/ from the committed tree (see the script)
```

There is no license file yet, so the usual copyright defaults apply; ask before reusing the code.
