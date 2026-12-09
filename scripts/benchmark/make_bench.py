"""Build a benchmark drop of genuinely distinct, fictional documents.

PROGRAMMATICALLY GENERATED TEST DATA. Every party is fictional and every
document says so. Each file is built from its own customer, its own clause
values, a wording variant per clause, its own section numbering and its own
commercial filler clauses, so no two documents share their text. Nothing is
a renamed copy or padded file, except the ONE deliberate exact duplicate,
which the app must recognise as a duplicate and must not count as new work.

    python scripts/benchmark/make_bench.py 100   -> bench/bench_100.zip + bench/bench_100_manifest.json (not tracked)

The manifest records what each file really is (kind, customer, the clause
values written into it), so sorting and extraction can be checked against it.
"""
import io
import json
import pathlib
import random
import sys
import textwrap
import zipfile

import docx

HERE = pathlib.Path(__file__).resolve().parents[2] / "bench"     # generated corpora stay out of git
NOTE = "SAMPLE DOCUMENT. Fictional parties. Programmatically generated benchmark data; not a real agreement."
VENDOR = 'Larkspur Inference, Inc. ("Larkspur")'

# ---------------------------------------------------------------- fictional names
FIRST = ["Bramblewick", "Quorn", "Tidewell", "Ashgrove", "Marlpit", "Cindervale", "Hollowfen", "Larchmere", "Rookstone",
         "Wrenfield", "Saltcote", "Gorsebank", "Fernhallow", "Kestrelmoor", "Duskwater", "Pebblecombe", "Thistledown",
         "Mossbridge", "Ottercliff", "Brackenridge", "Nettlebed", "Sedgemoor", "Lanternfold", "Copperwell", "Juniperline",
         "Harrowgate", "Willowmere", "Foxbarrow", "Glimmerton", "Ivybrook", "Oakhollow", "Rushmere", "Stonechat",
         "Tansyfield", "Umberleigh", "Vetchworth", "Wychcombe", "Yarrowby", "Zephyrine", "Alderwick"]
SECOND = ["Freight", "Clinics", "Insurance", "Analytics", "Biotech", "Retail", "Energy", "Legal", "Payroll", "Telecom",
          "Pharmacy", "Logistics", "Media", "Robotics", "Lending", "Grocers", "Mutual", "Studios", "Aerospace", "Learning"]
SUFFIX = ["Ltd", "LLC", "GmbH", "Inc.", "S.A.", "B.V.", "plc", "Pty Ltd", "AB", "Oy"]
PEOPLE = ["R. Okonkwo", "M. Lindqvist", "A. Petrakis", "J. Moreau", "S. Tanaka", "D. Mbeki", "L. Ferreira", "K. Novak",
          "P. Haddad", "E. Kowalczyk", "T. Abernethy", "N. Castellanos", "H. Iversen", "C. Achterberg", "F. Oyelaran"]
LAW = ["the laws of England and Wales", "the laws of the State of Delaware", "the laws of Ireland",
       "the laws of the Netherlands", "the laws of the State of New York", "the laws of Sweden", "the laws of Ontario"]

# ---------------------------------------------------------------- security clauses: values and wordings
def breach(r):
    kind = r.choice(["hours", "hours", "hours", "business", "promptly"])
    if kind == "hours":
        h = r.choice([12, 24, 36, 48, 72, 96])
        v = {"type": "breach_notification", "value": h, "unit": "hours"}
        t = r.choice([f"Larkspur shall notify Customer of any Security Incident affecting Customer Data within {h} hours of becoming aware of it.",
                      f"In the event of a Personal Data Breach, Larkspur will inform Customer without undue delay and in any case no later than {h} hours after discovery.",
                      f"Larkspur must give Customer written notice of a confirmed Security Incident within {h} hours of confirmation, by email to Customer's designated security contact."])
    elif kind == "business":
        d = r.choice([1, 2, 3, 5])
        v = {"type": "breach_notification", "value": d, "unit": "business days"}
        t = f"Larkspur shall notify Customer of a Security Incident within {d} business day{'s' if d > 1 else ''} of becoming aware of it."
    else:
        v = {"type": "breach_notification", "value": None, "unit": "promptly"}
        t = "Larkspur shall promptly notify Customer upon becoming aware of a Security Incident affecting Customer Data."
    return t, v

