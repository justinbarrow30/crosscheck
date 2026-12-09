"""Save a contact sheet of frames from a recorded video, to check it by eye.

    python demo/frames.py demo/videos/3-bulk-import.mp4 out.png
"""
import json
import pathlib
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).parent))
from recorder import Demo  # noqa: E402

video, out = pathlib.Path(sys.argv[1]).resolve(), sys.argv[2]
FULL = len(sys.argv) > 3          # one full-size frame at this many seconds
d = Demo(video.as_uri(), str(pathlib.Path(__file__).parent.parent / "bench" / "runs" / "chrome-frames"))
time.sleep(2)
d.js(f"""document.body.innerHTML = '<video id=v src={json.dumps(video.as_uri())} muted style="display:none"></video><canvas id=c width=1280 height=800></canvas>';
document.body.style.margin = 0""")
d.wait_for("document.getElementById('v').readyState >= 1", 30)
# Play from the start, as a viewer would, and grab frames as it plays (seeking in a
# recorded MP4 without an index can show garbage that a viewer never sees).
d.js("document.getElementById('v').play()")
time.sleep(0.3)
duration = None
grab = [float(sys.argv[3])] if FULL else None
shots, start = 0, time.time()
while True:
    state = d.js("(() => { const v = document.getElementById('v'); return [v.currentTime, v.ended, v.duration]; })()")
    now, ended, dur = state
    if grab is None and dur and dur != float("inf"):
        grab = [f * dur for f in (0.08, 0.25, 0.42, 0.58, 0.75, 0.92)]
    if grab is None and time.time() - start > 1.5:          # length unknown: one frame every 6 s
        grab = [1 + 6 * k for k in range(6)]
    if grab and shots < len(grab) and now >= grab[shots]:
        i = shots
        if FULL:
            d.js("document.getElementById('c').getContext('2d').drawImage(document.getElementById('v'), 0, 0, 1280, 800)")
        else:
            d.js(f"""(() => {{ const c = document.getElementById('c').getContext('2d'), v = document.getElementById('v');
                c.drawImage(v, {(i % 3) * 426}, {(i // 3) * 266}, 426, 266); c.fillStyle = '#ff0'; c.font = 'bold 16px sans-serif';
                c.fillText(v.currentTime.toFixed(1) + ' s', {(i % 3) * 426 + 6}, {(i // 3) * 266 + 20}); }})()""")
        shots += 1
    if ended or (grab and shots >= len(grab)) or time.time() - start > 120:
        duration = now
        break
    time.sleep(0.05)
if FULL:
    d.cmd("Emulation.setDeviceMetricsOverride", width=1280, height=800, deviceScaleFactor=1, mobile=False)
    d.shot(out); print(f"frame at {duration:.1f} s"); d.close(); sys.exit()
d.cmd("Emulation.setDeviceMetricsOverride", width=1280, height=532, deviceScaleFactor=1, mobile=False)
d.shot(out)
print(f"duration {duration:.1f} s")
d.close()
