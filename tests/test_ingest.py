"""Checks for the file-reading step (no model, no API key needed).
Run: python make_sample.py   then   python test_ingest.py"""
import pathlib

from crosscheck import evidence
from crosscheck import ingest

ROOT = pathlib.Path(__file__).parent / "fixtures"
zip_bytes = (ROOT / "sample_drop.zip").read_bytes()
docs, skipped = ingest.collect([("sample_drop.zip", zip_bytes), ("broken.zip", b"not a zip")])
reasons = {s["name"].split("/")[-1]: s["reason"] for s in skipped}

assert len(docs) == 14, f"expected 14 readable documents, got {len(docs)}"
assert reasons["copy of SQ response 1.txt"].startswith("duplicate of"), "duplicate not caught"
assert "not supported" in reasons["logo.png"], "unsupported type not reported"
assert "no readable text" in reasons["notes.txt"], "empty file not reported"
assert reasons["broken.zip"] == "zip file is damaged", "bad zip not reported"

# Text that went through pdf and docx must still contain the original sentences,
# otherwise quote verification would reject everything from those files.
by_name = {d["name"].split("/")[-1]: d["text"] for d in docs}
for name, customer, side in [("MSA-security-exhibit-0412.pdf", "meridian", "contract"),
                             ("harbor_final_v3.docx", "harbor", "contract")]:
    original = (ROOT / "customers" / customer / f"{side}.txt").read_text(encoding="utf-8")
    for sentence in [line for line in original.splitlines() if line.strip()]:
        assert evidence.quote_in(sentence, by_name[name]), f"{name}: lost text: {sentence[:50]}"

assert ingest.slug("Quillpad Software Ltd.") == ingest.slug("Quillpad Software") == "quillpad-software"

# compare() must cope with a missing answer instead of crashing.
st = lambda typ, **kw: {"type": typ, "ref": "1", "quote": "x", **kw}
cust = {"slug": "x", "customer": "X", "questionnaire": [st("training", allowed=False)],
        "contract": [st("incident_notice", hours=72, vague=None), st("training", allowed=False),
                     st("termination_deletion", days=None)]}
findings, _, checks = evidence.compare({"incident_notice_hours": 72}, [cust])
assert {(f["type"], f["sev"]) for f in findings} == {("incident_notice", "unclear"),
                                                    ("termination_deletion", "unclear")}
# The checks on the model's work must catch a wrong number, a made-up quote and a missed topic.
text = "6.1 We notify customers within 72 hours.\n7.3 A new Subprocessor needs 30 days' notice."
good = st("incident_notice", hours=72, vague=None, quote="We notify customers within  72 hours.")
start, end = evidence.locate(good["quote"], text)
assert text[start:end] == "We notify customers within 72 hours.", "quote not located in source"
assert evidence.locate("We notify customers within 24 hours.", text) is None, "made-up quote accepted"
def refused(statement, before=""):
    try:
        evidence.confirm(statement, before)
    except ValueError:
        return True
    return False

question = "Q21. How quickly do you notify customers of a security incident? A21. "
assert refused(good), "quote that never mentions the topic was accepted"
assert evidence.confirm(good, question) == "number", "topic named in the question should count"
assert refused({**good, "hours": 24}, question), "a number that is not in the quote was accepted"
# Right number, wrong unit or wrong topic: these must not pass.
assert refused(st("incident_notice", hours=72, vague=None,
                  quote="Security incident logs are retained for 72 days.")), "72 days accepted as 72 hours"
assert refused(st("termination_deletion", days=3,
                  quote="Data is deleted within 3 business days of termination.")), "business days accepted as days"
assert refused(st("subprocessor_notice", days=30,
                  quote="A new Subprocessor is listed within 130 days.")), "130 accepted as 30"
assert evidence.confirm(st("subprocessor_notice", days=30,
                             quote="at least thirty (30) days' notice of a new Subprocessor")) == "number"
# Yes/no readings: code can only catch the obvious miss, and labels the rest "model".
no_training = st("training", allowed=False, quote="Customer data is never used to train models.")
assert evidence.confirm(no_training) == "model"
assert refused({**no_training, "quote": "Customer data is used to train models."}), "a 'no' without a negative word"

# Two contract-side documents that disagree must be reported, not silently resolved.
clash = {"slug": "y", "customer": "Y",
         "contract": [st("incident_notice", hours=72, vague=None), st("incident_notice", hours=24, vague=None)],
         "questionnaire": [st("incident_notice", hours=72, vague=None)]}
found, _, _ = evidence.compare({"incident_notice_hours": 72}, [clash])
assert [(f["sev"], f["rule"]) for f in found] == [("unclear", "contract documents disagree")]
assert evidence.missed_topics(text, [good]) == ["subprocessor_notice"], "missed topic not flagged"

print("ok:", len(docs), "documents read,", len(skipped), "skipped with reasons, gaps and wrong numbers caught")
