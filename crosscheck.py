"""Crosscheck: compare security promises in customer contracts with the
answers given in security questionnaires.

Pipeline:  extract.py (language model -> structured fields, saved to extracted/)
           verify()   every quote must exist word for word in its source file
           compare()  plain rules over the structured fields; no model involved
           build()    writes dist/index.html

Run:  python3 crosscheck.py
"""
import html
import json
import pathlib
import re

ROOT = pathlib.Path(__file__).parent
RULES_VERSION = "2"     # raise this whenever a comparison rule changes
SEV_ORDER = {"high": 0, "medium": 1, "unclear": 2, "info": 3}
TYPE_LABEL = {
    "incident_notice": "Incident notice",
    "retention": "Data retention",
    "training": "Training use",
    "residency": "Data location",
    "subprocessor_notice": "Subprocessor notice",
    "termination_deletion": "Deletion on termination",
}


def norm(s):
    return re.sub(r"\s+", " ", s).strip()


def load():
    std = json.loads((ROOT / "data/standard_terms.json").read_text(encoding="utf-8"))
    ext = json.loads((ROOT / "extracted/commitments.json").read_text(encoding="utf-8"))
    return std, ext


def quote_in(quote, text):
    """True if the quote appears word for word in the text (spacing ignored)."""
    return norm(quote) in norm(text)


def locate(quote, text):
    """Find where the quote sits in the original text (spacing ignored).
    Returns (start, end) character positions, or None if it is not there."""
    words = norm(quote).split(" ")
    if words == [""]:
        return None
    found = re.search(r"\s+".join(re.escape(w) for w in words), text)
    return (found.start(), found.end()) if found else None


# Words a quote must contain to be about its topic at all.
QUOTE_WORDS = {
    "incident_notice": r"incident|breach",
    "retention": r"retain|retention|stor(e|ed|es|age)\b|\bkept\b|\bkeep|persist|delet",
    "training": r"\btrain|improv|fine-tun",
    "residency": r"region|locat|data cent|countr|europe|united states|\b(EU|US|UK|EEA)\b",
    "subprocessor_notice": r"sub-?processor",
    "termination_deletion": r"terminat|expir",
}
NEGATIVE = r"\b(not|never|no|nor|neither|without|prohibit\w*|none)\b"


def confirm(st, before=""):
    """Checks in plain code on what the model said a quote means.

      1. The quote must mention the topic it is filed under. "before" is the
         text just ahead of the quote, so a short answer such as "Within 72
         hours." counts when the question above it names the topic.
      2. A number of hours or days must be written in the quote WITH that unit:
         "72" next to "days" does not confirm 72 hours, and "3 business days"
         does not confirm 3 days.
      3. A "no" reading (no retention, no training) needs a negative word in the quote.

    Returns "number" when a number and unit were confirmed, or "model" when the
    statement is a yes/no or region reading that code cannot confirm and a person
    should. Raises ValueError when a check fails."""
    quote = st["quote"]
    if not re.search(QUOTE_WORDS[st["type"]], before + " " + quote, re.I):
        raise ValueError(f"the quote does not mention {TYPE_LABEL[st['type']].lower()}")
    if st["type"] == "incident_notice" and st["hours"] is None:
        if st["vague"] and st["vague"].lower() in quote.lower():
            return "number"
        if not st["vague"]:
            raise ValueError("the model gave neither a number of hours nor the wording used")
        raise ValueError(f"the word “{st['vague']}” is not in the quote")
    for field, unit in (("hours", r"(hours?|hrs?)"), ("days", r"(calendar[\s-]+)?days?")):
        if st.get(field) is not None:
            if re.search(rf"(?<![\d.,]){st[field]}\)?[\s-]*{unit}\b", quote, re.I):
                return "number"
            raise ValueError(f"“{st[field]} {field}” is not written in the quote")
    if st.get("retained") is False or st.get("allowed") is False:
        if not re.search(NEGATIVE, quote, re.I):
            raise ValueError("the model read this as a “no”, but the quote has no negative word")
    return "model"


