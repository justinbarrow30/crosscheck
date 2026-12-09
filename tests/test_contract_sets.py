"""Checks for contract sets and standard terms (Phase 3), with no model and no API key.

  - the checks on a document's role, signed status, effective date and "amends"
  - which document an amendment is linked to
  - which obligations an amendment may replace, and that code never decides it
  - a person's decisions: amendment links, document details, standard terms
  - "non-standard" stays unresolved until standard terms are approved

Uses the fictional Sorrel documents in eval/contract_sets and a temporary database.
Run: python -m tests.test_contract_sets
"""
import json
import pathlib
import tempfile

from fastapi.testclient import TestClient

from crosscheck import app
from crosscheck import contracts
from crosscheck import db
from crosscheck import obligations

ROOT = pathlib.Path(__file__).parent / "fixtures"
SCHEDULE = (ROOT / "eval/contract_sets/sorrel security schedule.txt").read_text(encoding="utf-8")
AMEND_1 = (ROOT / "eval/contract_sets/sorrel amendment 1.txt").read_text(encoding="utf-8")
DRAFT_2 = (ROOT / "eval/contract_sets/sorrel amendment 2 draft.txt").read_text(encoding="utf-8")

# ---- 1. checks on document details --------------------------------------------------
good = contracts.check_details({
    "role": "schedule", "role_quote": "SECURITY SCHEDULE TO MASTER SERVICES AGREEMENT",
    "signed_status": "executed", "signed_quote": "SIGNED for and on behalf of Larkspur Inference, Inc.: /s/ Dana Whitlow",
    "effective_date": "2025-03-01", "date_quote": "This Schedule is effective as of 1 March 2025.",
    "amends": None, "amends_quote": None}, SCHEDULE)
assert (good["role"], good["signed_status"], good["effective_date"], good["reasons"]) == \
       ("schedule", "executed", "2025-03-01", []), good
assert all(SCHEDULE[e["start"]:e["end"]] == e["quote"] for e in good["evidence"])

signing_date = contracts.check_details({
    "role": "schedule", "role_quote": "SECURITY SCHEDULE TO MASTER SERVICES AGREEMENT",
    "signed_status": "unknown", "signed_quote": None,
    "effective_date": "2025-02-28", "date_quote": "/s/ Dana Whitlow, General Counsel, 28 February 2025",
    "amends": None, "amends_quote": None}, SCHEDULE)
assert signing_date["effective_date"] is None and "signing date" in signing_date["reasons"][0], signing_date

wrong_date = contracts.check_details({"role": "other", "signed_status": "unknown", "effective_date": "2025-03-02",
                                      "date_quote": "This Schedule is effective as of 1 March 2025."}, SCHEDULE)
assert wrong_date["effective_date"] is None and "not written in the quote" in wrong_date["reasons"][0]

blank_signature = contracts.check_details({"role": "other", "signed_status": "executed",
                                           "signed_quote": "SIGNED for and on behalf of Sorrel Grocers Ltd: ____________________"},
                                          DRAFT_2)
assert blank_signature["signed_status"] == "unknown" and "signature" in blank_signature["reasons"][0]

draft = contracts.check_details({"role": "amendment", "role_quote": "AMENDMENT NO. 2 TO THE SECURITY SCHEDULE",
                                 "signed_status": "draft", "signed_quote": "DRAFT FOR DISCUSSION. NOT FOR SIGNATURE.",
                                 "effective_date": None, "amends": "the Security Schedule dated 1 March 2025",
                                 "amends_quote": "This Amendment amends the Security Schedule dated 1 March 2025."}, DRAFT_2)
assert (draft["role"], draft["signed_status"], draft["amends_wording"], draft["reasons"]) == \
       ("amendment", "draft", "the Security Schedule dated 1 March 2025", []), draft

made_up = contracts.check_details({"role": "agreement", "role_quote": "MASTER SERVICES AGREEMENT dated 1 May 2024",
                                   "signed_status": "draft", "signed_quote": "SIGNED for and on behalf of"}, SCHEDULE)
