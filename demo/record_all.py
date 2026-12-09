"""The four demo recordings. Run one at a time:

    python demo/record_all.py query    http://localhost:8771
    python demo/record_all.py evidence http://localhost:8771
    python demo/record_all.py import   http://localhost:8771  bench/bench_100.zip  bench/results_first_100.json
    python demo/record_all.py questionnaire http://localhost:8770

Videos and screenshots go to demo/videos and demo/screenshots.
"""
import json
import pathlib
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).parent))
from recorder import Demo  # noqa: E402

HERE = pathlib.Path(__file__).parent
VID, SHOT = HERE / "videos", HERE / "screenshots"
VID.mkdir(exist_ok=True); SHOT.mkdir(exist_ok=True)
PROFILE = str(HERE.parent / "bench" / "runs" / "chrome-profile")
REVIEWER = "Demo Reviewer"


def finish(d, name, started):
    out, size = d.stop(VID / name)
    secs = time.time() - started - d.cut_total
    print(f"{out.name}: {size:,} bytes, about {secs:.0f} s of video, {d.cut_total:.0f} s cut")
    return out


def query(base):
    d = Demo(base, PROFILE); time.sleep(3); d.overlay()
    d.js("localStorage.setItem('reviewer', '')")
    t = time.time(); d.start()
    d.caption("1 · Ask the register a question", "Obligations from 100 fictional contracts, DPAs, amendments and questionnaires")
    time.sleep(2.5)
    d.click("#ask")
    d.type("Which customers must we notify of a breach within 24 hours or less?")
    d.click("#askform button[type=submit]", 0.3)
    d.caption("The model turns the question into filters", "Code checks every filter against your words; the rows come from the database")
    d.wait_for("document.querySelector('#askresult .chip, #askresult button') !== null", 60)
    time.sleep(1.2)
    d.point("#askresult", 1.8)
    d.caption("The interpreted filters stay visible and editable")
    d.point("#f-type", 1.2); d.point("#adv summary", 1.0)
    d.scroll("#counts")
    d.caption("Matching customers, each with its source and check status")
    d.point("#regtable tr.row td", 1.4)
    d.point("#regtable tr.row td.src", 1.6)
    d.scroll("#regtable h2", "center") if d.js("!!document.querySelector('#regtable h2')") else None
    if d.js("!!document.querySelector('#regtable h2')"):
        d.caption("Terms code cannot compare (business days, “promptly”) are listed, not dropped")
        time.sleep(2.5)
    d.scroll("#adv", "center")
    d.caption("Change a filter directly: now within 48 hours")
    d.click("#f-tval", 0.3)
    d.js("const i = document.querySelector('#f-tval'); i.value = ''; i.focus()")
    d.type("48", 0.15)
    d.js("document.querySelector('#f-tval').dispatchEvent(new Event('change', {bubbles: true}))")
    time.sleep(1.5)
    d.scroll("#counts")
    d.point("#counts", 2.0)
    d.shot(SHOT / "1-query.png")
    d.caption("")
    out = finish(d, "1-query", t); d.close(); return out


