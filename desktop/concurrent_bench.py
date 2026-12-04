#!/usr/bin/env python3
"""Concurrent desktop trim benchmark. Own profiles, displays and slice; raw JSONL to --out."""
import argparse
from contextlib import ExitStack
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
import math
import os
from pathlib import Path
import shlex
import signal
import socket
import statistics
import subprocess
import tempfile
from threading import Thread
import time

from app_sleep import ROOT, available_mb, cgroup_of, trim
import browser_bench
import native_bench as nb
import probe

BROWSERS = ("chromium", "firefox")
EDITORS = {"t3code": "t3code", "vscode": "code", "antigravity": "/opt/Antigravity/antigravity"}
ARMS = ("idle", "trim", "unload", "combined")
MEMORY_PSI = Path("/proc/pressure/memory")
KEEP = ("PATH", "XDG_RUNTIME_DIR", "XDG_DATA_DIRS", "LANG", "USER", "LOGNAME")
SLICE = f"leantrial{os.getpid()}.slice"


def user(*args, **kwargs):
    return subprocess.run(["systemctl", "--user", *args], timeout=20, **kwargs)


def guard():
    full = next(line for line in MEMORY_PSI.read_text().splitlines() if line.startswith("full "))
    available = available_mb()
    pressure = float(full.split()[1].split("=")[1])
    if available < 750 or pressure > 10:
        raise RuntimeError(f"stopping benchmark under system memory pressure: {available} MiB, full avg10 {pressure}%")


def scope(unit, command, **popen):
    prefix = ["systemd-run", "--user", "--scope", "--quiet", "--collect", f"--slice={SLICE}", f"--unit={unit}"]
    proc = subprocess.Popen([*prefix, *command], **popen)
    try:
        for _ in range(100):
            group = cgroup_of(proc.pid) or ""
            if group.endswith(f"/{SLICE}/{unit}.scope") and (ROOT / group[1:] / "memory.reclaim").exists():
                return proc, group
            if proc.poll() is not None:
                break
            time.sleep(0.1)
        raise RuntimeError(f"{unit} failed to start in its benchmark scope")
    except BaseException:
        user("stop", f"{unit}.scope", capture_output=True)
        proc.wait(timeout=20)
        raise


def screen(env):
    return subprocess.check_output(["grim", "-t", "ppm", "-"], env=env, timeout=5)


def display(stack, work, name):
    socket_file = work / f"{name}.display"
    config = work / "labwc"
    config.mkdir(exist_ok=True)
    unit = f"{SLICE.removesuffix('.slice')}-{name}-display.service"
    keep = {k: os.environ[k] for k in KEEP if k in os.environ}
    startup = "sh -c " + shlex.quote(f'printf "%s\\n" "$WAYLAND_DISPLAY" > {shlex.quote(str(socket_file))}')
    # Only a headless output and a private runtime are exposed to the compositor.
    runtime = work / f"{name}.runtime"
    runtime.mkdir(mode=0o700)
    variables = {"XDG_RUNTIME_DIR": str(runtime), "WLR_BACKENDS": "headless", "WLR_LIBINPUT_NO_DEVICES": "1",
                 "WLR_HEADLESS_OUTPUTS": "1", "DBUS_SESSION_BUS_ADDRESS": "disabled:"}
    subprocess.run(["systemd-run", "--user", "--quiet", "--collect", f"--slice={SLICE}", f"--unit={unit}",
                    "--property", f"StandardError=append:{work / (name + '.display.log')}",
                    "env", "-i", *[f"{k}={v}" for k, v in (keep | variables).items()],
                    "labwc", "-C", str(config), "-s", startup], check=True, timeout=20)
    stack.callback(user, "stop", unit, capture_output=True)
    for _ in range(100):
        if socket_file.exists() and (socket_name := socket_file.read_text().strip()):
            return keep | {"WAYLAND_DISPLAY": socket_name, "XDG_RUNTIME_DIR": str(runtime)}
        time.sleep(0.1)
    log = work / f"{name}.display.log"
    raise RuntimeError(f"{name} test display did not start: {log.read_text()[-1500:] if log.exists() else ''}")