# Plain words that suggest a document talks about a topic. Used only to warn
# when the model returned nothing for a topic the document seems to cover.
HINTS = {
    "incident_notice": r"security incident|breach",
    "retention": r"\bretain|\bretention",
    "training": r"\btrain",
    "residency": r"data cent(re|er)s? located|data residency|\bregions?\b",
    "subprocessor_notice": r"subprocessor",
    "termination_deletion": r"terminat",
}


def missed_topics(text, statements):
    """Topics the text seems to mention but for which no statement was kept."""
    have = {st["type"] for st in statements}
    return [t for t, words in HINTS.items() if t not in have and re.search(words, text, re.I)]


def verify(ext):
    """Return a list of quotes that do not appear verbatim in their source,
    or whose extracted number is not written in the quote."""
    errors = []
    for cust in ext:
        for side in ("contract", "questionnaire"):
            text = norm((ROOT / "data" / cust["slug"] / f"{side}.txt").read_text(encoding="utf-8"))
            for st in cust[side]:
                if not quote_in(st["quote"], text):
                    errors.append(f"{cust['slug']}/{side} {st['ref']}: quote not found in source")
                    continue
                try:
                    start = locate(st["quote"], text)[0]
                    confirm(st, text[max(0, start - 300):start])
                except ValueError as err:
                    errors.append(f"{cust['slug']}/{side} {st['ref']}: {err}")
    return errors


