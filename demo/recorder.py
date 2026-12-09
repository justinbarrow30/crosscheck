"""Record a browser demo of Crosscheck as an MP4, with a visible cursor and captions.

Starts a separate Chrome with a temporary profile, drives it over the Chrome
DevTools Protocol, and records the tab with the browser's own screen recorder
(getDisplayMedia + MediaRecorder). The video is passed back to Python and
written to disk; nothing is downloaded.

Recording can be paused for long waits. Every pause is shown in the video as a
caption that states the real time that was cut.
"""
import base64
import json
import os
import pathlib
import subprocess
import tempfile
import time
import urllib.request

import websocket

CHROME = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
W, H = 1280, 800
SHARE_BAR = 56
# VP9 in MP4: Chrome's H.264 encoder produced garbled video on this machine (2026-12-08).
CODECS = os.environ.get("DEMO_CODECS", "video/mp4;codecs=vp9,video/webm;codecs=vp9")

OVERLAY = r"""
(() => {
  if (window.__demo) return;
  const css = document.createElement('style');
  css.textContent = `
    #demo-cursor { position:fixed; inset:auto; left:0; top:0; width:26px; height:26px; margin:0; padding:0; border:0; background:none;
      overflow:visible; pointer-events:none; transition: transform .7s cubic-bezier(.4,.1,.2,1); z-index:2147483647; }
    #demo-cursor svg { filter: drop-shadow(0 1px 2px rgba(0,0,0,.6)); }
    #demo-cursor.click::after { content:''; position:absolute; left:-12px; top:-12px; width:24px; height:24px; border-radius:50%;
      border:3px solid #5fd4a6; animation: demo-ring .45s ease-out forwards; }
    @keyframes demo-ring { from { transform:scale(.4); opacity:1 } to { transform:scale(1.6); opacity:0 } }
    #demo-caption { position:fixed; inset:auto; left:50%; bottom:22px; transform:translateX(-50%); margin:0; max-width:1100px;
      background:#0a0e14; color:#fff; font:600 19px/1.35 system-ui, sans-serif; padding:10px 20px; border-radius:10px;
      border:1px solid rgba(255,255,255,.25); pointer-events:none; text-align:center; z-index:2147483647; }
    #demo-caption small { display:block; font-weight:400; font-size:15px; color:#cfd8e3; }
    #demo-caption:empty { display:none; }`;
  document.head.append(css);
  const cur = document.createElement('div'); cur.id = 'demo-cursor'; cur.popover = 'manual';
  cur.innerHTML = '<svg width="26" height="26" viewBox="0 0 24 24"><path d="M3 2l7 19 2.6-7.4L20 11z" fill="#fff" stroke="#111" stroke-width="1.4" stroke-linejoin="round"/></svg>';
  const cap = document.createElement('div'); cap.id = 'demo-caption'; cap.popover = 'manual';
  document.body.append(cur, cap);
  const raise = () => { for (const e of [cur, cap]) { try { e.hidePopover(); } catch (_) {} e.showPopover(); } };
  raise();
  // A dialog opened later sits above popovers opened earlier, so lift the overlay again whenever one opens.
  new MutationObserver(() => setTimeout(raise, 0)).observe(document.body, {subtree: true, attributes: true, attributeFilter: ['open']});
  window.__demo = {
    raise,
    move(x, y) { cur.style.transform = `translate(${x}px, ${y}px)`; },
    click() { cur.classList.remove('click'); void cur.offsetWidth; cur.classList.add('click'); },
    caption(html) { cap.innerHTML = html; raise(); },
  };
  window.__demo.move(640, 400);
})();
"""

