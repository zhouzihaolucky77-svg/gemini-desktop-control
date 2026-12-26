#!/usr/bin/env python3
"""Core Session & Window Management Plugin (desktop-control v7.0)."""
from __future__ import annotations

from typing import Any, Optional

import pyautogui
import win32con
import win32gui

from kernel import privacy_guard
from kernel.event_bus import EVENT_BUS
from memory.scratchpad import SCRATCHPAD
from memory.skill_macros import SKILL_MACROS
from synergy import fast_verifier
import native_bridge
import vision_tools


def register(registry: Any, ctx: Any) -> None:
    def start_session(
        status: str = "Gemini 正在协助操控窗口",
        enable_pip: bool = False,
        pip_corner: str = "bottom_right",
    ) -> dict:
        """Start standalone 140FPS Aurora overlay renderer daemon, Win32 SetWinEventHook bus & optional Glass-Box PiP."""
        ctx.overlay.clear_abort_flag()
        pruned = ctx.prune_shot_dir()
        EVENT_BUS.start()
        ctx.ensure_overlay(status)
        if enable_pip:
            ctx.overlay.set_pip(enabled=True, corner=pip_corner, always_show=True)
        return {
            "ok": True,
            "overlay": "started",
            "status": status,
            "pruned_old_shots": pruned,
            "pip": dict(ctx.overlay.state.get("pip") or {}),
            "renderer": ctx.overlay.status_dict(),
            "event_bus": EVENT_BUS.status(),
        }

    def end_session() -> dict:
        """Gracefully fade out standalone Aurora overlay daemon and clean bound session state."""
        ctx.stop_overlay()
        return {"ok": True, "overlay": "stopped"}

    def desktop_info() -> dict:
        """Get v8.5 Production microkernel telemetry: screen, renderer, PiP, handoff, scratchpad, macros, synergy & accel."""
        w, h = pyautogui.size()
        mx, my = pyautogui.position()
        sp = SCRATCHPAD.read()
        try:
            from kernel import native_accel
            accel = native_accel.accel_status()
        except Exception:
            accel = {"rust_pyo3_loaded": False, "backend": "python"}
        return {
            "version": "v8.5-production",
            "architecture": "microkernel+13_plugins+standalone_140fps_pip+element_ir+capture_privacy+golden_channels+handoff+muscle_memory+synergy+streamable_http+tray",
            "screen_width": w,
            "screen_height": h,
            "user_mouse": [mx, my],
            "foreground_window": ctx.get_foreground_title(),
            "bound_hwnd": ctx.bound_hwnd,
            "bound_title": win32gui.GetWindowText(ctx.bound_hwnd) if (ctx.bound_hwnd and win32gui.IsWindow(ctx.bound_hwnd)) else "",
            "aborted": bool(ctx.overlay.is_aborted()),
            "session_uptime_sec": ctx.overlay.status_dict()["uptime_sec"],
            "cached_shots": ctx.count_cached_shots(),
            "max_cached_shots": ctx.max_cached_shots,
            "renderer": ctx.overlay.status_dict(),
            "pip": dict(ctx.overlay.state.get("pip") or {}),
            "handoff": ctx.handoff.status(),
            "event_bus": EVENT_BUS.status(),
            "scratchpad": sp["summary"],
            "saved_macros": len(SKILL_MACROS.list_macros()),
            "synergy": fast_verifier.SYNERGY_STATS.snapshot(),
            "native_accel": accel,
            "registry": ctx.registry.stats() if ctx.registry else {},
            "privacy_guard": {
                "active": True,
                "hard_blocked_processes": len(privacy_guard.HARD_BLOCKED_PROCESSES),
                "hard_blocked_titles": len(privacy_guard.HARD_BLOCKED_TITLE_KEYWORDS),
                "custom_rules": len(privacy_guard.get_privacy_policy()["custom_blocked_titles"])
                + len(privacy_guard.get_privacy_policy()["custom_blocked_processes"]),
            },
        }

    def list_windows(max_items: int = 30) -> list[dict]:
        """List visible top-level Windows with title, process_name, class_name, hwnd, rect, and capture-layer privacy_blocked flag."""
        return ctx.list_windows_raw(max_items=max_items)

    def focus_window(title_keyword: str, bring_to_front: bool = False) -> dict:
        """Bind target window for non-intrusive background control & real-time 140FPS Aurora border tracking.

        By default bring_to_front=False so it NEVER steals your focus or interrupts what you're doing!
        Enforces capture-layer privacy blacklist before binding.
        """
        ab = ctx.overlay.is_aborted(auto_clear_stale=True)
        if ab:
            return ab

        matched = ctx.find_window(title_keyword)
        if not matched:
            return {"ok": False, "error": f"No visible window matching '{title_keyword}'"}

        hwnd = int(matched["hwnd"])
        blocked = ctx.enforce_privacy(hwnd=hwnd, title=matched["title"])
        if blocked:
            return blocked

        ctx.bound_hwnd = hwnd
        if bring_to_front:
            if win32gui.IsIconic(hwnd):
                win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
                import time
                time.sleep(0.15)
            try:
                win32gui.BringWindowToTop(hwnd)
                win32gui.SetForegroundWindow(hwnd)
            except Exception:
                pass

        l, t, r, b = win32gui.GetWindowRect(hwnd)
        ctx.overlay.state["target_hwnd"] = hwnd
        ctx.overlay.state["target_rect"] = [l, t, r, b]
        ctx.overlay.state["theme"] = ctx.detect_window_theme((l, t, r, b), hwnd=hwnd, win_title=matched["title"])
        ctx.ensure_overlay(f"后台协助 · {matched['title'][:22]}")

        return {
            "ok": True,
            "non_intrusive": not bring_to_front,
            "title": matched["title"],
            "process_name": matched.get("process_name", ""),
            "hwnd": hwnd,
            "rect": [l, t, r, b],
            "center": [int((l + r) / 2), int((t + b) / 2)],
        }

    def list_monitors() -> list[dict]:
        """Enumerate all connected monitors and virtual desktop coordinates."""
        return vision_tools.list_monitors()

    def window_manage(
        title_keyword: str = "",
        action: str = "info",
        x: Optional[int] = None,
        y: Optional[int] = None,
        width: Optional[int] = None,
        height: Optional[int] = None,
    ) -> dict:
        """Non-intrusively arrange/query a window without stealing focus: info | snap_left | snap_right | center | move_resize | minimize | restore | maximize."""
        ab = ctx.overlay.is_aborted()
        if ab:
            return ab
        hwnd = ctx.resolve_target_hwnd(title_keyword)
        if not hwnd:
            return {"ok": False, "error": "Target window not found"}

        sw, sh = pyautogui.size()
        work_h = sh - 44
        act = (action or "info").lower().strip()
        flags = win32con.SWP_NOZORDER | win32con.SWP_NOACTIVATE

        if act == "minimize":
            win32gui.ShowWindow(hwnd, win32con.SW_MINIMIZE)
        elif act == "restore":
            win32gui.ShowWindow(hwnd, win32con.SW_SHOWNOACTIVATE)
        elif act == "maximize":
            win32gui.ShowWindow(hwnd, win32con.SW_MAXIMIZE)
        elif act == "snap_left":
            win32gui.ShowWindow(hwnd, win32con.SW_SHOWNOACTIVATE)
            win32gui.SetWindowPos(hwnd, 0, 0, 0, sw // 2, work_h, flags)
        elif act == "snap_right":
            win32gui.ShowWindow(hwnd, win32con.SW_SHOWNOACTIVATE)
            win32gui.SetWindowPos(hwnd, 0, sw // 2, 0, sw // 2, work_h, flags)
        elif act == "center":
            l, t, r, b = win32gui.GetWindowRect(hwnd)
            w, h = max(300, r - l), max(220, b - t)
            win32gui.SetWindowPos(hwnd, 0, (sw - w) // 2, max(20, (work_h - h) // 2), w, h, flags)
        elif act == "move_resize":
            l, t, r, b = win32gui.GetWindowRect(hwnd)
            nx = l if x is None else int(x)
            ny = t if y is None else int(y)
            nw = (r - l) if width is None else max(160, int(width))
            nh = (b - t) if height is None else max(120, int(height))
            win32gui.SetWindowPos(hwnd, 0, nx, ny, nw, nh, flags)

        rect = list(vision_tools.get_dwm_bounds(hwnd))
        if hwnd == ctx.bound_hwnd:
            ctx.overlay.state["target_rect"] = rect
            ctx.overlay.write_state()
        return {"ok": True, "action": act, "hwnd": hwnd, "title": win32gui.GetWindowText(hwnd), "rect": rect}

    def window_radar(title_keyword: str = "") -> dict:
        """Process telemetry + Modal Popup Blocker Radar (`GetLastActivePopup` + owned popups) + privacy status."""
        hwnd = ctx.resolve_target_hwnd(title_keyword)
        if not hwnd:
            return {"ok": False, "error": "Target window not found"}
        info = native_bridge.get_window_process_info(hwnd)
        info["privacy"] = privacy_guard.check_window_privacy(hwnd).to_dict()
        return info

    # Core resident tools (5)
    registry.register(start_session, group="core", resident=True)
    registry.register(end_session, group="core", resident=True)
    registry.register(desktop_info, group="core", resident=True)
    registry.register(list_windows, group="core", resident=True)
    registry.register(focus_window, group="core", resident=True)

    # Dynamic window group tools (3)
    registry.register(list_monitors, group="window", resident=False)
    registry.register(window_manage, group="window", resident=False)
    registry.register(window_radar, group="window", resident=False)
