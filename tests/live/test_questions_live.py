"""Questions with the real model: the sample and the contract-set documents are
imported into a temporary database, each question in eval/questions/expected.json
is interpreted by the model and checked by code, and the rows are compared with
the hand-written expected rows. Refused questions must be refused.

Needs ANTHROPIC_API_KEY. Saved model answers are reused, so a repeat run is free.
Run: python -m tests.live.test_questions_live
"""
import json
import pathlib
import tempfile

import anthropic

from crosscheck import app
from crosscheck import db
from crosscheck import questions

ROOT = pathlib.Path(__file__).parent.parent / "fixtures"
expected = json.loads((ROOT / "eval/questions/expected.json").read_text(encoding="utf-8"))
client, stats, problems = anthropic.Anthropic(), {}, []


def key(r):
    return (r["customer"], r["type"], r["responsible_party"])


def find(want, rows):
    return [r for r in rows if key(r) == (want["customer"], want["type"], want["party"])
            and any(want["anchor"].lower() in e["quote"].lower() for e in r["evidence"] if e["role"] == "main")]


with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
    db.WORK = pathlib.Path(folder)
    db.setup()
    for path in expected["documents"]:
        import_id = db.new_import([(path, (ROOT / path).read_bytes())])
        app.run_job(import_id, client)
        assert db.get_import(import_id)["state"] == "done", db.get_import(import_id)["error"]
    customers = db.register_options()["all_customers"]

    for q in expected["questions"]:
        out = questions.interpret(q["question"], customers, client, stats)
        print(f"\n{q['question']}")
        if "refused" in out:
            problems.append(f"REFUSED  {q['question']}: {out['refused']}")
            print(f"  refused: {out['refused']}")
            continue
        print("  filters: " + " · ".join(questions.describe(out["filters"])))
        rows, not_comparable = questions.answer(out["filters"])
        for label, wanted, got in (("row", q["rows"], rows), ("not comparable", q["not_comparable"], not_comparable)):
            matched = set()
            for want in wanted:
                hits = find(want, got)
                if len(hits) != 1:
                    problems.append(f"MISSED {label}  {q['question']}: {want['customer']} {want['type']} “{want['anchor']}”")
                    continue
                matched.add(hits[0]["id"])
                if want.get("standing") and hits[0]["standing"] != want["standing"]:
                    problems.append(f"WRONG standing  {q['question']}: {want['customer']}: {hits[0]['standing']}")
            for r in got:
                if r["id"] not in matched:
                    main = next(e["quote"] for e in r["evidence"] if e["role"] == "main")
                    problems.append(f"EXTRA {label}  {q['question']}: {r['customer']} {r['type']} “{main[:60]}”")
        print(f"  {len(rows)} row(s): {sum(r['review_status'] in ('confirmed', 'corrected') for r in rows)} reviewed, "
              f"{sum(r['review_status'] == 'unreviewed' for r in rows)} unreviewed; {len(not_comparable)} not comparable")

    for q in expected["refused"]:
        out = questions.interpret(q["question"], customers, client, stats)
        print(f"\n{q['question']}\n  " + (f"refused: {out['refused']}" if "refused" in out else "NOT refused"))
        if "refused" not in out:
            problems.append(f"NOT REFUSED  {q['question']}: {questions.describe(out['filters'])}")

print("\nProblems:" if problems else "\nNo problems.")
for p in problems:
    print("  " + p)
print("\nmodel calls:", stats.get("calls", 0), "| reused:", stats.get("reused", 0))
raise SystemExit(1 if problems else 0)