RECORDER = r"""
(async () => {
  const stream = await navigator.mediaDevices.getDisplayMedia({video: {frameRate: 30, width: %d, height: %d, resizeMode: 'crop-and-scale'},
                                                               audio: false, preferCurrentTab: true, selfBrowserSurface: 'include'});
  const surface = stream.getVideoTracks()[0].getSettings().displaySurface;
  if (surface !== 'browser') { stream.getTracks().forEach(t => t.stop()); throw new Error('capture is ' + surface + ', not this tab; refusing to record'); }
  const type = %s.split(',').find(t => MediaRecorder.isTypeSupported(t));
  const rec = new MediaRecorder(stream, {mimeType: type, videoBitsPerSecond: 6_000_000});
  window.__rec = {rec, chunks: [], type, stream};
  rec.ondataavailable = e => e.data.size && window.__rec.chunks.push(e.data);
  rec.start(1000);
  return type;
})()
""" % (W, H, json.dumps(CODECS))


def close_leftover():
    """A recording browser left open by an earlier failed run would be reused by mistake."""
    try:
        v = json.load(urllib.request.urlopen("http://127.0.0.1:9333/json/version", timeout=2))
    except Exception:
        return
    ws = websocket.create_connection(v["webSocketDebuggerUrl"], suppress_origin=True)
    ws.send(json.dumps({"id": 1, "method": "Browser.close"})); ws.close()
    time.sleep(2)


