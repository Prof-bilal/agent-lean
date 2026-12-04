"""Benchmark targets. Every document and project is generated inside work, so nothing of the user's is opened."""
import json
import shutil
import subprocess
from pathlib import Path

HOME = Path.home()
ELECTRON = ["--ozone-platform=wayland", "--password-store=basic"]
SITES = ["https://www.youtube.com", "https://github.com/Prof-bilal/omarchy-app-sleep",
         "https://news.ycombinator.com", "https://en.wikipedia.org/wiki/Linux",
         "https://github.com/omacom/omarchy", "https://www.bbc.com",
         "https://developer.mozilla.org/en-US/docs/Web/JavaScript", "https://docs.python.org/3/library/",
         "https://www.reddit.com", "https://stackoverflow.com/questions", "https://www.openstreetmap.org",
         "https://www.npmjs.com/package/react"]
TASK = ("Read module0.py, module1.py and module2.py in this folder and say in three sentences what they do. "
        "Do not change any file and do not run any command.")
# Agents that get TASK, signed in with a copy of their login file. Flags keep them from changing anything.
# name: (binary, arguments, login files relative to HOME)
SIGNED_IN = {
    "claude-code": ("claude", ["--permission-mode", "plan", TASK], [".claude/.credentials.json"]),
    "codex": ("codex", ["--no-daemon", "--sandbox", "read-only", TASK], [".codex/auth.json"]),
    "copilot": ("copilot", ["-i", TASK], [".copilot/config.json"]),
    "cline": ("cline", ["--plan", "--auto-approve", "false", TASK], [".cline/data/settings/providers.json"]),
    "command-code": ("command-code", ["--trust", "--plan", TASK], [".commandcode/auth.json"]),
    "pi": ("pi", ["--tools", "read", TASK], [".pi/agent/auth.json"]),
    "opencode": ("opencode", ["--prompt", TASK], []),
}
# Measured at their start screen: their sign-in lives in the keyring or was not found.
IDLE = {name: (name, [], []) for name in ("gemini", "cursor-agent", "crush", "amp", "qwen", "kilo", "omp")}


def real_path(tool):
    """Version-manager shims do not work with an empty HOME."""
    found = subprocess.run(["mise", "which", tool], capture_output=True, text=True).stdout.strip() or shutil.which(tool)
    return found if found and "/mise/shims/" not in found else None


def files(work):
    doc = work / "notes.txt"
    doc.write_text("".join(f"Line {i}: test text for the editor.\n" for i in range(20000)))
    project = work / "project"
    project.mkdir()
    for i in range(200):
        (project / f"module{i}.py").write_text("".join(f"def f{i}_{j}(x):\n    return x + {j}\n\n" for j in range(150)))
    for command in (["init", "-q"], ["add", "."],
                    ["-c", "user.name=bench", "-c", "user.email=bench@localhost", "commit", "-qm", "files"]):
        subprocess.run(["git", "-C", str(project), *command], check=True)
    vault = work / "vault"
    vault.mkdir()
    for i in range(300):
        (vault / f"note{i}.md").write_text(f"# Note {i}\n\n" + "A paragraph of notes with a [[note1]] link.\n\n" * 60)
    return doc, project, vault


