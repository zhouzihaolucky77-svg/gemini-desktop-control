#!/usr/bin/env python3
"""Microkernel Runtime Context shared across all plugins (desktop-control v7.0).

Replaces scattered module-level globals from the old 3,115-line monolith with a clean,
injectable `RuntimeContext` holding:
  - Bound window state & window resolution
  - Standalone `OverlayClient` (independent 140FPS renderer daemon)
  - Window-scoped Human-Yield Guard (`WindowFromPoint` + `GetAncestor`)
  - Capture-layer Privacy Guard enforcement helper
  - Caret query, input-box activation, WM_CHAR, warp-click-restore, and shot-cache pruning
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes
import os
import tempfile
import time
from typing import Any, Optional

import mss
import win32api
import win32con
import win32gui
import win32process

import bg_driver
from kernel import privacy_guard
from kernel.copilot_handoff import CopilotHandoffManager
from kernel.event_bus import EVENT_BUS
import pro_input
from renderer.overlay_client import OverlayClient
import vision_tools

GA_ROOT = 2
MAX_CACHED_SHOTS = 30
_SHOT_PREFIXES = ("screen_", "region_", "annotated_", "window_", "som_", "apex_", "micro_", "cdp_", "icons_")


class _GUITHREADINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("hwndActive", wintypes.HWND),
        ("hwndFocus", wintypes.HWND),
        ("hwndCapture", wintypes.HWND),
        ("hwndMenuOwner", wintypes.HWND),
        ("hwndMoveSize", wintypes.HWND),
        ("hwndCaret", wintypes.HWND),
        ("rcCaret", wintypes.RECT),
    ]


class RuntimeContext:
    """Shared microkernel runtime injected into every plugin."""

    def __init__(self, base_dir: str, shot_dir: Optional[str] = None):
        self.base_dir = base_dir
        self.shot_dir = shot_dir or os.path.join(tempfile.gettempdir(), "agy_desktop_shots")
        os.makedirs(self.shot_dir, exist_ok=True)
        self.max_cached_shots = MAX_CACHED_SHOTS
        self.bound_hwnd: int = 0
        self.overlay = OverlayClient(base_dir=self.base_dir, shot_dir=self.shot_dir)
        self.handoff = CopilotHandoffManager()
        self.registry: Any = None  # attached by microkernel bootstrap
        EVENT_BUS.add_listener(self._on_bound_window_event)

    def _on_bound_window_event(self, ev: dict[str, Any]) -> None:
        """Push bound-window geometry changes directly to the standalone 140FPS overlay without polling."""
        bh = self.bound_hwnd
        if not bh or ev.get("root_hwnd") != bh:
            return
        if ev.get("event") in ("movesize_end", "location_change", "minimize_end"):
            try:
                if win32gui.IsWindow(bh) and not win32gui.IsIconic(bh):
                    rect = list(vision_tools.get_dwm_bounds(bh))
                    if self.overlay.state.get("target_rect") != rect:
                        self.overlay.state["target_rect"] = rect
                        self.overlay.write_state()
            except Exception:
                pass

    # ── Shot cache management ─────────────────────────────────────────────────
    def prune_shot_dir(self, max_keep: int = MAX_CACHED_SHOTS) -> int:
        removed = 0
        try:
            entries = []
            for fn in os.listdir(self.shot_dir):
                if fn.endswith(".png") and fn.startswith(_SHOT_PREFIXES):
                    full = os.path.join(self.shot_dir, fn)
                    try:
                        entries.append((os.path.getmtime(full), full))
                    except OSError:
                        pass
            if len(entries) > max_keep:
                entries.sort(key=lambda x: x[0])
                for _, full in entries[: len(entries) - max_keep]:
                    try:
                        os.remove(full)
                        removed += 1
                    except OSError:
                        pass
        except Exception:
            pass
        return removed

    def count_cached_shots(self) -> int:
        try:
            return sum(
                1 for fn in os.listdir(self.shot_dir)
                if fn.endswith(".png") and fn.startswith(_SHOT_PREFIXES)
            )
        except Exception:
            return 0

    # ── Window & Privacy Helpers ──────────────────────────────────────────────
    def get_foreground_title(self) -> str:
        try:
            hwnd = win32gui.GetForegroundWindow()
            return win32gui.GetWindowText(hwnd) if hwnd else ""
        except Exception:
            return ""

    def is_bound_foreground(self, hwnd: int) -> bool:
        if not hwnd or not win32gui.IsWindow(hwnd):
            return True
        try:
            fg = win32gui.GetForegroundWindow()
            if not fg:
                return False
            if fg == hwnd:
                return True
            return win32gui.GetAncestor(fg, win32con.GA_ROOT) == win32gui.GetAncestor(hwnd, win32con.GA_ROOT)
        except Exception:
            return False

    def check_foreground_guard(self, force: bool, action_desc: str) -> Optional[dict[str, Any]]:
        if not force and self.bound_hwnd and win32gui.IsWindow(self.bound_hwnd) and not self.is_bound_foreground(self.bound_hwnd):
            return {
                "ok": False,
                "error": (
                    f"Bound target window is not in foreground; refusing to run {action_desc} into another app. "
                    "Focus the target window first or pass force=True."
                ),
                "foreground_window": self.get_foreground_title(),
            }
        return None

    def enforce_privacy(self, hwnd: int = 0, title: str = "") -> Optional[dict[str, Any]]:
        """Return a structured privacy-blocked response if target window hits the capture-layer blacklist."""
        verdict = privacy_guard.check_window_privacy(hwnd=hwnd, title=title)
        if verdict.blocked:
            return {
                "ok": False,
                "privacy_blocked": True,
                "error": verdict.reason,
                "privacy": verdict.to_dict(),
            }
        return None

    def list_windows_raw(self, max_items: int = 30) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []

        def enum_cb(hwnd, _):
            if not win32gui.IsWindowVisible(hwnd):
                return
            title = (win32gui.GetWindowText(hwnd) or "").strip()
            if not title:
                return
            try:
                l, t, r, b = win32gui.GetWindowRect(hwnd)
                if r - l <= 10 or b - t <= 10:
                    return
                cls = win32gui.GetClassName(hwnd)
                proc = privacy_guard.get_process_name(hwnd)
                verdict = privacy_guard.check_window_privacy(hwnd=hwnd, title=title, process_name=proc)
                results.append({
                    "title": title,
                    "class_name": cls,
                    "process_name": proc,
                    "hwnd": hwnd,
                    "minimized": bool(win32gui.IsIconic(hwnd)),
                    "rect": [l, t, r, b],
                    "center": [int((l + r) / 2), int((t + b) / 2)],
                    "privacy_blocked": verdict.blocked,
                })
            except Exception:
                pass

        win32gui.EnumWindows(enum_cb, None)
        return results[:max_items]

    _WIN_ALIASES: dict[str, tuple[str, ...]] = {
        "记事本": ("记事本", "notepad"),
        "计算器": ("计算器", "calculator", "calc"),
        "画图": ("画图", "mspaint", "paint"),
        "资源管理器": ("文件资源管理器", "资源管理器", "cabinetwclass", "explorer.exe"),
        "浏览器": ("edge", "msedge", "chrome", "firefox"),
    }

    def find_window(self, title_keyword: str) -> Optional[dict[str, Any]]:
        kw = (title_keyword or "").strip().lower()
        if not kw:
            return None
        probes = self._WIN_ALIASES.get(kw, (kw,))
        wins = self.list_windows_raw(80)
        for p in probes:
            for w in wins:
                if p in w["title"].lower() or p in w["class_name"].lower() or p in w.get("process_name", "").lower():
                    return w
        return None

    def resolve_target_hwnd(self, title_keyword: str = "") -> int:
        if title_keyword:
            m = self.find_window(title_keyword)
            if m:
                return int(m["hwnd"])
        if self.bound_hwnd and win32gui.IsWindow(self.bound_hwnd):
            return int(self.bound_hwnd)
        return int(win32gui.GetForegroundWindow() or 0)

    def detect_window_theme(self, rect: tuple[int, int, int, int] | list[int], hwnd: int = 0, win_title: str = "") -> str:
        wt = (win_title or "").lower()
        if hwnd and win32gui.IsWindow(hwnd) and not self.is_bound_foreground(hwnd):
            if any(k in wt for k in ("visual studio", "vscode", "powershell", "terminal", "终端", "cmd", "dsh", "cursor")):
                return "dark"
            return "light"
        try:
            l, t, r, b = int(rect[0]), int(rect[1]), int(rect[2]), int(rect[3])
            cx = max(10, int(l + (r - l) * 0.5))
            cy = max(10, int(t + min(180, (b - t) * 0.45)))
            with mss.MSS() as sct:
                mon = sct.monitors[1]
                cx = min(mon["left"] + mon["width"] - 12, max(mon["left"] + 4, cx))
                cy = min(mon["top"] + mon["height"] - 12, max(mon["top"] + 4, cy))
                grab = sct.grab({"left": cx, "top": cy, "width": 8, "height": 8})
                rgb = grab.rgb
                if rgb:
                    lum = sum(rgb) / len(rgb)
                    return "light" if lum >= 135 else "dark"
        except Exception:
            pass
        return "light"

    def ensure_overlay(self, status: str = "Gemini 正在后台协助操作") -> None:
        if self.bound_hwnd and not win32gui.IsWindow(self.bound_hwnd):
            self.bound_hwnd = 0
        self.overlay.ensure(status=status, bound_hwnd=self.bound_hwnd)

    def stop_overlay(self) -> None:
        self.bound_hwnd = 0
        self.overlay.stop()

    def bind_overlay_hwnd(self, hwnd: int, status: str, cursor_pos: Optional[tuple[int, int]] = None) -> None:
        if hwnd and win32gui.IsWindow(hwnd):
            self.bound_hwnd = int(hwnd)
            rect = list(vision_tools.get_dwm_bounds(hwnd))
            title = win32gui.GetWindowText(hwnd) or ""
            self.overlay.state["target_hwnd"] = self.bound_hwnd
            self.overlay.state["target_rect"] = rect
            self.overlay.state["theme"] = self.detect_window_theme(rect, hwnd=hwnd, win_title=title)
            if cursor_pos is not None:
                self.overlay.state["cursor_visible"] = True
                self.overlay.state["cursor"] = [int(cursor_pos[0]), int(cursor_pos[1])]
        self.ensure_overlay(status)

    # ── Window-Scoped Human-Yield Guard ───────────────────────────────────────
    def is_mouse_on_bound_window(self, mx: int, my: int) -> bool:
        if not self.bound_hwnd or not win32gui.IsWindow(self.bound_hwnd):
            return False
        try:
            pt_hwnd = win32gui.WindowFromPoint((int(mx), int(my)))
            if not pt_hwnd:
                return False
            root = ctypes.windll.user32.GetAncestor(wintypes.HWND(pt_hwnd), GA_ROOT)
            return int(root or pt_hwnd) == int(self.bound_hwnd)
        except Exception:
            return False

    def check_copilot_handoff(self, bound_hwnd: int = 0, simulate_touch_sec: float = 0.0) -> dict[str, Any]:
        """Glass-Box 'Touch-to-Pause / Release-to-Resume' Co-Pilot check between steps/phrases."""
        hwnd = int(bound_hwnd or self.bound_hwnd or 0)
        return self.handoff.checkpoint_and_wait(
            bound_hwnd=hwnd,
            overlay=self.overlay,
            abort_fn=self.overlay.is_aborted,
            simulate_touch_sec=simulate_touch_sec,
        )

    def check_human_yield(self, prev_mouse: tuple[int, int] | None, yield_sec: float = 1.4) -> tuple[bool, tuple[int, int]]:
        try:
            mx, my = win32api.GetCursorPos()
        except Exception:
            return False, prev_mouse or (0, 0)
        if prev_mouse is None:
            return False, (mx, my)
        moved = ((mx - prev_mouse[0]) ** 2 + (my - prev_mouse[1]) ** 2) ** 0.5
        lbtn = bool(win32api.GetAsyncKeyState(win32con.VK_LBUTTON) & 0x8000)
        rbtn = bool(win32api.GetAsyncKeyState(win32con.VK_RBUTTON) & 0x8000)
        if (moved >= 28.0 or lbtn or rbtn) and self.is_mouse_on_bound_window(mx, my):
            old_status = str(self.overlay.state.get("status") or "Gemini 正在后台协助操作")
            self.ensure_overlay("主人正在操作本窗口 · 礼让中")
            self.overlay.sleep_abortable(yield_sec)
            try:
                nx, ny = win32api.GetCursorPos()
            except Exception:
                nx, ny = mx, my
            self.ensure_overlay(old_status)
            return True, (nx, ny)
        return False, (mx, my)

    # ── Low-Level Input & Caret Primitives ────────────────────────────────────
    def get_caret_screen_pos(
        self,
        hwnd: int,
        fallback_rect: tuple[int, int, int, int],
        uia_tp: object = None,
        back_chars: int = 0,
    ) -> Optional[list[int]]:
        fl, ft, fr, fb = fallback_rect
        if uia_tp is not None:
            try:
                import uiautomation as auto
                sels = uia_tp.GetSelection()
                if sels:
                    rng = sels[0].Clone()
                    if back_chars > 0:
                        try:
                            rng.MoveEndpointByUnit(auto.TextPatternRangeEndpoint.Start, auto.TextUnit.Character, -int(back_chars))
                        except Exception:
                            pass
                    rects = rng.GetBoundingRectangles()
                    if rects:
                        r0 = rects[0]
                        sx, sy = int(r0.left), int(r0.bottom)
                        if fl - 30 <= sx <= fr + 30 and ft - 30 <= sy <= fb + 30 and (r0.bottom - r0.top) >= 4:
                            return [sx, sy]
                    rng2 = sels[0].Clone()
                    if rng2.MoveEndpointByUnit(auto.TextPatternRangeEndpoint.Start, auto.TextUnit.Character, -1) != 0:
                        rects2 = rng2.GetBoundingRectangles()
                        if rects2:
                            r1 = rects2[-1]
                            sx, sy = int(r1.right), int(r1.bottom)
                            if fl - 30 <= sx <= fr + 30 and ft - 30 <= sy <= fb + 30:
                                return [sx, sy]
            except Exception:
                pass

        try:
            if not hwnd or not win32gui.IsWindow(hwnd):
                return None
            tid, _ = win32process.GetWindowThreadProcessId(hwnd)
            if not tid:
                return None
            info = _GUITHREADINFO()
            info.cbSize = ctypes.sizeof(_GUITHREADINFO)
            if not ctypes.windll.user32.GetGUIThreadInfo(tid, ctypes.byref(info)):
                return None
            ch = info.hwndCaret
            rc = info.rcCaret
            if ch and (rc.right - rc.left > 0 or rc.bottom - rc.top > 0):
                sx, sy = win32gui.ClientToScreen(ch, (rc.left, rc.bottom))
                if fl - 30 <= sx <= fr + 30 and ft - 30 <= sy <= fb + 30:
                    return [int(sx), int(sy)]
        except Exception:
            pass
        return None

    def activate_input_box(
        self,
        hwnd: int,
        uia_ctrl: object,
        edit_hwnd: int,
        click_x: int,
        click_y: int,
        physical: bool = False,
    ) -> str:
        if uia_ctrl is not None:
            try:
                uia_ctrl.SetFocus()
            except Exception:
                pass
        if edit_hwnd and win32gui.IsWindow(edit_hwnd) and not physical:
            try:
                r_bg = bg_driver.post_bg_click(edit_hwnd, click_x, click_y)
                if r_bg.get("ok"):
                    return "uia_focus+bg_wm_click"
            except Exception:
                pass
        if not physical and hwnd and win32gui.IsWindow(hwnd):
            try:
                r_tc = bg_driver.inject_touch_click(click_x, click_y, target_hwnd=hwnd)
                if r_tc.get("ok"):
                    return "inject_touch_select"
            except Exception:
                pass
        if physical or (hwnd and self.is_bound_foreground(hwnd)):
            try:
                self.handoff.mark_ai_input()
                pro_input.click_at(click_x, click_y, button="left", restore_mouse=True)
                self.handoff.mark_ai_input()
                return "foreground_click_select"
            except Exception:
                pass
        return "uia_focus_only"

    @staticmethod
    def post_wm_char(hwnd: int, ch: str) -> None:
        cp = ord(ch)
        if cp <= 0xFFFF:
            win32gui.PostMessage(hwnd, win32con.WM_CHAR, cp, 0)
        else:
            raw = ch.encode("utf-16-le")
            hi = int.from_bytes(raw[0:2], "little")
            lo = int.from_bytes(raw[2:4], "little")
            win32gui.PostMessage(hwnd, win32con.WM_CHAR, hi, 0)
            win32gui.PostMessage(hwnd, win32con.WM_CHAR, lo, 0)

    def warp_click_restore(self, x: int, y: int, button: str = "left", clicks: int = 1) -> None:
        self.handoff.mark_ai_input()
        try:
            orig_x, orig_y = win32api.GetCursorPos()
        except Exception:
            orig_x, orig_y = None, None
        try:
            win32api.SetCursorPos((int(x), int(y)))
            time.sleep(0.012)
            down_flag = win32con.MOUSEEVENTF_LEFTDOWN if button == "left" else win32con.MOUSEEVENTF_RIGHTDOWN
            up_flag = win32con.MOUSEEVENTF_LEFTUP if button == "left" else win32con.MOUSEEVENTF_RIGHTUP
            for i in range(max(1, clicks)):
                if i:
                    time.sleep(0.04)
                win32api.mouse_event(down_flag, 0, 0, 0, 0)
                time.sleep(0.015)
                win32api.mouse_event(up_flag, 0, 0, 0, 0)
            time.sleep(0.012)
        finally:
            if orig_x is not None and orig_y is not None:
                try:
                    win32api.SetCursorPos((int(orig_x), int(orig_y)))
                except Exception:
                    pass
            self.handoff.mark_ai_input()
