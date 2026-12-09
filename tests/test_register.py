"""Checks for the register screen's server side: filters, one record, a person's
review (confirm, correct, reject), history, the review queue and coverage.
Goes through the app's real web endpoints with a temporary database.
No model and no API key.

Run: python -m tests.test_register
"""
import json
import pathlib
import tempfile

from fastapi.testclient import TestClient

from crosscheck import app
from crosscheck import db
from crosscheck import obligations

TEXT_A = """SECURITY ADDENDUM. Between Larkspur Inference, Inc. ("Larkspur") and Alder Foods Ltd. ("Customer")

6.1 Larkspur shall notify Customer of any Security Incident within 24 hours of becoming aware of it.

6.5 Customer shall notify Larkspur within 3 business days of any compromise of its credentials.
"""
TEXT_B = """SECURITY ADDENDUM. Between Larkspur Inference, Inc. ("Larkspur") and Birch Media plc ("Customer")

5.1 Larkspur shall process and store Customer Content only in data centres located in the European Union.
"""


def proposal(type, party, wording, quote, ref, timing=None, locations=None, details=None):
    return {"type": type, "responsible_party": party, "party_wording": wording, "action": f"{type} duty",
            "timing": timing, "locations": locations, "scope": None, "conditions": None, "exceptions": None,
            "details": details if details is not None else ({"recipient": None, "method": None} if type == "breach_notification" else {}),
            "evidence": [{"role": "main", "ref": ref, "quote": quote}]}


OURS = proposal("breach_notification", "vendor", "Larkspur",
                "Larkspur shall notify Customer of any Security Incident within 24 hours of becoming aware of it.", "6.1",
                {"value": 24, "unit": "hours", "calendar": "unknown", "operator": "at_most",
                 "trigger": "becoming aware of it", "wording": None})
THEIRS = proposal("breach_notification", "customer", "Customer",
                  "Customer shall notify Larkspur within 3 business days of any compromise of its credentials.", "6.5",
                  {"value": 3, "unit": "days", "calendar": "business", "operator": "at_most", "trigger": None, "wording": None})
EU = proposal("data_location", "vendor", "Larkspur",
              "Larkspur shall process and store Customer Content only in data centres located in the European Union.", "5.1",
              locations={"allowed": ["European Union"], "prohibited": []})


def store(doc, run_key, proposals):
    items = [obligations.check(obligations.validate(p)[0], doc["text"]) for p in proposals]
    sections = [{"section": 1, "start": 0, "end": len(doc["text"]), "cache_key": run_key, "raw": proposals}]
    db.save_obligations(doc["document_id"], run_key, sections, items, [], "test-model", "1", "1")


