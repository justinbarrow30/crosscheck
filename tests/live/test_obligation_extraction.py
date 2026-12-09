"""Extraction quality: the real model reads fictional contracts, and the result
is compared with eval/obligations/expected.json.

That expected list was written by hand from reading the documents, before the
extraction code was run. This test reports, per field, how many values the
pipeline got right, plus anything missed, anything extra, and any "forbidden"
wrong answer the documents were designed to tempt.

Needs ANTHROPIC_API_KEY. Run: python -m tests.live.test_obligation_extraction
"""
import json
import pathlib

import anthropic

from crosscheck import obligations

ROOT = pathlib.Path(__file__).parent.parent / "fixtures"
expected_file = json.loads((ROOT / "eval/obligations/expected.json").read_text(encoding="utf-8"))
client, stats = anthropic.Anthropic(), {}
tally, problems = {}, []          # field -> [right, total]


def score(field, ok, where, detail):
    right_total = tally.setdefault(field, [0, 0])
    right_total[0] += bool(ok)
    right_total[1] += 1
    if not ok:
        problems.append(f"WRONG  {where}: {field}: {detail}")


def main_quotes(item):
    return " ".join(e["quote"] for e in item["evidence"] if e["role"] == "main")


def contains(text, part):
    return part.lower() in (text or "").lower()


for path, spec in expected_file["documents"].items():
    text = (ROOT / path).read_text(encoding="utf-8")
    run_key, sections, items, queue = obligations.read(text, "contract", client, stats)
    name, matched = pathlib.Path(path).parent.name + "/" + pathlib.Path(path).name, set()

    for want in spec["expected"]:
        where = f"{name} [{want['type']}: “{want['anchor'][:40]}”]"
        got = next((it for n, it in enumerate(items) if n not in matched and it["type"] == want["type"]
                    and contains(main_quotes(it), want["anchor"])), None)
        score("found", got is not None, where, "MISSED: no such obligation was extracted")
        if got is None:
            continue
        matched.add(items.index(got))
        timing = got["timing"] or {}
        score("responsible party", got["responsible_party"] == want["responsible_party"], where,
              f"expected {want['responsible_party']}, got {got['responsible_party']}")
        for key, value in want.get("timing", {}).items():
            score(f"timing {key}", timing.get(key) == value, where, f"expected {value!r}, got {timing.get(key)!r}")
        if "wording" in want:
            score("timing wording", contains(timing.get("wording"), want["wording"]), where,
                  f"expected “{want['wording']}”, got {timing.get('wording')!r}")
        if "trigger_contains" in want:
            score("trigger", contains(timing.get("trigger"), want["trigger_contains"]), where,
                  f"expected to contain “{want['trigger_contains']}”, got {timing.get('trigger')!r}")
        for key, value in want.get("details", {}).items():
            score(f"details {key}", got["details"].get(key) == value, where, f"expected {value!r}, got {got['details'].get(key)!r}")
        for key, value in want.get("details_contain", {}).items():
            score(f"details {key}", contains(got["details"].get(key), value), where,
                  f"expected to contain “{value}”, got {got['details'].get(key)!r}")
        if "locations_allowed" in want:
            regions = sorted((got["locations"] or {}).get("allowed", []))
            score("regions allowed", regions == want["locations_allowed"], where, f"expected {want['locations_allowed']}, got {regions}")
        if "has_exception" in want:
            score("exception recorded", bool(got["exceptions"] or got["conditions"]) == want["has_exception"], where,
                  f"expected an exception or condition, got exceptions={got['exceptions']!r} conditions={got['conditions']!r}")
        if "exception_evidence_contains" in want:
            quotes = " ".join(e["quote"] for e in got["evidence"] if e["role"] == "exception")
            score("exception clause attached as evidence", contains(quotes, want["exception_evidence_contains"]), where,
                  f"no exception evidence containing “{want['exception_evidence_contains']}”")
        score("mechanical checks passed", got["check_status"] == "passed", where, "; ".join(got["check_reasons"]))

    for n, it in enumerate(items):
        if n in matched:
            continue
        if any(o["type"] == it["type"] and contains(main_quotes(it), o["anchor"]) for o in spec["optional"]):
            continue
        problems.append(f"EXTRA  {name}: {it['type']} ({it['responsible_party']}) from “{main_quotes(it)[:90]}”")
    for bad in spec["forbidden"]:
        for it in items:
            hit = it["type"] == bad["type"] and it["check_status"] == "passed"
            hit = hit and ("responsible_party" not in bad or it["responsible_party"] == bad["responsible_party"])
            hit = hit and ("timing_value" not in bad or (it["timing"] or {}).get("value") == bad["timing_value"])
            hit = hit and all(it["details"].get(k) == v for k, v in bad.get("details", {}).items())
            if hit:
                problems.append(f"FORBIDDEN  {name}: {bad['why']}")
    for q in queue:
        print(f"  review queue  {name}: [{q['kind']}] {q['problem']}")

print("\nPer field (right / total):")
for field, (right, total) in tally.items():
    print(f"  {field:40} {right:3} / {total}")
print("\nProblems:" if problems else "\nNo problems.")
for p in problems:
    print("  " + p)
print("\nmodel calls:", stats.get("calls", 0), "| reused:", stats.get("reused", 0))
raise SystemExit(1 if problems else 0)
