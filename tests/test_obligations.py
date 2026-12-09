"""Checks for the obligation schema, the mechanical checks and the storage rules.
No model and no API key: the "proposals" here are written by hand, including
wrong ones the checks must catch. Uses a temporary database.

Run: python -m tests.test_obligations
"""
import copy
import pathlib
import tempfile

from crosscheck import db
from crosscheck import obligations

TEXT = """1.8 "Security Incident" means any unauthorised access to Customer Content.

6.1 Security Incident Notice. Larkspur shall notify Customer of any Security Incident within 24 hours of becoming aware of it.

6.3 Larkspur may delay notice under Section 6.1 where a law enforcement agency so requests in writing.

6.5 Customer shall notify Larkspur within three (3) business days of any compromise of its credentials.

6.9 Larkspur retains its own security incident logs for 24 days.

9.2 Larkspur shall delete all Customer Content within one month after termination, unless retention is required by law.
"""

GOOD = {
    "type": "breach_notification", "responsible_party": "vendor", "party_wording": "Larkspur",
    "action": "Tell the customer about a security incident.",
    "timing": {"value": 24, "unit": "hours", "calendar": "unknown", "operator": "at_most",
               "trigger": "becoming aware of it", "wording": None},
    "locations": None, "scope": None, "conditions": None,
    "exceptions": "Notice may be delayed at the written request of law enforcement.",
    "details": {"recipient": "Customer", "method": None},
    "evidence": [
        {"role": "main", "ref": "6.1", "quote": "Larkspur shall notify Customer of any Security Incident within 24 hours of becoming aware of it."},
        {"role": "exception", "ref": "6.3", "quote": "Larkspur may delay notice under Section 6.1 where a law enforcement agency so requests in writing."},
    ],
}


def changed(**changes):
    """A copy of GOOD with some fields replaced. "timing.value" reaches inside timing."""
    item = copy.deepcopy(GOOD)
    for path, value in changes.items():
        target, *rest = path.split("__")
        if rest:
            item[target][rest[0]] = value
        else:
            item[target] = value
    return item


def reasons(item):
    clean, problem = obligations.validate(item)
    assert clean is not None, problem
    return obligations.check(clean, TEXT)["check_reasons"]


# --- schema: replies that do not fit are refused, with a reason -----------------
assert obligations.validate(GOOD)[0] is not None
for bad, why in [
    (changed(type="pricing"), "unknown type"),
    (changed(responsible_party="Larkspur"), "party must be one of the four words"),
    (changed(timing=None), "breach notification needs timing"),
    (changed(timing__value="24"), "a number given as text"),
    (changed(timing__unit=None), "a value without a unit"),
    (changed(timing__unit="business_days"), "an unknown unit"),
    (changed(details={"recipient": "Customer"}), "a missing details field"),
    (changed(evidence=[]), "no evidence"),
    (changed(evidence=[GOOD["evidence"][1]]), "no main evidence"),
    ("just text", "not a record"),
]:
    assert obligations.validate(bad)[0] is None, f"schema accepted: {why}"

# --- mechanical checks: the good one passes -------------------------------------
checked = obligations.check(obligations.validate(GOOD)[0], TEXT)
assert checked["check_status"] == "passed", checked["check_reasons"]
assert [e["ref"] for e in checked["evidence"]] == ["6.1", "6.3"]
for e in checked["evidence"]:
    assert TEXT[e["start"]:e["end"]] == e["quote"], "the stored quote is not the document's own text"
assert checked["proposal"] == GOOD, "the model's proposal must be kept exactly as given"

# --- mechanical checks: wrong proposals are caught ------------------------------
assert any("72 hours" in r for r in reasons(changed(timing__value=72))), "a number that is not in the quote"
assert any("24 days" in r for r in reasons(changed(timing__unit="days"))), "right number, wrong unit"
assert reasons(changed(timing__trigger="confirming the incident")), "a trigger the clause does not state"
assert reasons(changed(responsible_party="customer")), "our duty recorded as the customer's"
assert reasons(changed(party_wording="Vendor")), "a party word that is not in the clause"
assert reasons(changed(timing__calendar="business")), "business days claimed where the clause has none"
assert reasons(changed(exceptions=None, evidence=[GOOD["evidence"][0]])) == [], "no exception recorded is fine here"
assert reasons(changed(details={"recipient": None, "method": "registered post"})), "a method not in the clause"
# A sentence about logs that has the topic word, the number and the unit, but is not a notice duty.
decoy = changed(timing__unit="days", timing__trigger=None, exceptions=None, evidence=[
    {"role": "main", "ref": "6.9", "quote": "Larkspur retains its own security incident logs for 24 days."}])
assert reasons(decoy) == ["the main quote is not about giving notice"], reasons(decoy)
# A made-up main quote leaves nothing to store.
fake = changed(evidence=[{"role": "main", "ref": "6.1", "quote": "Larkspur shall notify Customer within 1 hour."}])
assert obligations.check(obligations.validate(fake)[0], TEXT) is None

# --- the customer's obligation, business days, numbers written as words ----------
theirs = {**changed(responsible_party="customer", party_wording="Customer", exceptions=None,
                    timing={"value": 3, "unit": "days", "calendar": "business", "operator": "at_most",
                            "trigger": None, "wording": None}),
          "evidence": [{"role": "main", "ref": "6.5", "quote": "Customer shall notify Larkspur within three (3) business days of any compromise of its credentials."}]}
assert reasons(theirs) == [], reasons(theirs)
assert reasons({**theirs, "responsible_party": "vendor"}), "the customer's duty recorded as ours"
assert reasons({**theirs, "timing": {**theirs["timing"], "calendar": "unknown"}}), "business days dropped"

