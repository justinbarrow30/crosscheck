"""Which customer a document belongs to (no model calls).

Found in the 100-document benchmark on 2026-12-08: "Willowmere Payroll GmbH" and
"Willowmere Payroll Inc." were merged into one customer because the legal form
was dropped before comparing names. Expected answers written before the fix:
- "Quillpad Software Ltd." and "Quillpad Software" are one customer (as before).
- "Willowmere Payroll GmbH" and "Willowmere Payroll Inc." are two customers.
- A third document naming just "Willowmere Payroll" is filed under one of them
  and flagged for a person, naming both candidates.
- A name with no look-alike is never flagged.

    python -m tests.test_customers
"""
import os
import pathlib
import shutil
import tempfile

work = pathlib.Path(tempfile.mkdtemp(prefix="crosscheck-cust-"))
os.environ["CROSSCHECK_DATA_DIR"] = str(work)
from crosscheck import db  # noqa: E402
from crosscheck import ingest  # noqa: E402

db.setup()
ok = 0


def doc(n, name):
    """A minimal stored document, then sorting's decision for it."""
    with db.open_db() as con:
        did = con.execute("""insert into documents (sha256, stored_path, size, text, parser_version, first_seen_at)
                             values (?, '-', 1, 'x', '1', '2026-12-08')""", (f"h{n}",)).lastrowid
    d = {"document_id": did, "customer": name, "label": "contract", "status": "sorted", "slug": ingest.slug(name)}
    db.record_sorting(d)
    return did, d["slug"]


def check(cond, what):
    global ok
    assert cond, what
    ok += 1


a, sa = doc(1, "Quillpad Software Ltd.")
b, sb = doc(2, "Quillpad Software")
check(sa == sb, "Ltd. and no legal form: one customer")
g, sg = doc(3, "Willowmere Payroll GmbH")
i, si = doc(4, "Willowmere Payroll Inc.")
check(sg != si, "GmbH and Inc.: two customers")
g2, sg2 = doc(5, "Willowmere Payroll GmbH")
check(sg2 == sg, "a second GmbH document joins the GmbH customer")
bare, sbare = doc(6, "Willowmere Payroll")
check(sbare in (sg, si), "a bare name is filed under one of them")
flagged = db.flag_uncertain_customers([a, b, g, i, g2, bare])
check(flagged == 1, f"only the bare Willowmere name is flagged, got {flagged}")
with db.open_db() as con:
    item = con.execute("select document_id, problem from review_items where kind = 'uncertain_customer'").fetchone()
    custs = con.execute("select count(*) from customers").fetchone()[0]
check(item["document_id"] == bare and "GmbH" in item["problem"] and "Inc." in item["problem"], "the item names both candidates")
check(custs == 3, f"three customers: Quillpad, Willowmere GmbH, Willowmere Inc.; got {custs}")
check(db.flag_uncertain_customers([bare]) == 0, "not flagged twice")
shutil.rmtree(work, ignore_errors=True)
print(f"{ok} checks passed.")
