#!/usr/bin/env python3
"""One MCP server that starts the real stdio servers only when a tool is called.

  gateway.py             serve on stdin/stdout (what Codex runs)
  gateway.py --import    put your local MCP servers in ~/.codex/config.toml behind this gateway
  gateway.py --restore   undo --import
  gateway.py --refresh   start each server once and cache its tool list
  gateway.py --selftest
"""
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import tomllib
from concurrent.futures import Future
from pathlib import Path

# Outside the plugin folder so an update cannot overwrite it.
REGISTRY = Path(os.environ.get("MCP_GATEWAY_REGISTRY", Path.home() / ".config" / "codex-lean" / "servers.json"))
CACHE = REGISTRY.with_name("tools-cache.json")
IDLE_MINUTES = float(os.environ.get("MCP_GATEWAY_IDLE_MINUTES", 10))
START_TIMEOUT = 120  # uvx may download on first start
PROTOCOL = "2025-06-18"
CONFIG = Path(os.environ.get("CODEX_HOME", Path.home() / ".codex")) / "config.toml"
MARK = "enabled = false # codex-lean\n"
# Servers using other settings (env_vars, url, ...) stay direct: the gateway would not honour them.
MOVABLE = {"command", "args", "env", "cwd", "startup_timeout_sec", "tool_timeout_sec", "tools", "enabled"}


class Child:
    """One running real server."""

    def __init__(self, name, entry):
        env = {**os.environ, **(entry.get("env") or {})}
        self.proc = subprocess.Popen(
            [entry["command"], *entry.get("args", [])], env=env, cwd=entry.get("cwd"), text=True,
            # Its own process group, so stop() also reaches what npx or uvx start. Bad bytes must not end the reader.
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, start_new_session=True, errors="replace")
        self.pending = {}  # request id -> Future, one per call still running
        self.lock = threading.Lock()
        self.next_id = 0
        self.last_used = time.monotonic()
        threading.Thread(target=self._read, daemon=True).start()
        try:
            self.request("initialize", {
                "protocolVersion": PROTOCOL, "capabilities": {},
                "clientInfo": {"name": "mcp-gateway", "version": "0.1.0"}}, START_TIMEOUT)
            self.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        except Exception:
            self.stop()
            raise

    def send(self, message):
        with self.lock:
            self.proc.stdin.write(json.dumps(message) + "\n")
            self.proc.stdin.flush()

    # shortcut: child progress and list-changed notifications are dropped; forward them if a server needs it.
    def _read(self):
        for line in self.proc.stdout:
            try:
                message = json.loads(line)
                if "method" in message:
                    if "id" in message:  # server asking us for sampling, roots, etc.
                        self.send({"jsonrpc": "2.0", "id": message["id"],
                                   "error": {"code": -32601, "message": "not supported by gateway"}})
                    continue
                future = self.pending.pop(message.get("id"), None)
            except (ValueError, AttributeError, OSError):
                continue
            if future:
                future.set_result(message)
        for key in list(self.pending):
            future = self.pending.pop(key, None)
            if future:
                future.set_exception(RuntimeError("server exited"))

    def request(self, method, params, timeout=None):
        future = Future()
        with self.lock:
            self.next_id += 1
            request_id = self.next_id
        self.pending[request_id] = future
        try:
            self.send({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params})
            if self.proc.poll() is not None:
                raise RuntimeError("server exited")
            reply = future.result(timeout)
        finally:
            self.pending.pop(request_id, None)
            self.last_used = time.monotonic()
        if "error" in reply:
            raise RuntimeError(reply["error"].get("message", "server error"))
        return reply["result"]

    def list_tools(self):
        tools, cursor = [], None
        while True:
            result = self.request("tools/list", {"cursor": cursor} if cursor else {}, START_TIMEOUT)
            tools += result.get("tools", [])
            cursor = result.get("nextCursor")
            if not cursor:
                return tools

    def stop(self):
        try:
            self.proc.stdin.close()
        except OSError:
            pass
        self.signal(signal.SIGTERM)
        try:
            self.proc.wait(5)
        except subprocess.TimeoutExpired:
            pass
        self.signal(signal.SIGKILL)  # anything in the group that ignored the polite request
        self.proc.wait()

    def signal(self, number):
        try:
            os.killpg(self.proc.pid, number)
        except ProcessLookupError:
            pass


