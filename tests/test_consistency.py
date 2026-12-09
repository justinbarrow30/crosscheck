"""Consistency checking inside drafting (Phase 6), with no model and no API key.

  - a drafted answer that gives a longer notice window than the contract is a
    conflict on THAT question, and its status becomes "conflicting"
  - approving it then needs a note; the approval keeps the finding visible
  - after the answer changes, the old check is shown as out of date, not as passed
  - retention promises and answers about different services: NOT COMPARABLE
  - no customer chosen: nothing compared, and the check says so

A stand-in model reads documents into statements with simple patterns.
Run: python -m tests.test_consistency
"""
import json
import pathlib
import re
import tempfile
import types

from crosscheck import consistency
from crosscheck import db
from crosscheck import extract

CONTRACT = """SECURITY ADDENDUM between Larkspur and Alder Foods Ltd. ("Customer")
6.1 Larkspur shall notify Customer of any Security Incident within 24 hours of becoming aware of it.
4.1 Larkspur shall not retain Customer Content submitted to the real-time inference API."""
PAST = """QUESTIONNAIRE RESPONSES for Alder Foods Ltd.
Q12. Do you retain customer prompts or outputs?
A12. Batch inference inputs and outputs are stored until the customer deletes them."""

problems, passed = [], 0


def check(ok, what):
    global passed
    passed += bool(ok)
    if not ok:
        problems.append(what)
        print("FAIL", what)


class FakeModel:
    """Reads 'within N hours' sentences as incident notice and two retention sentences."""
    def __init__(self):
        self.calls, self.messages = 0, types.SimpleNamespace(create=self.create)

    def create(self, model, max_tokens, messages):
        self.calls += 1
        doc = messages[0]["content"].split("<document>")[1]
        out = []
        for m in re.finditer(r"[^\n.]*within (\d+) hours[^\n.]*\.", doc):
            out.append({"type": "incident_notice", "ref": "x", "hours": int(m.group(1)), "vague": None, "quote": m.group(0).strip()})
        if "shall not retain" in doc:
            out.append({"type": "retention", "ref": "4.1", "retained": False, "scope": "inference",
                        "quote": "Larkspur shall not retain Customer Content submitted to the real-time inference API."})
        if "are stored until" in doc:
            out.append({"type": "retention", "ref": "A12", "retained": True, "scope": "batch",
                        "quote": "Batch inference inputs and outputs are stored until the customer deletes them."})
        return types.SimpleNamespace(content=[types.SimpleNamespace(type="text", text=json.dumps(out))],
                                     usage=types.SimpleNamespace(input_tokens=1, output_tokens=1))


with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
    db.WORK = pathlib.Path(folder)
    extract.CACHE = pathlib.Path(folder) / "cache"
    db.setup()
    docs = []
    for n, (name, label, text) in enumerate([("alder contract.txt", "contract", CONTRACT), ("alder answers.txt", "questionnaire", PAST)]):
        sha = f"{n:064x}"
        docs.append({"name": name, "sha256": sha, "hash": sha[:16], "size": len(text), "data": text.encode(), "text": text,
                     "pages": [{"page": 1, "start": 0, "end": len(text), "readable": True}], "label": label,
                     "customer": "Alder Foods Ltd.", "slug": "alder", "status": "sorted"})
    import_id = db.new_import([("drop.zip", b"x")])
    db.record_files(import_id, docs, [], "1")
    for doc in docs:
        db.record_sorting(doc)
    alder = db.register_options()["all_customers"][0]["id"]

    text = "1. How quickly will you notify us of a security incident?\n2. Is customer data encrypted?\n3. Do you retain our prompts?"
    lines = text.split("\n")
    items = [{"ref": str(n + 1), "text": l[3:], "start": text.index(l) + 3, "end": text.index(l) + len(l)} for n, l in enumerate(lines)]
    qid = db.save_questionnaire("q.txt", text.encode(), text, alder, "Sam", None, {}, items, [], [])
    ids = {i["ref"]: i["id"] for i in db.get_questionnaire(qid)["items"]}

    def draft(ref, answer, status="supported"):
        db.save_draft(ids[ref], None, {"words": [], "kinds": {}, "offered": 0}, {}, {
            "outcome": "answered", "answer": answer, "status": status, "reasons": ["test draft"], "sources": []})

    draft("1", "We notify customers within 72 hours of confirming an incident.")
    draft("2", "Yes, with AES-256.")
    fake = FakeModel()
    check_ = consistency.check_questionnaire(qid, fake)
    q = {i["ref"]: i for i in db.get_questionnaire(qid)["items"]}
    check(q["1"]["status"] == "conflicting" and q["1"]["consistency"]["state"] == "conflict"
          and q["1"]["consistency"]["findings"][0]["source"] == "draft",
          f"a drafted 72 hours against a 24-hour contract is a conflict on that question: {q['1']['status']}")
    check(q["1"]["draft"]["reasons"][0].startswith("Consistency check: Contract promises incident notice within 24 hours"),
          "the reason names the rule's finding")
    check(q["2"]["status"] == "supported" and q["2"]["consistency"]["state"] == "checked", "an unrelated answer is not flagged")
    check(any(n["type"] == "retention" and "Different scopes" in n["why"] for n in check_["not_comparable"])
          and q["3"]["consistency"]["not_comparable"], "inference vs batch retention: not comparable, shown on the retention question")
    check(not any(f["type"] == "retention" for f in check_["findings"]), "different scopes are never reported as a conflict")
    check(fake.calls == 3, f"one model call per document read (contract, earlier answers, current answers): {fake.calls}")

    try:
        db.decide_answer(ids["1"], "approve", "Sam", answer="Within 72 hours.")
        check(False, "approving a conflicting answer without a note is refused")
    except ValueError:
        check(True, "")
    item = db.decide_answer(ids["1"], "approve", "Sam", answer="Within 24 hours of becoming aware.", note="contract 6.1")
    check(item["status"] == "human_reviewed" and item["consistency"]["state"] == "out_of_date",
          "after the answer changed, the earlier check is out of date, not passed")
    consistency.check_questionnaire(qid, fake)
    item = db.get_item(ids["1"])
    check(item["consistency"]["state"] == "checked", "re-checked: the corrected answer no longer conflicts")

    qid2 = db.save_questionnaire("q2.txt", text.encode(), text, None, "Sam", None, {}, items, [], [])
    out = consistency.check_questionnaire(qid2, fake)
    check("No customer" in out["note"] and not out["findings"], "no customer: nothing compared, and it says so")

print(f"\n{passed} checks passed" + (f", {len(problems)} FAILED" if problems else "."))
raise SystemExit(1 if problems else 0)