def retention(r):
    d = r.choice([0, 0, 7, 30, 90])
    v = {"type": "retention", "value": d, "unit": "days"}
    if d == 0:
        t = r.choice(["Larkspur shall not retain Customer Content submitted to the inference API after the response is returned.",
                      "Inputs and outputs are processed transiently and are not stored by Larkspur once a request completes."])
    else:
        t = r.choice([f"Larkspur may retain prompts and outputs for up to {d} days solely for abuse monitoring, after which they are deleted.",
                      f"Customer Content may be stored for no more than {d} days for the purpose of investigating misuse."])
    return t, v

def training(r):
    allowed = r.random() < 0.25
    v = {"type": "training_use", "allowed": allowed}
    t = ("Larkspur may use de-identified Customer Content to improve its models unless Customer opts out in writing."
         if allowed else r.choice(["Larkspur shall not use Customer Content to train, fine-tune or otherwise improve any model.",
                                   "Customer Data will not be used for model training of any kind, whether or not de-identified."]))
    return t, v

def location(r):
    regions = r.choice([["EU"], ["EU"], ["UK"], ["US"], ["EU", "UK"], ["EEA"], ["Canada"], ["Australia"]])
    v = {"type": "data_location", "regions": regions}
    where = " or the ".join(regions) if len(regions) > 1 else regions[0]
    t = r.choice([f"Larkspur shall store and process Customer Data only in the {where}.",
                  f"All Customer Data shall remain within data centres located in the {where}, including backups."])
    return t, v

def subprocessor(r):
    d = r.choice([10, 14, 15, 30, 45, 60])
    v = {"type": "subprocessor_notice", "value": d, "unit": "days"}
    t = r.choice([f"Larkspur shall give Customer at least {d} days' prior written notice before engaging a new Subprocessor.",
                  f"Larkspur will notify Customer of any intended addition of a Subprocessor no less than {d} days in advance, during which Customer may object."])
    return t, v

def deletion(r):
    d = r.choice([14, 30, 30, 60, 90, 180])
    v = {"type": "deletion", "value": d, "unit": "days"}
    t = r.choice([f"Larkspur shall delete all Customer Data within {d} days after termination of this Agreement.",
                  f"Upon expiry or termination, Larkspur will securely erase Customer Data no later than {d} days thereafter, unless law requires retention."])
    return t, v

def customer_duty(r):
    d = r.choice([24, 48, 72])
    return (f"Customer shall notify Larkspur within {d} hours if it becomes aware of any compromise of its API credentials.",
            {"type": "breach_notification", "party": "customer", "value": d, "unit": "hours"})

SECURITY = {"Security Incident Notice": breach, "Data Retention": retention, "Model Training": training,
            "Data Location": location, "Subprocessors": subprocessor, "Deletion on Termination": deletion}

FILLER = [
    ("Fees", lambda r: f"Customer shall pay the fees set out in each Order Form. Invoices are payable within {r.choice([15, 30, 45, 60])} days of the invoice date."),
    ("Late Payment", lambda r: f"Overdue amounts bear interest at {r.choice(['0.5', '1', '1.5'])}% per month or the maximum rate permitted by law, whichever is lower."),
    ("Term", lambda r: f"This Agreement starts on the Effective Date and continues for {r.choice([12, 24, 36])} months, renewing for successive {r.choice([12, 12, 24])}-month terms unless either party gives {r.choice([30, 60, 90])} days' notice."),
    ("Limitation of Liability", lambda r: f"Each party's aggregate liability is limited to {r.choice(['one times', 'twice', 'three times'])} the fees paid in the {r.choice([6, 12])} months before the claim."),
    ("Confidentiality", lambda r: f"Each party shall protect the other's Confidential Information with at least reasonable care for {r.choice([3, 5, 7])} years after disclosure."),
    ("Governing Law", lambda r: f"This Agreement is governed by {r.choice(LAW)}."),
    ("Service Levels", lambda r: f"Larkspur targets monthly API availability of {r.choice(['99.5', '99.9', '99.95'])}%. Service credits are the sole remedy for missed targets."),
    ("Support", lambda r: f"Support is provided by email {r.choice(['during business hours', '24 hours a day for Severity 1 issues'])}, with a first response target of {r.choice([1, 4, 8])} hours."),
    ("Intellectual Property", lambda r: "Customer owns its inputs and outputs. Larkspur owns the service, models and all improvements to them."),
    ("Insurance", lambda r: f"Larkspur shall maintain cyber liability insurance of at least {r.choice(['USD 2', 'USD 5', 'EUR 3', 'GBP 4'])} million."),
    ("Audit", lambda r: f"Customer may request Larkspur's most recent independent audit report {r.choice(['once per year', 'twice per year'])}."),
    ("Assignment", lambda r: "Neither party may assign this Agreement without the other's consent, except to a successor of its business."),
    ("Usage Limits", lambda r: f"Customer's rate limit is {r.choice([500, 1000, 4000, 10000])} requests per minute unless an Order Form says otherwise."),
    ("Acceptable Use", lambda r: "Customer shall not use the service to build a competing model or to generate unlawful content."),
    ("Notices", lambda r: f"Notices must be sent to the addresses in the Order Form{r.choice(['', ' and by email to the legal contact'])}."),
]