def evidence(base):
    d = Demo(base, PROFILE); time.sleep(3); d.overlay()
    d.js("localStorage.setItem('reviewer', '')")
    d.js("document.querySelector('#f-type').value = 'breach_notification'; document.querySelector('#f-type').dispatchEvent(new Event('change', {bubbles: true}))")
    time.sleep(1.5)
    t = time.time(); d.start()
    d.caption("2 · Open an obligation and inspect its evidence")
    time.sleep(1.5)
    d.click("#regtable tr.row", 1.5)
    d.caption("Clearly marked: AI-extracted, not yet reviewed by a person", "“Source text matched” is a mechanical word check, not legal review or approval")
    d.point("#pbody .badges", 2.5)
    d.caption("The complete obligation, with its conditions and exceptions")
    d.js("document.querySelector('#pbody dl.fields').scrollIntoView({block: 'start', behavior: 'smooth'})"); time.sleep(2.5)
    d.caption("The exact quotation the record rests on")
    d.point("#pbody figure blockquote", 2.2)
    d.caption("The original document, with the passage highlighted")
    d.js("document.querySelector('#pbody pre.docview').scrollIntoView({block: 'center', behavior: 'smooth'})"); time.sleep(1.2)
    d.point("#pbody pre.docview mark:not(.other)", 2.8)
    d.caption("Source location and document version", "Section, character range, file fingerprint, size, when received, and from which import")
    d.js("[...document.querySelectorAll('#pbody h4')].find(h => h.textContent.startsWith('Source location')).scrollIntoView({block: 'start', behavior: 'smooth'})")
    time.sleep(3.2)
    d.caption("Validation and review status", "A person reviews here; their name is recorded with the decision")
    d.js("document.querySelector('#pbody .namefield').scrollIntoView({block: 'center', behavior: 'smooth'})"); time.sleep(1.5)
    d.point("#pbody .namefield input", 2.0)
    d.shot(SHOT / "2-evidence-review.png")
    d.js("document.querySelector('#pbody pre.docview').scrollIntoView({block: 'center'})"); time.sleep(0.5)
    d.shot(SHOT / "2-evidence-highlight.png")
    d.caption("")
    out = finish(d, "2-evidence", t); d.close(); return out


def bulk_import(base, zip_path, first_time_results):
    first = json.loads(pathlib.Path(first_time_results).read_text(encoding="utf-8"))
    ft = first["times_s"]["total_import"]
    d = Demo(base, PROFILE); time.sleep(3); d.overlay()
    t = time.time(); d.start()
    d.caption("3 · Bulk import: one zip of 100 files", "Programmatically generated fictional documents: contracts, DPAs, amendments, questionnaires, policies")
    time.sleep(2.5)
    d.click("#t-docs", 0.8)
    d.point("#drop", 1.0); d.js("window.__demo.click()")
    d.upload("#pick", [zip_path])
    d.caption("Reading, sorting by customer and kind, extracting obligations, checking quotes",
              f"CACHED: model answers are reused from the first-time run, which took {int(ft // 60)} min {int(ft % 60)} s for these files")
    start = time.time(); paused = False
    while not d.js("document.querySelector('#progress').style.display === 'none' && !!document.querySelector('#results .stats')"):
        if not paused and time.time() - start > 14:
            d.pause(); paused = True
        time.sleep(0.5)
    if paused:
        cut = d.resume()
        d.caption(f"Cut: {cut:.0f} s of processing not shown", f"This cached import took {time.time() - start:.0f} s in all")
        time.sleep(2.5)
    d.scroll("#results")
    d.caption("Every file accounted for", "Received, unique, exact duplicates, unreadable, customers, obligations, items for a person")
    d.point("#results .stats", 3.0)
    d.shot(SHOT / "3-import-summary.png")
    d.js("document.querySelector('#results table').scrollIntoView({block: 'start', behavior: 'smooth'})"); time.sleep(1.0)
    d.caption("Organized by customer")
    d.point("#results table td", 2.5)
    d.click("#t-register", 1.5)
    d.caption("The register, ready to query", "Coverage summary at the top; details on the Documents tab")
    d.point("#coverbar", 2.5)
    d.shot(SHOT / "3-register-after-import.png")
    d.caption("")
    out = finish(d, "3-bulk-import", t); d.close(); return out