with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
    db.WORK = pathlib.Path(folder)
    db.WORK.mkdir(exist_ok=True)
    (db.WORK / "reviews.json").write_text(json.dumps({"abcdef123456": {"status": "confirmed", "at": "2026-12-07T10:00:00"}}))
    db.setup()
    assert db.finding_reviews() == {"abcdef123456": "confirmed"}, "verdicts saved before Phase 2 were not moved"
    assert not (db.WORK / "reviews.json").exists()

    docs = []
    for name, text, customer in [("alder.txt", TEXT_A, "Alder Foods Ltd."), ("birch.txt", TEXT_B, "Birch Media plc")]:
        sha = (name * 64)[:64].replace(".", "0")
        docs.append({"name": name, "sha256": sha, "hash": sha[:16], "size": len(text), "data": text.encode(), "text": text,
                     "pages": [{"page": 1, "start": 0, "end": len(text), "readable": True}],
                     "label": "contract", "customer": customer, "slug": customer.split()[0].lower(), "status": "sorted"})
    import_id = db.new_import([("drop.zip", b"x")])
    db.record_files(import_id, docs, [{"name": "drop.zip > logo.png", "kind": "unsupported",
                                       "reason": "file type .png is not supported"}], "1")
    db.finish_import(import_id, "done", {})
    for doc in docs:
        db.record_sorting(doc)
    store(docs[0], "a-1", [OURS, THEIRS])
    store(docs[1], "b-1", [EU])

    web = TestClient(app.app)
    get = lambda url: web.get(url).json()
    review = lambda oid, **body: web.post(f"/api/obligations/{oid}/review", json=body)

    # --- filters ------------------------------------------------------------------
    everything = get("/api/register")
    assert everything["counts"]["shown"] == 3 and everything["counts"]["unreviewed"] == 3
    ids = {(r["customer"], r["responsible_party"], r["type"]): r["id"] for r in everything["rows"]}
    ours, theirs, eu = (ids[("Alder Foods Ltd.", "us", "breach_notification")],
                        ids[("Alder Foods Ltd.", "customer", "breach_notification")],
                        ids[("Birch Media plc", "us", "data_location")])
    alder = get("/api/register/options")["customers"][0]["id"]
    assert [r["id"] for r in get(f"/api/register?customer={alder}")["rows"]] == [ours, theirs]
    assert [r["id"] for r in get("/api/register?type=data_location")["rows"]] == [eu]
    assert [r["id"] for r in get("/api/register?party=customer")["rows"]] == [theirs]
    assert [r["id"] for r in get("/api/register?q=European")["rows"]] == [eu], "search must reach the evidence quotes"
    assert get("/api/register?q=nothing-like-this")["rows"] == []
    assert get("/api/register?nonstandard=unresolved")["counts"]["shown"] == 3, "no baseline yet: all unresolved"
    eu_row = next(r for r in everything["rows"] if r["id"] == eu)
    assert eu_row["locations"] == [{"region": "EU", "rule": "allowed"}]

    # --- one record ---------------------------------------------------------------
    one = get(f"/api/obligations/{ours}")
    assert one["evidence"][0]["quote"] == OURS["evidence"][0]["quote"]
    assert TEXT_A[one["evidence"][0]["start_pos"]:one["evidence"][0]["end_pos"]] == one["evidence"][0]["quote"]
    assert [h["action"] for h in one["history"]] == ["proposed", "checked"]
    assert web.get("/api/obligations/9999").status_code == 404

    # --- review: what is refused ---------------------------------------------------
    assert review(ours, action="confirm", reviewer="").status_code == 400, "a review needs a name"
    assert review(eu, action="reject", reviewer="Sam").status_code == 400, "a rejection needs a reason"
    assert review(ours, action="correct", reviewer="Sam", changes={"timing": {"value": 48, "unit": "fortnights"}}).status_code == 400
    assert review(ours, action="correct", reviewer="Sam", changes={"responsible_party": "vendor"}).status_code == 400
    assert review(eu, action="correct", reviewer="Sam", changes={"timing": {"value": 1, "unit": "days"}}).status_code == 400, \
        "data location has no timing"
    assert review(ours, action="approve", reviewer="Sam").status_code == 400
    assert get("/api/register")["counts"]["unreviewed"] == 3, "a refused review must change nothing"

    # --- review: confirm one, correct one, reject one ----------------------------------
    corrected = review(ours, action="correct", reviewer="Sam", note="Clause 6.1 says 48 in the signed copy.",
                       changes={"timing": {"value": "48", "unit": "hours", "calendar": "unknown", "operator": "at_most",
                                           "trigger_text": "becoming aware of it", "wording": ""}})
    assert corrected.status_code == 200, corrected.text
    corrected = corrected.json()
    assert corrected["review_status"] == "corrected" and corrected["timing"]["value"] == 48
    assert corrected["proposal"]["timing"]["value"] == 24, "the model's proposal must stay as it was"
    change = corrected["history"][-1]
    assert change["actor"] == "Sam" and change["action"] == "corrected"
    assert change["detail"]["changes"] == {"timing": [
        {"value": 24, "unit": "hours", "calendar": "unknown", "operator": "at_most", "trigger_text": "becoming aware of it", "wording": None},
        {"value": 48, "unit": "hours", "calendar": "unknown", "operator": "at_most", "trigger_text": "becoming aware of it", "wording": None}]}
    assert review(ours, action="correct", reviewer="Sam", changes={"action": corrected["action"]}).status_code == 400, \
        "a correction that changes nothing is refused"
    assert review(theirs, action="confirm", reviewer="Sam").json()["review_status"] == "confirmed"
    assert review(eu, action="reject", reviewer="Sam", note="Test rejection").json()["review_status"] == "rejected"

    counts = get("/api/register")["counts"]
    assert (counts["shown"], counts["confirmed"], counts["corrected"], counts["unreviewed"]) == (2, 1, 1, 0), counts
    assert get("/api/register?review=rejected")["rows"][0]["id"] == eu
    assert get("/api/register?review=all")["counts"]["shown"] == 3
    histories = {oid: [h["action"] for h in get(f"/api/obligations/{oid}")["history"]] for oid in (ours, theirs, eu)}
    assert histories == {ours: ["proposed", "checked", "corrected"], theirs: ["proposed", "checked", "confirmed"],
                         eu: ["proposed", "checked", "rejected"]}, histories

    # --- a newer reading must not overwrite what a person decided ------------------
    store(docs[0], "a-2", [{**OURS, "action": "a newer wording"}, THEIRS])
    store(docs[1], "b-2", [EU])
    after = get(f"/api/obligations/{ours}")
    assert after["timing"]["value"] == 48 and after["review_status"] == "corrected", "a correction was overwritten"
    assert get(f"/api/obligations/{theirs}")["review_status"] == "confirmed"
    assert get(f"/api/obligations/{eu}")["review_status"] == "rejected"
    assert get("/api/register?review=all")["counts"]["shown"] == 3, "re-reading must not add duplicates"
    queue = get("/api/review-queue")["items"]
    assert [(q["kind"], q["obligation_id"]) for q in queue] == [("reextraction_differs", ours)], queue
    # Deciding on the obligation again resolves the item, and says who did it.
    review(ours, action="confirm", reviewer="Sam", note="Seen the newer reading; 48 stands.")
    assert get("/api/review-queue")["items"] == []
    with db.open_db() as con:
        row = con.execute("select status, resolved_by from review_items").fetchone()
        assert tuple(row) == ("resolved", "Sam")

    # --- a queue item that is not about one obligation ------------------------------
    with db.open_db() as con:
        con.execute("insert into review_items (kind, document_id, problem, created_at) values "
                    "('possible_miss', ?, 'keyword hint', '2026-12-08')", (docs[1]["document_id"],))
    item_id = get("/api/review-queue")["items"][0]["id"]
    assert web.post(f"/api/review-items/{item_id}", json={"outcome": "dismissed", "reviewer": "Sam"}).status_code == 400
    assert web.post(f"/api/review-items/{item_id}", json={"outcome": "dismissed", "reviewer": "Sam",
                                                          "note": "No such duty in the text."}).status_code == 200
    assert get("/api/review-queue")["items"] == []
    assert web.post(f"/api/review-items/{item_id}", json={"outcome": "dismissed", "reviewer": "Sam",
                                                          "note": "again"}).status_code == 404

    # --- coverage --------------------------------------------------------------------
    cov = get("/api/coverage")
    assert cov["files_by_outcome"] == {"stored": 2, "unsupported": 1}
    assert cov["contract_documents"] == cov["contract_documents_read"] == 2
    # Phase 3 added two honest gaps here: these test documents were never read for
    # their role, signed status and dates, so that is reported too.
    assert [g.split(" ", 2)[:2] for g in cov["gaps"]] == [["1", "received"], ["2", "contract"], ["2", "contract"]], cov["gaps"]
    assert "could not be read" in cov["gaps"][0] and "role, signed status" in cov["gaps"][1]         and "whether they were signed" in cov["gaps"][2], cov["gaps"]
    # The same unreadable file sent again is one gap, not two.
    again = db.new_import([("drop.zip", b"x")])
    db.record_files(again, [], [{"name": "drop.zip > logo.png", "kind": "unsupported",
                                 "reason": "file type .png is not supported"}], "1")
    db.finish_import(again, "done", {})
    cov = get("/api/coverage")
    assert [(f["name"], f["times_received"]) for f in cov["not_read_files"]] == [("drop.zip > logo.png", 2)]
    assert cov["gaps"][0].startswith("1 received file"), cov["gaps"]

    # --- the comparison view's verdicts are now in the database ------------------------
    assert web.post("/api/review", json={"id": "0123456789ab", "status": "wrong"}).json() == {"status": "wrong"}
    assert db.finding_reviews()["0123456789ab"] == "wrong"

print("ok: filters, record, confirm / correct / reject with history, refusals, re-reading keeps reviewed",
      "records, review queue, coverage gaps")
