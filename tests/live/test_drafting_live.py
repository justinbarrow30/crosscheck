"""Questionnaire drafting with the real model. The documents in
eval/drafting/expected.json are imported into a temporary database, the
incoming Harbor questionnaire is split into questions, every question is
drafted, and the result is compared with the hand-written expectations:
the questions found, each status, the documents quoted, words the answer
must contain, and that no other customer's contract is ever quoted.

Needs ANTHROPIC_API_KEY. Saved model answers are reused, so a repeat run is free.
Run: python -m tests.live.test_drafting_live
"""
import json
import pathlib
import tempfile

import anthropic

from crosscheck import app
from crosscheck import db
from crosscheck import drafting

ROOT = pathlib.Path(__file__).parent.parent / "fixtures"
expected = json.loads((ROOT / "eval/drafting/expected.json").read_text(encoding="utf-8"))
client, stats, problems = anthropic.Anthropic(), {}, []

with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
    db.WORK = pathlib.Path(folder)
    db.setup()
    for path in expected["documents"]:
        import_id = db.new_import([(path, (ROOT / path).read_bytes())])
        app.run_job(import_id, client)
        assert db.get_import(import_id)["state"] == "done", db.get_import(import_id)["error"]
    with db.open_db() as con:
        labels = {r["name"]: r["label"] for r in con.execute(
            f"select d.label, {db.DOC_NAME} as name from documents d")}
        customer_id = next(r["id"] for r in con.execute("select id, name from customers") if r["name"] == expected["customer"])
    for name, label in sorted(labels.items()):
        print(f"  {label:14} {name}")
    for name in ("security policy", "trust overview"):
        got = [label for n, label in labels.items() if name in n]
        if got != [{"security policy": "policy", "trust overview": "trust"}[name]]:
            problems.append(f"SORTING  {name} was labelled {got}")

    # The Knowledge Base: a person approves the company documents (here, the test does).
    # Harbor's own contracts are switched on, so conflicts with them are drafted as such.
    with db.open_db() as con:
        company = [(r["id"], r["label"]) for r in con.execute("select id, label from documents where label in ('policy', 'trust')")]
    for doc_id, label in company:
        db.add_kb_entry(doc_id, "policy" if label == "policy" else "product documentation", "live test")

    path = ROOT / expected["questionnaire"]
    text = path.read_text(encoding="utf-8")
    key, reply = drafting.split(text, client, stats)
    found, split_problems, misses = drafting.check_split(reply, text)
    qid = db.save_questionnaire(path.name, path.read_bytes(), text, customer_id, "live test", key, reply,
                                found, split_problems, misses, use_contracts=True)
    print(f"\n{len(found)} questions found; problems: {split_problems or 'none'}; possible misses: "
          f"{[m['line'] for m in misses] or 'none'}")
    if split_problems or misses:
        problems.append(f"SPLIT  problems {split_problems}, possible misses {[m['line'] for m in misses]}")
    items = db.get_questionnaire(qid)["items"]
    for bad in expected["not_questions"]:
        if any(bad.lower() in i["text"].lower() for i in items):
            problems.append(f"SPLIT  kept a non-question: {bad}")

    for want in expected["questions"]:
        hits = [i for i in items if i["text"].startswith(want["starts"])]
        if len(hits) != 1:
            problems.append(f"SPLIT  {want['ref']} “{want['starts']}” found {len(hits)} times")
            continue
        item = hits[0]
        if item["ref"] != want["ref"]:
            problems.append(f"REF  {want['ref']}: got {item['ref']}")
        got = app.draft_item(item["id"], client, stats)
        draft = got["draft"]
        cited = [s["doc"] for s in draft["sources"]]
        print(f"\n{want['ref']} {item['text']}\n  {got['status']}: {got['answer']}")
        for s in draft["sources"]:
            print(f"    [{s['kind']}] {s['doc']}: “{s['quote'][:90]}”")
        for r in draft["reasons"]:
            print(f"    - {r}")
        if got["status"] not in want["status"]:
            problems.append(f"STATUS  {want['ref']}: {got['status']}, expected {' or '.join(want['status'])}")
        for doc in want["cite"]:
            if not any(doc in c.lower() for c in cited):
                problems.append(f"SOURCE  {want['ref']}: does not quote “{doc}” (quotes {cited})")
        for word in want["contains"]:
            if word.lower() not in (got["answer"] or "").lower():
                problems.append(f"ANSWER  {want['ref']}: does not say “{word}”")
        for s in draft["sources"]:
            if s["kind"] == "contract" and "harbor" not in s["doc"].lower():
                problems.append(f"BOUNDARY  {want['ref']}: quotes another customer's contract {s['doc']}")
        if got["status"] == "not_found" and got["answer"] is not None:
            problems.append(f"BLANK  {want['ref']}: not found but has an answer")

print("\nProblems:" if problems else "\nNo problems.")
for p in problems:
    print("  " + p)
print("\nmodel calls:", stats.get("calls", 0), "| reused:", stats.get("reused", 0), "| tokens:", stats.get("tokens", 0))
raise SystemExit(1 if problems else 0)
