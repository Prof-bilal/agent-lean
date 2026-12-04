#!/usr/bin/env python3
"""Emit one read-only snapshot for the Usage panel."""

import json
import os
import subprocess
import sys
import time
from collections import defaultdict
from pathlib import Path

from browser_host import snapshot_path, valid_counts

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "desktop"))
from app_sleep import find_apps, memory_mb

PROC = Path("/proc")
TRIM_TAIL = 1 << 20
SERVICES = {
    "mongodb.service": "MongoDB",
    "docker.service": "Docker",
    "containerd.service": "containerd",
}


def memory():
    fields = dict(line.split(":", 1) for line in (PROC / "meminfo").read_text().splitlines())
    total, available = (int(fields[key].split()[0]) for key in ("MemTotal", "MemAvailable"))
    return {"total_mib": total // 1024, "available_mib": available // 1024,
            "used_mib": (total - available) // 1024}


def service_status(unit):
    if unit not in SERVICES:
        raise ValueError("service is not allowlisted")
    result = subprocess.run(
        ["systemctl", "show", unit, "--no-pager",
         "--property=ActiveState,SubState,ControlGroup"],
        check=True, capture_output=True, text=True, timeout=5)
    fields = dict(line.split("=", 1) for line in result.stdout.splitlines() if "=" in line)
    group = fields.get("ControlGroup", "")
    current = None
    if group:
        try:
            current = int((Path("/sys/fs/cgroup") / group.lstrip("/") / "memory.current").read_text()) // (1024 * 1024)
        except (OSError, ValueError):
            pass
    return {"unit": unit, "name": SERVICES[unit], "active": fields.get("ActiveState") == "active",
            "state": fields.get("SubState", fields.get("ActiveState", "unknown")),
            "memory_mib": current}


def services():
    rows = []
    for unit in SERVICES:
        try:
            rows.append(service_status(unit))
        except (OSError, subprocess.SubprocessError, ValueError):
            rows.append({"unit": unit, "name": SERVICES[unit], "active": False,
                         "state": "unavailable", "memory_mib": None})
    return rows


def change_service(action, unit):
    if action not in ("start", "stop") or unit not in SERVICES:
        raise ValueError("service action is not allowlisted")
    subprocess.run(["systemctl", action, unit], check=True, timeout=20)
    return service_status(unit)


def apps():
    rows = []
    for executable, (focused, groups) in find_apps().items():
        try:
            size = sum(map(memory_mb, groups))
        except FileNotFoundError:
            continue  # an app closed during the sample
        rows.append({"name": Path(executable).name, "mib": size, "focused": focused})
    return sorted(rows, key=lambda row: (-row["mib"], row["name"]))


def trims(path):
    count, reclaimed, latest = 0, 0, None
    # shortcut: count the last 1 MiB of the log, add indexed history if users need lifetime totals.
    with path.open("rb") as log:
        offset = max(0, log.seek(0, os.SEEK_END) - TRIM_TAIL)
        log.seek(max(0, offset - 1))
        data = log.read(TRIM_TAIL + 1)
    if offset:
        data = data[1:] if data.startswith(b"\n") else data.partition(b"\n")[2]
    for line in data.splitlines():
        try:
            row = json.loads(line)
            if (not isinstance(row, dict) or row.get("live") is not True
                    or row.get("holdout", False) is not False):
                continue
            before, after = row["memory_mb"], row["memory_after"]
            if (type(before) is not int or type(after) is not int or min(before, after) < 0
                    or not isinstance(row["app"], str) or not isinstance(row["time"], str)):
                continue
        except (KeyError, ValueError):
            continue
        delta = max(0, before - after)
        count += 1
        reclaimed += delta
        latest = {"app": row["app"], "time": row["time"], "reclaimed_mib": delta}
    return {"count": count, "reclaimed_mib": reclaimed, "latest": latest, "truncated": bool(offset)}


def gateway_id(args, cwd):
    if len(args) < 2:
        return None
    command = Path(args[0]).name
    if command in ("node", "nodejs") and args[1] == str(Path.home() / ".local/share/agent-lean/gateway.js"):
        if len(args) == 4 and args[2] == "--agent":
            return args[3]
    script = args[2] if args[1:2] == ["-B"] and len(args) > 2 else args[1]
    if command.startswith("python") and Path(script).name == "gateway.py" and args[-1] == script:
        parts = (cwd / script).parts
        if "codex-lean" in parts:
            return "codex"
        if "claude-lean" in parts:
            return "claude"
    return None


def mcp_activity(pids):
    directory = snapshot_path().parent / "codex-lean"
    totals = {"reporting": 0, "running": 0, "idle_stops": 0, "last_idle_stop": None}
    for pid in pids:
        try:
            start = (PROC / str(pid) / "stat").read_text().rsplit(")", 1)[1].split()[19]
            with (directory / f"{pid}-{start}.json").open("rb") as file:
                report = json.loads(file.read(1024))
            running, idle_stops, last = (report[key] for key in ("running", "idle_stops", "last_idle_stop"))
        except (OSError, IndexError, KeyError, TypeError, ValueError):
            continue
        if any(type(n) is not int or n < 0 for n in (running, idle_stops)):
            continue
        if (idle_stops == 0 and last is not None
                or idle_stops > 0 and (type(last) is not int or not 0 < last <= time.time())):
            continue
        totals["reporting"] += 1
        totals["running"] += running
        totals["idle_stops"] += idle_stops
        if last is not None:
            totals["last_idle_stop"] = max(last, totals["last_idle_stop"] or 0)
    return totals if totals["reporting"] else None


def agents():
    groups, children = defaultdict(set), defaultdict(list)
    uid = os.getuid()
    for proc in PROC.iterdir():
        if not proc.name.isdecimal():
            continue
        try:
            if proc.stat().st_uid != uid:
                continue
            stat = (proc / "stat").read_text()
            pid = int(proc.name)
            children[int(stat.rsplit(")", 1)[1].split()[1])].append(pid)
            name = stat.split("(", 1)[1].rsplit(")", 1)[0]
            if name in ("claude", "codex"):
                groups[name].add(pid)
        except (OSError, ValueError, IndexError):
            continue
    gateways = defaultdict(set)
    for pid in (pid for pids in children.values() for pid in pids):
        proc = PROC / str(pid)
        try:
            args = (proc / "cmdline").read_bytes().rstrip(b"\0").decode(errors="replace").split("\0")
            if len(args) < 2 or Path(args[1]).name not in ("-B", "gateway.py", "gateway.js"):
                continue
            agent = gateway_id(args, (proc / "cwd").readlink() if not Path(args[1]).is_absolute() else ROOT)
            if agent:
                gateways[agent].add(pid)
        except OSError:
            continue
    rows = []
    for agent in sorted(groups.keys() | gateways.keys()):
        pids = set()
        pending = list(groups[agent] | gateways[agent])
        while pending:
            pid = pending.pop()
            if pid not in pids:
                pids.add(pid)
                pending.extend(children[pid])
        total, measured = 0, 0
        for pid in pids:
            try:
                with (PROC / str(pid) / "smaps_rollup").open() as file:
                    value = next(line for line in file if line.startswith("Pss:"))
                total += int(value.split()[1])
                measured += 1
            except (OSError, StopIteration, ValueError):
                continue
        row = {"name": agent, "gateways": len(gateways[agent]), "sessions": len(groups[agent]),
               "pss_mib": total // 1024 if measured else None, "partial": measured < len(pids)}
        if agent == "codex":
            row["mcp"] = mcp_activity(gateways[agent])
        rows.append(row)
    return rows


def browser(path, now):
    with path.open("rb") as file:
        data = json.loads(file.read(513))
    updated = data.pop("updated_at", None) if isinstance(data, dict) else None
    if not valid_counts(data) or type(updated) is not int or not 0 < updated <= now:
        raise ValueError("invalid browser snapshot")
    return {**data, "updated_at": updated, "stale": now - updated > 180}


def snapshot():
    result = {}
    now = int(time.time())
    for name, collect in (("memory", memory), ("apps", apps), ("agents", agents),
                          ("services", services),
                          ("trims", lambda: trims(ROOT / "desktop/trim.log")),
                          ("browser", lambda: browser(snapshot_path(), now))):
        try:
            result[name] = {"data": collect()}
        except PermissionError:
            result[name] = {"error": "Permission denied"}
        except (OSError, ValueError, KeyError, subprocess.SubprocessError):
            result[name] = {"error": "Unavailable"}
    return result


if __name__ == "__main__":
    if len(sys.argv) == 3:
        try:
            print(json.dumps({"service": change_service(sys.argv[1], sys.argv[2])}))
        except (OSError, subprocess.SubprocessError, ValueError) as error:
            print(json.dumps({"error": str(error)}))
            raise SystemExit(1)
    else:
        print(json.dumps(snapshot()))
