"""Measure one import of a benchmark drop through the real app.

    python scripts/benchmark/run_bench.py bench/bench_100.zip --workspace <empty folder> --cache <folder> --label first_100

Runs the FastAPI app in this process (same code path as the browser: POST
/api/upload, then the background import thread), against its own workspace
(database + stored files) and its own model-answer cache, so a "first-time"
run starts with nothing saved and a "cached" run is clearly labelled as such.
Writes docs/benchmark/results_<label>.json.
"""
import argparse
import json
import os
import pathlib
import platform
import statistics
import sys
import threading
import time
import zipfile

REPO = pathlib.Path(__file__).resolve().parents[2]
ap = argparse.ArgumentParser()
ap.add_argument("zip"); ap.add_argument("--workspace", required=True); ap.add_argument("--cache", required=True)
ap.add_argument("--label", required=True); ap.add_argument("--asks", type=int, default=3)
args = ap.parse_args()
os.environ["CROSSCHECK_DATA_DIR"] = str(pathlib.Path(args.workspace).resolve())
os.environ["CROSSCHECK_CACHE"] = str(pathlib.Path(args.cache).resolve())
cache_before = len(list(pathlib.Path(args.cache).glob("*.json"))) if pathlib.Path(args.cache).exists() else 0
assert not (pathlib.Path(args.workspace) / "crosscheck.db").exists(), "workspace must be empty"
sys.path.insert(0, str(REPO))

from fastapi.testclient import TestClient  # noqa: E402
from crosscheck import app as appmod  # noqa: E402
from crosscheck import db  # noqa: E402

import ctypes
from ctypes import wintypes


class _Counters(ctypes.Structure):
    _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD)] +                [(n, ctypes.c_size_t) for n in ("PeakWorkingSetSize", "WorkingSetSize", "QuotaPeakPagedPoolUsage",
                "QuotaPagedPoolUsage", "QuotaPeakNonPagedPoolUsage", "QuotaNonPagedPoolUsage", "PagefileUsage", "PeakPagefileUsage")]


def peak_memory_mb():
    """Peak working set of this process (Windows), read from the operating system."""
    c = _Counters(); c.cb = ctypes.sizeof(c)
    k32 = ctypes.windll.kernel32
    k32.GetCurrentProcess.restype = wintypes.HANDLE
    k32.K32GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(_Counters), wintypes.DWORD]
    k32.K32GetProcessMemoryInfo(k32.GetCurrentProcess(), ctypes.byref(c), c.cb)
    return round(c.PeakWorkingSetSize / 2**20)


def ram_gb():
    class M(ctypes.Structure):
        _fields_ = [("l", wintypes.DWORD), ("load", wintypes.DWORD)] + [(n, ctypes.c_ulonglong) for n in "abcdefg"]
    m = M(); m.l = ctypes.sizeof(m); ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
    return round(m.a / 2**30, 1)

client = TestClient(appmod.app).__enter__()     # runs the app's startup (creates tables, resumes imports)
zpath = pathlib.Path(args.zip)
data = zpath.read_bytes()
with zipfile.ZipFile(zpath) as z:
    entries = z.infolist()
manifest_path = zpath.with_name(zpath.stem + "_manifest.json")
manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.exists() else None


t0 = time.perf_counter()
res = client.post("/api/upload", files=[("files", (zpath.name, data, "application/zip"))])
assert res.status_code == 200, res.text
intake = time.perf_counter() - t0
job_id = res.json()["job"]

stages, last, first_result, first_result_rows = [], None, None, 0
while True:
    job = client.get(f"/api/job/{job_id}").json()
    now = time.perf_counter() - t0
    if job["stage"] != last:
        stages.append({"stage": job["stage"], "at_s": round(now, 2)}); last = job["stage"]
    if first_result is None:
        rows = client.get("/api/register").json()["rows"]
        if rows:
            first_result, first_result_rows = now, len(rows)
    if job["state"] != "running":
        break
    time.sleep(0.5)
total = time.perf_counter() - t0
if first_result is None and client.get("/api/register").json()["rows"]:
    first_result = total

# ---- what was processed
with db.open_db() as con:
    docs = con.execute("select count(*), sum(length(text)) from documents").fetchone()
    pages = con.execute("select count(*), sum(readable = 0) from pages").fetchone()
    obligations = dict(con.execute("select check_status, count(*) from obligations group by 1").fetchall())
    open_review = con.execute("select count(*) from review_items where status = 'open'").fetchone()[0]
    customers = con.execute("select count(*) from customers").fetchone()[0]

