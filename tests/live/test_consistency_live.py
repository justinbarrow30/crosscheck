"""Phase 6 acceptance, with the real model (saved replies are reused, so a
repeat run is free). The sample drop is imported into a temporary database.

  1. For every sample customer, a blank incoming questionnaire asking about the
     six topics is loaded and checked. The conflicts planted in the sample (the
     same ones test_crosscheck.py expects) must be flagged for the right
     customer, on the question about that topic; the "promptly" case must be
     NOT COMPARABLE; customers with nothing planted must get no conflict.
  2. The Harbor questionnaire from eval/drafting is drafted and checked:
     3.1 (incident notice) and 4.1 (training) must become "conflicting",
     because what we told Harbor before contradicts Harbor's contract.

Needs ANTHROPIC_API_KEY. Run: python -m tests.live.test_consistency_live
"""
import json
import pathlib
import tempfile

import anthropic

from crosscheck import app
from crosscheck import consistency
from crosscheck import db
from crosscheck import drafting

ROOT = pathlib.Path(__file__).parent.parent / "fixtures"
QUESTIONS = [("1", "Do you retain customer prompts or outputs?", "retention"),
             ("2", "Is customer data used to train models?", "training"),
             ("3", "Where is customer data processed and stored?", "residency"),
             ("4", "How quickly do you notify customers of a security incident?", "incident_notice"),
             ("5", "How much notice do you give before adding a subprocessor?", "subprocessor_notice"),
             ("6", "How long after contract termination is customer data deleted?", "termination_deletion")]
PLANTED = {("Quillpad", "retention"), ("Harbor", "incident_notice"), ("Harbor", "training"),
           ("Meridian", "residency"), ("Tessellate", "subprocessor_notice"), ("Fennel", "termination_deletion")}
NOT_COMPARABLE = {("Tessellate", "incident_notice")}
client, stats, problems = anthropic.Anthropic(), {}, []

with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
    db.WORK = pathlib.Path(folder)
    db.setup()
    for path in ["sample_drop.zip", "eval/drafting/larkspur information security policy.txt",
                 "eval/drafting/larkspur trust overview.txt"]:
        import_id = db.new_import([(path, (ROOT / path).read_bytes())])
        app.run_job(import_id, client)
        assert db.get_import(import_id)["state"] == "done", db.get_import(import_id)["error"]
    customers = {c["name"].split()[0]: c["id"] for c in db.register_options()["all_customers"]}

    text = "\n".join(f"{n}. {q}" for n, q, _ in QUESTIONS)
    found, nc = set(), set()
    for name, cid in sorted(customers.items()):
        items = [{"ref": n, "text": q, "start": text.index(q), "end": text.index(q) + len(q)} for n, q, _ in QUESTIONS]
        qid = db.save_questionnaire(f"{name} blank.txt", text.encode(), text, cid, "test", None, {}, items, [], [])
        check = consistency.check_questionnaire(qid, client, stats)
        by_id = {i["id"]: i for i in db.get_questionnaire(qid)["items"]}
        topic_of = {i["id"]: QUESTIONS[int(i["ref"]) - 1][2] for i in by_id.values()}
        print(f"\n{name}: compared {check['compared']}")
        for f in check["findings"]:
            print(f"  CONFLICT  {f['type']}: {f['title']}  (questions {[by_id[i]['ref'] for i in f['item_ids']]})")
            found.add((name, f["type"]))
            if [topic_of[i] for i in f["item_ids"]] != [f["type"]]:
                problems.append(f"WRONG QUESTION  {name} {f['type']}: attached to {[by_id[i]['ref'] for i in f['item_ids']]}")
        for f in check["not_comparable"]:
            print(f"  not comparable  {f['type']}: {f['why']}")
            nc.add((name, f["type"]))
        if any(i["status"] == "conflicting" for i in by_id.values()) != any(n == name for n, _ in PLANTED):
            problems.append(f"STATUS  {name}: conflicting questions do not match the planted conflicts")
    for miss in PLANTED - found:
        problems.append(f"MISSED  {miss}")
    for extra in found - PLANTED:
        problems.append(f"EXTRA  {extra}")
    for miss in NOT_COMPARABLE - nc:
        problems.append(f"NOT REPORTED AS NOT COMPARABLE  {miss}")

    # 2. The Harbor questionnaire, drafted and checked.
    path = ROOT / "eval/drafting/harbor incoming questionnaire.txt"
    qtext = path.read_text(encoding="utf-8")
    key, reply = drafting.split(qtext, client, stats)
    qs, _, _ = drafting.check_split(reply, qtext)
    qid = db.save_questionnaire(path.name, path.read_bytes(), qtext, customers["Harbor"], "test", key, reply, qs, [], [])
    for item in db.get_questionnaire(qid)["items"]:
        app.draft_item(item["id"], client, stats)
    consistency.check_questionnaire(qid, client, stats)
    print("\nHarbor questionnaire after the check:")
    for item in db.get_questionnaire(qid)["items"]:
        print(f"  {item['ref']}  {item['status']:12} {item['consistency']['state']}"
              + "".join(f"\n        {f['source']}: {f['title']}" for f in item["consistency"].get("findings", [])))
        if item["ref"] in ("3.1", "4.1") and item["status"] != "conflicting":
            problems.append(f"HARBOR  {item['ref']} is {item['status']}, expected conflicting")

print("\nProblems:" if problems else "\nNo problems.")
for p in problems:
    print("  " + p)
print("\nmodel calls:", stats.get("calls", 0), "| reused:", stats.get("reused", 0), "| tokens:", stats.get("tokens", 0))
raise SystemExit(1 if problems else 0)