class Gui(nb.App):
    def __init__(self, stack, work, name, command, cwd, firefox_prefs=None, extra=None):
        self.env = display(stack, work, name)
        self.blank = screen(self.env)
        self.unit = f"{SLICE.removesuffix('.slice')}-{name}"
        command, home = nb.isolate(work, self.unit, command)
        env = self.env | home | {"DBUS_SESSION_BUS_ADDRESS": "disabled:", "GDK_BACKEND": "wayland"} | (extra or {})
        self.home = Path(home["HOME"])
        if firefox_prefs:
            env["MOZ_REMOTE_ALLOW_SYSTEM_ACCESS"] = "1"
            (self.home / "user.js").write_text("\n".join(
                f"user_pref({json.dumps(key)}, {json.dumps(value)});" for key, value in firefox_prefs.items()))
        self.log = work / f"{name}.log"
        with self.log.open("wb") as log:
            self.proc, self.group = scope(self.unit, ["env", "-i", *[f"{k}={v}" for k, v in env.items()], *command],
                                          cwd=cwd, stdin=subprocess.DEVNULL, stdout=log, stderr=log)
        self.dir = ROOT / self.group[1:]
        stack.callback(self.stop)

    def drawn(self, out=None):
        deadline = time.monotonic() + 35
        while time.monotonic() < deadline and self.dir.exists():
            guard()
            frame = screen(self.env)
            if frame != self.blank:
                if out:
                    out.write_bytes(frame)
                return
            time.sleep(0.25)
        raise RuntimeError(f"{self.unit} did not draw a window: {self.log.read_text(errors='replace')[-2500:]}")

    def keys(self, *args):
        subprocess.run(["wtype", *args], env=self.env, check=True, timeout=10)

    def shortcut(self, key, shift=False):
        modifiers = ["-M", "ctrl"] + (["-M", "shift"] if shift else [])
        self.keys(*modifiers, "-k", key)

    def action(self, name, heavy):
        before = screen(self.env)
        start = time.monotonic()
        self.shortcut("p" if heavy else "f", shift=not heavy)
        changed = None
        while time.monotonic() - start < 5:
            if screen(self.env) != before:
                changed = round((time.monotonic() - start) * 1000, 1)
                break
            time.sleep(0.03)
        if changed is None:
            raise RuntimeError(f"{name} did not visibly respond")
        self.keys("--", "module1.py" if heavy else "needle")
        self.keys("-k", "Return")
        time.sleep(1)
        if heavy:
            self.keys("-k", "Page_Down", "-k", "Page_Down")
        self.keys("-k", "Escape")
        return changed


def local_port():
    with socket.socket() as address:
        address.bind(("127.0.0.1", 0))
        return address.getsockname()[1]