def should_stop(child, now):
    """True if this running server can be stopped now. `now` is time.monotonic()."""
    # A running call always keeps the server, however long it takes.
    return not child.pending and now - child.last_used >= IDLE_MINUTES * 60


def load_json(path, default):
    try:
        return json.loads(path.read_text())
    except FileNotFoundError:
        return default


def write_json(path, data):
    """Atomic write that keeps the file private: entries may hold API keys."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(dir=path.parent)
    with os.fdopen(fd, "w") as f:
        json.dump(data, f, indent=2)
    os.replace(temp, path)


class Gateway:
    def __init__(self, stats_path=None):
        self.children = {}
        self.lock = threading.Lock()
        self.locks = {}  # per server, so one slow start doesn't block the others
        self.stats_path = stats_path
        self.idle_stops = 0
        self.last_idle_stop = None
        self.last_stats = None
        self.publish_stats()

    def publish_stats(self):
        """Call under the gateway lock after startup. Telemetry must never block serving on failure."""
        if self.stats_path is None:
            return
        stats = {"running": sum(child.proc.poll() is None for child in self.children.values()),
                 "idle_stops": self.idle_stops, "last_idle_stop": self.last_idle_stop}
        if stats != self.last_stats:
            try:
                write_json(self.stats_path, stats)
            except OSError:
                return
            self.last_stats = stats

    def servers(self):
        """Registry entries visible from this chat's folder."""
        cwd = Path.cwd()
        return {name: entry for name, entry in load_json(REGISTRY, {}).items()
                if not entry.get("project") or cwd.is_relative_to(entry["project"])}

    def child(self, name):
        with self.lock:
            lock = self.locks.setdefault(name, threading.Lock())
        with lock:
            child = self.children.get(name)
            if child and child.proc.poll() is None:
                child.last_used = time.monotonic()
                return child
            entry = self.servers()[name]
            child = Child(name, entry)
            with self.lock:
                self.children[name] = child
                self.publish_stats()
            self.remember(name, entry, child.list_tools())
            return child

    def remember(self, name, entry, tools):
        with self.lock:
            cache = load_json(CACHE, {})
            cache[name] = {"key": entry_key(entry), "tools": tools}
            write_json(CACHE, cache)

    def tools(self):
        out = []
        for name, entry in self.servers().items():
            cached = load_json(CACHE, {}).get(name)
            if not cached or cached["key"] != entry_key(entry):
                try:
                    child = self.child(name)
                    cached = load_json(CACHE, {})[name]
                    self.reap(only=child)
                except Exception as error:  # one broken server must not hide the rest
                    print(f"gateway: {name}: {error}", file=sys.stderr)
                    continue
            out += [{**tool, "name": f"{name}__{tool['name']}"} for tool in cached["tools"]]
        return out

    def call(self, params):
        name, _, tool = params["name"].partition("__")
        if name not in self.servers():
            raise RuntimeError(f"unknown server: {name}")
        for _ in range(2):
            child = self.child(name)
            with self.lock:  # the reaper must not stop it between lookup and send
                if self.children.get(name) is child:
                    child.last_used = time.monotonic()
                    break
        return child.request("tools/call", {**params, "name": tool})

    def reap(self, only=None):
        """Stop idle servers; `only` stops one that was started just to list tools."""
        now = time.monotonic()
        with self.lock:
            stale = [n for n, c in list(self.children.items())
                     if (c is only and not c.pending) or (only is None and should_stop(c, now))]
            stopped = [self.children.pop(n) for n in stale]
        for child in stopped:
            idle = only is None and child.proc.poll() is None
            child.stop()
            if idle:
                with self.lock:
                    self.idle_stops += 1
                    self.last_idle_stop = int(time.time())
        with self.lock:
            self.publish_stats()

    def close(self):
        with self.lock:
            stats_path, self.stats_path = self.stats_path, None
        if stats_path is not None:
            try:
                stats_path.unlink(missing_ok=True)
            except OSError:
                pass
        for child in self.children.values():
            child.stop()


def entry_key(entry):
    return hashlib.sha256(json.dumps(entry, sort_keys=True).encode()).hexdigest()