def compare(std, ext):
    findings, incidents, checks = [], [], 0

    # What each finding carries about its evidence: the quote, plus where it
    # came from (file, position, page) and how it was checked, when known.
    EVIDENCE = ("ref", "quote", "doc", "hash", "start", "end", "page", "check")

    VALUE_KEYS = ("hours", "vague", "days", "allowed", "regions")

    def add(cust, typ, sev, title, c, q, rule, nonstd=False, labels=("Contract", "Questionnaire")):
        findings.append({
            "slug": cust["slug"], "customer": cust["customer"], "type": typ, "sev": sev,
            "title": title, "rule": rule, "rules_version": RULES_VERSION, "nonstandard": nonstd,
            "labels": list(labels),
            "contract": {k: c.get(k) for k in EVIDENCE},
            "answer": {k: q.get(k) for k in EVIDENCE} if q else None,
        })

    def pair(C, Q, typ, field):
        """Fetch the contract statement and the questionnaire answer for one topic.
        Returns (None, None) when there is nothing to compare. Real uploads can be
        missing an answer or a number; that is reported as "unclear", never guessed."""
        nonlocal checks
        c, q = C.get(typ, [None])[0], Q.get(typ, [None])[0]
        if c is None:
            return None, None                 # the contract promises nothing here
        checks += 1
        if same_side_clash("contract", C[typ], typ) or same_side_clash("questionnaire", Q.get(typ, []), typ):
            return None, None
        label = TYPE_LABEL[typ].lower()
        if q is None:
            add(cust, typ, "unclear", f"Contract makes a promise on {label}. "
                "No questionnaire answer covers it.", c, None, "no answer on file")
            return None, None
        if field and (c[field] is None or q[field] is None):
            add(cust, typ, "unclear", f"A document mentions {label} without a clear number.",
                c, q, "no number stated")
            return None, None
        return c, q

    def same_side_clash(side, statements, typ):
        """Two documents on the same side that say different things on one topic
        (for example a contract and a later amendment). Code cannot know which
        one governs, so this is reported instead of quietly using the first."""
        values = [{k: st[k] for k in VALUE_KEYS if k in st} for st in statements]
        other = next((st for st, v in zip(statements, values) if v != values[0]), None)
        if other is None:
            return False
        add(cust, typ, "unclear",
            f"Two {side} documents give different terms on {TYPE_LABEL[typ].lower()}. "
            "Which one governs has not been established, so no comparison was made.",
            statements[0], other, f"{side} documents disagree", labels=[side.capitalize()] * 2)
        return True

    for cust in ext:
        C, Q = {}, {}
        for st in cust["contract"]:
            C.setdefault(st["type"], []).append(st)
        for st in cust["questionnaire"]:
            Q.setdefault(st["type"], []).append(st)

        # Incident notice: the answer must not state a longer window than the contract.
        for c in C.get("incident_notice", [])[:1]:
            incidents.append({"customer": cust["customer"], "hours": c["hours"], "vague": c["vague"],
                              "ref": c["ref"], "quote": c["quote"]})
        c, q = pair(C, Q, "incident_notice", None)
        std_h = std["incident_notice_hours"]
        if c is None:
            pass
        elif c["hours"] is None:
            said = f"{q['hours']} hours" if q["hours"] is not None else f"“{q['vague']}”"
            add(cust, "incident_notice", "unclear",
                f"Contract sets no deadline for incident notice: it says “{c['vague']}”. "
                f"The questionnaire says {said}.", c, q,
                "notice window undefined in contract", True)
        elif q["hours"] is None:
            add(cust, "incident_notice", "unclear",
                f"Contract promises incident notice within {c['hours']} hours. "
                f"The questionnaire gives no number: it says “{q['vague']}”.", c, q,
                "notice window undefined in answer", c["hours"] != std_h)
        elif q["hours"] > c["hours"]:
            add(cust, "incident_notice", "high",
                f"Contract promises incident notice within {c['hours']} hours. "
                f"The questionnaire says {q['hours']} hours.", c, q,
                "answer window longer than contract window", c["hours"] != std_h)
        elif c["hours"] != std_h:
            add(cust, "incident_notice", "info",
                f"Contract promises incident notice within {c['hours']} hours (standard is {std_h}). "
                f"The questionnaire agrees.", c, q, "non-standard term, consistent", True)

        # Retention: a no-retention promise must not cover a service the answer says stores data.
        for c in C.get("retention", []):
            if c["retained"]:
                continue
            checks += 1
            hits = [q for q in Q.get("retention", [])
                    if q["retained"] and (c["scope"] == "all" or q["scope"] == c["scope"])]
            if hits:
                scope = "all services" if c["scope"] == "all" else c["scope"]
                add(cust, "retention", "high",
                    f"Contract promises no retention across {scope}. "
                    f"The questionnaire says {hits[0]['scope']} data is stored.", c, hits[0],
                    "promise scope wider than stated practice",
                    c["scope"] != std["retention_scope_promised"])

        # Training use.
        c, q = pair(C, Q, "training", "allowed")
        if c and not c["allowed"] and q["allowed"]:
            add(cust, "training", "high",
                "Contract bars using customer data to train or improve models. "
                "The questionnaire says it may be used.", c, q,
                "answer permits a use the contract prohibits")

        # Data location: the answer must not name a region outside the contract's list.
        if "residency" in C:
            c = C["residency"][0]
            checks += 1
            q = Q.get("residency", [None])[0]
            if q is None:
                add(cust, "residency", "unclear",
                    f"Contract limits processing to {', '.join(c['regions'])}. "
                    "No questionnaire answer covers data location.", c, None,
                    "no answer on file", True)
            else:
                extra = sorted(set(q["regions"]) - set(c["regions"]))
                if extra:
                    add(cust, "residency", "high",
                        f"Contract limits processing to {', '.join(c['regions'])}. "
                        f"The questionnaire also names {', '.join(extra)}.", c, q,
                        "answer names a region outside the contract", True)

        # Subprocessor notice: the answer must not state a shorter notice period.
        c, q = pair(C, Q, "subprocessor_notice", "days")
        if c and q["days"] < c["days"]:
            add(cust, "subprocessor_notice", "medium",
                f"Contract promises {c['days']} days' notice of new subprocessors. "
                f"The questionnaire says {q['days']} days.", c, q,
                "answer notice shorter than contract notice",
                c["days"] != std["subprocessor_notice_days"])

        # Deletion on termination: the answer must not state a longer period.
        c, q = pair(C, Q, "termination_deletion", "days")
        if c and q["days"] > c["days"]:
            add(cust, "termination_deletion", "medium",
                f"Contract promises deletion within {c['days']} days of termination. "
                f"The questionnaire says {q['days']} days.", c, q,
                "answer period longer than contract period",
                c["days"] != std["termination_deletion_days"])

    findings.sort(key=lambda f: (SEV_ORDER[f["sev"]], f["customer"]))
    incidents.sort(key=lambda i: (i["hours"] is None, i["hours"] or 0, i["customer"]))
    return findings, incidents, checks


