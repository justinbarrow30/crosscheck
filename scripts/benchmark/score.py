"""Compare what an import extracted with what the generator wrote into each document.

    python scripts/benchmark/score.py <data folder> bench/bench_100_manifest.json

For every security clause written into a contract, DPA or amendment: was an
obligation of that type found for that customer, with the same number and unit?
("Not retained" is stored with no time period, so it counts as value 0.)
Also: were two different companies kept apart.
"""
import collections
import json
import pathlib
import sqlite3
import sys

work, manifest = pathlib.Path(sys.argv[1]), json.loads(pathlib.Path(sys.argv[2]).read_text(encoding="utf-8"))
db_file = work / "database" / "crosscheck.db"
if not db_file.exists():
    db_file = work / "crosscheck.db"            # data folders made before version 1.0
con = sqlite3.connect(db_file); con.row_factory = sqlite3.Row
has_name = "customer_name" in [r[1] for r in con.execute("pragma table_info(documents)")]
name = "d.customer_name" if has_name else "c.name"     # workspaces made before 2026-12-08 lack the column
rows = con.execute(f"""select o.type, o.check_status, {name} as customer_name, t.value, t.unit, t.calendar
                      from obligations o join documents d on d.id = o.document_id
                      left join customers c on c.id = d.customer_id
                      left join timing t on t.obligation_id = o.id""").fetchall()
by = collections.defaultdict(list)
for r in rows:
    by[((r["customer_name"] or "").lower(), r["type"])].append(r)


def same_value(o, r):
    if o["unit"] == "promptly":
        return r["value"] is None
    if o["value"] == 0:
        return r["value"] in (None, 0)
    if r["value"] != o["value"]:
        return False
    if o["unit"] == "business days":
        return r["calendar"] == "business"
    return (r["unit"] or "").rstrip("s") == o["unit"].rstrip("s")


written = found = value_differs = 0
missing = []
for item in manifest["items"]:
    if item["kind"] not in ("contract", "dpa", "amendment"):
        continue
    for o in item["obligations"]:
        written += 1
        cands = by.get((item["customer"].lower(), o["type"]), [])
        if not cands:
            missing.append({"file": item["file"], **o}); continue
        if "unit" in o and not any(same_value(o, r) for r in cands):
            value_differs += 1
            missing.append({"file": item["file"], **o, "extracted": [(r["value"], r["unit"], r["calendar"]) for r in cands]})
            continue
        found += 1
names = {i["customer"] for i in manifest["items"] if i.get("customer")}
customers_in_db = con.execute("select count(*) from customers").fetchone()[0]
out = {"clauses_written": written, "found_same_type_and_value": found, "type_found_value_differs": value_differs,
       "not_found": written - found - value_differs, "customers_in_manifest": len(names), "customers_in_database": customers_in_db,
       "open_review_items": dict(collections.Counter(r[0] for r in con.execute("select kind from review_items where status = 'open'"))),
       "misses": missing}
print(json.dumps(out, indent=1))
