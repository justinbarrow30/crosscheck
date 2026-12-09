"""Checks for questions and the incident view (Phase 4), with no model and no API key.

  - filters are checked in code, whoever proposed them
  - a filter the model proposes must be backed by the question's own words
  - time and region comparisons, and rows that cannot be compared are reported
  - incident deadlines only when every input is known; otherwise the missing inputs are named

A stand-in model returns fixed replies. Uses a temporary database.
Run: python -m tests.test_questions
"""
import json
import pathlib
import tempfile
import types

from fastapi.testclient import TestClient

from crosscheck import app
from crosscheck import db
from crosscheck import extract
from crosscheck import incidents
from crosscheck import obligations
from crosscheck import questions

TEXT = {
 "Alder Foods Ltd.": """SECURITY ADDENDUM between Larkspur Inference, Inc. ("Larkspur") and Alder Foods Ltd. ("Customer")
6.1 Larkspur shall notify Customer of any Security Incident within 24 hours of becoming aware of it.
6.2 Larkspur shall notify Customer of any Security Incident within 3 business days of confirming it.
5.1 Larkspur shall store Customer Content only in data centres located in the European Union.
6.5 Customer shall notify Larkspur within 24 hours of any compromise of its credentials.""",
 "Birch Media plc": """SECURITY ADDENDUM between Larkspur Inference, Inc. ("Larkspur") and Birch Media plc ("Customer")
6.1 Larkspur shall notify Customer promptly after becoming aware of any Security Incident.
6.3 Larkspur shall notify Customer of any Security Incident within 1 calendar day of becoming aware of it.
5.1 Larkspur shall store Customer Content only in data centres located in the European Union or the United Kingdom.""",
 "Birch Logistics Ltd": """SECURITY ADDENDUM between Larkspur Inference, Inc. ("Larkspur") and Birch Logistics Ltd ("Customer")
6.1 Larkspur shall notify Customer of any Security Incident within 48 hours of discovering it.""",
}


def P(type, party, quote, timing=None, locations=None):
    return {"type": type, "responsible_party": party, "party_wording": "Larkspur" if party == "vendor" else "Customer",
            "action": f"{type} duty", "timing": timing, "locations": locations, "scope": None, "conditions": None,
            "exceptions": None, "details": {"recipient": "Customer", "method": None} if type == "breach_notification" else {},
            "evidence": [{"role": "main", "ref": quote[:3], "quote": quote}]}


def T(value, unit, calendar="unknown", trigger=None, wording=None):
    return {"value": value, "unit": unit, "calendar": calendar, "operator": "at_most" if value else None,
            "trigger": trigger, "wording": wording}


PROPOSALS = {
 "Alder Foods Ltd.": [
  P("breach_notification", "vendor", "Larkspur shall notify Customer of any Security Incident within 24 hours of becoming aware of it.", T(24, "hours", trigger="becoming aware of it")),
  P("breach_notification", "vendor", "Larkspur shall notify Customer of any Security Incident within 3 business days of confirming it.", T(3, "days", "business", trigger="confirming it")),
  P("data_location", "vendor", "Larkspur shall store Customer Content only in data centres located in the European Union.", locations={"allowed": ["European Union"], "prohibited": []}),
  P("breach_notification", "customer", "Customer shall notify Larkspur within 24 hours of any compromise of its credentials.", T(24, "hours", trigger="any compromise of its credentials"))],
 "Birch Media plc": [
  P("breach_notification", "vendor", "Larkspur shall notify Customer promptly after becoming aware of any Security Incident.", T(None, None, trigger="becoming aware of any Security Incident", wording="promptly")),
  P("breach_notification", "vendor", "Larkspur shall notify Customer of any Security Incident within 1 calendar day of becoming aware of it.", T(1, "days", "calendar", trigger="becoming aware of it")),
  P("data_location", "vendor", "Larkspur shall store Customer Content only in data centres located in the European Union or the United Kingdom.", locations={"allowed": ["European Union", "United Kingdom"], "prohibited": []})],
 "Birch Logistics Ltd": [
  P("breach_notification", "vendor", "Larkspur shall notify Customer of any Security Incident within 48 hours of discovering it.", T(48, "hours", trigger="discovering it"))],
}


class FakeModel:
    """Returns a fixed reply, so interpret() can be tested without the real model."""
    def __init__(self, reply):
        self.reply, self.messages = reply, types.SimpleNamespace(create=self.create)

    def create(self, model, max_tokens, messages):
        return types.SimpleNamespace(content=[types.SimpleNamespace(type="text", text=json.dumps(self.reply))],
                                     usage=types.SimpleNamespace(input_tokens=1, output_tokens=1))