assert made_up["role"] == "unknown" and made_up["signed_status"] == "unknown" and len(made_up["reasons"]) == 2
assert contracts.check_details("not a record", SCHEDULE)["reasons"] == ["the reply was not a record"]

# ---- 2. which document an amendment amends ---------------------------------------------
two = [{"id": 1, "role": "agreement", "effective_date": "2024-05-01"},
       {"id": 2, "role": "schedule", "effective_date": "2025-03-01"}]
assert contracts.link_target("the Security Schedule dated 1 March 2025", two)[0] == 2
assert contracts.link_target("the Agreement", two)[0] == 1
assert contracts.link_target("the earlier terms", two)[0] is None, "two candidates and no clue: a person picks"
assert contracts.link_target("anything", [two[0]])[0] == 1
assert contracts.link_target("anything", [])[0] is None

# ---- 3. which obligations an amendment may replace ---------------------------------------
docs = {1: {"customer_id": 7, "role": "schedule", "signed_status": "executed", "effective_date": "2025-03-01"},
        2: {"customer_id": 7, "role": "amendment", "signed_status": "executed", "effective_date": "2026-02-01"},
        3: {"customer_id": 7, "role": "amendment", "signed_status": "draft", "effective_date": None},
        4: {"customer_id": 8, "role": "dpa", "signed_status": "executed", "effective_date": None},
        5: {"customer_id": 7, "role": "amendment", "signed_status": "unknown", "effective_date": None}}
ob = lambda i, d, t, p="us", r="unreviewed", c=None: {"id": i, "document_id": d, "customer_id": c or docs[d]["customer_id"],
                                                      "type": t, "responsible_party": p, "review_status": r}
obs = [ob(10, 1, "breach_notification"), ob(11, 1, "breach_notification", "customer"), ob(12, 1, "deletion"),
       ob(20, 2, "breach_notification"), ob(30, 3, "deletion"), ob(40, 4, "breach_notification"),
       ob(50, 5, "breach_notification")]
pairs = set(contracts.supersessions(docs, obs))
assert (20, 10) in pairs, "the amendment's breach notice may replace the schedule's"
assert (20, 11) not in pairs, "the customer's own duty is not replaced by a change to ours"
assert (30, 12) not in pairs, "a draft amendment replaces nothing"
assert (20, 40) not in pairs, "another customer's obligation is never linked"
assert (50, 10) in pairs, "an amendment whose signed status is unknown still raises the question"
assert (50, 20) not in pairs and (20, 50) not in pairs, "two amendments without dates are not ordered by guessing"
docs[5]["effective_date"] = "2026-09-01"
assert (50, 20) in set(contracts.supersessions(docs, obs)), "a later dated amendment may replace an earlier one"
obs[3]["review_status"] = "rejected"
assert (20, 10) not in set(contracts.supersessions(docs, obs)), "a rejected obligation takes no part"

# ---- 4. comparison with the standard terms ---------------------------------------------
terms = contracts.check_terms(json.loads((ROOT / "standard_terms.json").read_text(encoding="utf-8")))
t = lambda value, unit, calendar="unknown", operator="at_most", wording=None: {
    "value": value, "unit": unit, "calendar": calendar, "operator": operator, "wording": wording}
J = lambda type, timing=None, party="us", details=None, locations=(): contracts.judge(
    {"type": type, "responsible_party": party, "timing": timing, "details": details or {}, "locations": list(locations)}, terms)[0]
