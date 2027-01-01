"""Check the running app the way a visitor meets it, in a headless browser.

Two checks, both against the local app started by ./scripts/dev.sh:

    play      Opens the demo page, presses "Play it for me" and watches the
              story bar until all seven steps are done. Prints each step with
              the seconds it took.

    screens   Opens every screen in light, dark and sunlight mode, at desktop
              and phone width. Reports anything that spills off the side of
              the screen, and any emoji in the text.

Both report console errors and failed requests, and both exit with 1 when
something is wrong, so they can be run before a pitch or a practice.

    backend/.venv/Scripts/python.exe scripts/check_demo.py play
    backend/.venv/Scripts/python.exe scripts/check_demo.py screens
    backend/.venv/Scripts/python.exe scripts/check_demo.py screens reports demo

(On Linux and macOS the Python is backend/.venv/bin/python.)

It needs Edge or Chrome on the machine, and nothing else: it talks to the
browser with the httpx and websockets packages the backend already installs.
Set BROWSER to the browser's path if it is not found. It signs in through
the demo roster, so the backend must run with PUBLIC_DEMO=1, and it only
ever opens http://localhost:5173 unless --site says otherwise.

"play" puts the demo data back to the start before it begins.
"""
import argparse
import base64
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx
from websockets.sync.client import connect

BROWSERS = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
]
ON_PATH = ["google-chrome", "chromium", "chromium-browser", "microsoft-edge", "msedge", "chrome"]

ROUTES = ["/dashboard", "/patients", "/patients/:id", "/visits", "/visits/enrol",
          "/visits/facility", "/transport", "/reports", "/reports?view=nutrition",
          "/settings", "/settings?view=voice", "/demo"]
SIZES = [("desk", 1280, 860, False), ("phone", 390, 844, True)]
# "sun" is sunlight mode, which sits over the light theme.
THEMES = ["light", "dark", "sun"]

# What is wrong with the page in front of us, as the page itself can tell.
PROBE = r"""
(() => {
  const iw = window.innerWidth
  const wide = []
  for (const el of document.querySelectorAll('body *')) {
    const r = el.getBoundingClientRect()
    if (r.width === 0 || r.height === 0) continue
    if (r.right > iw + 1 || r.left < -1) {
      if (wide.some(w => w.el.contains(el))) continue
      wide.push({ el, tag: el.tagName.toLowerCase(),
                  cls: String(el.className && el.className.baseVal !== undefined ? el.className.baseVal : el.className || '').slice(0, 60),
                  left: Math.round(r.left), right: Math.round(r.right),
                  text: (el.innerText || '').slice(0, 40).replace(/\s+/g, ' ') })
    }
  }
  // Something inside a scroller is off the side on purpose.
  const spills = wide.filter(w => {
    let p = w.el.parentElement
    while (p && p !== document.body) {
      const o = getComputedStyle(p).overflowX
      if (o === 'auto' || o === 'scroll' || o === 'hidden' || o === 'clip') return false
      p = p.parentElement
    }
    return true
  }).slice(0, 6).map(({ el, ...rest }) => rest)
  const text = document.body.innerText || ''
  const emoji = (text.match(/\p{Extended_Pictographic}/gu) || []).filter(c => !/[\u00a9\u00ae\u2122]/.test(c))
  return JSON.stringify({
    theme: document.documentElement.getAttribute('data-theme'),
    over: document.documentElement.scrollWidth - iw,
    spills, emoji: [...new Set(emoji)].join(' '),
  })
})()
"""

STORY = r"""
(() => {
  const steps = [...document.querySelectorAll('.story-steps li')]
  const next = document.querySelector('.story-next span')
  const chip = document.querySelector('.stage-chip')
  return JSON.stringify({
    done: steps.filter(li => li.classList.contains('done')).length,
    now: steps.findIndex(li => li.classList.contains('now')) + 1,
    total: steps.length,
    next: next ? next.innerText.replace(/\s+/g, ' ').slice(0, 150) : '',
    chip: chip ? chip.innerText.trim() : '',
    buttons: [...document.querySelectorAll('.story-next button')].map(b => b.innerText.trim()).filter(Boolean),
  })
})()
"""