def body_sections(r, picked, extra_duty):
    """Number the sections in this document's own style and mix filler with security clauses."""
    style = r.choice(["decimal", "article", "plain"])
    items = [(n, f(r)) for n, f in r.sample(FILLER, r.randint(8, 13))]
    sec = []
    for name in picked:
        t, v = SECURITY[name](r)
        items.append((name, t)); sec.append(v)
    if extra_duty:
        t, v = customer_duty(r); items.append(("Customer Credentials", t)); sec.append(v)
    r.shuffle(items)
    lines, top = [], 1
    for i, (name, text) in enumerate(items):
        if style == "decimal":
            if i % 3 == 0 and i:
                top += 1
            ref = f"{top}.{i % 3 + 1}"
            lines.append(f"{ref} {name}. {text}")
        elif style == "article":
            lines.append(f"Article {i + 1}: {name}\n{text}")
        else:
            lines.append(f"{i + 1}. {name.upper()}. {text}")
    return "\n\n".join(lines), sec


def signature(r, signed, date):
    if signed:
        return (f"Signed for Larkspur Inference, Inc.: {r.choice(PEOPLE)}, {date}\n"
                f"Signed for Customer: {r.choice(PEOPLE)}, {date}")
    return "Signed for Larkspur Inference, Inc.: ____________  Date: ______\nSigned for Customer: ____________  Date: ______"


def date(r, year=None):
    return f"{year or r.choice([2023, 2024, 2025])}-{r.randint(1, 12):02d}-{r.randint(1, 28):02d}"


# ---------------------------------------------------------------- document kinds
def main_agreement(r, cust):
    d = date(r)
    picked = r.sample(list(SECURITY), r.randint(3, 6))
    body, sec = body_sections(r, picked, r.random() < 0.2)
    title = r.choice(["MASTER SERVICES AGREEMENT", "ENTERPRISE API AGREEMENT", "CLOUD SERVICES AGREEMENT", "SUBSCRIPTION AGREEMENT"])
    text = (f"{title}\n{NOTE}\nBetween {VENDOR} and {cust} (\"Customer\")\nEffective Date: {d}\n\n{body}\n\n{signature(r, True, d)}")
    return text, {"kind": "contract", "customer": cust, "signed": True, "effective": d, "obligations": sec}


def dpa(r, cust):
    d = date(r)
    picked = r.sample(["Security Incident Notice", "Data Location", "Subprocessors", "Deletion on Termination", "Data Retention"], r.randint(3, 5))
    body, sec = body_sections(r, picked, False)
    body = "\n\n".join(l for l in body.split("\n\n") if not any(w in l for w in ("Fees", "Late Payment", "Usage Limits", "Service Levels"))) or body
    text = (f"DATA PROCESSING ADDENDUM\n{NOTE}\nThis Addendum forms part of the agreement between {VENDOR} (processor) and {cust} "
            f"(\"Customer\", controller).\nEffective Date: {d}\n\nDefinitions. \"Personal Data\" and \"Personal Data Breach\" have the meanings given in applicable data protection law.\n\n"
            f"{body}\n\n{signature(r, True, d)}")
    return text, {"kind": "dpa", "customer": cust, "signed": True, "effective": d, "obligations": sec}


def amendment(r, cust, draft):
    d = date(r, 2026)
    name = r.choice(list(SECURITY))
    t, v = SECURITY[name](r)
    n = r.randint(1, 3)
    head = "DRAFT FOR DISCUSSION - NOT FOR SIGNATURE\n" if draft else ""
    text = (f"{head}AMENDMENT NO. {n} TO THE SERVICES AGREEMENT\n{NOTE}\nBetween {VENDOR} and {cust} (\"Customer\")\n"
            f"Amendment Effective Date: {d}\n\nA. The parties amend the Agreement as follows. The clause headed \"{name}\" is deleted and replaced with:\n"
            f"\"{t}\"\n\nB. All other terms of the Agreement remain in force.\n\n{signature(r, not draft, d)}")
    return text, {"kind": "amendment", "customer": cust, "signed": not draft, "effective": d, "obligations": [v]}


