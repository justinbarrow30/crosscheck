"""Screenshots of the running application for the showcase page (docs/).

Drives a separate, headless Chrome (nothing appears on screen, nothing but the
page is captured) at a fixed 1280 x 800 page size, 2x pixel density.

Needs two Crosscheck servers running on fictional data (python -m crosscheck with
CROSSCHECK_PORT and CROSSCHECK_DATA_DIR set): 8771 on a data folder holding the
imported 100-file benchmark, 8770 on one holding the demo Knowledge Base and
questionnaires. Images are written to docs/img/.

Run: python scripts/screenshots.py [filter|kb|review|import|query|source ...]
"""
import base64
import json
import pathlib
import subprocess
import sys
import tempfile
import time
import urllib.request

import websocket

CHROME = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
PORT = 9334
W, H, SCALE = 1280, 800, 2
OUT = pathlib.Path(__file__).resolve().parent.parent / "docs" / "img"
BENCH, DEMO = "http://localhost:8771", "http://localhost:8770"


class Page:
    def __init__(self):
        self.profile = tempfile.mkdtemp(prefix="crosscheck-shots-")
        self.proc = subprocess.Popen([CHROME, "--headless=new", f"--user-data-dir={self.profile}",
                                      f"--remote-debugging-port={PORT}", "--no-first-run", "--hide-scrollbars",
                                      f"--window-size={W},{H}", "about:blank"])
        for _ in range(60):
            try:
                tabs = json.load(urllib.request.urlopen(f"http://127.0.0.1:{PORT}/json"))
                page = next(t for t in tabs if t["type"] == "page")
                break
            except Exception:
                time.sleep(0.5)
        self.ws = websocket.create_connection(page["webSocketDebuggerUrl"], timeout=180, suppress_origin=True)
        self.n = 0
        self.cmd("Page.enable"); self.cmd("Runtime.enable")
        self.cmd("Emulation.setDeviceMetricsOverride", width=W, height=H, deviceScaleFactor=SCALE, mobile=False)

    def cmd(self, method, **params):
        self.n += 1; my = self.n
        self.ws.send(json.dumps({"id": my, "method": method, "params": params}))
        while True:
            msg = json.loads(self.ws.recv())
            if msg.get("id") == my:
                if "error" in msg:
                    raise RuntimeError(f"{method}: {msg['error']}")
                return msg.get("result", {})

    def js(self, expr):
        r = self.cmd("Runtime.evaluate", expression=expr, awaitPromise=True, returnByValue=True)
        if "exceptionDetails" in r:
            raise RuntimeError(r["exceptionDetails"].get("exception", {}).get("description", r["exceptionDetails"]))
        return r.get("result", {}).get("value")

    def goto(self, url):
        self.cmd("Page.navigate", url=url)
        time.sleep(1.5)
        self.js("localStorage.setItem('reviewer', 'Demo Reviewer')")   # read when the page draws name boxes
        self.cmd("Page.reload")
        time.sleep(2.5)

    def wait(self, expr, timeout=120):
        end = time.time() + timeout
        while time.time() < end:
            if self.js(f"!!({expr})"):
                return
            time.sleep(0.4)
        raise TimeoutError(expr)

    def shot(self, name):
        time.sleep(0.8)
        data = self.cmd("Page.captureScreenshot", format="png")["data"]
        OUT.mkdir(parents=True, exist_ok=True)
        (OUT / f"{name}.png").write_bytes(base64.b64decode(data))
        print("saved", OUT / f"{name}.png")

    def close(self):
        try:
            self.cmd("Browser.close")
        except Exception:
            pass
        self.proc.wait(timeout=15)


def import_shot(p):
    """Bulk import results, organized (the 100-file benchmark workspace)."""
    p.goto(BENCH)
    p.js("document.getElementById('t-docs').click()")
    p.wait("document.querySelector('#results .stats')")
    p.js("""(() => { const h = [...document.querySelectorAll('#tab-docs > h2')].find(x => /Add documents/.test(x.textContent));
                     h.scrollIntoView({block: 'start'}); window.scrollBy(0, -16); })()""")
    p.shot("1-import")