def route_of(arg: str) -> str:
    """A route from the command line, with or without its leading slash.

    Git Bash on Windows rewrites an argument that starts with a slash into a
    path under its own folder, so "/demo" arrives as "C:/Program Files/Git/demo".
    """
    text = arg.replace("\\", "/")
    if re.match(r"^[A-Za-z]:/", text):
        text = text.split("/Git/", 1)[-1] if "/Git/" in text else text.rsplit("/", 1)[-1]
    return "/" + text.lstrip("/")


def find_browser() -> str:
    named = os.environ.get("BROWSER")
    if named and Path(named).exists():
        return named
    for path in BROWSERS:
        if Path(path).exists():
            return path
    for name in ON_PATH:
        found = shutil.which(name)
        if found:
            return found
    raise SystemExit("No Edge or Chrome found. Set BROWSER to the browser's path.")


class Tab:
    """One browser tab, spoken to over the DevTools protocol."""

    def __init__(self, ws_url):
        self._conn = connect(ws_url, max_size=None, open_timeout=20)
        self.ws = self._conn.__enter__()
        self.n = 0
        self.events = []
        self.kept = []          # events from earlier pages, for the final count

    def send(self, method, **params):
        self.n += 1
        mine = self.n
        self.ws.send(json.dumps({"id": mine, "method": method, "params": params}))
        while True:
            msg = json.loads(self.ws.recv(timeout=60))
            if msg.get("id") == mine:
                if "error" in msg:
                    raise RuntimeError("{}: {}".format(method, msg["error"]))
                return msg.get("result", {})
            self.events.append(msg)

    def wait(self, seconds):
        end = time.time() + seconds
        while time.time() < end:
            try:
                self.events.append(json.loads(
                    self.ws.recv(timeout=max(0.05, end - time.time()))))
            except TimeoutError:
                break

    def js(self, expression, wait=True):
        out = self.send("Runtime.evaluate", expression=expression,
                        awaitPromise=wait, returnByValue=True)
        if out.get("exceptionDetails"):
            raise RuntimeError(str(out["exceptionDetails"])[:300])
        return out["result"].get("value")

    def until(self, expression, seconds=30):
        end = time.time() + seconds
        while time.time() < end:
            if self.js(expression):
                return True
            self.wait(0.5)
        return False

    def go(self, url, settle=2.6):
        self.kept += self.events
        self.events = []
        self.send("Page.navigate", url=url)
        self.until("document.readyState === 'complete'", 15)
        self.wait(settle)

    def troubles(self, events=None):
        errors, failed = [], []
        for e in (self.events if events is None else events):
            m, p = e.get("method"), e.get("params", {})
            if m == "Runtime.exceptionThrown":
                d = p.get("exceptionDetails", {})
                errors.append((d.get("exception", {}).get("description")
                               or d.get("text") or "")[:200])
            elif m == "Runtime.consoleAPICalled" and p.get("type") == "error":
                errors.append(" ".join(str(a.get("value", a.get("description", "")))
                                       for a in p.get("args", []))[:200])
            elif m == "Log.entryAdded" and p.get("entry", {}).get("level") == "error":
                errors.append((p["entry"].get("text", "") + " "
                               + p["entry"].get("url", ""))[:200])
            elif m == "Network.responseReceived":
                r = p.get("response", {})
                if r.get("status", 0) >= 400:
                    failed.append("{} {}".format(r["status"], r.get("url", "")[-70:]))
        return sorted(set(errors)), sorted(set(failed))