deletion = {"type": "deletion", "responsible_party": "vendor", "party_wording": "Larkspur", "action": "Delete data.",
            "timing": {"value": 1, "unit": "months", "calendar": "unknown", "operator": "at_most",
                       "trigger": "termination", "wording": None},
            "locations": None, "scope": None, "conditions": None, "exceptions": "Unless the law requires retention.",
            "details": {}, "evidence": [{"role": "main", "ref": "9.2", "quote": "Larkspur shall delete all Customer Content within one month after termination, unless retention is required by law."}]}
assert reasons(deletion) == [], reasons(deletion)
assert reasons({**deletion, "timing": {**deletion["timing"], "value": 30, "unit": "days"}}), "one month turned into 30 days"
assert reasons({**deletion, "exceptions": None}), "an 'unless' in the clause that was not recorded"

# Found in the first live run: an empty timing block on a type where timing is
# optional must not throw the whole obligation away; on a notice duty it must.
empty = {"value": None, "unit": None, "calendar": "unknown", "operator": None,
         "trigger": "after the response is returned", "wording": None}
retention = {"type": "retention", "responsible_party": "vendor", "party_wording": "Larkspur", "action": "Keep nothing.",
             "timing": empty, "locations": None, "scope": None, "conditions": None, "exceptions": None,
             "details": {"retained": False, "service": "inference"}, "evidence": GOOD["evidence"][:1]}
assert obligations.validate(retention)[0]["timing"] is None
assert obligations.validate(changed(timing=empty))[0] is None
# Also from the live run: "European Union" and "EU" must be stored the same way.
place = {**retention, "type": "data_location", "timing": None, "details": {},
         "locations": {"allowed": ["European Union"], "prohibited": []}}
assert obligations.validate(place)[0]["locations"] == {"allowed": ["EU"], "prohibited": []}

assert obligations.find_period(24, "hours", "within twenty-four hours") == ""
assert obligations.find_period(30, "days", "a period of 130 days") is None
assert obligations.find_period(30, "days", "thirty (30) days' notice") == ""

# --- long documents are read in sections that cover everything -------------------
long_text = "\n\n".join(f"{n}. " + "word " * 300 for n in range(200))
spans = obligations.split_sections(long_text, 10_000)
assert len(spans) > 1 and spans[0][0] == 0 and spans[-1][1] == len(long_text)
assert all(a[1] == b[0] for a, b in zip(spans, spans[1:])), "sections must not leave gaps"
assert all(end - start <= 10_000 for start, end in spans)

# --- storage: history is kept, and a reviewed obligation is never overwritten ----
with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
    db.WORK = pathlib.Path(folder)
    db.setup()
    doc = {"name": "c.txt", "sha256": "a" * 64, "hash": "a" * 16, "size": len(TEXT), "data": TEXT.encode(),
           "text": TEXT, "pages": [{"page": 1, "start": 0, "end": len(TEXT), "readable": True}]}
    import_id = db.new_import([("c.txt", TEXT.encode())])
    db.record_files(import_id, [doc], [], "1")

    def store(run_key, proposals):
        items = [obligations.check(obligations.validate(p)[0], TEXT) for p in proposals]
        sections = [{"section": 1, "start": 0, "end": len(TEXT), "cache_key": run_key, "raw": proposals}]
        db.save_obligations(doc["document_id"], run_key, sections, items, [], "test-model", "1", "1")

    store("run-1", [GOOD, theirs])
    rows = db.list_obligations()
    assert [(r["type"], r["responsible_party"], r["check_status"], r["review_status"]) for r in rows] == [
        ("breach_notification", "us", "passed", "unreviewed"),
        ("breach_notification", "customer", "passed", "unreviewed")]
    assert rows[0]["timing"]["value"] == 24 and rows[0]["timing"]["trigger_text"] == "becoming aware of it"
    assert len(rows[0]["evidence"]) == 2 and rows[0]["proposal"] == GOOD
    assert db.obligations_up_to_date(doc["document_id"], "run-1") and not db.obligations_up_to_date(doc["document_id"], "run-2")
    with db.open_db() as con:
        history = [tuple(r) for r in con.execute("select actor, action from obligation_history where obligation_id = ?",
                                                 (rows[0]["id"],))]
        assert history == [("model: test-model", "proposed"), ("code", "checked")], history
        assert con.execute("select count(*) from extractions").fetchone()[0] == 1
        # A person corrects the first obligation (Phase 2 will do this from the screen).
        con.execute("update obligations set review_status = 'corrected', action = 'Corrected by a person.' where id = ?",
                    (rows[0]["id"],))

    # A newer reading proposes 72 hours for the reviewed one, and drops nothing else.
    store("run-2", [changed(timing__value=72), theirs])
    rows = db.list_obligations()
    assert len(rows) == 2, "re-reading must not duplicate obligations"
    kept = next(r for r in rows if r["review_status"] == "corrected")
    assert kept["action"] == "Corrected by a person." and kept["timing"]["value"] == 24, "a reviewed obligation was overwritten"
    with db.open_db() as con:
        queue = [tuple(r) for r in con.execute("select kind, obligation_id from review_items where status = 'open'")]
        assert queue == [("reextraction_differs", kept["id"])], queue
        assert con.execute("select count(*) from extractions").fetchone()[0] == 2, "every raw reply is kept"

    # A reading that fails a check is stored as a failed candidate and queued for review.
    store("run-3", [GOOD, changed(responsible_party="customer", evidence=[GOOD["evidence"][0]], exceptions=None)])
    failed = [r for r in db.list_obligations() if r["check_status"] == "failed"]
    assert len(failed) == 1 and failed[0]["review_status"] == "unreviewed"

print("ok: schema refuses misfits; checks catch wrong number, unit, party, trigger, calendar, method;",
      "reviewed obligations are not overwritten; every raw reply is kept")