def query_shot(p):
    """A question in plain English, and the register narrowed to the answer."""
    p.goto(BENCH)
    p.wait("document.querySelector('#regtable tr')")
    p.js("""(() => { document.getElementById('ask').value = 'Which customers must we notify of a breach within 24 hours?';
                     document.querySelector('#askform button[type=submit]').click(); })()""")
    p.wait("document.querySelector('#askresult b, #askresult .bad')", 60)
    if p.js("!!document.querySelector('#askresult .bad')"):
        raise RuntimeError("the question was refused: " + p.js("document.getElementById('askresult').innerText"))
    time.sleep(1.5)
    # The chips above already show every filter the question set; fold the advanced
    # filter controls so more result rows fit on screen.
    p.js("document.getElementById('adv').open = false; window.scrollTo(0, 0)")
    p.shot("2-query")


def source_shot(p):
    """An open record with its original passage highlighted."""
    query_shot_state = "document.querySelector('#regtable tr.row')"
    p.wait(query_shot_state)
    p.js("document.querySelector('#regtable tr.row').click()")
    p.wait("document.getElementById('panel').open && document.querySelector('#pbody mark')")
    time.sleep(1)
    p.js("""(() => { const m = document.querySelector('#pbody mark'); const body = document.querySelector('#panel');
                     m.scrollIntoView({block: 'center'}); })()""")
    p.shot("3-source")


def filter_shot(p):
    """The register filtered by one customer: each commitment with its type, timing, scope and source."""
    p.goto(BENCH)
    p.wait("document.querySelector('#regtable tr.row')")
    p.js("""(() => { const s = document.getElementById('f-customer'); s.value = '25';
                     s.dispatchEvent(new Event('change')); })()""")
    p.wait("/^9 obligations/.test(document.getElementById('counts').innerText)", 30)
    p.js("""(() => { document.getElementById('f-customer').scrollIntoView({block: 'start'}); window.scrollBy(0, -20); })()""")
    p.shot("7-filter")


def kb_shot(p):
    """The Knowledge Base: approved documents with their kind and scope, and reusable answers."""
    p.goto(DEMO)
    p.js("document.getElementById('t-docs').click(); showSub('kb')")
    p.wait("document.querySelector('#kb table')")
    p.js("""(() => { document.querySelector('#tab-docs .subnav').scrollIntoView({block: 'start'}); window.scrollBy(0, -12); })()""")
    p.shot("5-knowledge-base")


def review_shot(p):
    """A drafted questionnaire: answer statuses, the contract check, export, and a policy-only answer flagged."""
    p.goto(DEMO)
    p.js("document.getElementById('t-quest').click()")
    p.wait("document.querySelector('#qlist tr.row')")
    qid = p.js("""(async () => { const d = await (await fetch('/api/questionnaires')).json();
                    return d.questionnaires.find(q => /harbor/.test(q.name) && q.loaded_by === 'Demo Reviewer').id; })()""")
    p.js(f"openQuestionnaire({qid})")
    p.wait("document.querySelector('#qcards article')")
    p.js("""(() => { const h = document.querySelector('#qview h2'); h.scrollIntoView({block: 'start'}); window.scrollBy(0, -12); })()""")
    p.shot("6-questionnaire-review")


SHOTS = {"filter": filter_shot, "kb": kb_shot, "review": review_shot, "import": import_shot, "query": query_shot, "source": source_shot}

if __name__ == "__main__":
    wanted = sys.argv[1:] or list(SHOTS)
    page = Page()
    try:
        for name in wanted:
            if name == "source" and "query" not in wanted:
                query_shot(page)
            SHOTS[name](page)
    finally:
        page.close()
