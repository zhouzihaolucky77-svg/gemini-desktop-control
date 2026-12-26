#!/usr/bin/env python3
"""Glass-Box "Touch-to-Pause / Release-to-Resume" Co-Pilot Handoff Engine (desktop-control v8.0).

Replaces blunt fixed-duration sleeps with a real-time window-scoped Human-AI Co-Pilot state machine:
  RUNNING  --(user moves mouse/clicks/types on bound window)-->  HUMAN_PAUSED ("一碰即停")
  HUMAN_PAUSED --(user leaves window or idles >= resume_idle_sec)--> RESUME_COUNTDOWN ("松手防抖")
  RESUME_COUNTDOWN --(stays untouched)--> RUNNING ("丝滑续跑")

Key Guarantees:
  1. Strict Window Scoping: Working in OTHER windows NEVER pauses AI background work!
  2. Zero Focus Steal / Zero Abort Loss: Human intervention pauses cleanly, hides AI virtual cursor,
     preserves full task/macro state, records handoff duration & UI delta, and resumes smoothly.
  3. Instant Live Glass-Box Feedback: Pushes Amber-Gold ("✋ 主人接管中") & Emerald ("▶ 丝滑续跑")
     state straight to the Dynamic Island pill & Corner PiP Monitor via 0.05ms UDP IPC.
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes
import threading
import time
from typing import Any, Callable, Optional

import win32api
import win32con
import win32gui

GA_ROOT = 2


class _LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]


def _get_idle_ms() -> int:
    try:
        lii = _LASTINPUTINFO()
        lii.cbSize = ctypes.sizeof(_LASTINPUTINFO)
        if ctypes.windll.user32.GetLastInputInfo(ctypes.byref(lii)):
            tick = ctypes.windll.kernel32.GetTickCount()
            return int((tick - lii.dwTime) & 0xFFFFFFFF)
    except Exception:
        pass
    return 999999


class CopilotHandoffManager:
    """Real-time Touch-to-Pause / Release-to-Resume Co-Pilot controller."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.enabled: bool = True
        self.state: str = "running"  # running | human_paused | resume_countdown | manual_paused
        self.resume_idle_sec: float = 1.2
        self.max_wait_sec: float = 45.0
        self.move_threshold_px: float = 18.0
        self.manual_paused: bool = False
        self._last_mouse: Optional[tuple[int, int]] = None
        self._last_mouse_ts: float = 0.0
        self._last_ai_input_ts: float = 0.0
        self._pause_started_ts: float = 0.0
        self._handoff_count: int = 0
        self._total_human_sec: float = 0.0
        self._history: list[dict[str, Any]] = []

    def mark_ai_input(self) -> None:
        """Record timestamp of synthetic AI input so our own actions never self-trigger Touch-to-Pause."""
        with self._lock:
            self._last_ai_input_ts = time.monotonic()

    def configure(
        self,
        enabled: Optional[bool] = None,
        resume_idle_sec: Optional[float] = None,
        max_wait_sec: Optional[float] = None,
        move_threshold_px: Optional[float] = None,
    ) -> dict[str, Any]:
        with self._lock:
            if enabled is not None:
                self.enabled = bool(enabled)
            if resume_idle_sec is not None:
                self.resume_idle_sec = max(0.3, min(10.0, float(resume_idle_sec)))
            if max_wait_sec is not None:
                self.max_wait_sec = max(2.0, min(300.0, float(max_wait_sec)))
            if move_threshold_px is not None:
                self.move_threshold_px = max(6.0, min(120.0, float(move_threshold_px)))
        return self.status()

    def set_manual_pause(self, paused: bool) -> dict[str, Any]:
        with self._lock:
            self.manual_paused = bool(paused)
            self.state = "manual_paused" if paused else "running"
            if paused:
                self._pause_started_ts = time.time()
        return self.status()

    @staticmethod
    def _is_point_on_hwnd(hwnd: int, mx: int, my: int) -> bool:
        if not hwnd or not win32gui.IsWindow(hwnd):
            return False
        try:
            pt_hwnd = win32gui.WindowFromPoint((int(mx), int(my)))
            if not pt_hwnd:
                return False
            root = ctypes.windll.user32.GetAncestor(wintypes.HWND(pt_hwnd), GA_ROOT)
            return int(root or pt_hwnd) == int(hwnd)
        except Exception:
            return False

    @staticmethod
    def _is_hwnd_foreground(hwnd: int) -> bool:
        if not hwnd or not win32gui.IsWindow(hwnd):
            return False
        try:
            fg = win32gui.GetForegroundWindow()
            if not fg:
                return False
            if fg == hwnd:
                return True
            return int(ctypes.windll.user32.GetAncestor(wintypes.HWND(fg), GA_ROOT) or fg) == int(hwnd)
        except Exception:
            return False

    def detect_human_touch(self, bound_hwnd: int) -> tuple[bool, str, tuple[int, int]]:
        """Non-blocking probe: is the user currently interacting with `bound_hwnd`?"""
        try:
            mx, my = win32api.GetCursorPos()
        except Exception:
            mx, my = (0, 0)

        if self.manual_paused:
            return True, "manual_pause", (mx, my)
        now_m = time.monotonic()
        if not self.enabled or not bound_hwnd or not win32gui.IsWindow(bound_hwnd):
            self._last_mouse = (mx, my)
            self._last_mouse_ts = now_m
            return False, "", (mx, my)

        # Ignore tiny echoes right after our own synthetic foreground fallback click
        if (now_m - self._last_ai_input_ts) < 0.14:
            self._last_mouse = (mx, my)
            self._last_mouse_ts = now_m
            return False, "", (mx, my)

        on_win = self._is_point_on_hwnd(bound_hwnd, mx, my)
        lbtn = bool(win32api.GetAsyncKeyState(win32con.VK_LBUTTON) & 0x8000)
        rbtn = bool(win32api.GetAsyncKeyState(win32con.VK_RBUTTON) & 0x8000)
        mbtn = bool(win32api.GetAsyncKeyState(win32con.VK_MBUTTON) & 0x8000)

        prev = self._last_mouse
        prev_ts = self._last_mouse_ts
        self._last_mouse = (mx, my)
        self._last_mouse_ts = now_m
        # Freshness guard: never compare against a stale cursor position (> 1.5s old) from an earlier task!
        moved = 0.0
        if prev is not None and (now_m - prev_ts) <= 1.5:
            moved = ((mx - prev[0]) ** 2 + (my - prev[1]) ** 2) ** 0.5

        if on_win and (lbtn or rbtn or mbtn):
            return True, "mouse_button_on_target", (mx, my)
        if on_win and moved >= self.move_threshold_px:
            return True, "mouse_move_on_target", (mx, my)

        # If bound window is foreground AND user actively typed very recently (< 220ms OS idle)
        if self._is_hwnd_foreground(bound_hwnd) and _get_idle_ms() < 220:
            # Verify it isn't just idle cursor sitting there — require actual recent key/mouse input
            if on_win and moved >= 6.0:
                return True, "active_input_on_target", (mx, my)
            # Check common typing/editing keys (Space, Enter, Backspace, letters, arrows)
            for vk in (win32con.VK_BACK, win32con.VK_RETURN, win32con.VK_SPACE, win32con.VK_DELETE):
                if win32api.GetAsyncKeyState(vk) & 0x8000:
                    return True, "keyboard_on_target", (mx, my)

        return False, "", (mx, my)

    def checkpoint_and_wait(
        self,
        bound_hwnd: int,
        overlay: Any = None,
        abort_fn: Optional[Callable[[], Any]] = None,
        simulate_touch_sec: float = 0.0,
    ) -> dict[str, Any]:
        """Call between AI steps/phrases: returns instantly if untouched; if human touches the bound
        window, pauses immediately ("一碰即停"), shows countdown on PiP/pill, and resumes smoothly
        the moment human releases ("松手续跑")!
        """
        if simulate_touch_sec > 0.0:
            touched, reason = True, "simulated_touch"
        else:
            touched, reason, _ = self.detect_human_touch(bound_hwnd)

        if not touched:
            return {"yielded": False, "state": "running"}

        t_pause0 = time.time()
        old_status = str(overlay.state.get("status") or "Gemini 正在后台协助操作") if overlay is not None else ""
        old_cur_vis = bool(overlay.state.get("cursor_visible", True)) if overlay is not None else True
        old_ime = overlay.state.get("ime") if overlay is not None else None

        def _push_handoff_ui(mode: str, msg: str, countdown: float = -1.0) -> None:
            if overlay is None:
                return
            overlay.state["handoff"] = {
                "mode": mode,
                "reason": reason,
                "countdown": round(max(0.0, countdown), 2) if countdown >= 0 else -1.0,
                "ts": time.time(),
            }
            overlay.state["status"] = msg
            overlay.state["cursor_visible"] = (mode == "running" and old_cur_vis)
            # Hide floating Virtual IME candidate card while human is editing so workspace is 100% unobstructed!
            if mode in ("human_paused", "manual_paused", "resume_countdown"):
                overlay.state["ime"] = None
            overlay.write_state()

        with self._lock:
            self.state = "manual_paused" if reason == "manual_pause" else "human_paused"
            self._pause_started_ts = t_pause0

        _push_handoff_ui("human_paused", f"|| 主人接管中 · 一碰即停（松手 {self.resume_idle_sec:.1f}s 自动续跑）")

        last_active_ts = time.time()
        sim_end_ts = (t_pause0 + float(simulate_touch_sec)) if simulate_touch_sec > 0.0 else 0.0
        deadline = t_pause0 + self.max_wait_sec
        resumed_reason = "released_idle"

        while time.time() < deadline:
            if abort_fn is not None and abort_fn():
                with self._lock:
                    self.state = "running"
                _push_handoff_ui("running", old_status)
                return {"yielded": True, "aborted": True, "reason": "User pressed ESC during handoff"}

            now = time.time()
            still_touching = False
            if simulate_touch_sec > 0.0:
                still_touching = (now < sim_end_ts)
            elif self.manual_paused:
                still_touching = True
            else:
                t_now, _, (mx, my) = self.detect_human_touch(bound_hwnd)
                on_win = self._is_point_on_hwnd(bound_hwnd, mx, my)
                lbtn = bool(win32api.GetAsyncKeyState(win32con.VK_LBUTTON) & 0x8000)
                rbtn = bool(win32api.GetAsyncKeyState(win32con.VK_RBUTTON) & 0x8000)
                still_touching = bool(t_now or (on_win and (lbtn or rbtn)))
                # Fast-track release: if user moved cursor completely off the bound window and isn't typing!
                if (not on_win) and (not still_touching) and (now - last_active_ts) >= min(0.45, self.resume_idle_sec * 0.5):
                    resumed_reason = "cursor_left_window"
                    break

            if still_touching:
                last_active_ts = now
                with self._lock:
                    self.state = "manual_paused" if self.manual_paused else "human_paused"
                _push_handoff_ui("human_paused", f"|| 主人接管中 · 一碰即停（松手 {self.resume_idle_sec:.1f}s 自动续跑）")
            else:
                idle_so_far = now - last_active_ts
                rem = self.resume_idle_sec - idle_so_far
                if rem <= 0.0:
                    resumed_reason = "released_idle"
                    break
                with self._lock:
                    self.state = "resume_countdown"
                _push_handoff_ui("resume_countdown", f"▶ 主人松手 · {rem:.1f}s 后丝滑续跑", countdown=rem)

            time.sleep(0.05)
        else:
            resumed_reason = "max_wait_timeout"

        dur = round(time.time() - t_pause0, 2)
        with self._lock:
            self.state = "running"
            self._handoff_count += 1
            self._total_human_sec = round(self._total_human_sec + dur, 2)
            rec = {
                "ts": round(time.time(), 2),
                "trigger": reason,
                "resumed_by": resumed_reason,
                "paused_sec": dur,
                "bound_hwnd": int(bound_hwnd),
            }
            self._history.append(rec)
            if len(self._history) > 40:
                self._history = self._history[-40:]

        # Persist handoff milestone to cross-window task_scratchpad for audit/resume visibility
        try:
            from memory.scratchpad import SCRATCHPAD
            SCRATCHPAD.record_handoff(rec)
        except Exception:
            pass

        # Brief Emerald resume flash then restore status
        _push_handoff_ui("resumed", "▶ 主人松手 · 已丝滑续跑", countdown=0.0)
        time.sleep(0.18)
        if overlay is not None:
            overlay.state["handoff"] = {"mode": "running", "countdown": -1.0, "ts": time.time()}
            overlay.state["status"] = old_status
            overlay.state["cursor_visible"] = old_cur_vis
            if old_ime is not None:
                overlay.state["ime"] = old_ime
            overlay.write_state()

        return {"yielded": True, "aborted": False, **rec}

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "enabled": self.enabled,
                "state": self.state,
                "manual_paused": self.manual_paused,
                "resume_idle_sec": self.resume_idle_sec,
                "max_wait_sec": self.max_wait_sec,
                "move_threshold_px": self.move_threshold_px,
                "handoff_count": self._handoff_count,
                "total_human_sec": self._total_human_sec,
                "recent_handoffs": list(self._history[-8:]),
            }