class T3Code(Gui):
    def __init__(self, stack, work, project):
        self.port = local_port()
        super().__init__(stack, work, "t3code", ["t3code", "--ozone-platform=wayland", "--password-store=basic",
                         "--user-data-dir={home}/data", f"--remote-debugging-port={self.port}"], project,
                         extra={"T3CODE_PORT": str(local_port()), "T3CODE_HOST": "127.0.0.1"})

    def evaluate(self, expression):
        script = """
        const [port, expression] = process.argv.slice(1);
        const response = await fetch('http://127.0.0.1:' + port + '/json/list');
        const pages = await response.json();
        const page = pages.find(p => p.type === 'page' && p.url.startsWith('t3code://app/'));
        if (!page) throw new Error('T3 Code UI targets: ' + JSON.stringify(pages.map(p => [p.type, p.url])));
        const ws = new WebSocket(page.webSocketDebuggerUrl);
        const reply = await new Promise((resolve, reject) => {
          ws.addEventListener('error', reject, {once: true});
          ws.addEventListener('open', () => ws.send(JSON.stringify({id: 1, method: 'Runtime.evaluate',
            params: {expression, returnByValue: true, awaitPromise: true}})), {once: true});
          ws.addEventListener('message', e => {const r = JSON.parse(e.data); if (r.id === 1) resolve(r);});
        });
        ws.close();
        if (reply.error || reply.result.exceptionDetails) throw new Error(JSON.stringify(reply));
        console.log(JSON.stringify(reply.result.result.value));
        """
        result = subprocess.run(["node", "--input-type=module", "-e", script, str(self.port), expression],
                                capture_output=True, text=True, timeout=12)
        if result.returncode:
            raise RuntimeError(result.stderr[:600])
        return json.loads(result.stdout)

    def setup(self):
        error = None
        for _ in range(10):
            try:
                ready = self.evaluate("""(() => {
                    const start = [...document.querySelectorAll('button')].find(e => e.textContent.trim() === 'Start');
                    if (start) { start.click(); return true; }
                    return document.body.innerText.includes('Settings') || document.body.innerText.slice(0, 400);
                })()""")
                if ready is True:
                    return
                error = ready
            except RuntimeError as exc:
                error = exc
            wait_until(time.monotonic() + 1)
        raise RuntimeError(f"T3 Code signed-out setup did not become usable: {error}; "
                           f"{self.log.read_text(errors='replace')[-800:]}")

    def action(self, name, heavy):
        # shortcut: this fixture visits local settings with no provider or signed-in chat.
        result = self.evaluate("""(async () => {
            const links = [...document.querySelectorAll('a,button')];
            const settings = links.find(e => [e.getAttribute('aria-label'), e.getAttribute('title'), e.textContent]
                .some(label => label?.trim() === 'Settings') ||
                (e.getAttribute('href') || '').includes('/settings'));
            if (!settings) return {labels: links.map(e => (e.getAttribute('aria-label') ||
                e.textContent).trim()).filter(Boolean).slice(0, 25)};
            const before = location.href;
            const start = performance.now();
            settings.click();
            while (location.href === before && performance.now() - start < 5000) {
                await new Promise(resolve => setTimeout(resolve, 16));
            }
            if (location.href === before) return {error: 'settings did not open'};
            const elapsed = performance.now() - start;
            document.querySelectorAll('main,[data-radix-scroll-area-viewport]').forEach(e => e.scrollTop += 300);
            history.back();
            return elapsed;
        })()""")
        if not isinstance(result, (int, float)):
            raise RuntimeError(f"T3 Code settings could not be exercised: {result}")
        return round(result, 1)


class Firefox:
    """Use the Firefox test profile's Marionette socket to exercise native discard and reload."""
    def __init__(self, stack, work, pages):
        port = local_port()
        self.app = Gui(stack, work, "firefox", ["firefox", "--no-remote", "--profile", "{home}",
                       "--remote-allow-system-access", "--marionette", "about:blank"], work,
                       {"marionette.port": port, "browser.aboutwelcome.enabled": False})
        self.dir = self.app.dir
        for _ in range(120):
            try:
                self.sock = socket.create_connection(("127.0.0.1", port), timeout=0.2)
                break
            except OSError:
                time.sleep(0.25)
        else:
            raise RuntimeError("Firefox Marionette did not bind its test port")
        stack.callback(self.sock.close)
        self.sock.settimeout(20)
        self.stream = self.sock.makefile("rb")
        stack.callback(self.stream.close)
        greeting = self.receive()
        if greeting.get("applicationType") != "gecko":
            raise RuntimeError("unexpected Firefox Marionette greeting")
        self.seq = 0
        self.call("WebDriver:NewSession", {"capabilities": {"alwaysMatch": {}}})
        self.handles = [self.call("WebDriver:GetWindowHandle", {})["value"]]
        for index, page in enumerate(pages):
            if index:
                self.handles.append(self.call("WebDriver:NewWindow", {"type": "tab"})["handle"])
            self.select(index)
            self.call("WebDriver:Navigate", {"url": page})
        self.pages = pages

    def receive(self):
        length = bytearray()
        while (character := self.stream.read(1)) != b":":
            if not character or not character.isdigit() or len(length) > 8:
                raise RuntimeError("invalid Firefox Marionette frame")
            length.extend(character)
        return json.loads(self.stream.read(int(length)))

    def call(self, name, params):
        self.seq += 1
        message = json.dumps([0, self.seq, name, params]).encode()
        self.sock.sendall(str(len(message)).encode() + b":" + message)
        _, seq, error, result = self.receive()
        if error or seq != self.seq:
            raise RuntimeError(f"Firefox {name}: {error or 'invalid response'}")
        return result

    def execute(self, script, args=()):
        return self.call("WebDriver:ExecuteScript", {"script": script, "args": list(args)})["value"]

    def select(self, index):
        self.call("WebDriver:SwitchToWindow", {"handle": self.handles[index], "focus": True})

    def visit(self, index):
        start = time.monotonic()
        self.select(index)
        self.call("Marionette:SetContext", {"value": "content"})
        for _ in range(100):
            result = self.execute(
                "if (location.href !== arguments[0] || !window.touch) return null;"
                " window.scrollBy(0, 500); return window.touch();", [self.pages[index]])
            if isinstance(result, (float, int)):
                return round((time.monotonic() - start) * 1000, 1)
            time.sleep(0.05)
        raise RuntimeError(f"Firefox fixture tab {index} never became usable")

    def unload(self):
        self.select(0)
        self.call("Marionette:SetContext", {"value": "chrome"})
        count = self.execute("const tabs = [...gBrowser.tabs].slice(1);"
                             "for (const tab of tabs) gBrowser.discardBrowser(tab);"
                             "return tabs.filter(t => !t.linkedPanel).length;")
        if count != len(self.pages) - 1:
            raise RuntimeError(f"Firefox discarded {count} fixture tabs")
        return count