# ---- query response times (database only; no model calls)
def timed(url, n=30):
    ts = []
    for _ in range(n):
        a = time.perf_counter(); r = client.get(url); ts.append((time.perf_counter() - a) * 1000)
        assert r.status_code == 200, (url, r.text)
    return {"median_ms": round(statistics.median(ts), 1), "p95_ms": round(sorted(ts)[int(0.95 * len(ts)) - 1], 1),
            "rows": len(r.json().get("rows", [])) if isinstance(r.json(), dict) else None}
queries = {
    "register, no filter": timed("/api/register"),
    "register, type=breach_notification": timed("/api/register?type=breach_notification"),
    "register, breach at most 48 hours": timed("/api/register?type=breach_notification&t_op=at_most&t_value=48&t_unit=hours"),
    "register, regions only EU": timed("/api/register?type=data_location&r_match=only&regions=EU"),
    "register, words 'subprocessor'": timed("/api/register?q=subprocessor"),
    "coverage summary": timed("/api/coverage", 10),
}
asks = []
for q in ["Which customers did we promise breach notice within 24 hours or less?",
          "Which customers require their data to stay only in the EU?",
          "Which contracts let us keep prompts for more than 30 days?"][:args.asks]:
    a = time.perf_counter(); r = client.post("/api/ask", json={"question": q})
    asks.append({"question": q, "seconds_to_filters_incl_model_call": round(time.perf_counter() - a, 2), "status": r.status_code,
                 "filters": r.json().get("described", r.json()) if r.status_code == 200 else r.text[:200]})

# ---- sorting checked against the manifest
sorting = None
if manifest and job["state"] == "done":
    truth = {f"{zpath.name} > {m['file']}": m for m in manifest["items"]}
    same = {"contract": {"contract", "dpa", "amendment"}, "dpa": {"dpa", "contract"}, "amendment": {"amendment", "contract", "dpa"},
            "questionnaire": {"questionnaire"}, "policy": {"policy"}, "trust": {"trust", "policy"}, "other": {"other"}}
    right, wrong, cust_right, cust_total = 0, [], 0, 0
    for f in job["files"]:
        m = truth.get(f["name"])
        if not m or m["kind"] not in same:
            continue
        if f["label"] in same[m["kind"]]:
            right += 1
        else:
            wrong.append({"file": m["file"], "is": m["kind"], "sorted_as": f["label"]})
        if m.get("customer") and m["kind"] != "other":
            cust_total += 1
            cust_right += (f["customer"] or "").lower() == m["customer"].lower()
    sorting = {"label_matches": right, "label_mismatches": wrong, "customer_matches": cust_right, "customer_checked": cust_total}

model = job.get("model", {})
PRICE = {"claude-sonnet-5-5": (2.00, 10.00), "claude-haiku-5-5": (0.10, 0.50)}   # USD per million tokens, input/output
cost = {m: round(u["input_tokens"] / 1e6 * PRICE[m][0] + u["output_tokens"] / 1e6 * PRICE[m][1], 4)
        for m, u in model.get("by_model", {}).items()}
out = {
    "label": args.label, "zip": zpath.name,
    "cache": {"saved_answers_before": cache_before,
              "saved_answers_after": len(list(pathlib.Path(args.cache).glob("*.json")))},
    "received": {"files_in_zip": len([e for e in entries if not e.is_dir()]),
                 "compressed_bytes": len(data), "expanded_bytes": sum(e.file_size for e in entries)},
    "job_state": job["state"], "job_error": job.get("error"),
    "coverage": job.get("coverage"),
    "processed": {"unique_documents": docs[0], "text_characters": docs[1], "pages": pages[0], "unreadable_pages": pages[1],
                  "customers": customers, "obligations": obligations, "open_review_items": open_review,
                  "skipped": job.get("skipped")},
    "times_s": {"intake_upload_and_unzip": round(intake, 2), "total_import": round(total, 2),
                "first_useful_result": round(first_result, 2) if first_result else None,
                "first_result_rows": first_result_rows, "stages": stages},
    "model": {"calls": model.get("calls"), "reused_from_cache": model.get("reused"), "tokens": model.get("tokens"),
              "by_model": model.get("by_model"), "cost_usd": cost, "cost_usd_total": round(sum(cost.values()), 4)},
    "queries": queries, "asks": asks, "sorting_vs_manifest": sorting,
    "peak_process_memory_mb": peak_memory_mb(),
    "machine": {"platform": platform.platform(), "python": platform.python_version(), "cpu": platform.processor(),
                "logical_cpus": os.cpu_count(),
                "ram_gb": ram_gb(),
                "import_workers": 4},
}
(REPO / "docs" / "benchmark" / f"results_{args.label}.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
print(json.dumps({k: out[k] for k in ("job_state", "times_s", "model", "processed")}, indent=1)[:3000])
