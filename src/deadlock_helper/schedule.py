"""Daily data refresh as a macOS launchd job: `refresh` (new matches since the latest patch),
then `peers` (your-level benchmark). launchd also runs a missed job when the Mac wakes up."""

from __future__ import annotations

import os
import plistlib
import shutil
import subprocess
import sys
from pathlib import Path

from .config import Paths

LABEL = "com.deadlock-helper.refresh"
PLIST = Path.home() / "Library" / "LaunchAgents" / f"{LABEL}.plist"


def _domain() -> str:
    return f"gui/{os.getuid()}"


def _job(paths: Paths, project: Path, hour: int, minute: int) -> dict:
    uv = shutil.which("uv") or "uv"
    data = f" --data-dir {paths.root}" if paths.root.resolve() != (project / "data").resolve() else ""
    script = (f"cd {project} && {uv} run deadlock-helper{data} refresh && "
              f"{uv} run deadlock-helper{data} peers")
    log = str(paths.root / "refresh.log")
    return {
        "Label": LABEL,
        "ProgramArguments": ["/bin/zsh", "-lc", script],
        "StartCalendarInterval": {"Hour": hour, "Minute": minute},
        "StandardOutPath": log,
        "StandardErrorPath": log,
        "WorkingDirectory": str(project),
    }


def install(paths: Paths, project: Path, hour: int = 6, minute: int = 0) -> str:
    if sys.platform != "darwin":
        return (f"Not macOS. Add this to `crontab -e` instead:\n"
                f"{minute} {hour} * * *  cd {project} && uv run deadlock-helper refresh && uv run deadlock-helper peers "
                f">> {paths.root / 'refresh.log'} 2>&1")
    PLIST.parent.mkdir(parents=True, exist_ok=True)
    if PLIST.exists():
        subprocess.run(["launchctl", "bootout", _domain(), str(PLIST)], capture_output=True)
    PLIST.write_bytes(plistlib.dumps(_job(paths, project, hour, minute)))
    r = subprocess.run(["launchctl", "bootstrap", _domain(), str(PLIST)], capture_output=True, text=True)
    if r.returncode != 0:
        return f"Wrote {PLIST} but launchctl refused to load it: {r.stderr.strip() or r.returncode}"
    return f"Daily refresh scheduled at {hour:02d}:{minute:02d} ({PLIST}). Log: {paths.root / 'refresh.log'}"


def remove() -> str:
    if not PLIST.exists():
        return "No scheduled refresh found."
    subprocess.run(["launchctl", "bootout", _domain(), str(PLIST)], capture_output=True)
    PLIST.unlink()
    return f"Removed the daily refresh ({PLIST})."


def status(paths: Paths) -> str:
    if not PLIST.exists():
        return "No daily refresh scheduled. Run `deadlock-helper schedule install`."
    job = plistlib.loads(PLIST.read_bytes())
    when = job.get("StartCalendarInterval", {})
    loaded = subprocess.run(["launchctl", "print", f"{_domain()}/{LABEL}"], capture_output=True).returncode == 0
    log = paths.root / "refresh.log"
    last = log.read_text().strip().splitlines()[-1] if log.exists() and log.stat().st_size else "no runs yet"
    return (f"Daily refresh at {when.get('Hour', 0):02d}:{when.get('Minute', 0):02d}, "
            f"{'loaded' if loaded else 'NOT loaded (run install again)'}.\nLast log line: {last}")
