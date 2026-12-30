"""CLI launcher for the cross-platform MayaKeeps Electron desktop widget."""
from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import sys


def _find_desktop_dir() -> Path:
    candidates = [
        Path(__file__).resolve().parents[2] / "desktop",
        Path.cwd() / "desktop",
    ]
    for path in candidates:
        if (path / "package.json").exists() and (path / "main.js").exists():
            return path
    raise FileNotFoundError(
        "Could not locate the 'desktop/' Electron widget directory. "
        "Run from the MayaKeeps repository root."
    )


def _find_electron_binary(desktop_dir: Path, *, is_win: bool | None = None) -> list[str] | None:
    if is_win is None:
        is_win = os.name == "nt"
    local_bin = desktop_dir / "node_modules" / ".bin" / ("electron.cmd" if is_win else "electron")
    if local_bin.exists():
        return [str(local_bin), str(desktop_dir)]
    global_bin = shutil.which("electron")
    if global_bin:
        return [global_bin, str(desktop_dir)]
    return None


def main() -> None:
    try:
        desktop_dir = _find_desktop_dir()
    except FileNotFoundError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        sys.exit(1)

    cmd = _find_electron_binary(desktop_dir)
    if cmd is None:
        print(
            "Electron is not installed for the desktop widget yet.\n"
            f"Run:\n  cd {desktop_dir} && npm install\n"
            "Then run `mayakeeps-widget` again.",
            file=sys.stderr,
        )
        sys.exit(1)

    env = os.environ.copy()
    env.pop("ELECTRON_RUN_AS_NODE", None)
    try:
        proc = subprocess.run(cmd, cwd=str(desktop_dir), env=env)
        sys.exit(proc.returncode)
    except KeyboardInterrupt:
        sys.exit(0)


if __name__ == "__main__":
    main()
