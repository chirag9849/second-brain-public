"""Add (or remove) the Second Brain connector in the Claude desktop app's settings.

The desktop app keeps its settings in memory and rewrites its config file often, so an
edit made while it runs is lost. This script waits until the app is closed, then makes
the change, keeping a backup copy of the file next to it.

Run from a plain PowerShell window (not from a Claude chat inside the app):

    cd "<your Second Brain folder>"
    .venv\\Scripts\\python.exe scripts\\connect_claude.py           (add it)
    .venv\\Scripts\\python.exe scripts\\connect_claude.py --remove  (take it out)

Then quit Claude from the tray icon. When the script says "Done", open Claude again.
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NAME = "second-brain"
ENTRY = {
    "command": str(ROOT / ".venv" / "Scripts" / "python.exe"),
    "args": ["-m", "secondbrain.mcp_server"],
    "env": {"PYTHONPATH": str(ROOT)},
}


def config_files() -> list[Path]:
    local = os.environ.get("LOCALAPPDATA", "")
    roaming = os.environ.get("APPDATA", "")
    found = [Path(p) for p in glob.glob(os.path.join(local, "Claude-Data", "claude_*",
                                                     "claude_desktop_config.json"))]
    classic = Path(roaming) / "Claude" / "claude_desktop_config.json"
    if classic.exists():
        found.append(classic)
    return found


def desktop_running() -> bool:
    """True while the Claude desktop app runs (not the Claude Code helper it starts)."""
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "Get-Process -Name claude -ErrorAction SilentlyContinue | "
             "ForEach-Object { $_.Path }"],
            capture_output=True, text=True, timeout=20).stdout
    except (OSError, subprocess.SubprocessError):
        return False
    for path in out.splitlines():
        p = path.strip().lower()
        if p and "claude-code" not in p and "claude-data" not in p:
            return True
    return False


def change(path: Path, remove: bool) -> str:
    raw = path.read_text(encoding="utf-8-sig")       # a byte order mark is fine
    try:
        data = json.loads(raw) if raw.strip() else {}
    except ValueError as e:
        return (f"not changed: it isn't valid JSON ({e}). Fix the file or ask Claude's "
                "support, then run this again.")
    if not isinstance(data, dict):
        return "not changed: it doesn't hold a settings object."
    if data.get("mcpServers") is None:
        data["mcpServers"] = {}
    servers = data["mcpServers"]
    if not isinstance(servers, dict):
        return "not changed: its mcpServers entry isn't an object."
    if remove:
        if NAME not in servers:
            return "not there; nothing to remove"
        del servers[NAME]
    else:
        if servers.get(NAME) == ENTRY:
            return "already there"
        servers[NAME] = ENTRY
    backup = path.with_name(path.name + time.strftime(".bak-secondbrain-%Y%m%d-%H%M%S"))
    n = 2
    while backup.exists():
        backup = backup.with_name(backup.name.split("~")[0] + f"~{n}")
        n += 1
    shutil.copy2(path, backup)
    tmp = path.with_name(path.name + ".tmp-secondbrain")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    json.loads(tmp.read_text(encoding="utf-8"))
    os.replace(tmp, path)
    return ("removed" if remove else "added") + f" (backup: {backup.name})"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--remove", action="store_true", help="take the connector out")
    ap.add_argument("--now", action="store_true", help="don't wait for the app to close")
    args = ap.parse_args()
    if not args.remove and not Path(ENTRY["command"]).exists():
        print(f"There is no {ENTRY['command']}. Make the virtual environment first (see "
              "Install in the README), then run this again. Nothing was changed.")
        return 1
    files = config_files()
    if not files:
        print("No Claude desktop config file found. Open Claude once, then try again.")
        return 1
    if not args.now and desktop_running():
        print("Waiting for the Claude desktop app to close.")
        print("Quit it now: right-click the Claude icon in the tray, then Quit.")
        deadline = time.monotonic() + 600
        while desktop_running():
            if time.monotonic() > deadline:
                print("Claude is still open after 10 minutes. Nothing was changed.")
                return 1
            time.sleep(1)
        time.sleep(1)
    for path in files:
        print(f"{path}: {change(path, args.remove)}")
    print("Done. Open Claude again.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
