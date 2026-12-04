import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class InstallerTests(unittest.TestCase):
    def test_fresh_install_and_rollback(self):
        # Exercise file placement and backup in isolation from the live shell.
        with tempfile.TemporaryDirectory() as work:
            work = Path(work)
            bin_dir = work / "bin"
            bin_dir.mkdir()
            commands = {
                "omarchy": """#!/bin/bash
case "$2" in validate) exit 0;; enable) touch "$TEST_ROOT/enabled";; disable) rm -f "$TEST_ROOT/enabled";; esac
""",
                "omarchy-shell": """#!/bin/bash
if [[ $2 = listPlugins ]]; then
    if compgen -G "$XDG_CONFIG_HOME/omarchy/plugins/*/manifest.json" >/dev/null; then
        if [[ -e $TEST_ROOT/enabled ]]; then active=true; else active=false; fi
        printf '[{"id":"agentlean.web-search","enabled":%s}]\n' "$active"
    else
        echo '[]'
    fi
fi
""",
                "uv": """#!/bin/bash
mkdir -p "$UV_PROJECT_ENVIRONMENT/bin"
ln -sf /usr/bin/true "$UV_PROJECT_ENVIRONMENT/bin/python"
""",
            }
            for name, script in commands.items():
                command = bin_dir / name
                command.write_text(script)
                command.chmod(0o700)
            env = dict(os.environ, XDG_CONFIG_HOME=str(work / "config"), XDG_DATA_HOME=str(work / "data"),
                       TEST_ROOT=str(work), PATH=f"{bin_dir}:{os.environ['PATH']}")

            def run(*args):
                return subprocess.check_output(["bash", str(ROOT / "install.sh"), *args], env=env, text=True)

            output = run()
            self.assertIn("ready", output)
            backup = output.split("Rollback backup: ", 1)[1].splitlines()[0]
            self.assertTrue((work / "enabled").exists())
            self.assertIn("already installed", run())
            self.assertIn("Rolled back", run("rollback", backup))
            self.assertFalse((work / "enabled").exists())
            self.assertFalse(list((work / "config/omarchy/plugins").iterdir()))
            self.assertFalse(list((work / "data/applications").iterdir()))


if __name__ == "__main__":
    unittest.main()