QUESTIONS = {
    "breach_notification": ["How quickly do you notify customers of a security incident?", "What is your breach notification timeline?"],
    "retention": ["Do you retain customer prompts or outputs?", "How long are API inputs and outputs stored?"],
    "training_use": ["Is customer data used to train models?", "Do you train on customer content?"],
    "data_location": ["Where is customer data stored and processed?", "Which regions host customer data?"],
    "subprocessor_notice": ["How much notice do you give before adding a subprocessor?", "Do customers get advance notice of new subprocessors?"],
    "deletion": ["How long after contract termination is customer data deleted?", "When is data deleted after the contract ends?"],
}
OTHER_Q = [("Do you hold an independent security attestation?", "Yes. Our most recent independent audit report is available on request under NDA."),
           ("Is multi-factor authentication enforced for staff?", "Yes, for all staff access to production systems."),
           ("Do you perform annual penetration tests?", "Yes, by an independent firm at least annually."),
           ("Is data encrypted at rest?", "Yes, using AES-256 with keys managed in a hardware-backed key service."),
           ("Do you have a business continuity plan?", "Yes. It is tested twice a year.")]


def questionnaire(r, cust):
    d = date(r, r.choice([2025, 2026]))
    topics = r.sample(list(QUESTIONS), r.randint(3, 6))
    lines, facts, n = [], [], r.randint(3, 20)
    answers = {"breach_notification": lambda: (lambda h: (f"We notify affected customers within {h} hours of confirming an incident.", h))(r.choice([24, 48, 72])),
               "retention": lambda: r.choice([("Real-time requests are not retained after the response is returned.", 0), (f"Inputs and outputs are kept for 30 days for abuse monitoring.", 30)]),
               "training_use": lambda: r.choice([("No. Customer data is never used to train models.", False), ("De-identified data may be used to improve models unless the customer opts out.", True)]),
               "data_location": lambda: r.choice([("Customer data is stored in the EU.", "EU"), ("Customer data is stored in the US.", "US"), ("Customers choose EU or US hosting.", "EU/US")]),
               "subprocessor_notice": lambda: (lambda x: (f"We give {x} days' notice before a new subprocessor begins processing.", x))(r.choice([14, 30])),
               "deletion": lambda: (lambda x: (f"Customer data is deleted within {x} days of termination.", x))(r.choice([30, 60, 90]))}
    items = [(QUESTIONS[t][r.randrange(2)], *answers[t](), t) for t in topics]
    items += [(q, a, None, None) for q, a in r.sample(OTHER_Q, r.randint(1, 3))]
    r.shuffle(items)
    for q, a, val, t in items:
        lines.append(f"Q{n}. {q}\nA{n}. {a}")
        if t:
            facts.append({"type": t, "answer": val})
        n += r.randint(1, 4)
    text = (f"VENDOR SECURITY QUESTIONNAIRE: RESPONSES\n{NOTE}\nRequested by: {cust}. Completed by: Larkspur Trust Team. Date: {d}\n\n"
            + "\n\n".join(lines))
    return text, {"kind": "questionnaire", "customer": cust, "answers": facts}


