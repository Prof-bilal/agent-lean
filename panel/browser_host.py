#!/usr/bin/env python3
"""Optional Chromium native host. Accepts aggregate tab counts only."""

import argparse
import json
import os
import re
import struct
import sys
import tempfile
import time
from pathlib import Path

HOST = "com.agentlean.browser_stats"
BROWSERS = {"chromium": "chromium", "chrome": "google-chrome"}


def snapshot_path():
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    return Path(runtime or f"/run/user/{os.getuid()}") / "agent-lean-browser.json"


def valid_counts(value):
    return (isinstance(value, dict) and set(value) == {"total", "asleep"}
            and all(type(n) is int for n in value.values())
            and 0 <= value["asleep"] <= value["total"])


def receive(source, sink, path):
    header = source.read(4)
    size = struct.unpack("=I", header)[0] if len(header) == 4 else 0
    if not 0 < size <= 256:
        raise ValueError("invalid message size")
    payload = source.read(size)
    if len(payload) != size:
        raise ValueError("incomplete message")
    counts = json.loads(payload)
    if not valid_counts(counts):
        raise ValueError("expected aggregate tab counts")
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as temporary:
        name = Path(temporary.name)
        try:
            json.dump({**counts, "updated_at": int(time.time())}, temporary)
            temporary.close()
            name.replace(path)
        finally:
            name.unlink(missing_ok=True)
    response = b'{"ok":true}'
    sink.write(struct.pack("=I", len(response)) + response)
    sink.flush()


def register(browser, extension_id):
    if not re.fullmatch("[a-p]{32}", extension_id):
        raise ValueError("expected the 32-letter browser-lean extension ID")
    host = Path(__file__).resolve()
    if not os.access(host, os.X_OK):
        raise ValueError(f"make {host} executable first")
    config = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    target = config / BROWSERS[browser] / "NativeMessagingHosts" / f"{HOST}.json"
    manifest = {"name": HOST, "description": "Browser-Lean tab counts", "path": str(host),
                "type": "stdio", "allowed_origins": [f"chrome-extension://{extension_id}/"]}
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        with target.open("x") as file:
            json.dump(manifest, file, indent=2)
    except FileExistsError:
        if json.loads(target.read_text()) != manifest:
            raise ValueError(f"existing registration differs: {target}")
    print(target)


if __name__ == "__main__":
    try:
        if sys.argv[1:2] == ["--register"]:
            parser = argparse.ArgumentParser()
            parser.add_argument("--register", required=True, choices=BROWSERS)
            parser.add_argument("extension_id")
            args = parser.parse_args()
            register(args.register, args.extension_id)
        else:
            receive(sys.stdin.buffer, sys.stdout.buffer, snapshot_path())
    except (OSError, ValueError) as error:
        sys.exit(str(error))