class Chromium(browser_bench.Browser):
    def __init__(self, stack, work, pages):
        super().__init__(f"{SLICE.removesuffix('.slice')}-chromium", work)
        stack.callback(self.close)
        self.dir = ROOT / self.group[1:]
        self.pages = pages
        self.ids = [self.tabs()[0]["id"]]
        self.js(f"chrome.tabs.update({self.ids[0]}, {{url: {json.dumps(pages[0])}}}).then(() => 1)")
        for page in pages[1:]:
            self.ids.append(self.js(f"chrome.tabs.create({{url: {json.dumps(page)}}}).then(t => t.id)"))

    def visit(self, index):
        start = time.monotonic()
        self.ids = [t["id"] for t in self.tabs()]
        self.return_ms(self.ids[index])
        # Javascript contexts from a discarded tab no longer exist. Attach to the reloaded page.
        self.js(f"chrome.tabs.update({self.ids[index]}, {{active:true}}).then(() => 1)")
        targets = self.call("Target.getTargets")["targetInfos"]
        target = next((t for t in targets if t["type"] == "page" and t["url"] == self.pages[index]), None)
        if target is None:
            raise RuntimeError(f"Chromium fixture tab {index} did not navigate")
        session = self.call("Target.attachToTarget", targetId=target["targetId"], flatten=True)["sessionId"]
        try:
            reply = self.call("Runtime.evaluate", session, expression="window.scrollBy(0,500); window.touch()",
                              returnByValue=True)
            if reply.get("exceptionDetails") or not isinstance(reply["result"].get("value"), (int, float)):
                raise RuntimeError(f"Chromium tab {index} did not return fixture data")
        finally:
            self.call("Target.detachFromTarget", sessionId=session)
        return round((time.monotonic() - start) * 1000, 1)

    def unload(self):
        self.visit(0)
        count = self.js("run(true)")
        if count != len(self.ids) - 1:
            raise RuntimeError(f"Browser Lean discarded {count} fixture tabs")
        return count


def fixtures(work, tab_count):
    project = work / "project"
    project.mkdir()
    for i in range(200):
        (project / f"module{i}.py").write_text("\n".join(f"def needle_{i}_{j}(): return {i + j}" for j in range(200)))
    pages = work / "pages"
    pages.mkdir()
    page_data = probe.PAGE.replace("25000", "10000").replace("25*1048576", "10*1048576")
    for i in range(tab_count):
        page = pages / f"tab{i}.html"
        page.write_text(page_data)
    return project, pages


def snapshot(apps):
    guard()
    baseline = Path("/sys/block/zram0/mm_stat")
    details = {}
    for name, app in apps.items():
        stat = dict(line.split() for line in (app.dir / "memory.stat").read_text().splitlines())
        cpu = dict(line.split() for line in (app.dir / "cpu.stat").read_text().splitlines())
        details[name] = nb.App.measure(app) | {"major_faults": int(stat["pgmajfault"]),
                                             "cpu_ms": int(cpu["usage_usec"]) / 1000}
    return {"available": available_mb(), "psi_ms": probe.psi(MEMORY_PSI),
            "zram": list(map(int, baseline.read_text().split()[:3])), "disk_swap_kib": probe.disk_swap_kb(),
            "apps": details}