POLICIES = [
    ("larkspur incident response policy", "policy", "INCIDENT RESPONSE POLICY",
     ["Incidents are rated SEV1 to SEV4 by the on-call security lead.", "Affected customers are notified within 72 hours of confirmation, unless their contract sets a shorter period.",
      "Every SEV1 incident has a written post-incident review within 10 business days.", "Incident records are kept for 6 years."]),
    ("larkspur data retention standard", "policy", "DATA RETENTION STANDARD",
     ["Real-time inference requests are processed in memory and are not stored.", "Abuse-monitoring logs are kept for at most 30 days.",
      "Billing records are kept for 7 years to meet tax law.", "Backups are encrypted and expire after 35 days."]),
    ("larkspur subprocessor management policy", "policy", "SUBPROCESSOR MANAGEMENT POLICY",
     ["New subprocessors are reviewed by Security and Legal before use.", "Customers receive 30 days' notice of new subprocessors through the subprocessor page and by email.",
      "Each subprocessor is reassessed every 12 months."]),
    ("larkspur model training policy", "policy", "MODEL TRAINING POLICY",
     ["Customer content from the commercial API is not used to train models.", "Product feedback that a customer explicitly submits may be used to improve models.",
      "Exceptions require written approval from the Chief Privacy Officer."]),
    ("larkspur trust overview 2026", "trust", "TRUST OVERVIEW 2026",
     ["Larkspur hosts customer data in the US and, for customers who choose it, in the EU.", "Data is encrypted in transit with TLS 1.2 or later and at rest with AES-256.",
      "An independent audit is performed every year; the report is available under NDA.", "Staff access to production requires hardware security keys."]),
    ("larkspur data residency whitepaper", "trust", "DATA RESIDENCY WHITEPAPER",
     ["EU-hosted customers' content is stored and processed in EU data centres, including backups.", "Support staff outside the EU may view metadata but not content.",
      "Residency is set per workspace and cannot be changed without a migration request."]),
]

OTHER = [
    ("mutual nda", "NON-DISCLOSURE AGREEMENT", "The parties will exchange confidential information to evaluate a possible partnership. Obligations last {y} years."),
    ("order form", "ORDER FORM", "Committed spend: {m} credits per month for {y} years. Pricing per the current rate card."),
    ("meeting notes", "QBR MEETING NOTES", "Attendees discussed usage growth of {m}% and the roadmap for batch inference. Next review in {y} months."),
    ("invoice", "INVOICE", "Amount due: {m}0.00 for API usage. Payment terms: net {y}0 days."),
    ("press release", "PRESS RELEASE (DRAFT)", "The customer announced it will use Larkspur models across {m} support teams within {y} quarters."),
    ("onboarding checklist", "ONBOARDING CHECKLIST", "Create workspace; invite {m} users; configure SSO; set rate limits; review within {y} weeks."),
    ("support ticket export", "SUPPORT TICKET EXPORT", "Ticket {m}: latency spike resolved after {y} hours. No data was affected."),
    ("statement of work", "STATEMENT OF WORK", "Larkspur will provide {m} hours of solution engineering over {y} months for prompt design workshops."),
]


# ---------------------------------------------------------------- file formats
def make_docx(text):
    d = docx.Document()
    for line in text.splitlines():
        d.add_paragraph(line)
    out = io.BytesIO(); d.save(out)
    return out.getvalue()