assert J("breach_notification", t(72, "hours")) == "no"
assert J("breach_notification", t(48, "hours")) == "yes"
assert J("breach_notification", t(3, "days", "calendar")) == "no", "3 calendar days is 72 hours"
assert J("breach_notification", t(3, "days")) == "unresolved", "days not stated as calendar days are not turned into hours"
assert J("breach_notification", t(3, "days", "business")) == "unresolved", "business days are never calendar days"
assert J("breach_notification", t(None, None, wording="without undue delay")) == "unresolved"
assert J("breach_notification", t(24, "hours"), party="customer") == "unresolved"
assert J("subprocessor_notice", t(30, "days", operator="at_least")) == "no"
assert J("subprocessor_notice", t(60, "days", operator="at_least")) == "yes"
assert J("subprocessor_notice", t(1, "months", operator="at_least")) == "unresolved", "a month is not 30 days"
assert J("deletion", t(30, "days")) == "no" and J("deletion", None) == "unresolved"
assert J("training_use", details={"allowed": False}) == "no" and J("training_use", details={"allowed": True}) == "yes"
assert J("data_location", locations=[{"region": "EU", "rule": "allowed"}]) == "yes"
assert J("retention", details={"retained": False, "service": "real-time inference API"}) == "no"
assert J("retention", details={"retained": False, "service": "batch API"}) == "yes"
assert J("audit_rights", details={"frequency": "once a year"}) == "unresolved"
for bad in ({**terms, "incident_notice_hours": 0}, {**terms, "training_allowed": "no"},
            {**terms, "residency_regions": "EU"}):
    try:
        contracts.check_terms(bad)
        raise SystemExit(f"bad standard terms were accepted: {bad}")
    except ValueError:
        pass

# ---- 5. the whole flow in a database ------------------------------------------------
P = lambda type, party, quote, ref, timing=None, locations=None: {
    "type": type, "responsible_party": party, "party_wording": "Larkspur" if party == "vendor" else "Customer",
    "action": f"{type} duty", "timing": timing, "locations": locations, "scope": None, "conditions": None,
    "exceptions": None, "details": {"recipient": None, "method": None} if type == "breach_notification" else {},
    "evidence": [{"role": "main", "ref": ref, "quote": quote}]}
T = lambda value, unit, operator="at_most", trigger=None: {"value": value, "unit": unit, "calendar": "unknown",
                                                           "operator": operator, "trigger": trigger, "wording": None}
SCHEDULE_OBS = [
    P("breach_notification", "vendor", "Larkspur shall notify Customer of any Security Incident affecting Customer Content within 72 hours of becoming aware of it.", "1", T(72, "hours", trigger="becoming aware of it")),
    P("data_location", "vendor", "Larkspur shall store and process Customer Content only in data centres located in the European Union.", "2", locations={"allowed": ["European Union"], "prohibited": []}),
    P("deletion", "vendor", "Larkspur shall delete all Customer Content within 30 days after termination of the Agreement.", "4", T(30, "days", trigger="termination of the Agreement")),
    P("breach_notification", "customer", "Customer shall notify Larkspur within 24 hours of becoming aware of any compromise of its account credentials.", "5", T(24, "hours", trigger="becoming aware")),
]
AMEND_OBS = [
    P("breach_notification", "vendor", "Larkspur shall notify Customer of any Security Incident affecting Customer Content within 48 hours of becoming aware of it.", "1", T(48, "hours", trigger="becoming aware of it")),
    P("data_location", "vendor", "Larkspur shall store and process Customer Content only in data centres located in the European Union or the United Kingdom.", "2", locations={"allowed": ["European Union", "United Kingdom"], "prohibited": []}),
]
DRAFT_OBS = [P("deletion", "vendor", "Larkspur shall delete all Customer Content within 14 days after termination of the Agreement.", "4", T(14, "days", trigger="termination of the Agreement"))]
DETAILS = {
    "schedule": {"role": "schedule", "role_quote": "SECURITY SCHEDULE TO MASTER SERVICES AGREEMENT", "signed_status": "executed",
                 "signed_quote": "/s/ Dana Whitlow", "effective_date": "2025-03-01",
                 "date_quote": "This Schedule is effective as of 1 March 2025.", "amends": None},
    "amend1": {"role": "amendment", "role_quote": "AMENDMENT NO. 1 TO THE SECURITY SCHEDULE", "signed_status": "executed",
               "signed_quote": "/s/ Priya Anand", "effective_date": "2026-02-01",
               "date_quote": "and is effective as of 1 February 2026.", "amends": "the Security Schedule dated 1 March 2025",
               "amends_quote": "This Amendment amends the Security Schedule dated 1 March 2025"},
    "draft2": {"role": "amendment", "role_quote": "AMENDMENT NO. 2 TO THE SECURITY SCHEDULE", "signed_status": "draft",
               "signed_quote": "DRAFT FOR DISCUSSION.", "effective_date": None, "amends": "the Security Schedule dated 1 March 2025",
               "amends_quote": "This Amendment amends the Security Schedule dated 1 March 2025."},
}


