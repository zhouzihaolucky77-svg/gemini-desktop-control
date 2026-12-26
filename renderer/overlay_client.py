#!/usr/bin/env python3
"""IPC Client for the Standalone 140FPS Overlay Renderer Daemon (desktop-control v7.0).

Zero Win32 GDI/DIB rendering logic lives in the microkernel or plugins. All visual feedback
(Aurora 2.0 border, 4-corner target lock reticle, cubic Bezier cursor choreography, click ripple,
Dynamic Island status pill, and 1px caret-locked Virtual IME) flows over zero-latency UDP packets
to `renderer/overlay_daemon.py`.
"""
from __future__ import annotations

import atexit
import json
import math
import os
import socket
import subprocess
import sys
import time
from typing import Any, Callable, Optional

import pyautogui
import win32gui

import reliability
import vision_tools


class OverlayClient:
    """Manages lifecycle & zero-latency UDP IPC with the independent `overlay_daemon.py` process."""

    def __init__(self, base_dir: str, shot_dir: str):
        self.base_dir = base_dir
        self.shot_dir = shot_dir
        self.daemon_script = os.path.join(base_dir, "renderer", "overlay_daemon.py")
        if not os.path.exists(self.daemon_script):
            self.daemon_script = os.path.join(base_dir, "overlay.py")

        # Per-PID & per-instance IPC files prevent collisions when stdio & --http instances run concurrently;
        # `overlay_abort.json` remains intentionally global so ESC or Tray Emergency Stop aborts ANY instance!
        inst_tag = f"{os.getpid()}_{id(self) & 0xFFFF:04x}"
        self.state_file = os.path.join(shot_dir, f"overlay_state_{inst_tag}.json")
        self.port_file = self.state_file + ".port"
        self.abort_file = os.path.join(shot_dir, "overlay_abort.json")
        self.err_log_path = os.path.join(shot_dir, f"overlay_err_{inst_tag}.log")

        self._proc: Optional[subprocess.Popen] = None
        self._udp_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._port: int = 0
        self.session_started_ts: float = 0.0
        self._last_heartbeat_ts: float = 0.0

        self.state: dict[str, Any] = {
            "active": False,
            "status": "Gemini 正在后台协助操作",
            "target_hwnd": 0,
            "target_rect": None,
            "cursor": None,
            "cursor_visible": True,
            "cursor_mode": "glide",
            "theme": "light",
            "click_ts": 0.0,
            "click_pos": None,
            "ime": None,
            "lock_rect": None,
            "lock_ts": 0.0,
            "progress": -1.0,
            "pip": {"enabled": False, "corner": "bottom_right", "fps": 3.5, "width": 316, "height": 218, "always_show": False},
            "handoff": {"mode": "running", "countdown": -1.0},
            "step_badge": "",
            "quit": False,
        }
        atexit.register(self.stop)

    def is_alive(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    @property
    def pid(self) -> int:
        return int(self._proc.pid) if self.is_alive() and self._proc is not None else 0

    def status_dict(self) -> dict[str, Any]:
        uptime = round(time.time() - self.session_started_ts, 1) if self.session_started_ts > 0 else 0.0
        return {
            "mode": "independent_daemon",
            "daemon_script": os.path.basename(self.daemon_script),
            "alive": self.is_alive(),
            "pid": self.pid,
            "udp_port": self._port,
            "uptime_sec": uptime,
            "state_file": os.path.basename(self.state_file),
            "err_log_path": os.path.basename(self.err_log_path),
        }

    def clear_abort_flag(self) -> None:
        if os.path.exists(self.abort_file):
            try:
                os.remove(self.abort_file)
            except Exception:
                pass

    def is_aborted(self, auto_clear_stale: bool = False) -> Optional[dict[str, Any]]:
        if os.path.exists(self.abort_file):
            try:
                age = time.time() - os.path.getmtime(self.abort_file)
                if auto_clear_stale and (not self.is_alive()) and age > 15.0:
                    os.remove(self.abort_file)
                    return None
                with open(self.abort_file, "r", encoding="utf-8") as f:
                    data = json.load(f)
                return {"ok": False, "aborted": True, "reason": data.get("reason", "User pressed ESC")}
            except Exception:
                return {"ok": False, "aborted": True, "reason": "User pressed ESC"}
        return None

    def sleep_abortable(self, seconds: float) -> bool:
        """Sleep in small slices so ESC abort is detected within ~35ms. Returns True if aborted."""
        end = time.time() + max(0.0, float(seconds))
        while True:
            if self.is_aborted():
                return True
            rem = end - time.time()
            if rem <= 0:
                return False
            time.sleep(min(0.035, rem))

    def refresh_port(self) -> int:
        if self._port > 0:
            return self._port
        try:
            if os.path.exists(self.port_file):
                with open(self.port_file, "r", encoding="utf-8") as f:
                    p = int(f.read().strip())
                if 1024 <= p <= 65535:
                    self._port = p
                    return self._port
        except Exception:
            pass
        return 0

    def write_state(self, force_file: bool = False) -> None:
        """Push overlay state via 0.05ms localhost UDP with atomic state-file fallback."""
        payload = json.dumps(self.state, ensure_ascii=False).encode("utf-8")
        port = self.refresh_port()
        sent_udp = False
        if port > 0:
            try:
                self._udp_sock.sendto(payload, ("127.0.0.1", port))
                sent_udp = True
            except Exception:
                pass
        if force_file or not sent_udp:
            tmp = self.state_file + ".tmp"
            try:
                with open(tmp, "wb") as f:
                    f.write(payload)
                os.replace(tmp, self.state_file)
            except Exception:
                pass

    def ensure(self, status: str = "Gemini 正在后台协助操作", bound_hwnd: int = 0) -> None:
        now = time.time()
        if self.session_started_ts <= 0.0:
            self.session_started_ts = now

        self.state["active"] = True
        self.state["quit"] = False
        self.state["status"] = status
        if bound_hwnd:
            if win32gui.IsWindow(bound_hwnd):
                self.state["target_hwnd"] = int(bound_hwnd)
                if not self.state.get("target_rect"):
                    self.state["target_rect"] = list(vision_tools.get_dwm_bounds(bound_hwnd))
            else:
                self.state["target_hwnd"] = 0
                self.state["target_rect"] = None

        # Self-heal if daemon spawned but never published its UDP port
        if self.is_alive() and self.refresh_port() == 0:
            try:
                if self._proc is not None:
                    self._proc.terminate()
                    self._proc.wait(timeout=1.0)
            except Exception:
                try:
                    if self._proc is not None:
                        self._proc.kill()
                except Exception:
                    pass
            self._proc = None

        if not self.is_alive():
            self._port = 0
            try:
                if os.path.exists(self.port_file):
                    os.remove(self.port_file)
            except Exception:
                pass
            self.write_state(force_file=True)
            self._last_heartbeat_ts = now
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            err_fh = None
            try:
                err_fh = open(self.err_log_path, "wb")
            except Exception:
                err_fh = None
            # CRITICAL Windows MCP fix: NEVER inherit parent stdin pipe (prevents NtQueryInformationFile deadlock!)
            child_env = os.environ.copy()
            child_env.setdefault("OPENBLAS_NUM_THREADS", "1")
            child_env.setdefault("OMP_NUM_THREADS", "1")
            cmd = [sys.executable, self.daemon_script, self.state_file, self.abort_file, "--parent-pid", str(os.getpid())]
            try:
                self._proc = subprocess.Popen(
                    cmd,
                    creationflags=creationflags,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=err_fh if err_fh is not None else subprocess.DEVNULL,
                    close_fds=True,
                    env=child_env,
                )
            finally:
                if err_fh is not None:
                    try:
                        err_fh.close()
                    except Exception:
                        pass
            deadline = time.time() + 2.0
            while time.time() < deadline:
                if self.refresh_port() > 0:
                    break
                time.sleep(0.025)
            self.write_state(force_file=True)
        else:
            if now - self._last_heartbeat_ts >= 30.0:
                self._last_heartbeat_ts = now
                self.write_state(force_file=True)
            else:
                self.write_state()

    def stop(self) -> None:
        was_running = self.is_alive() or self._port > 0 or os.path.exists(self.state_file)
        self.state["active"] = False
        self.state["ime"] = None
        self.state["lock_rect"] = None
        self.state["cursor"] = None
        self.state["target_hwnd"] = 0
        self.state["target_rect"] = None
        self.state["progress"] = -1.0
        self.state["step_badge"] = ""
        self.state["handoff"] = {"mode": "running", "countdown": -1.0}
        if isinstance(self.state.get("pip"), dict):
            self.state["pip"]["enabled"] = False
        self.state["quit"] = True
        if was_running:
            self.write_state(force_file=True)
        if self.is_alive() and self._proc is not None:
            try:
                self._proc.wait(timeout=0.9)
            except Exception:
                try:
                    self._proc.terminate()
                    self._proc.wait(timeout=0.4)
                except Exception:
                    pass
        self._proc = None
        self._port = 0
        self.session_started_ts = 0.0
        self._last_heartbeat_ts = 0.0
        # Clean up our per-instance IPC files (preserve non-empty stderr logs for diagnostics)
        for fp in (self.state_file, self.port_file, self.state_file + ".tmp"):
            try:
                if os.path.exists(fp):
                    os.remove(fp)
            except Exception:
                pass
        try:
            if os.path.exists(self.err_log_path) and os.path.getsize(self.err_log_path) == 0:
                os.remove(self.err_log_path)
        except Exception:
            pass
        try:
            reliability.LOOP_TRACKER.reset()
        except Exception:
            pass

    def flash_target_lock(self, rect: list[int] | tuple[int, int, int, int]) -> None:
        if rect and len(rect) == 4:
            self.state["lock_rect"] = [int(v) for v in rect]
            self.state["lock_ts"] = time.time()
            self.write_state()

    def set_ime(
        self,
        mode: str,
        pinyin: str,
        candidates: list[str],
        pos: list[int],
        task_badge: str,
        progress: float,
        selected: int = 0,
        committed: bool = False,
    ) -> None:
        self.state["ime"] = {
            "visible": True,
            "mode": mode,
            "pinyin": pinyin,
            "candidates": candidates,
            "selected": selected,
            "committed": committed,
            "pos": [int(pos[0]), int(pos[1])],
            "task_badge": task_badge,
            "progress": max(0.0, min(1.0, float(progress))),
        }
        self.write_state()

    def clear_ime(self) -> None:
        if self.state.get("ime") is not None:
            self.state["ime"] = None
            self.write_state()

    def set_progress(self, progress: float) -> None:
        self.state["progress"] = progress
        self.write_state()

    def set_pip(
        self,
        enabled: bool,
        corner: str = "bottom_right",
        fps: float = 3.5,
        width: int = 316,
        height: int = 218,
        always_show: bool = False,
    ) -> dict[str, Any]:
        self.state["pip"] = {
            "enabled": bool(enabled),
            "corner": str(corner or "bottom_right").lower(),
            "fps": max(1.0, min(6.0, float(fps or 3.5))),
            "width": max(240, min(480, int(width))),
            "height": max(168, min(340, int(height))),
            "always_show": bool(always_show),
        }
        self.write_state()
        return dict(self.state["pip"])

    def set_step_badge(self, badge: str, progress: Optional[float] = None) -> None:
        self.state["step_badge"] = str(badge or "")[:64]
        if progress is not None:
            self.state["progress"] = float(progress)
        self.write_state()

    def glide_cursor(
        self,
        x: int,
        y: int,
        click_ripple: bool = False,
        duration: float = 0.0,
        dwell: float = 0.08,
        lock_rect: Optional[list[int]] = None,
        on_click: Optional[Callable[[], None]] = None,
    ) -> None:
        """Signature Gemini visual choreography: soft fade-in spawn -> Cubic Bezier arc -> click ripple + callback."""
        tx, ty = int(x), int(y)
        cur = self.state.get("cursor")
        was_visible = bool(self.state.get("cursor_visible"))
        dist_existing = math.hypot(tx - float(cur[0]), ty - float(cur[1])) if (cur and len(cur) == 2) else 0.0

        if (not was_visible) or (cur is None) or (dist_existing < 26.0):
            sw_s, sh_s = pyautogui.size()
            tr = self.state.get("target_rect")
            if tr and len(tr) == 4 and (tr[2] - tr[0]) > 220 and (tr[3] - tr[1]) > 140:
                wcx = int((tr[0] + tr[2]) * 0.62)
                wcy = int((tr[1] + tr[3]) * 0.62)
                sx = wcx if abs(wcx - tx) >= 130 else (tx + (185 if tx + 210 < tr[2] else -185))
                sy = wcy if abs(wcy - ty) >= 95 else (ty + (130 if ty + 150 < tr[3] else -130))
            else:
                sx = tx + (185 if tx + 210 < sw_s else -185)
                sy = ty + (125 if ty + 145 < sh_s else -125)
            sx = max(24, min(sw_s - 24, int(sx)))
            sy = max(24, min(sh_s - 24, int(sy)))
            self.state["cursor_mode"] = "spawn"
            self.state["cursor"] = [sx, sy]
            self.state["cursor_visible"] = True
            self.write_state()
            if self.sleep_abortable(0.16):
                return
            cur = [sx, sy]

        dist = math.hypot(tx - float(cur[0]), ty - float(cur[1]))
        if duration <= 0.0:
            eff_dur = max(0.32, min(0.58, 0.26 + 0.13 * math.log2(1.0 + dist / 100.0)))
        else:
            eff_dur = max(0.20, min(float(duration), 1.2))

        self.state["cursor_visible"] = True
        self.state["cursor_mode"] = "glide"
        self.state["cursor"] = [tx, ty]
        self.state["cursor_duration"] = round(eff_dur, 3)
        if lock_rect and len(lock_rect) == 4:
            self.state["lock_rect"] = [int(v) for v in lock_rect]
            self.state["lock_ts"] = time.time()
        self.write_state()
        if self.sleep_abortable(eff_dur + max(0.0, float(dwell))):
            return

        if click_ripple:
            self.state["click_pos"] = [tx, ty]
            self.state["click_ts"] = time.time()
            self.write_state()
            if callable(on_click):
                try:
                    on_click()
                except Exception:
                    pass
            self.sleep_abortable(0.24)
        elif callable(on_click):
            try:
                on_click()
            except Exception:
                pass
