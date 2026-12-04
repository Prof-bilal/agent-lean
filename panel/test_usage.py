import io
import json
import os
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import browser_host
import collect


class UsageTest(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.path = Path(work.name)

    def test_service_controls_are_allowlisted(self):
        with self.assertRaises(ValueError):
            collect.service_status("sshd.service")
        with self.assertRaises(ValueError):
            collect.change_service("restart", "docker.service")

    def test_service_status_reads_state_and_cgroup_memory(self):
        cgroup = self.path / "system.slice" / "docker.service"
        cgroup.mkdir(parents=True)
        (cgroup / "memory.current").write_text(str(3 * 1024 * 1024))
        result = type("Result", (), {"stdout": "ActiveState=active\nSubState=running\nControlGroup=/system.slice/docker.service\n"})()
        with (patch.object(collect.subprocess, "run", return_value=result),
              patch.object(collect, "Path", lambda path: self.path if path == "/sys/fs/cgroup" else Path(path))):
            self.assertEqual(collect.service_status("docker.service"), {
                "unit": "docker.service", "name": "Docker", "active": True,
                "state": "running", "memory_mib": 3,
            })

    def test_trims_ignore_holdouts_dry_runs_and_bad_rows(self):
        path = self.path / "trim.log"
        row = {"time": "2026-12-04 10:09:08", "app": "code", "live": True,
               "holdout": False, "memory_mb": 700, "memory_after": 400}
        rows = [row, {**row, "holdout": True}, {**row, "live": False},
                [], {**row, "memory_after": 800}, {**row, "memory_after": "invalid"}]
        path.write_text("broken\n" + "\n".join(map(json.dumps, rows)))
        result = collect.trims(path)
        self.assertEqual((result["count"], result["reclaimed_mib"]), (2, 300))
        self.assertEqual(result["latest"]["reclaimed_mib"], 0)

    def test_agent_tree_counts_gateway_descendants_once(self):
        def process(pid, parent, name, args, pss):
            folder = self.path / str(pid)
            folder.mkdir()
            (folder / "stat").write_text(f"{pid} ({name}) S {parent}")
            (folder / "cmdline").write_bytes("\0".join(args).encode() + b"\0")
            if pss is not None:
                (folder / "smaps_rollup").write_text(f"Pss: {pss * 1024} kB\n")

        process(10, 1, "codex", ["codex"], 50)
        process(11, 10, "python3", ["python3", "/plugin/codex-lean/gateway.py"], 20)
        process(12, 11, "helper", ["helper"], 4)
        process(13, 11, "helper", ["helper"], None)
        with patch.object(collect, "PROC", self.path):
            self.assertEqual(collect.agents(), [
                {"name": "codex", "sessions": 1, "gateways": 1, "pss_mib": 74, "partial": True, "mcp": None},
            ])

    def test_mcp_activity_uses_only_valid_reports_from_live_gateways(self):
        reports = self.path / "codex-lean"
        reports.mkdir()
        for pid in (10, 20, 30):
            proc = self.path / str(pid)
            proc.mkdir()
            (proc / "stat").write_text(f"{pid} (python3) S " + "0 " * 18 + "99")
        for name, running, idle, last in (("10-99", 2, 1, 100), ("20-99", 3, 4, 200),
                                          ("30-99", True, 1, 100), ("30-98", 88, 9, 500)):
            (reports / f"{name}.json").write_text(json.dumps(
                {"running": running, "idle_stops": idle, "last_idle_stop": last}))
        with (patch.object(collect, "PROC", self.path),
              patch.object(collect, "snapshot_path", return_value=self.path / "browser.json")):
            self.assertEqual(collect.mcp_activity({10, 20, 30, 40}),
                             {"reporting": 2, "running": 5, "idle_stops": 5, "last_idle_stop": 200})

    def test_browser_protocol_rejects_extra_fields_and_preserves_snapshot(self):
        path = self.path / "browser.json"

        def send(value):
            body = json.dumps(value).encode()
            reply = io.BytesIO()
            browser_host.receive(io.BytesIO(struct.pack("=I", len(body)) + body), reply, path)
            return json.loads(reply.getvalue()[4:])

        with patch.object(browser_host.time, "time", return_value=1000):
            self.assertEqual(send({"total": 3, "asleep": 2}), {"ok": True})
        for invalid in ({"total": 3, "asleep": 2, "url": "private"},
                        {"total": 3, "asleep": 4}, {"total": True, "asleep": 0}):
            with self.assertRaises(ValueError):
                send(invalid)
        self.assertEqual(collect.browser(path, 1100),
                         {"total": 3, "asleep": 2, "updated_at": 1000, "stale": False})
        self.assertTrue(collect.browser(path, 1200)["stale"])
        self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)

    def test_sections_fail_independently(self):
        with (patch.object(collect, "memory", return_value={"total_mib": 1024}),
              patch.object(collect, "apps", side_effect=PermissionError),
              patch.object(collect, "snapshot_path", return_value=self.path / "missing")):
            result = collect.snapshot()
        self.assertEqual(result["memory"], {"data": {"total_mib": 1024}})
        self.assertEqual(result["apps"], {"error": "Permission denied"})
        self.assertEqual(result["browser"], {"error": "Unavailable"})

    def test_registration_is_repeatable_and_preserves_existing_host(self):
        extension_id = "a" * 32
        target = self.path / "chromium" / "NativeMessagingHosts" / f"{browser_host.HOST}.json"
        with (patch.dict(os.environ, {"XDG_CONFIG_HOME": str(self.path)}),
              patch("sys.stdout", new_callable=io.StringIO)):
            browser_host.register("chromium", extension_id)
            first = target.read_text()
            browser_host.register("chromium", extension_id)
            with self.assertRaisesRegex(ValueError, "existing registration differs"):
                browser_host.register("chromium", "b" * 32)
        self.assertEqual(json.loads(first)["allowed_origins"], [f"chrome-extension://{extension_id}/"])
        self.assertEqual(target.read_text(), first)