def wait_until(deadline):
    while (left := deadline - time.monotonic()) > 0:
        guard()
        time.sleep(min(left, 1))


def trial(args, work, arm, rep):
    tab_count = 10 if args.ten_tabs else 4
    project, page_dir = fixtures(work, tab_count)
    with ExitStack() as stack:
        class FixtureHandler(SimpleHTTPRequestHandler):
            def log_message(self, _format, *_args):
                pass

        server = stack.enter_context(ThreadingHTTPServer(("127.0.0.1", 0),
                                     partial(FixtureHandler, directory=page_dir)))
        Thread(target=server.serve_forever, daemon=True).start()
        stack.callback(server.shutdown)
        pages = [f"http://127.0.0.1:{server.server_port}/{page.name}" for page in sorted(page_dir.glob("*.html"))]
        browsers, editors = {}, {}
        # Stagger first launches so an editor's startup and a browser's page loads do not compete.
        for name, launch in zip(BROWSERS, (Chromium, Firefox), strict=True):
            browser = browsers[name] = launch(stack, work, pages)
            for idx in (*range(1, len(pages)), 0):
                browser.visit(idx)
            guard()
        for name, binary in ({} if args.browsers_only else EDITORS).items():
            if name == "t3code":
                app = T3Code(stack, work, project)
            else:
                app = Gui(stack, work, name, [binary, "--ozone-platform=wayland", "--password-store=basic",
                          "--user-data-dir={home}/data", "--wait", "--disable-workspace-trust",
                          "--extensions-dir={home}/ext", str(project)], project)
            editors[name] = app
            app.drawn()
            wait_until(time.monotonic() + (12 if name == "t3code" else 5))
            if name == "t3code":
                app.setup()
                wait_until(time.monotonic() + 2)
            app.drawn(args.out.parent / f"{name}.ppm" if args.smoke else None)
            app.action(name, True)
            if args.smoke:
                print(f"verified {name} window and input", flush=True)
        apps = browsers | editors
        settle_s = 3 if args.smoke else 8 if args.ten_tabs else 25
        wait_until(time.monotonic() + settle_s)
        row = {"arm": arm, "rep": rep, "tabs_per_browser": tab_count,
               "start": snapshot(apps), "discarded": {}, "returns": {}}
        began = time.monotonic()
        if arm in ("unload", "combined"):
            for name, app in browsers.items():
                row["discarded"][name] = app.unload()
        if arm in ("trim", "combined"):
            for name, app in apps.items():
                guard()
                group = "/" + str(app.dir.relative_to(ROOT))
                if f"/{SLICE}/" not in group or not group.endswith(f"-{name}.scope"):
                    raise RuntimeError(f"refusing to trim unknown scope for {name}")
                if arm == "trim":
                    trim(group)
                else:
                    trim(group, fraction=0.25, chunk=32 << 20, keep_going=lambda: guard() is None)
        row["trim_s"] = round(time.monotonic() - began, 3)
        away_s = 30 if args.ten_tabs else 20 if args.smoke or args.browsers_only else 45
        if row["trim_s"] > away_s and not args.smoke:
            raise RuntimeError("treatment exceeded the matched sampling window")
        wait_until(began + away_s)
        if args.ten_tabs:
            row["active_tab_ms"] = {name: app.visit(0) for name, app in browsers.items()}
        row["away"] = snapshot(apps)
        for stage, tabs in (("frequent", (1,)), ("rare", range(2, tab_count))):
            results = {}
            for name, app in browsers.items():
                results[name] = [app.visit(i) for i in tabs]
            for name, app in editors.items():
                results[name] = [app.action(name, stage == "rare")]
            row["returns"][stage] = results
            row[stage] = snapshot(apps)
            if stage == "frequent" and not args.ten_tabs:
                wait_until(time.monotonic() + (2 if args.smoke else 25 if args.browsers_only else 45))
        return row


def arm_order(rep, arms=ARMS):
    return arms if rep % 2 == 0 else arms[::-1]


def describe(values):
    values = sorted(values)
    return {"runs": len(values), "median": round(statistics.median(values), 1),
            "min": round(values[0], 1), "p95": round(values[math.ceil(0.95 * len(values)) - 1], 1),
            "max": round(values[-1], 1)}