def serve():
    runtime = Path(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}")
    try:
        start = Path("/proc/self/stat").read_text().rsplit(")", 1)[1].split()[19]
        stats_path = runtime / "codex-lean" / f"{os.getpid()}-{start}.json"
    except (OSError, IndexError):
        stats_path = None
    gateway = Gateway(stats_path)
    output = threading.Lock()

    def reply(request_id, **body):
        with output:
            print(json.dumps({"jsonrpc": "2.0", "id": request_id, **body}), flush=True)

    def handle(message):
        method, request_id = message.get("method"), message.get("id")
        try:
            if method == "initialize":
                result = {"protocolVersion": message["params"].get("protocolVersion", PROTOCOL),
                          "capabilities": {"tools": {}},
                          "serverInfo": {"name": "mcp-gateway", "version": "0.1.0"}}
            elif method == "ping":
                result = {}
            elif method == "tools/list":
                result = {"tools": gateway.tools()}
            elif method == "tools/call":
                result = gateway.call(message["params"])
            else:
                return reply(request_id, error={"code": -32601, "message": "method not found"})
            reply(request_id, result=result)
        except Exception as error:
            if method == "tools/call":
                reply(request_id, result={"isError": True, "content": [{"type": "text", "text": f"gateway: {error}"}]})
            else:
                reply(request_id, error={"code": -32603, "message": str(error)})

    def reaper():
        while True:
            time.sleep(30)
            gateway.reap()

    threading.Thread(target=reaper, daemon=True).start()
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))  # so the finally below still stops the servers
    try:
        # shortcut: cancel notifications are ignored, so a cancelled call finishes in the background.
        for line in sys.stdin:
            try:
                message = json.loads(line)
            except ValueError:
                continue
            if "id" in message and "method" in message:
                threading.Thread(target=handle, args=(message,), daemon=True).start()
    finally:
        gateway.close()


def edit_config(text):
    """Back up and atomically replace config.toml; refuses text that does not parse."""
    tomllib.loads(text)
    real = CONFIG.resolve()
    backup = real.with_name(f"{real.name}.before-lean-{time.time_ns()}")
    shutil.copy2(real, backup)
    fd, temp = tempfile.mkstemp(dir=real.parent)
    with os.fdopen(fd, "w") as f:
        f.write(text)
    shutil.copymode(real, temp)
    os.replace(temp, real)
    return backup


def import_servers():
    text = CONFIG.read_text()
    registry = load_json(REGISTRY, {})
    moved = []
    for name, entry in tomllib.loads(text).get("mcp_servers", {}).items():
        if name == "lean" or "command" not in entry or "enabled" in entry:
            continue  # the gateway itself, HTTP servers, and anything already switched on or off by hand
        header = re.compile(rf'^\[mcp_servers\.(?:{re.escape(name)}|"{re.escape(name)}")\][ \t]*(?:#.*)?\n', re.M)
        # Codex would no longer apply a server's per-tool rules behind the gateway, so keep stricter ones direct.
        guarded = any(rule != {"approval_mode": "approve"} for rule in entry.get("tools", {}).values())
        if set(entry) - MOVABLE or guarded or "__" in name or not header.search(text):
            print(f"left in place: {name} (uses settings the gateway cannot carry)")
            continue
        registry[name] = {k: entry[k] for k in ("command", "args", "env", "cwd") if k in entry}
        text = header.sub(lambda m: m[0] + MARK, text, count=1)
        moved.append(name)
    if not moved:
        return print("moved: nothing")
    write_json(REGISTRY, registry)  # first, so a server is never disabled without being served
    print(f"moved: {', '.join(moved)}\nbackup: {edit_config(text)}\nstart a new Codex session")


def restore_servers():
    text = CONFIG.read_text()
    count = text.count(MARK)
    if not count:
        return print("restored: nothing")
    registry = load_json(REGISTRY, {})
    parsed = tomllib.loads(text).get("mcp_servers", {})
    restored = [n for n in registry if parsed.get(n, {}).get("enabled") is False]
    backup = edit_config(text.replace(MARK, ""))
    after = tomllib.loads(CONFIG.read_text()).get("mcp_servers", {})
    for name in restored:
        if "enabled" not in after[name]:
            del registry[name]
    write_json(REGISTRY, registry)
    print(f"restored: {count} server(s)\nbackup: {backup}\nstart a new Codex session")


def refresh():
    gateway = Gateway()
    registry = load_json(REGISTRY, {})
    for name, entry in registry.items():
        try:
            child = Child(name, entry)
            tools = child.list_tools()
            child.stop()
            gateway.remember(name, entry, tools)
            print(f"{name}: {len(tools)} tools")
        except Exception as error:
            print(f"{name}: FAILED {error}")