def store(doc, run_key, proposals):
    items = [obligations.check(obligations.validate(p)[0], doc["text"]) for p in proposals]
    assert all(i["check_status"] == "passed" for i in items), [i["check_reasons"] for i in items]
    sections = [{"section": 1, "start": 0, "end": len(doc["text"]), "cache_key": run_key, "raw": proposals}]
    db.save_obligations(doc["document_id"], run_key, sections, items, [], "test-model", "1", "1")


def find(doc, type, party="us"):
    with db.open_db() as con:
        return con.execute("select id from obligations where document_id = ? and type = ? and responsible_party = ?",
                           (doc["document_id"], type, party)).fetchone()[0]


with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
    db.WORK = pathlib.Path(folder)
    db.setup()
    web = TestClient(app.app)
    get = lambda url: web.get(url).json()
    post = lambda url, **body: web.post(url, json=body)

    docs = {}
    for key, name, text in (("schedule", "sorrel security schedule.txt", SCHEDULE),
                            ("amend1", "sorrel amendment 1.txt", AMEND_1), ("draft2", "sorrel amendment 2 draft.txt", DRAFT_2)):
        sha = (key * 64)[:64].encode().hex()[:64]
        docs[key] = {"name": name, "sha256": sha, "hash": sha[:16], "size": len(text), "data": text.encode(), "text": text,
                     "pages": [{"page": 1, "start": 0, "end": len(text), "readable": True}], "label": "contract",
                     "customer": "Sorrel Grocers Ltd", "slug": "sorrel-grocers", "status": "sorted"}
    import_id = db.new_import([("drop.zip", b"x")])
    db.record_files(import_id, list(docs.values()), [], "1")
    db.finish_import(import_id, "done", {})
    for key, doc in docs.items():
        db.record_sorting(doc)
        db.save_document_details(doc["document_id"], f"{key}-1", DETAILS[key], contracts.check_details(DETAILS[key], doc["text"]), "test-model")
    store(docs["schedule"], "s-1", SCHEDULE_OBS)
    store(docs["amend1"], "a-1", AMEND_OBS)
    store(docs["draft2"], "d-1", DRAFT_OBS)
    db.refresh()

    s_breach, s_loc, s_del = find(docs["schedule"], "breach_notification"), find(docs["schedule"], "data_location"), find(docs["schedule"], "deletion")
    s_cust = find(docs["schedule"], "breach_notification", "customer")
    a_breach, a_loc, d_del = find(docs["amend1"], "breach_notification"), find(docs["amend1"], "data_location"), find(docs["draft2"], "deletion")
    standing = lambda oid: get(f"/api/obligations/{oid}")["standing"]

    # The acceptance case: both obligations shown, the older one possibly superseded, an open item.
    register = get("/api/register")
    assert register["counts"]["shown"] == 7 and register["counts"]["possibly_superseded"] == 2, register["counts"]
    assert [standing(o) for o in (s_breach, s_loc, s_del, s_cust, a_breach, a_loc, d_del)] == \
           ["possibly_superseded", "possibly_superseded", "current", "current", "current", "current", "current"]
    queue = get("/api/review-queue")["items"]
    precedence = [q for q in queue if q["kind"] == "precedence"]
    assert sorted((q["pair"]["newer_id"], q["pair"]["older_id"]) for q in precedence) == sorted([(a_breach, s_breach), (a_loc, s_loc)])
    assert sum(q["kind"] == "amendment_check" for q in queue) == 1, "one reminder for the signed amendment, none for the draft"
    assert get(f"/api/register?signed=draft")["counts"]["shown"] == 1, "the draft's obligation is labelled draft"
    sets = get("/api/contract-sets")["sets"]
    assert [d["name"] for d in sets[0]["documents"]] == ["sorrel security schedule.txt", "sorrel amendment 1.txt",
                                                        "sorrel amendment 2 draft.txt"], "documents in date order"
    assert sets[0]["documents"][1]["amends_name"] == "sorrel security schedule.txt"
    assert sets[0]["undecided_links"] == 2

    # Non-standard: unresolved until standard terms are approved.
    assert {r["nonstandard"] for r in register["rows"]} == {"unresolved"}
    assert post("/api/baselines/1/approve", reviewer="").status_code == 400
    assert post("/api/baselines/1/approve", reviewer="Sam", note="Checked against the template").status_code == 200
    judged = {r["id"]: (r["nonstandard"], r["baseline_version"]) for r in get("/api/register")["rows"]}
    assert judged == {s_breach: ("no", "1"), s_loc: ("yes", "1"), s_del: ("no", "1"), s_cust: ("unresolved", "1"),
                      a_breach: ("yes", "1"), a_loc: ("yes", "1"), d_del: ("yes", "1")}, judged
    assert post("/api/baselines/1/approve", reviewer="Sam").status_code == 400, "approved twice"
    assert post("/api/baselines", reviewer="Sam", terms={**terms, "incident_notice_hours": -4}).status_code == 400
    v2 = post("/api/baselines", reviewer="Sam", terms={**terms, "incident_notice_hours": 48}).json()["version"]
    assert get(f"/api/obligations/{a_breach}")["nonstandard"] == "yes", "an unapproved version changes nothing"
    post(f"/api/baselines/{v2}/approve", reviewer="Sam")
    assert (get(f"/api/obligations/{a_breach}")["nonstandard"], get(f"/api/obligations/{a_breach}")["baseline_version"]) == ("no", "2")
    assert get(f"/api/obligations/{s_breach}")["nonstandard"] == "yes"

    # Confirming the older obligation does not answer the amendment question.
    assert post(f"/api/obligations/{s_breach}/review", action="confirm", reviewer="Sam").status_code == 200
    assert standing(s_breach) == "possibly_superseded"
    assert any(q["kind"] == "precedence" and q["obligation_id"] == s_breach for q in get("/api/review-queue")["items"])
    # A precedence item cannot be dismissed like a hint; it needs a decision.
    item = next(q for q in get("/api/review-queue")["items"] if q["kind"] == "precedence" and q["obligation_id"] == s_breach)
    assert post(f"/api/review-items/{item['id']}", outcome="dismissed", reviewer="Sam", note="x").status_code == 400

    # A person decides: the amendment replaces the schedule's breach notice.
    pair = item["supersession_id"]
    assert post(f"/api/supersessions/{pair}", decision="replaces", reviewer="Sam").status_code == 400, "needs a reason"
    assert post(f"/api/supersessions/{pair}", decision="wins", reviewer="Sam", note="x").status_code == 400
    assert post(f"/api/supersessions/{pair}", decision="replaces", reviewer="Sam", note="Amendment 1 clause A").status_code == 200
    assert standing(s_breach) == "superseded"
    history = get(f"/api/obligations/{s_breach}")["history"]
    assert [h["action"] for h in history][-2:] == ["amendment link decided", "standing changed"] and history[-1]["actor"] == "Sam"
    assert not any(q["supersession_id"] == pair for q in get("/api/review-queue")["items"])
    # Both apply: the data location question.
    loc_pair = next(q["supersession_id"] for q in get("/api/review-queue")["items"] if q["kind"] == "precedence")
    post(f"/api/supersessions/{loc_pair}", decision="both_apply", reviewer="Sam", note="Clause B adds the UK; check with legal")
    assert standing(s_loc) == "current"
    db.refresh()
    assert standing(s_breach) == "superseded" and standing(s_loc) == "current", "running the links again keeps decisions"

    # Rejecting the amendment's obligation retires its link and restores the older one.
    post(f"/api/obligations/{a_breach}/review", action="reject", reviewer="Sam", note="Test: misread clause")
    assert standing(s_breach) == "current"
    with db.open_db() as con:
        assert con.execute("select status from supersessions where id = ?", (pair,)).fetchone()[0] == "void"
    post(f"/api/obligations/{a_breach}/review", action="confirm", reviewer="Sam", note="Test: undo the rejection")
    reopened = next(q for q in get("/api/review-queue")["items"] if q["supersession_id"] == pair)
    assert json.loads(reopened["detail"])["earlier_decision"] == "replaces", "a re-opened link says what was decided before"
    assert standing(s_breach) == "possibly_superseded"

    # A person corrects document details: the amendment is really a draft. Its links are retired.
    doc_id = docs["amend1"]["document_id"]
    assert post(f"/api/documents/{doc_id}/review", action="correct", reviewer="Sam",
                changes={"effective_date": "1 Feb 2026"}).status_code == 400
    assert post(f"/api/documents/{doc_id}/review", action="correct", reviewer="Sam",
                changes={"amends_document_id": docs["amend1"]["document_id"]}).status_code == 400, "cannot amend itself"
    done = post(f"/api/documents/{doc_id}/review", action="correct", reviewer="Sam", note="Unsigned copy",
                changes={"signed_status": "draft"})
    assert done.status_code == 200 and done.json()["details_status"] == "corrected", done.text
    assert standing(s_breach) == "current" and standing(s_loc) == "current"
    # A newer reading of the document does not overwrite the person's correction.
    db.save_document_details(doc_id, "amend1-2", DETAILS["amend1"], contracts.check_details(DETAILS["amend1"], AMEND_1), "test-model")
    assert get(f"/api/documents/{doc_id}")["signed_status"] == "draft"
    assert any(q["kind"] == "reextraction_differs" and q["document_id"] == doc_id for q in get("/api/review-queue")["items"])
    post(f"/api/documents/{doc_id}/review", action="correct", reviewer="Sam", note="Signed copy found",
         changes={"signed_status": "executed"})
    assert standing(s_breach) == "possibly_superseded"

    # Re-reading the amendment replaces its unreviewed obligation; the old link is retired, a new one opens.
    store(docs["amend1"], "a-2", [{**AMEND_OBS[1], "action": "newer wording"}])
    db.refresh()
    with db.open_db() as con:
        assert con.execute("select count(*) from supersessions where older_id = ? and status = 'open'", (s_loc,)).fetchone()[0] == 1
        assert con.execute("select count(*) from obligations where document_id = ?", (doc_id,)).fetchone()[0] == 2, \
            "the confirmed breach notice is kept; only the unreviewed one was replaced"

    # A correction is judged again with its new values.
    post(f"/api/obligations/{s_del}/review", action="correct", reviewer="Sam", note="Signed copy says 45",
         changes={"timing": {"value": 45, "unit": "days", "calendar": "unknown", "operator": "at_most",
                             "trigger_text": "termination of the Agreement", "wording": ""}})
    assert get(f"/api/obligations/{s_del}")["nonstandard"] == "yes"
    cov = get("/api/coverage")
    assert any("replaced by an amendment" in g for g in cov["gaps"]), cov["gaps"]

print("ok: document details checked against quotes (signing date, blank signature, made-up quote caught); amendment "
      "links; draft replaces nothing; customer's own duty kept apart; precedence decided only by a person and kept; "
      "non-standard unresolved until standard terms approved, then judged with the version")