def report(path):
    parsed = map(json.loads, path.read_text().splitlines())
    rows = {(r["rep"], r["arm"]): r for r in parsed}
    stages = ("away", "frequent", "rare")
    app_ram = lambda row, stage: sum(app["ram"] for app in row[stage]["apps"].values())
    results = {}
    for control, variant in (("idle", "trim"), ("idle", "unload"), ("idle", "combined"),
                             ("trim", "unload"), ("trim", "combined")):
        pairs = [(rows[rep, control], row) for (rep, arm), row in rows.items()
                 if arm == variant and (rep, control) in rows]
        if not pairs:
            continue
        left, right = zip(*pairs)
        result = {"trim_s": {arm: describe(r["trim_s"] for r in side)
                             for arm, side in ((control, left), (variant, right))}}
        for phase in stages:
            savings = [app_ram(a, phase) - app_ram(b, phase) for a, b in pairs]
            headroom = [(b[phase]["available"] - b["start"]["available"])
                        - (a[phase]["available"] - a["start"]["available"]) for a, b in pairs]
            result[phase] = {
                "ram_saved_mib": describe(savings), "ram_saved_by_pair_mib": [round(x, 1) for x in savings],
                "ram_saved_pct": describe(100 * v / app_ram(a, phase) for v, (a, _) in zip(savings, pairs)),
                "available_gain_mib": describe(headroom), "available_gain_by_pair_mib": headroom,
                "system_full_stall_ms": {arm: describe(r[phase]["psi_ms"]["full"] - r["start"]["psi_ms"]["full"]
                                                       for r in side)
                                         for arm, side in ((control, left), (variant, right))},
            }
            if phase != "away":
                result[phase]["return_ms"] = {name: {arm: describe(v for r in side for v in r["returns"][phase][name])
                                                    for arm, side in ((control, left), (variant, right))}
                                              for name in left[0]["returns"][phase]}
        results[f"{variant}_vs_{control}"] = result
    print(json.dumps(results, indent=2))


def interrupt(_signal, _frame):
    raise KeyboardInterrupt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--work-parent", type=Path)
    parser.add_argument("--smoke", action="store_true")
    parser.add_argument("--browsers-only", action="store_true")
    parser.add_argument("--ten-tabs", action="store_true", help="compare idle, trim and unload with ten tabs per browser")
    parser.add_argument("--selftest", action="store_true")
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    if args.selftest:
        assert arm_order(0) == arm_order(1)[::-1]
        assert set(arm_order(1)) == set(ARMS)
        assert arm_order(1, ARMS[:3]) == ("unload", "trim", "idle")
        assert describe(range(1, 21)) == {"runs": 20, "median": 10.5, "min": 1, "p95": 19, "max": 20}
        print("ok")
        return
    if args.report:
        report(args.report)
        return
    if not args.out or not args.work_parent:
        parser.error("--out and --work-parent are required")
    if args.ten_tabs:
        args.browsers_only = True
    arms = ARMS[:3] if args.ten_tabs else ARMS
    smoke_arm = "trim" if args.ten_tabs else "combined"
    probe.scope = scope
    signal.signal(signal.SIGTERM, interrupt)
    args.out = args.out.resolve()
    args.work_parent = args.work_parent.resolve()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    try:
        with args.out.open("x", buffering=1) as raw:
            for rep in range(1 if args.smoke else 5):
                for arm in (smoke_arm,) if args.smoke else arm_order(rep, arms):
                    floor = 2100 if args.browsers_only else 2800
                    if available_mb() < floor:
                        raise RuntimeError(f"need {floor:,} MiB MemAvailable to start isolated apps")
                    print(f"starting rep {rep + 1} {arm}", flush=True)
                    with tempfile.TemporaryDirectory(prefix="leantrial-", dir=args.work_parent) as folder:
                        row = trial(args, Path(folder), arm, rep)
                    raw.write(json.dumps(row) + "\n")
                    print(f"finished rep {rep + 1} {arm}, reclaim {row['trim_s']:.2f}s", flush=True)
    finally:
        user("stop", SLICE, capture_output=True)


if __name__ == "__main__":
    main()
