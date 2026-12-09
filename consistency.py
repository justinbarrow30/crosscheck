"""Consistency checking inside questionnaire drafting (Phase 6).

Before answers go back to a customer, compare them with what that customer's
own contract promises. The comparison rules are the existing ones in
crosscheck.compare (unchanged, tested by test_crosscheck.py); this module only
gathers their inputs and attaches the results to questions.

  1. checked_statements()  the model reads a document into flat statements
     (incident notice hours, retention, training, data location, subprocessor
     notice days, deletion days); code keeps a statement only if its quote is
     in the document word for word and its number and unit are in the quote.
     Contract documents and earlier answers were already read at import, so
     their saved readings are reused (no new model call).
  2. check_questionnaire() compares the customer's contract with
       a) the current answers in this questionnaire (approved, else drafted), and
       b) the answers we gave this customer before,
     using crosscheck.compare. A high or medium finding is a conflict; a finding
     the rules cannot settle ("no number", two contract documents that differ,
     different scopes) is listed as NOT COMPARABLE, never as consistent.
  3. A finding is attached to a question when it is about that question's answer
     (by position) or, for earlier answers, when the question names the topic.

No customer chosen: nothing to compare, and the check says so.
"""
import hashlib
import json
import re

import crosscheck
import db
import extract

PROMPT_SIDE = {"contract": "contract", "dpa": "data processing agreement", "questionnaire": "security questionnaire"}
CONFLICT = ("high", "medium")


def checked_statements(text, label, name, short_hash, client, stats, pdf=False):
    """Read one document into statements (saved replies are reused) and check them."""
    return check_statements(extract.extract_text(text, PROMPT_SIDE[label], client, stats), text, name, short_hash, pdf)


def check_statements(statements, text, name, short_hash, pdf=False):
    """Keep a statement only if code can find its quote word for word and
    confirm its number and unit. Returns (kept, problems); problems are
    [{ref, quote, problem}]."""
    kept, problems = [], []
    for st in statements:
        problem = {"ref": st.get("ref"), "quote": str(st.get("quote") or "")}
        if "invalid" in st:
            problems.append({**problem, "problem": f"left out: reply did not fit the schema ({st['invalid']})"})
            continue
        spot = crosscheck.locate(st["quote"], text)
        if spot is None:
            problems.append({**problem, "problem": "quote is not word for word in the file"})
            continue
        start, end = spot
        st = {**st, "doc": name, "hash": short_hash, "start": start, "end": end,
              "quote": text[start:end],                     # shown text comes from the file itself
              "page": text.count("\f", 0, start) + 1 if pdf else None}
        try:
            st["check"] = crosscheck.confirm(st, text[max(0, start - 300):start])
        except ValueError as err:
            problems.append({**problem, "problem": f"left out: {err}"})
            continue
        kept.append(st)
    return kept, problems


def answers_document(items):
    """The questionnaire's current answers as one small text, so the model reads
    them in one call. Returns (text, spans) where spans maps item id -> (start, end)."""
    parts, spans, pos = [], {}, 0
    for item in items:
        answer = (item["approved"] or {}).get("answer") if item["approved"] else (item["draft"] or {}).get("answer")
        if not answer:
            continue
        block = f"Q{item['ref'] or item['id']}. {item['text']}\nA{item['ref'] or item['id']}. {answer}"
        spans[item["id"]] = (pos, pos + len(block))
        parts.append(block)
        pos += len(block) + 2
    return "\n\n".join(parts), spans


# Words that show which topic a QUESTION asks about. Kept narrow on purpose: a
# finding about earlier answers is attached only to questions that name its topic.
QUESTION_WORDS = {
    "incident_notice": r"incident|breach",
    "retention": r"\bretain|retention|\bprompts\b|\boutputs\b",
    "training": r"\btrain",
    "residency": r"\bwhere\b.*\b(data|hosted|stored|processed)\b|\bregions?\b|\blocat|\bhosted\b|data cent|countr",
    "subprocessor_notice": r"sub-?processor",
    "termination_deletion": r"terminat",
}