def build(std, ext, findings, incidents, checks):
    e = html.escape
    sev_name = {"high": "High", "medium": "Medium", "unclear": "Unclear", "info": "Consistent"}
    counts = {s: sum(f["sev"] == s for f in findings) for s in SEV_ORDER}
    conflicts = counts["high"] + counts["medium"]
    statements = sum(len(c["contract"]) + len(c["questionnaire"]) for c in ext)

    cards = []
    for f in findings:
        ans = (f'<figure class="src"><figcaption>Questionnaire {e(f["answer"]["ref"])}</figcaption>'
               f'<blockquote>{e(f["answer"]["quote"])}</blockquote></figure>'
               if f["answer"] else
               '<figure class="src none"><figcaption>Questionnaire</figcaption>'
               '<blockquote>No matching answer on file.</blockquote></figure>')
        tag = '<span class="tag">Non-standard term</span>' if f["nonstandard"] else ""
        cards.append(
            f'<article class="card {f["sev"]}" data-sev="{f["sev"]}">'
            f'<header><span class="pill {f["sev"]}">{sev_name[f["sev"]]}</span>'
            f'<span class="who">{e(f["customer"])}</span>'
            f'<span class="what">{TYPE_LABEL[f["type"]]}</span></header>'
            f'<h3>{e(f["title"])}</h3>'
            f'<div class="pair"><figure class="src"><figcaption>Contract {e(f["contract"]["ref"])}</figcaption>'
            f'<blockquote>{e(f["contract"]["quote"])}</blockquote></figure>{ans}</div>'
            f'<footer><span class="rule">Rule: {e(f["rule"])}</span>{tag}</footer></article>')

    rows = []
    for i in incidents:
        if i["hours"] is None:
            win = f'<span class="pill unclear">Not defined</span>'
            dl = f'Contract says “{e(i["vague"])}”'
            attr = ""
        else:
            win = f'{i["hours"]} hours'
            dl = f'Detection + {i["hours"]} h'
            attr = f' data-hours="{i["hours"]}"'
        rows.append(f'<tr><td>{e(i["customer"])}</td><td class="num">{win}</td>'
                    f'<td class="deadline"{attr}>{dl}</td><td class="ref">{e(i["ref"])}</td></tr>')

    chips = [f'<button class="chip on" data-f="all" type="button">All <b>{len(findings)}</b></button>']
    for s in SEV_ORDER:
        if counts[s]:
            chips.append(f'<button class="chip" data-f="{s}" type="button">{sev_name[s]} <b>{counts[s]}</b></button>')

    page = (ROOT / "template.html").read_text(encoding="utf-8")
    for key, val in {
        "{{CUSTOMERS}}": str(len(ext)), "{{DOCS}}": str(len(ext) * 2),
        "{{STATEMENTS}}": str(statements), "{{CHECKS}}": str(checks),
        "{{CONFLICTS}}": str(conflicts), "{{UNCLEAR}}": str(counts["unclear"]),
        "{{PASSED}}": str(checks - conflicts - counts["unclear"]),
        "{{CHIPS}}": "".join(chips), "{{CARDS}}": "\n".join(cards), "{{ROWS}}": "\n".join(rows),
    }.items():
        page = page.replace(key, val)
    (ROOT / "dist").mkdir(exist_ok=True)
    (ROOT / "dist/index.html").write_text(page, encoding="utf-8")


def main():
    std, ext = load()
    errors = verify(ext)
    if errors:
        raise SystemExit("Quote verification failed:\n" + "\n".join(errors))
    findings, incidents, checks = compare(std, ext)
    build(std, ext, findings, incidents, checks)
    print(f"{checks} checks, {len(findings)} findings -> dist/index.html")
    for f in findings:
        print(f"  [{f['sev']:7}] {f['slug']:10} {f['type']}")


if __name__ == "__main__":
    main()