FAKE_SERVER = """
import json, os, subprocess, sys
helper = subprocess.Popen(["sleep", "60"], stdout=subprocess.DEVNULL)  # like the process npx or uvx leaves behind
sys.stdout.buffer.write(b"\\xff not utf-8\\n")
sys.stdout.flush()
for line in sys.stdin:
    m = json.loads(line)
    if "id" not in m: continue
    r = {"tools": [{"name": "pid", "inputSchema": {"type": "object"}}]} if m["method"] == "tools/list" \\
        else {"content": [{"type": "text", "text": f"{os.getpid()} {helper.pid}"}]}
    print(json.dumps({"jsonrpc": "2.0", "id": m["id"], "result": r}), flush=True)
"""


def exited(pid):
    for _ in range(50):
        try:
            if Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] == "Z":
                return True
        except OSError:
            return True
        time.sleep(0.1)
    return False


def selftest():
    global REGISTRY, CACHE, CONFIG
    with tempfile.TemporaryDirectory() as folder:
        REGISTRY, CACHE = Path(folder, "servers.json"), Path(folder, "cache.json")
        write_json(REGISTRY, {"fake": {"command": sys.executable, "args": ["-c", FAKE_SERVER]}})
        stats_path = Path(folder, "stats.json")
        gateway = Gateway(stats_path)
        try:
            assert [t["name"] for t in gateway.tools()] == ["fake__pid"]
            assert not gateway.children, "listing tools must not leave a server running"
            assert load_json(stats_path, None) == {"running": 0, "idle_stops": 0, "last_idle_stop": None}
            first = gateway.call({"name": "fake__pid", "arguments": {}})
            assert load_json(stats_path, None)["running"] == 1
            child = gateway.children["fake"]
            assert gateway.call({"name": "fake__pid", "arguments": {}}) == first, "should reuse"
            now = time.monotonic()
            assert not should_stop(child, now), "just used"
            child.last_used = now - IDLE_MINUTES * 60 - 1
            child.pending[0] = Future()
            assert not should_stop(child, now), "a call is still running"
            child.pending.clear()
            assert should_stop(child, now), "idle long enough"
            gateway.reap()
            assert child.proc.poll() is not None and not gateway.children
            stats = load_json(stats_path, None)
            assert stats["running"] == 0 and stats["idle_stops"] == 1 and stats["last_idle_stop"] > 0, stats
            helper = int(first["content"][0]["text"].split()[1])
            assert exited(helper), "stopping a server must stop what it started"
            assert gateway.call({"name": "fake__pid", "arguments": {}}) != first, "should restart"
        finally:
            gateway.close()
        assert not stats_path.exists()
        CONFIG, REGISTRY = Path(folder, "config.toml"), Path(folder, "new", "servers.json")
        original = ('model = "m"\n[mcp_servers.a]\ncommand = "a"\nargs = ["x"]\n[mcp_servers.a.tools.t]\napproval_mode = "approve"\n'
                    '[mcp_servers.web]\nurl = "u"\n[mcp_servers.off]\ncommand = "o"\nenabled = false\n'
                    '[mcp_servers.special]\ncommand = "s"\nenv_vars = ["K"]\n[mcp_servers."b"] # note\ncommand = "b"\n'
                    '[mcp_servers.guarded]\ncommand = "g"\n[mcp_servers.guarded.tools.t]\napproval_mode = "prompt"\n')
        CONFIG.write_text(original)
        import_servers()
        servers = tomllib.loads(CONFIG.read_text())["mcp_servers"]
        assert servers["a"]["enabled"] is False and servers["b"]["enabled"] is False
        assert "enabled" not in servers["special"] and set(load_json(REGISTRY, {})) == {"a", "b"}
        assert "enabled" not in servers["guarded"], "a stricter per-tool setting must keep applying"
        restore_servers()
        assert CONFIG.read_text() == original, "restore must undo import"
        assert load_json(REGISTRY, {}) == {}
    print("ok")


if __name__ == "__main__":
    actions = {"--import": import_servers, "--restore": restore_servers, "--refresh": refresh, "--selftest": selftest}
    actions.get(sys.argv[1] if len(sys.argv) > 1 else "", serve)()