def targets(work):
    """{name: dict(command, key, floor, settle, auth, seed)}. Missing programs are left out."""
    doc, project, vault = files(work)
    pdf = next(Path("/usr/share").glob("**/*.pdf"), None)
    found = {}

    def add(name, command, key="Page_Down", floor=8, settle=60, auth=(), seed=None):
        if command and all(command) and (shutil.which(command[0])):
            found[name] = {"command": command, "key": key, "floor": floor, "settle": settle, "auth": list(auth),
                           "seed": seed or {}}

    data = "--user-data-dir={home}/data"
    for name, binary in (("chromium", "chromium"), ("edge", "microsoft-edge-stable")):
        add(name, [binary, *ELECTRON, data, "--no-first-run", *SITES], key="ctrl+Tab", settle=90)
    add("firefox", ["firefox", "--no-remote", "--profile", "{home}", *SITES], key="ctrl+Tab", settle=90)
    for name, url in (("discord-web", "https://discord.com/login"), ("whatsapp-web", "https://web.whatsapp.com/"),
                      ("youtube-web", "https://youtube.com/")):
        add(name, ["chromium", *ELECTRON, data, "--no-first-run", f"--app={url}"], key="Tab", settle=90)

    editor = lambda *binary: [*binary, *ELECTRON, data, "--extensions-dir={home}/ext", str(project)]
    add("vscode", editor("code"))
    add("antigravity", editor("/opt/Antigravity/antigravity"))
    add("kiro", editor(str(HOME / "Applications/kiro-1.4.178/kiro"), "--no-sandbox"))
    add("claude-desktop", ["claude-desktop", *ELECTRON, data], key="Tab")
    add("t3code", ["t3code", *ELECTRON, data], key="Tab")
    add("shikigami", [str(HOME / "Applications/Shikigami-0.53.0/AppRun"), "--no-sandbox", *ELECTRON, data], key="Tab")
    add("deepai-code", [str(HOME / "Applications/DeepAI-Code-0.3.32-x86_64.AppImage"), "--no-sandbox", *ELECTRON, data],
        key="Tab")
    add("obsidian", ["obsidian", *ELECTRON, data],
        seed={"data/obsidian.json": json.dumps({"vaults": {"bench": {"path": str(vault), "open": True}}})})
    add("postman", ["/opt/postman/Postman", *ELECTRON, data], key="Tab")
    add("mongodb-compass", ["mongodb-compass", "--ignore-additional-command-line-flags", *ELECTRON, data], key="Tab")

    add("libreoffice", ["libreoffice", "-env:UserInstallation=file://{home}/lo", "--norestore", "--nologo",
                        "--writer", str(doc)])
    add("nautilus", ["nautilus", "--new-window", "/usr/share/icons/Adwaita/symbolic/actions"])
    add("papers", ["papers", str(pdf)] if pdf else None)
    add("omawrite", ["omawrite", str(doc)])
    add("omacalc", ["omacalc"], key="5", floor=2, settle=30)
    add("pinta", ["pinta"], key="Tab", floor=2)
    add("xournalpp", ["xournalpp"], key="Tab", floor=2)
    add("kdenlive", ["kdenlive"], key="Tab", floor=2)
    add("obs", ["obs", "--multi"], key="Tab", floor=2)
    add("mpv", ["mpv", "--no-config", "--pause", "--force-window=yes", "av://lavfi:testsrc=size=1280x720:rate=30"],
        key="period", settle=30)

    term = lambda *command: ["foot", "-o", "scrollback.lines=100000", "-e", *command]
    scroll = ["bash", "-c", "seq 400000; exec sleep 86400"]
    add("foot", term(*scroll), key="a", floor=1, settle=40)
    add("ghostty", ["ghostty", "--gtk-single-instance=false", "-e", *scroll], key="a", floor=1, settle=40)
    add("tmux", term("tmux", "-S", "{home}/tmux.sock", "new-session",
                     "seq 100000; exec sleep 86400"), key="a", floor=1, settle=40)
    add("neovim", term("nvim", str(doc)), settle=40)
    add("lazygit", term("lazygit", "-p", str(project)), key="Down", floor=1, settle=40)

    for name, (tool, arguments, auth) in {**SIGNED_IN, **IDLE}.items():
        binary = real_path(tool)
        if not binary:
            continue
        trust = json.dumps({"hasCompletedOnboarding": True, "theme": "dark",
                            "projects": {str(project): {"hasTrustDialogAccepted": True}}})
        seed = {"claude-code": {".claude/.claude.json": trust},
                "codex": {".codex/config.toml": f'[projects."{project}"]\ntrust_level = "trusted"\n'}}.get(name)
        add(name, term(binary, *arguments), key="a", floor=1, settle=90 if name in SIGNED_IN else 45, auth=auth, seed=seed)
    return found, project
