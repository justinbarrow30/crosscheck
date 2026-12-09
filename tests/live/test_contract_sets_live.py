"""Contract sets with the real model: the fictional Sorrel and Pellucid documents
are read (document details and obligations), stored in a temporary database,
linked, and compared with standard terms version 1 once it is approved.
The result is scored against eval/contract_sets/expected.json, which was
written by hand before this code was run.

Needs ANTHROPIC_API_KEY. Saved model answers are reused, so a repeat run is free.
Run: python -m tests.live.test_contract_sets_live
"""
import json
import pathlib
import tempfile

import anthropic

from crosscheck import contracts
from crosscheck import db
from crosscheck import ingest
from crosscheck import obligations

ROOT = pathlib.Path(__file__).parent.parent / "fixtures"
expected = json.loads((ROOT / "eval/contract_sets/expected.json").read_text(encoding="utf-8"))
client, stats = anthropic.Anthropic(), {}
tally, problems = {}, []


def score(field, ok, where, detail):
    right_total = tally.setdefault(field, [0, 0])
    right_total[0] += bool(ok)
    right_total[1] += 1
    if not ok:
        problems.append(f"WRONG  {where}: {field}: {detail}")


with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
    db.WORK = pathlib.Path(folder)
    db.setup()
    docs = {}
    for customer, paths in expected["customer_documents"].items():
        for path in paths:
            data = (ROOT / path).read_bytes()
            found, skipped = ingest.collect([(path, data)])
            doc = found[0] | {"label": "contract", "customer": customer, "slug": ingest.slug(customer), "status": "sorted"}
            docs[path] = doc
    import_id = db.new_import([("eval", b"x")])
    db.record_files(import_id, list(docs.values()), [], ingest.PARSER)
    db.finish_import(import_id, "done", {})
    for path, doc in docs.items():
        db.record_sorting(doc)
        key, reply = contracts.describe(doc["text"], client, stats)
        checked = contracts.check_details(reply, doc["text"])
        db.save_document_details(doc["document_id"], key, reply, checked, contracts.MODEL)
        run_key, sections, items, queue = obligations.read(doc["text"], "contract", client, stats)
        db.save_obligations(doc["document_id"], run_key, sections, items, queue, obligations.MODEL,
                            obligations.SCHEMA_VERSION, ingest.PARSER)
        if checked["reasons"]:
            print(f"  review queue  {path}: {'; '.join(checked['reasons'])}")
    db.refresh()
    db.approve_baseline(1, "test", "approved for this test")

    by_id = {doc["document_id"]: path for path, doc in docs.items()}
    for path, want in expected["documents"].items():
        got = db.get_document(docs[path]["document_id"])
        where = pathlib.Path(path).name
        for field, column in (("role", "doc_role"), ("signed_status", "signed_status"), ("effective_date", "effective_date")):
            score(field, got[column] == want[field], where, f"expected {want[field]!r}, got {got[column]!r}")
        score("amends", by_id.get(got["amends_document_id"]) == want["amends"], where,
              f"expected {want['amends']!r}, got {by_id.get(got['amends_document_id'])!r} ({got['link_reason']})")

    rows = db.search_obligations(review="all")
    main = lambda r: " ".join(e["quote"] for e in r["evidence"] if e["role"] == "main")
    matched = set()
    for want in expected["obligations"]:
        where = f"{pathlib.Path(want['doc']).name} [{want['type']}/{want['party']}: “{want['anchor']}”]"
        got = next((r for r in rows if r["id"] not in matched and r["document_id"] == docs[want["doc"]]["document_id"]
                    and r["type"] == want["type"] and r["responsible_party"] == want["party"]
                    and want["anchor"].lower() in main(r).lower()), None)
        score("found", got is not None, where, "MISSED")
        if got is None:
            continue
        matched.add(got["id"])
        score("standing", got["standing"] == want["standing"], where, f"expected {want['standing']}, got {got['standing']}")
        score("non-standard", got["nonstandard"] == want["nonstandard"], where,
              f"expected {want['nonstandard']}, got {got['nonstandard']} ({got['nonstandard_reason']})")
        if "replaced_by" in want:
            pairs = db.get_obligation(got["id"])["supersessions"]
            newer = [p["newer"] for p in pairs if p["older_id"] == got["id"]]
            ok = any(want["replaced_by"].lower() in " ".join(e["quote"] for e in db.get_obligation(n["id"])["evidence"]).lower()
                     for n in newer)
            score("linked to the right newer obligation", ok and len(newer) == 1, where,
                  f"linked to {[n['action'] for n in newer]}")
    for r in rows:
        if r["id"] not in matched:
            problems.append(f"EXTRA  {r['document_name']}: {r['type']} ({r['responsible_party']}) “{main(r)[:80]}”")
    queue = db.review_queue()
    print(f"  open review items: {sorted({q['kind'] for q in queue})} ({len(queue)} in all)")

print("\nPer field (right / total):")
for field, (right, total) in tally.items():
    print(f"  {field:40} {right:3} / {total}")
print("\nProblems:" if problems else "\nNo problems.")
for p in problems:
    print("  " + p)
print("\nmodel calls:", stats.get("calls", 0), "| reused:", stats.get("reused", 0))
raise SystemExit(1 if problems else 0)