with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
    db.WORK = pathlib.Path(folder)
    extract.CACHE = pathlib.Path(folder) / "cache"
    db.setup()
    docs = []
    for n, (customer, text) in enumerate(TEXT.items()):
        sha = f"{n:064x}"
        docs.append({"name": f"{customer}.txt", "sha256": sha, "hash": sha[:16], "size": len(text), "data": text.encode(),
                     "text": text, "pages": [{"page": 1, "start": 0, "end": len(text), "readable": True}], "label": "contract",
                     "customer": customer, "slug": customer.split()[0].lower() + str(n), "status": "sorted"})
    import_id = db.new_import([("drop.zip", b"x")])
    db.record_files(import_id, docs, [], "1")
    db.finish_import(import_id, "done", {})
    for doc in docs:
        db.record_sorting(doc)
        items = [obligations.check(obligations.validate(p)[0], doc["text"]) for p in PROPOSALS[doc["customer"]]]
        assert all(i["check_status"] == "passed" for i in items), [i["check_reasons"] for i in items]
        db.save_obligations(doc["document_id"], doc["sha256"], [{"section": 1, "start": 0, "end": len(doc["text"]),
                            "cache_key": "k", "raw": []}], items, [], "test-model", "1", "1")
    db.refresh()
    customers = db.register_options()["all_customers"]
    web = TestClient(app.app)

    # ---- 1. filters are checked in code -----------------------------------------------
    ok, why = questions.check_filters({"customer": "Alder Foods", "type": "breach_notification",
                                       "timing": {"operator": "exactly", "value": 24, "unit": "hours"}}, customers)
    assert why is None and ok["customer"] == "Alder Foods Ltd.", why
    assert questions.check_filters({"customer": "Birch"}, customers)[1].startswith("“Birch” matches 2 customers")
    assert "no customer on file" in questions.check_filters({"customer": "Larkspur"}, customers)[1]
    assert questions.check_filters({"type": "pricing"}, customers)[1].startswith("type must be")
    assert questions.check_filters({"timing": {"operator": "within", "value": 24, "unit": "hours"}}, customers)[1]
    assert questions.check_filters({"expires": "2027"}, customers)[1] == "unknown filter(s): expires"
    assert questions.check_filters({"regions": {"match": "only", "regions": ["European Union"]}}, customers)[0]["regions"] == \
        {"match": "only", "regions": ["EU"]}

    # ---- 2. time and region comparisons --------------------------------------------------
    def ask(**f):
        clean, why = questions.check_filters(f, customers)
        assert why is None, why
        rows, not_comparable = questions.answer(clean)
        name = lambda r: (r["customer"].split()[0] + " " + r["customer"].split()[1], r["evidence"][0]["quote"][:30])
        return sorted(name(r) for r in rows), sorted(name(r) + (r["why"],) for r in not_comparable)
    rows, nc = ask(type="breach_notification", party="us", timing={"operator": "exactly", "value": 24, "unit": "hours"})
    assert rows == [("Alder Foods", "Larkspur shall notify Customer"), ("Birch Media", "Larkspur shall notify Customer")], rows
    assert [r[0] for r in nc] == ["Alder Foods", "Birch Media"], "business days and 'promptly' are reported, not dropped"
    assert "business days cannot be compared" in nc[0][2] and "no number is stated" in nc[1][2], nc
    rows, nc = ask(type="breach_notification", party="customer", timing={"operator": "exactly", "value": 24, "unit": "hours"})
    assert rows == [("Alder Foods", "Customer shall notify Larkspur")] and nc == [], "the customer's duty"
    rows, _ = ask(type="breach_notification", party="us", timing={"operator": "exactly", "value": 2, "unit": "days"})
    assert rows == [("Birch Logistics", "Larkspur shall notify Customer")], "48 hours is 2 days"
    rows, _ = ask(type="breach_notification", party="us", timing={"operator": "at_most", "value": 48, "unit": "hours"})
    assert len(rows) == 3
    rows, _ = ask(regions={"match": "only", "regions": ["EU"]})
    assert rows == [("Alder Foods", "Larkspur shall store Customer ")], "EU or UK is not EU-only"
    rows, _ = ask(regions={"match": "includes", "regions": ["EU"]})
    assert len(rows) == 2
    page = web.get("/api/register?type=breach_notification&party=us&t_op=exactly&t_value=24&t_unit=hours").json()
    assert page["counts"]["shown"] == 2 and len(page["not_comparable"]) == 2 and "Time: exactly 24 hours" in page["filters"]
    assert web.get("/api/register?t_op=exactly&t_value=24&t_unit=fortnights").status_code == 400

    # ---- 3. the model's filters must be backed by the question -------------------------------
    good = {"answerable": True, "reason": "breach notice, 24 hours", "filters": {
        "customer": None, "type": "breach_notification", "party": "us",
        "timing": {"operator": "exactly", "value": 24, "unit": "hours"}, "regions": None}}
    out = questions.interpret("Which customers did we promise 24-hour breach notice?", customers, FakeModel(good))
    assert out["filters"]["timing"]["value"] == 24 and "refused" not in out, out
    wrong_number = json.loads(json.dumps(good)); wrong_number["filters"]["timing"]["value"] = 72
    out = questions.interpret("Which customers did we promise 24-hour notice of a breach?", customers, FakeModel(wrong_number))
    assert "the number 72 is not written in the question" in out["refused"], out
    invented = {"answerable": True, "filters": {"customer": "Alder Foods", "type": "data_location"}}
    out = questions.interpret("Who has EU-only data location?", customers, FakeModel(invented))
    assert "customer “Alder Foods” is not written in the question" in out["refused"], out
    out = questions.interpret("Which customers are unhappy?", customers,
                              FakeModel({"answerable": False, "reason": "satisfaction is not recorded", "filters": {}}))
    assert out["refused"].startswith("this question cannot be answered") and "satisfaction" in out["refused"]
    out = questions.interpret("Tell me everything", customers, FakeModel({"answerable": True, "filters": {}}))
    assert out["refused"] == "no filter could be taken from this question"
    out = questions.interpret("Who has data in Mars?", customers,
                              FakeModel({"answerable": True, "filters": {"pricing": "x"}}))
    assert "unknown filter" in out["refused"]

    # ---- 4. incident deadlines --------------------------------------------------------------
    alder = next(c["id"] for c in customers if c["name"].startswith("Alder"))
    times = {"aware": "2026-03-28T12:00"}
    view = incidents.incident(alder, times, "Europe/London")
    assert len(view["entries"]) == 2, "the customer's own duty to tell us is not listed"
    assert all(e["missing"][0].startswith("not reviewed by a person") for e in view["entries"]), \
        "no deadline for an obligation nobody has reviewed"
    for e in view["entries"]:
        web.post(f"/api/obligations/{e['id']}/review", json={"action": "confirm", "reviewer": "Sam"})
    view = web.post("/api/incident", json={"customer_id": alder, "timezone": "Europe/London", "times": times}).json()
    hours24, business = view["entries"]
    assert hours24["deadline"] == "2026-03-29T13:00+01:00" and hours24["deadline_utc"] == "2026-03-29T12:00+00:00", \
        "24 elapsed hours across the clock change"
    assert business["missing"] == ["business days: no holiday calendar or working week has been given",
                                   "no time was entered for when we confirmed it (the clock starts at “confirming it”)"], business["missing"]
    assert "deadline" not in business
    assert web.post("/api/incident", json={"timezone": "Mars/Base", "times": times}).status_code == 400
    assert web.post("/api/incident", json={"timezone": "UTC", "times": {"aware": "yesterday"}}).status_code == 400

    view = incidents.incident(None, {"aware": "2026-06-01T09:00"}, "UTC")
    birch = [e for e in view["entries"] if e["customer"] == "Birch Media plc"]
    assert all("not reviewed" in e["missing"][0] for e in birch)
    promptly = next(e for e in birch if e["timing"]["wording"] == "promptly")
    assert "the contract gives no number of hours or days (it says “promptly”)" in promptly["missing"]
    logistics = next(e for e in view["entries"] if e["customer"] == "Birch Logistics Ltd")
    assert any("discovered or detected it" in m for m in logistics["missing"]), "discovery time was not entered"
    calendar_day = next(e for e in birch if e["timing"]["value"] == 1)
    web.post(f"/api/obligations/{calendar_day['id']}/review", json={"action": "confirm", "reviewer": "Sam"})
    again = next(e for e in incidents.incident(None, {"aware": "2026-06-01T09:00"}, "UTC")["entries"] if e["id"] == calendar_day["id"])
    assert again["deadline"] == "2026-06-02T09:00+00:00", "1 calendar day"

print("ok: filters checked in code; the model's filters must be in the question (wrong number, invented customer, "
      "unknown filter refused); 24 hours, 2 days = 48 hours, EU-only vs EU+UK; business days and 'promptly' reported "
      "as not comparable; deadlines only for reviewed hour/calendar-day terms with an entered trigger time, "
      "missing inputs named; elapsed time across a clock change")
