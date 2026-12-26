#!/usr/bin/env python3
"""CLI entry points for `uvx gemini-desktop-control` / `pip install gemini-desktop-control` (v8.5)."""
from __future__ import annotations

import os
import sys
from typing import Optional


def _ensure_root_on_path() -> str:
    pkg_dir = os.path.dirname(os.path.abspath(__file__))
    parent = os.path.dirname(pkg_dir)
    if parent not in sys.path:
        sys.path.insert(0, parent)
    return parent


def main(argv: Optional[list[str]] = None) -> None:
    """Primary entry point: `gemini-desktop-control [--http] [--port 8765] [--tray] [--all-tools] [--selftest]`."""
    _ensure_root_on_path()
    import server
    server.main(argv)


def tray_main() -> None:
    """Standalone lightweight Win32 system tray icon launcher (`gemini-desktop-control-tray`)."""
    _ensure_root_on_path()
    import json
    import time
    from tray_icon import DesktopControlTray

    tray = DesktopControlTray()
    ok = tray.start()
    print(json.dumps({"ok": ok, "tray": tray.status()}, ensure_ascii=False))
    if ok:
        try:
            while tray.status()["running"]:
                time.sleep(0.5)
        except KeyboardInterrupt:
            tray.stop()


def bench_main() -> None:
    """Run the 12-task Windows automated regression benchmark & HTML Time-Travel Replay generator."""
    _ensure_root_on_path()
    from benchmarks.run_benchmark import main as _run_bench
    _run_bench()


if __name__ == "__main__":
    main()