class Demo:
    def __init__(self, url, profile=None):
        close_leftover()
        self.profile = profile or tempfile.mkdtemp(prefix="crosscheck-rec-")
        self.proc = subprocess.Popen([
            CHROME, f"--user-data-dir={self.profile}", "--remote-debugging-port=9333", "--no-first-run",
            "--no-default-browser-check", f"--window-size={W},{H + 140}", "--window-position=40,40",
            # Capture only this tab, accepted without a prompt. (Do not add --use-fake-ui-for-media-stream:
            # it picks the whole screen instead of the tab.)
            "--auto-accept-this-tab-capture", "--disable-features=Translate", "--hide-crash-restore-bubble",
            "--force-device-scale-factor=1", url])
        for _ in range(60):
            try:
                tabs = json.load(urllib.request.urlopen("http://127.0.0.1:9333/json"))
                page = next(t for t in tabs if t["type"] == "page")
                break
            except Exception:
                time.sleep(0.5)
        self.ws = websocket.create_connection(page["webSocketDebuggerUrl"], timeout=120, suppress_origin=True)
        self.n = 0
        self.cmd("Page.enable"); self.cmd("Runtime.enable"); self.cmd("DOM.enable")
        # The window size sets the page size. (An emulated size garbles tab capture.)
        self.cmd("Browser.setWindowBounds", windowId=self.cmd("Browser.getWindowForTarget")["windowId"],
                 bounds={"width": W + 16, "height": H + 95})
        self.cut_total = 0.0

    # ---- protocol
    def cmd(self, method, **params):
        self.n += 1; my = self.n
        self.ws.send(json.dumps({"id": my, "method": method, "params": params}))
        while True:
            msg = json.loads(self.ws.recv())
            if msg.get("id") == my:
                if "error" in msg:
                    raise RuntimeError(f"{method}: {msg['error']}")
                return msg.get("result", {})

    def js(self, expr, gesture=False):
        r = self.cmd("Runtime.evaluate", expression=expr, awaitPromise=True, returnByValue=True, userGesture=gesture)
        if "exceptionDetails" in r:
            raise RuntimeError(f"JS error: {r['exceptionDetails'].get('exception', {}).get('description', r['exceptionDetails'])}")
        return r.get("result", {}).get("value")

    # ---- page
    def goto(self, url):
        self.cmd("Page.navigate", url=url); time.sleep(2.5); self.overlay()

    def overlay(self):
        self.js(OVERLAY)

    def wait_for(self, expr, timeout=600, every=0.5):
        end = time.time() + timeout
        while time.time() < end:
            if self.js(expr):
                return True
            time.sleep(every)
        raise TimeoutError(expr)

    def center(self, selector):
        box = self.js(f"""(() => {{ const e = document.querySelector({json.dumps(selector)});
            if (!e) return null; e.scrollIntoView({{block: 'center', behavior: 'smooth'}}); return true; }})()""")
        if not box:
            raise LookupError(selector)
        time.sleep(0.6)
        return self.js(f"""(() => {{ const r = document.querySelector({json.dumps(selector)}).getBoundingClientRect();
            return [r.left + Math.min(r.width / 2, 60), r.top + r.height / 2]; }})()""")

    def point(self, selector, pause=0.9):
        x, y = self.center(selector)
        self.js(f"window.__demo.move({x}, {y})"); time.sleep(pause)
        return x, y

    def click(self, selector, pause=0.6):
        x, y = self.point(selector)
        self.js("window.__demo.click()")
        for kind in ("mousePressed", "mouseReleased"):
            self.cmd("Input.dispatchMouseEvent", type=kind, x=x, y=y, button="left", clickCount=1)
        time.sleep(pause)

    def type(self, text, delay=0.045):
        for ch in text:
            self.cmd("Input.insertText", text=ch); time.sleep(delay)

    def key(self, key="Enter", code="Enter", vk=13):
        for kind in ("keyDown", "keyUp"):
            self.cmd("Input.dispatchKeyEvent", type=kind, key=key, code=code, windowsVirtualKeyCode=vk)

    def select(self, selector, value):
        self.click(selector, 0.3)
        self.js(f"""(() => {{ const s = document.querySelector({json.dumps(selector)}); s.value = {json.dumps(value)};
            s.dispatchEvent(new Event('change', {{bubbles: true}})); s.blur(); }})()""")
        time.sleep(0.8)

    def upload(self, selector, paths):
        doc = self.cmd("DOM.getDocument", depth=1)
        node = self.cmd("DOM.querySelector", nodeId=doc["root"]["nodeId"], selector=selector)["nodeId"]
        self.cmd("DOM.setFileInputFiles", nodeId=node, files=[str(pathlib.Path(p).resolve()) for p in paths])

    def caption(self, text, sub=""):
        html = text + (f"<small>{sub}</small>" if sub else "")
        self.js(f"window.__demo.caption({json.dumps(html)})")

    def scroll(self, selector, block="start"):
        self.js(f"document.querySelector({json.dumps(selector)}).scrollIntoView({{block: '{block}', behavior: 'smooth'}})")
        time.sleep(1.0)

    def shot(self, path):
        data = self.cmd("Page.captureScreenshot", format="png")["data"]
        pathlib.Path(path).write_bytes(base64.b64decode(data))

    # ---- recording
    def start(self):
        self.overlay()
        # While a tab is shared Chrome shows a 56-pixel "sharing this tab" bar (measured on
        # this machine), which makes the page shorter. Enlarge the window first: the recorder
        # must never see a size change, or the video is garbled.
        win = self.cmd("Browser.getWindowForTarget")["windowId"]
        self.cmd("Browser.setWindowBounds", windowId=win, bounds={"width": W + 16, "height": H + 95 + SHARE_BAR})
        time.sleep(1.0)
        kind = self.js(RECORDER, gesture=True)
        self.kind = kind
        time.sleep(1.0)
        self.page_size = self.js("[innerWidth, innerHeight]")
        return kind

    def pause(self):
        self.js("window.__rec.rec.pause()")
        self.paused_at = time.time()

    def resume(self):
        self.js("window.__rec.rec.resume()")
        cut = time.time() - self.paused_at
        self.cut_total += cut
        return cut

    def stop(self, out_path):
        b64 = self.js("""(async () => { const r = window.__rec; await new Promise(res => { r.rec.onstop = res; r.rec.stop(); });
            r.stream.getTracks().forEach(t => t.stop());
            const blob = new Blob(r.chunks, {type: r.type}); const buf = new Uint8Array(await blob.arrayBuffer());
            let s = ''; for (let i = 0; i < buf.length; i += 0x8000) s += String.fromCharCode.apply(null, buf.subarray(i, i + 0x8000));
            return btoa(s); })()""")
        data = base64.b64decode(b64)
        ext = ".mp4" if "mp4" in self.kind else ".webm"
        out = pathlib.Path(out_path).with_suffix(ext)
        out.write_bytes(data)
        return out, len(data)

    def close(self):
        try:
            self.cmd("Browser.close")
        except Exception:
            pass
        self.proc.wait(timeout=15)