class Browser:
    """A headless browser with its own empty profile, closed when done."""

    def __init__(self, port):
        self.port = port
        self.profile = tempfile.mkdtemp(prefix="mabia-check-")
        self.process = subprocess.Popen([
            find_browser(), "--headless=new", "--disable-gpu", "--hide-scrollbars",
            "--mute-audio", "--autoplay-policy=no-user-gesture-required",
            "--remote-debugging-port={}".format(port), "--remote-allow-origins=*",
            "--user-data-dir={}".format(self.profile), "about:blank"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def tab(self) -> Tab:
        for _ in range(50):
            try:
                pages = httpx.get("http://127.0.0.1:{}/json/list".format(self.port),
                                  timeout=2).json()
                page = next(p for p in pages if p.get("type") == "page")
                break
            except Exception:
                time.sleep(0.4)
        else:
            raise SystemExit("The browser did not start.")
        tab = Tab(page["webSocketDebuggerUrl"])
        for domain in ("Page", "Runtime", "Log", "Network"):
            tab.send(domain + ".enable")
        return tab

    def close(self):
        self.process.terminate()
        try:
            self.process.wait(timeout=10)
        except Exception:
            self.process.kill()
        shutil.rmtree(self.profile, ignore_errors=True)


def sign_in(tab: Tab, site: str, selector: str) -> None:
    """In through the demo roster: no number and no PIN are typed."""
    tab.go(site + "/login", settle=2)
    if not tab.until("Boolean(document.querySelector('{}'))".format(selector), 90):
        raise SystemExit(
            "The sign-in page did not offer the demo. Is the backend running "
            "with PUBLIC_DEMO=1, and is the app at {}?".format(site))
    tab.js("document.querySelector('{}').click()".format(selector), wait=False)
    if not tab.until("Boolean(localStorage.getItem('mabia.token'))", 40):
        raise SystemExit("Could not sign in through the demo roster.")


def authed(path: str, method: str = "GET") -> str:
    return """fetch('%s', {method: '%s', headers: {'Content-Type': 'application/json',
        Authorization: 'Bearer ' + localStorage.getItem('mabia.token')}%s})""" % (
        path, method, ", body: '{}'" if method == "POST" else "")


def play(site: str, shot: str) -> int:
    browser = Browser(9334)
    try:
        tab = browser.tab()
        tab.send("Emulation.setDeviceMetricsOverride", width=1366, height=900,
                 deviceScaleFactor=1, mobile=False)
        sign_in(tab, site, ".auth-demo button.primary:not([disabled])")
        tab.until("location.pathname === '/demo'", 30)
        # A clean start, whatever the last run left behind.
        tab.js(authed("/api/simulator/reset", "POST") + ".then(r => r.status)")
        tab.go(site + "/demo", settle=5)
        state = json.loads(tab.js(STORY))

        waited = time.time()
        while "ready" not in state["chip"] and time.time() - waited < 300:
            tab.wait(3)
            state = json.loads(tab.js(STORY))
        print("Voice after {:.0f} s: {}".format(time.time() - waited, state["chip"]))

        pressed = tab.js("""(() => { const b = [...document.querySelectorAll('.story-next button')]
            .find(b => b.innerText.trim().startsWith('Play it for me')); if (b) b.click(); return Boolean(b) })()""")
        if not pressed:
            print("There is no Play it for me button. The bar offers:", state["buttons"])
            return 1
        began = changed = time.time()
        seen = None
        while time.time() - began < 480:
            tab.wait(1.0)
            state = json.loads(tab.js(STORY))
            key = (state["done"], state["now"], state["next"])
            if key != seen:
                print("{:6.1f} s  {} of {} done  {}".format(
                    time.time() - began, state["done"], state["total"], state["next"]), flush=True)
                seen, changed = key, time.time()
            if state["done"] >= state["total"]:
                break
            if "Stop" not in state["buttons"] and time.time() - changed > 6:
                print("          It stopped playing by itself. The bar offers:", state["buttons"])
                break
            if time.time() - changed > 150:
                print("          Nothing changed for 150 seconds.")
                break
        if shot:
            Path(shot).write_bytes(base64.b64decode(
                tab.send("Page.captureScreenshot", format="png")["data"]))
        errors, failed = tab.troubles(tab.kept + tab.events)
        finished = state["done"] >= state["total"]
        print("{} in {:.0f} s, {} of {} steps done.".format(
            "Finished" if finished else "DID NOT FINISH", time.time() - began,
            state["done"], state["total"]))
        print("Console errors:", errors or "none")
        print("Failed requests:", failed or "none")
        return 0 if finished and not errors and not failed else 1
    finally:
        browser.close()


def screens(site: str, only, shots: str) -> int:
    browser = Browser(9333)
    bad = 0
    try:
        tab = browser.tab()
        tab.send("Emulation.setDeviceMetricsOverride", width=1280, height=860,
                 deviceScaleFactor=1, mobile=False)
        sign_in(tab, site, ".auth-who button")
        woman = tab.js(authed("/api/patients") + """.then(r => r.json()).then(d => {
            const rows = Array.isArray(d) ? d : d.patients || []
            const hit = rows[0] || {}; return hit.id || hit.patient_id || '' })""")
        routes = [r.replace(":id", str(woman))
                  for r in ([route_of(r) for r in only] or ROUTES)]
        if shots:
            Path(shots).mkdir(parents=True, exist_ok=True)

        for theme in THEMES:
            tab.js("localStorage.setItem('mabia.theme', '{}'); localStorage.setItem('mabia.sun', '{}')".format(
                "light" if theme == "sun" else theme, "on" if theme == "sun" else "off"))
            for size, width, height, mobile in SIZES:
                tab.send("Emulation.setDeviceMetricsOverride", width=width,
                         height=height, deviceScaleFactor=1, mobile=mobile)
                for route in routes:
                    tab.go(site + route, settle=4.5 if route == "/demo" else 2.6)
                    info = json.loads(tab.js(PROBE))
                    errors, failed = tab.troubles()
                    shown = route.replace(str(woman), ":id") if woman else route
                    found = []
                    if info["over"] > 1:
                        found.append("the page is {} px wider than the screen".format(info["over"]))
                    for spill in info["spills"]:
                        found.append("off the side: <{} class=\"{}\"> {}".format(
                            spill["tag"], spill["cls"], spill["text"]))
                    if info["emoji"]:
                        found.append("emoji in the text: " + info["emoji"])
                    found += ["console error: " + e for e in errors]
                    found += ["failed request: " + f for f in failed]
                    if shots:
                        name = (shown.strip("/").replace("/", "_").replace("?", "_")
                                .replace("=", "-").replace(":", "") or "root")
                        (Path(shots) / "{}-{}-{}.png".format(name, theme, size)).write_bytes(
                            base64.b64decode(tab.send("Page.captureScreenshot", format="png")["data"]))
                    print("{:5} {:5} {:26} {}".format(theme, size, shown,
                                                      "ok" if not found else ""), flush=True)
                    for line in found:
                        print("        " + line)
                    bad += 1 if found else 0
        total = len(THEMES) * len(SIZES) * len(routes)
        print("{} of {} screens with nothing wrong.".format(total - bad, total))
        return 1 if bad else 0
    finally:
        browser.close()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("check", choices=["play", "screens"])
    parser.add_argument("routes", nargs="*",
                        help="screens only: the routes to open, such as "
                             "reports or patients/:id (default: all)")
    parser.add_argument("--site", default="http://localhost:5173")
    parser.add_argument("--shots", default="",
                        help="a folder (screens) or a file (play) to save pictures to")
    args = parser.parse_args()
    if args.check == "play":
        return play(args.site, args.shots)
    return screens(args.site, args.routes, args.shots)


if __name__ == "__main__":
    sys.exit(main())
