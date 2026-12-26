#!/usr/bin/env python3
"""Standalone 140FPS Win32 Per-Pixel Alpha Overlay Renderer Daemon (desktop-control v7.0).

Decouples visual rendering completely from the MCP microkernel process:
  - Runs as an independent OS process communicating strictly via localhost UDP + atomic JSON state file
  - Monitors `--parent-pid` on a lightweight background thread so if the MCP host crashes or exits
    abnormally, the renderer gracefully triggers quit & fades out within ~1.2s (zero zombie overlays!)
  - Records its own PID in `overlay_daemon.pid` for diagnostics & clean lifecycle tracking
"""
from __future__ import annotations

import ctypes
import json
import os
import sys
import threading
import time

# Ensure package root (desktop-control/) is on sys.path so `import overlay` always works
_ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT_DIR not in sys.path:
    sys.path.insert(0, _ROOT_DIR)

import overlay as overlay_engine


def _pid_is_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    SYNCHRONIZE = 0x00100000
    WAIT_TIMEOUT = 0x00000102
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.OpenProcess(SYNCHRONIZE, False, int(pid))
    if not handle:
        return False
    try:
        return kernel32.WaitForSingleObject(handle, 0) == WAIT_TIMEOUT
    finally:
        kernel32.CloseHandle(handle)


def _start_parent_watchdog(parent_pid: int, state_file: str) -> None:
    """Watch the microkernel parent PID; if it dies unexpectedly, signal graceful fade-out quit."""
    if parent_pid <= 0:
        return

    def _watch():
        while True:
            time.sleep(1.2)
            if not _pid_is_alive(parent_pid):
                try:
                    tmp = state_file + ".orphan_quit"
                    payload = json.dumps({"active": False, "quit": True}, ensure_ascii=False).encode("utf-8")
                    with open(tmp, "wb") as f:
                        f.write(payload)
                    os.replace(tmp, state_file)
                except Exception:
                    pass
                time.sleep(1.0)
                os._exit(0)

    t = threading.Thread(target=_watch, name="OverlayParentWatchdog", daemon=True)
    t.start()


def main() -> None:
    if len(sys.argv) < 3:
        sys.stderr.write("Usage: overlay_daemon.py <state_file> <abort_file> [--parent-pid <pid>]\n")
        sys.exit(2)

    state_file = sys.argv[1]
    abort_file = sys.argv[2]
    parent_pid = 0
    if "--parent-pid" in sys.argv:
        try:
            idx = sys.argv.index("--parent-pid")
            parent_pid = int(sys.argv[idx + 1])
        except Exception:
            parent_pid = 0

    # Derive per-instance PID file from state_file so concurrent overlay daemons never collide
    pid_file = os.path.splitext(os.path.abspath(state_file))[0] + ".pid"
    try:
        with open(pid_file, "w", encoding="utf-8") as f:
            f.write(str(os.getpid()))
    except Exception:
        pass

    _start_parent_watchdog(parent_pid, state_file)

    try:
        overlay_engine.run_overlay(state_file, abort_file)
    finally:
        try:
            if os.path.exists(pid_file):
                os.remove(pid_file)
        except Exception:
            pass


if __name__ == "__main__":
    main()