def topic_items(items, topic):
    """Questions whose own words name a topic."""
    return [i["id"] for i in items if re.search(QUESTION_WORDS[topic], i["text"], re.I)]


def scope_not_comparable(contract, answers, source):
    """Retention promises and answers about different services (real-time
    inference vs batch) cannot be compared by the rules. Say so."""
    out = []
    for c in contract:
        for a in answers:
            if c["type"] == a["type"] == "retention" and "all" not in (c["scope"], a["scope"]) and c["scope"] != a["scope"]:
                out.append({"type": "retention", "source": source,
                            "why": f"The contract speaks about {c['scope']} data; the answer about {a['scope']} data. "
                                   "Different scopes are not compared.",
                            "contract": {k: c.get(k) for k in ("ref", "quote", "doc", "hash", "start", "end", "page")},
                            "answer": {k: a.get(k) for k in ("ref", "quote", "doc", "hash", "start", "end", "page")}})
    return out


def check_questionnaire(questionnaire_id, client, stats=None):
    """Run the check for one questionnaire and store it. Returns the stored check."""
    stats = stats if stats is not None else {}
    q = db.get_questionnaire(questionnaire_id)
    if q is None:
        raise LookupError("no such questionnaire")
    text, spans = answers_document(q["items"])
    result = {"customer": q["customer"], "findings": [], "not_comparable": [], "problems": [],
              "answer_hashes": {str(i["id"]): db.answer_hash(i) for i in q["items"]},
              "answers_key": hashlib.sha256(text.encode()).hexdigest()[:16], "rules_version": crosscheck.RULES_VERSION,
              "compared": {"contract_documents": 0, "earlier_answer_documents": 0, "answers": len(spans)}}
    if q["customer_id"] is None:
        result["note"] = "No customer was chosen for this questionnaire, so there is no contract to compare with."
        return db.save_consistency_check(questionnaire_id, result)

    contract, earlier = [], []
    for d in db.customer_documents(q["customer_id"]):
        kept, problems = checked_statements(d["text"], d["label"], d["name"], d["sha256"][:16], client, stats,
                                            d["name"].lower().endswith(".pdf"))
        result["problems"] += [{**p, "doc": d["name"]} for p in problems]
        if d["label"] == "questionnaire":
            earlier += kept
            result["compared"]["earlier_answer_documents"] += 1
        else:
            contract += kept
            result["compared"]["contract_documents"] += 1
    drafts = []
    if text:
        drafts, problems = checked_statements(text, "questionnaire", "answers in this questionnaire", None, client, stats)
        result["problems"] += [{**p, "doc": "answers in this questionnaire"} for p in problems]
    if not contract:
        result["note"] = "No statements could be read from this customer's contract documents, so nothing was compared."
        return db.save_consistency_check(questionnaire_id, result)

    std = json.loads((crosscheck.ROOT / "data/standard_terms.json").read_text(encoding="utf-8"))
    cust = {"slug": "x", "customer": q["customer"], "contract": contract}
    for source, answers in (("draft", drafts), ("earlier", earlier)):
        if not answers:
            continue
        findings, _, _ = crosscheck.compare(std, [{**cust, "questionnaire": answers}])
        for f in findings:
            if f["rule"] == "no answer on file" or f["sev"] == "info":
                continue            # the questionnaire does not ask about it, or it agrees
            a = f["answer"] or {}
            if source == "draft":
                items = [i for i, (s, e) in spans.items() if a.get("start") is not None and s <= a["start"] < e]
            else:
                items = topic_items(q["items"], f["type"])
            entry = {"type": f["type"], "source": source, "sev": f["sev"], "title": f["title"], "rule": f["rule"],
                     "contract": f["contract"], "answer": a, "item_ids": items}
            if f["sev"] in CONFLICT:
                result["findings"].append(entry)
            else:
                result["not_comparable"].append({**entry, "why": f["title"]})
        result["not_comparable"] += [{**n, "item_ids": topic_items(q["items"], n["type"])}
                                     for n in scope_not_comparable(contract, answers, source)]
    return db.save_consistency_check(questionnaire_id, result)