def make_pdf(text, blank=False):
    """A multi-page text PDF written by hand (about 60 lines a page)."""
    lines = []
    for line in text.splitlines():
        lines += textwrap.wrap(line, 95) or [""]
    pages = [lines[i:i + 60] for i in range(0, len(lines), 60)] or [[]]
    esc = lambda s: s.replace("\\", r"\\").replace("(", r"\(").replace(")", r"\)")
    objects = ["<< /Type /Catalog /Pages 2 0 R >>", None, "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    kids = []
    for page in pages:
        stream = "" if blank else "BT /F1 9 Tf 40 800 Td 12 TL\n" + "\n".join(f"({esc(l)}) Tj T*" for l in page) + "\nET"
        objects.append(f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream")
        objects.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents {len(objects)} 0 R "
                       "/Resources << /Font << /F1 3 0 R >> >> >>")
        kids.append(f"{len(objects)} 0 R")
    objects[1] = f"<< /Type /Pages /Kids [{' '.join(kids)}] /Count {len(kids)} >>"
    pdf, offsets = "%PDF-1.4\n", []
    for number, body in enumerate(objects, 1):
        offsets.append(len(pdf))
        pdf += f"{number} 0 obj\n{body}\nendobj\n"
    xref = len(pdf)
    pdf += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n" + "".join(f"{o:010d} 00000 n \n" for o in offsets)
    pdf += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n"
    return pdf.encode("latin-1")


def encode(r, text):
    fmt = r.choices(["txt", "docx", "pdf"], [5, 3, 2])[0]
    return fmt, {"txt": lambda: text.encode("utf-8"), "docx": lambda: make_docx(text), "pdf": lambda: make_pdf(text)}[fmt]()


# ---------------------------------------------------------------- the drop
def build(count, seed=20261208):
    r = random.Random(seed)
    # Proportions for 100 files: 30 agreements, 18 DPAs, 14 amendments (3 drafts), 20 questionnaires,
    # 6 policies/trust, 8 unrelated, 4 messy (empty, unsupported, blank PDF, one exact duplicate).
    scale = count / 100
    n_cust = round(30 * scale)
    names = set()
    while len(names) < n_cust:
        names.add(f"{r.choice(FIRST)} {r.choice(SECOND)} {r.choice(SUFFIX)}")
    customers = sorted(names)
    files, manifest = [], []

    used = set()

    def add(folder, stem, text, meta):
        fmt, data = encode(r, text)
        name, n = f"{folder}/{stem}.{fmt}", 2
        while name in used:
            name, n = f"{folder}/{stem} ({n}).{fmt}", n + 1
        used.add(name)
        files.append((name, data)); manifest.append({"file": name, "format": fmt, "words": len(text.split()), **meta})

    short = lambda c: " ".join(c.split()[:2]).lower()
    for c in customers:
        add(f"customers/{short(c)}", r.choice(["msa signed", "agreement executed", f"{short(c)} contract final", "services agreement"]),
            *main_agreement(r, c))
    for c in r.sample(customers, round(18 * scale)):
        add(f"customers/{short(c)}", r.choice(["dpa", "data processing addendum", "DPA signed"]), *dpa(r, c))
    drafts = round(3 * scale)
    for i, c in enumerate(r.sample(customers, round(14 * scale))):
        add(f"customers/{short(c)}", r.choice(["amendment 1", "amendment", "contract change"]) + (" DRAFT" if i < drafts else ""),
            *amendment(r, c, i < drafts))
    for c in r.sample(customers, round(20 * scale)):
        add(f"customers/{short(c)}", r.choice(["security questionnaire", "SIG responses", "vendor assessment answers"]), *questionnaire(r, c))
    for k in range(round(6 * scale)):
        stem, label, title, rules = POLICIES[k % len(POLICIES)]
        rules = rules + ([f"This version {k // len(POLICIES) + 1} was approved on {date(r, 2026)} by the {r.choice(['CISO', 'Trust Committee', 'Head of Privacy'])}."])
        text = f"LARKSPUR INFERENCE: {title}\n{NOTE}\nOwner: Larkspur Trust Team.\n\n" + "\n".join(f"{i + 1}. {x}" for i, x in enumerate(rules))
        add("company", f"{stem} v{k // len(POLICIES) + 1}", text, {"kind": label, "customer": None})
    for k in range(round(8 * scale)):
        stem, title, body = OTHER[k % len(OTHER)]
        c = r.choice(customers)
        text = f"{title}\n{NOTE}\nCustomer: {c}\n\n" + body.format(m=r.randint(2, 90), y=r.randint(1, 9))
        add("misc", f"{stem} {short(c)} {k}", text, {"kind": "other", "customer": c})
    # Messy files, each recorded as what it is.
    for k in range(max(1, round(scale))):
        files.append((f"misc/empty notes {k}.txt", b"")); manifest.append({"file": files[-1][0], "kind": "empty"})
        files.append((f"misc/office photo {k}.png", bytes([137, 80, 78, 71]) + r.randbytes(400)))
        manifest.append({"file": files[-1][0], "kind": "unsupported"})
        files.append((f"misc/scanned contract {k}.pdf", make_pdf("x\n" * 80, blank=True)))
        manifest.append({"file": files[-1][0], "kind": "no_text"})
        src = files[k]
        files.append((f"customers/copy of {src[0].split('/')[-2]} {src[0].split('/')[-1]}", src[1]))
        manifest.append({"file": files[-1][0], "kind": "exact_duplicate", "of": src[0]})
    return files, manifest


if __name__ == "__main__":
    count = int(sys.argv[1]) if len(sys.argv) > 1 else 100
    files, manifest = build(count)
    HERE.mkdir(exist_ok=True)
    out = HERE / f"bench_{count}.zip"
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in files:
            z.writestr(name, data)
    expanded = sum(len(d) for _, d in files)
    words = sum(m.get("words", 0) for m in manifest)
    (HERE / f"bench_{count}_manifest.json").write_text(json.dumps(
        {"files": len(files), "compressed_bytes": out.stat().st_size, "expanded_bytes": expanded, "words": words,
         "items": manifest}, indent=1), encoding="utf-8")
    kinds = {}
    for m in manifest:
        kinds[m["kind"]] = kinds.get(m["kind"], 0) + 1
    print(f"{len(files)} files, {out.stat().st_size:,} bytes zipped, {expanded:,} bytes expanded, {words:,} words")
    print(kinds)
