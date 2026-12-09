"""The sample documents contain planted problems. The engine must find all of
them and nothing else. Run: python3 test_crosscheck.py"""
import crosscheck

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

std, ext = crosscheck.load()
assert crosscheck.verify(ext) == [], "a quote is missing from its source"
findings, incidents, checks = crosscheck.compare(std, ext)
found = {(f["slug"], f["type"], f["sev"]) for f in findings}
assert found == EXPECTED, f"missed: {EXPECTED - found}  extra: {found - EXPECTED}"
assert not any(f["slug"] == "okapi" for f in findings), "clean customer was flagged"

# A tampered quote must be caught.
ext[0]["contract"][0]["quote"] = "Larkspur shall never retain anything."
assert crosscheck.verify(ext), "verification missed an invented quote"
print("ok:", len(EXPECTED), "expected findings, no extras, invented quote caught")
