"""The sample documents contain planted problems. The engine must find all of
them and nothing else. Run: python -m tests.test_crosscheck"""
import json
import pathlib

from crosscheck import evidence

FIX = pathlib.Path(__file__).parent / "fixtures"

EXPECTED = {
    ("quillpad", "retention", "high"),
    ("harbor", "incident_notice", "high"),
    ("harbor", "training", "high"),
    ("meridian", "residency", "high"),
    ("tessellate", "subprocessor_notice", "medium"),
    ("fennel", "termination_deletion", "medium"),
    ("tessellate", "incident_notice", "unclear"),
    ("meridian", "incident_notice", "info"),
}

std = json.loads((FIX / "standard_terms.json").read_text(encoding="utf-8"))
ext = json.loads((FIX / "commitments.json").read_text(encoding="utf-8"))
assert evidence.verify(ext, FIX / "customers") == [], "a quote is missing from its source"
findings, incidents, checks = evidence.compare(std, ext)
found = {(f["slug"], f["type"], f["sev"]) for f in findings}
assert found == EXPECTED, f"missed: {EXPECTED - found}  extra: {found - EXPECTED}"
assert not any(f["slug"] == "okapi" for f in findings), "clean customer was flagged"

# A tampered quote must be caught.
ext[0]["contract"][0]["quote"] = "Larkspur shall never retain anything."
assert evidence.verify(ext, FIX / "customers"), "verification missed an invented quote"
print("ok:", len(EXPECTED), "expected findings, no extras, invented quote caught")