def questionnaire(base):
    qfile = HERE.parent / "samples" / "meridian incoming questionnaire.txt"
    d = Demo(base, PROFILE); time.sleep(3); d.overlay()
    d.js(f"localStorage.setItem('reviewer', {json.dumps(REVIEWER)})")
    d.cmd("Browser.setDownloadBehavior", behavior="allow", downloadPath=str(VID))
    t = time.time(); d.start()
    d.caption("4 · Answer a customer questionnaire from sourced evidence", "A fictional 8-question questionnaire from Meridian Bank")
    time.sleep(2)
    d.click("#t-quest", 0.8)
    d.point("#q-file", 0.6); d.js("window.__demo.click()")
    d.upload("#q-file", [qfile])
    d.select("#q-customer", d.js("[...document.querySelectorAll('#q-customer option')].find(o => o.text.startsWith('Meridian')).value"))
    d.caption("Choosing the customer lets the drafts use that customer's own contract")
    d.click("#qload button[type=submit]", 0.5)
    d.wait_for("!!document.querySelector('#qcards article')", 120)
    time.sleep(1)
    d.caption("Questions found in the file, each checked word for word")
    d.scroll("#qview", "start"); time.sleep(1.2)
    d.click("#qview .qhead button.primary", 0.5)
    d.caption("Drafting answers: search, quote, check every quote and number (live model calls)")
    start = time.time(); time.sleep(5)
    d.pause()
    d.wait_for("!!document.querySelector('#qcons .cons b')", 600, 1.0)
    time.sleep(1)
    cut = d.resume()
    d.caption(f"Cut: {cut:.0f} s of drafting not shown", f"8 answers drafted and checked against Meridian's contract in {time.time() - start:.0f} s")
    time.sleep(2.5)
    d.scroll("#qcons", "start")
    d.caption("Every answer has a status; nothing is approved automatically", "Contract check: fixed rules, not a legal review")
    d.point("#qcounts", 1.6); d.point("#qcons", 2.2)
    sup = "#qcards article.s-supported"
    if d.js(f"!!document.querySelector('{sup}')"):
        d.scroll(sup, "start")
        d.caption("Supported: sources quoted, every quote and number found in them")
        d.point(f"{sup} .sources figure", 2.0)
        d.click(f"{sup} .sources figure", 1.5)
        d.caption("Each source opens with the passage highlighted")
        time.sleep(2.5)
        d.js("document.querySelector('#viewer').close()"); time.sleep(0.6)
        d.caption("A person approves; their name is recorded")
        d.click(f"{sup} .review button", 1.5)
    if d.js("!!document.querySelector('#qcards article.s-conflicting')"):
        d.scroll("#qcards article.s-conflicting", "start")
        d.caption("Conflicting: both sides quoted for a person to decide")
        time.sleep(3)
    if d.js("!!document.querySelector('#qcards article.s-not_found')"):
        d.scroll("#qcards article.s-not_found", "start")
        d.caption("Not found: left blank, with what was searched")
        time.sleep(2.8)
    d.shot(SHOT / "4-questionnaire.png")
    d.scroll("#qview", "start")
    d.caption("Export the draft for review", "Only approved answers go in the “Approved answer” column")
    d.click("#qview .qhead a", 1.2)
    d.js("""(async () => { const a = document.querySelector('#qview .qhead a'); const text = await (await fetch(a.href)).text();
        const rows = text.replace(/^\\ufeff/, '').trim().split(/\\r?\\n/).slice(0, 9).map(l => l.split(/,(?=(?:[^"]*"[^"]*")*[^"]*$)/).map(c => c.replace(/^"|"$/g, '').slice(0, 70)));
        const dlg = document.createElement('dialog'); dlg.style.cssText = 'max-width:1180px;font:12px system-ui;background:#fff;color:#111';
        dlg.innerHTML = '<b>Preview of the exported CSV (first columns)</b><table border=1 cellpadding=4 style="border-collapse:collapse;margin-top:8px">' +
          rows.map(r => '<tr>' + r.slice(0, 6).map(c => '<td>' + c.replace(/</g, '&lt;') + '</td>').join('') + '</tr>').join('') + '</table>';
        document.body.append(dlg); dlg.showModal(); })()""")
    time.sleep(4)
    d.shot(SHOT / "4-export-preview.png")
    d.caption("")
    out = finish(d, "4-questionnaire", t); d.close(); return out


if __name__ == "__main__":
    from recorder import close_leftover
    what, base = sys.argv[1], sys.argv[2]
    try:
        if what == "query": query(base)
        elif what == "evidence": evidence(base)
        elif what == "import": bulk_import(base, sys.argv[3], sys.argv[4])
        elif what == "questionnaire": questionnaire(base)
    finally:
        close_leftover()          # never leave the recording browser open after an error
