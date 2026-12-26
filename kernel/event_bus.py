#!/usr/bin/env python3
"""OS-Level Win32 SetWinEventHook Event-Driven Bus (desktop-control v7.5 Golden Channels).

Replaces high-frequency busy-wait polling across `wait_for_state_change`, `wait_for_settled`,
and window lifecycle tracking with true OS-dispatched WinEvents (`WINEVENT_OUTOFCONTEXT`):
  - Dedicated background Win32 message-pump thread (`GetMessageW` / `DispatchMessageW`)
  - 0.0% idle CPU & < 2ms wake-up latency via `threading.Condition`
  - Monotonic event sequence numbers (`seq`) preventing check-then-wait race conditions
  - Automatic capture-layer privacy redaction on all event window titles before buffering
  - Clean `UnhookWinEvent` + `WM_QUIT` teardown via `atexit`
"""
from __future__ import annotations

import atexit
from collections import deque
import ctypes
from ctypes import wintypes
import threading
import time
from typing import Any, Callable, Optional

import win32con
import win32gui

from kernel import privacy_guard

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32

# WinEvent constants (WinUser.h)
EVENT_SYSTEM_FOREGROUND = 0x0003
EVENT_SYSTEM_MENUPOPUPSTART = 0x0006
EVENT_SYSTEM_MENUPOPUPEND = 0x0007
EVENT_SYSTEM_MOVESIZESTART = 0x000A
EVENT_SYSTEM_MOVESIZEEND = 0x000B
EVENT_SYSTEM_DIALOGSTART = 0x0010
EVENT_SYSTEM_DIALOGEND = 0x0011
EVENT_SYSTEM_MINIMIZESTART = 0x0016
EVENT_SYSTEM_MINIMIZEEND = 0x0017

EVENT_OBJECT_CREATE = 0x8000
EVENT_OBJECT_DESTROY = 0x8001
EVENT_OBJECT_SHOW = 0x8002
EVENT_OBJECT_HIDE = 0x8003
EVENT_OBJECT_FOCUS = 0x8005
EVENT_OBJECT_SELECTION = 0x8006
EVENT_OBJECT_STATECHANGE = 0x800A
EVENT_OBJECT_LOCATIONCHANGE = 0x800B
EVENT_OBJECT_NAMECHANGE = 0x800C
EVENT_OBJECT_VALUECHANGE = 0x800E

WINEVENT_OUTOFCONTEXT = 0x0000
WINEVENT_SKIPOWNPROCESS = 0x0002
OBJID_WINDOW = 0
OBJID_CLIENT = -4
GA_ROOT = 2

EVENT_NAMES: dict[int, str] = {
    EVENT_SYSTEM_FOREGROUND: "foreground",
    EVENT_SYSTEM_MENUPOPUPSTART: "menu_open",
    EVENT_SYSTEM_MENUPOPUPEND: "menu_close",
    EVENT_SYSTEM_MOVESIZESTART: "movesize_start",
    EVENT_SYSTEM_MOVESIZEEND: "movesize_end",
    EVENT_SYSTEM_DIALOGSTART: "dialog_start",
    EVENT_SYSTEM_DIALOGEND: "dialog_end",
    EVENT_SYSTEM_MINIMIZESTART: "minimize_start",
    EVENT_SYSTEM_MINIMIZEEND: "minimize_end",
    EVENT_OBJECT_CREATE: "object_create",
    EVENT_OBJECT_DESTROY: "object_destroy",
    EVENT_OBJECT_SHOW: "object_show",
    EVENT_OBJECT_HIDE: "object_hide",
    EVENT_OBJECT_FOCUS: "focus",
    EVENT_OBJECT_SELECTION: "selection",
    EVENT_OBJECT_STATECHANGE: "state_change",
    EVENT_OBJECT_LOCATIONCHANGE: "location_change",
    EVENT_OBJECT_NAMECHANGE: "name_change",
    EVENT_OBJECT_VALUECHANGE: "value_change",
}

# Semantic aliases accepted by wait_desktop_event()
EVENT_GROUPS: dict[str, set[str]] = {
    "any": set(EVENT_NAMES.values()),
    "ui_mutation": {
        "foreground", "dialog_start", "dialog_end", "menu_open", "menu_close",
        "object_create", "object_destroy", "object_show", "object_hide",
        "focus", "selection", "state_change", "name_change", "value_change",
    },
    "modal": {"dialog_start", "dialog_end", "menu_open", "foreground", "object_show"},
    "window": {
        "foreground", "movesize_end", "minimize_start", "minimize_end",
        "dialog_start", "dialog_end", "name_change",
    },
    "title_change": {"name_change"},
    "window_create": {"object_create", "object_show", "dialog_start"},
}

WINEVENTPROC = ctypes.WINFUNCTYPE(
    None,
    wintypes.HANDLE,  # hWinEventHook
    wintypes.DWORD,   # event
    wintypes.HWND,    # hwnd
    wintypes.LONG,    # idObject
    wintypes.LONG,    # idChild
    wintypes.DWORD,   # idEventThread
    wintypes.DWORD,   # dwmsEventTime
)

# Configure exact Win32 prototypes (critical on 64-bit Windows!)
user32.SetWinEventHook.argtypes = [
    wintypes.DWORD, wintypes.DWORD, wintypes.HMODULE, WINEVENTPROC,
    wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
]
user32.SetWinEventHook.restype = wintypes.HANDLE
user32.UnhookWinEvent.argtypes = [wintypes.HANDLE]
user32.UnhookWinEvent.restype = wintypes.BOOL
user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
user32.GetAncestor.restype = wintypes.HWND
user32.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.PostThreadMessageW.restype = wintypes.BOOL
kernel32.GetCurrentThreadId.restype = wintypes.DWORD


def _safe_root_hwnd(hwnd: int) -> int:
    if not hwnd:
        return 0
    try:
        r = user32.GetAncestor(wintypes.HWND(hwnd), GA_ROOT)
        return int(r or hwnd)
    except Exception:
        return int(hwnd)


class WinEventBus:
    """Thread-safe, privacy-sanitized Win32 SetWinEventHook message-pump event bus."""

    def __init__(self, max_history: int = 300):
        self._lock = threading.Lock()
        self._cond = threading.Condition(self._lock)
        self._history: deque[dict[str, Any]] = deque(maxlen=max_history)
        self._seq: int = 0
        self._running: bool = False
        self._thread: Optional[threading.Thread] = None
        self._thread_id: int = 0
        self._ready = threading.Event()
        self._hook_handles: list[int] = []
        self._callback_ref: Any = None  # prevent GC of ctypes callback
        self._started_at: float = 0.0
        self._last_event_ts: float = 0.0
        self._dropped_noisy: int = 0
        self._loc_throttle: dict[int, float] = {}
        self._listeners: list[Callable[[dict[str, Any]], None]] = []

    def add_listener(self, cb: Callable[[dict[str, Any]], None]) -> None:
        with self._lock:
            if cb not in self._listeners:
                self._listeners.append(cb)

    def remove_listener(self, cb: Callable[[dict[str, Any]], None]) -> None:
        with self._lock:
            if cb in self._listeners:
                self._listeners.remove(cb)

    def current_seq(self) -> int:
        with self._lock:
            return self._seq

    def start(self) -> bool:
        with self._lock:
            if self._running and self._thread and self._thread.is_alive():
                return True
            self._ready.clear()
            self._running = True
            self._thread = threading.Thread(
                target=self._pump_loop,
                name="desktop-control-winevent-bus",
                daemon=True,
            )
            self._thread.start()
        self._ready.wait(timeout=2.0)
        return self.is_running()

    def stop(self) -> None:
        with self._lock:
            tid = self._thread_id
            self._running = False
            self._cond.notify_all()
        if tid:
            try:
                user32.PostThreadMessageW(wintypes.DWORD(tid), win32con.WM_QUIT, 0, 0)
            except Exception:
                pass
        t = self._thread
        if t is not None and t.is_alive() and t is not threading.current_thread():
            t.join(timeout=1.2)

    def is_running(self) -> bool:
        return bool(self._running and self._thread and self._thread.is_alive() and len(self._hook_handles) > 0)

    def _on_winevent(
        self,
        h_hook: Any,
        event: int,
        hwnd: int,
        id_object: int,
        id_child: int,
        id_thread: int,
        ms_time: int,
    ) -> None:
        try:
            ev_name = EVENT_NAMES.get(int(event))
            if not ev_name:
                return
            h_int = int(hwnd or 0)
            if not h_int:
                return

            # Filter out ultra-noisy non-window cursor/caret/scrollbar micro-events
            if ev_name in ("object_create", "object_destroy", "object_show", "object_hide"):
                if int(id_object) != OBJID_WINDOW:
                    self._dropped_noisy += 1
                    return
            elif ev_name == "location_change":
                if int(id_object) != OBJID_WINDOW:
                    self._dropped_noisy += 1
                    return
                now_m = time.monotonic()
                root_tmp = _safe_root_hwnd(h_int)
                if (now_m - self._loc_throttle.get(root_tmp, 0.0)) < 0.08:
                    self._dropped_noisy += 1
                    return
                if len(self._loc_throttle) > 256:
                    cutoff = now_m - 60.0
                    self._loc_throttle = {k: v for k, v in self._loc_throttle.items() if v >= cutoff}
                self._loc_throttle[root_tmp] = now_m
            elif ev_name == "name_change":
                if int(id_object) not in (OBJID_WINDOW, OBJID_CLIENT):
                    self._dropped_noisy += 1
                    return

            root_hwnd = _safe_root_hwnd(h_int)
            raw_title = ""
            cls_name = ""
            try:
                if win32gui.IsWindow(root_hwnd):
                    raw_title = (win32gui.GetWindowText(root_hwnd) or "").strip()
                    cls_name = (win32gui.GetClassName(root_hwnd) or "").strip()
            except Exception:
                pass

            # Ignore our own overlay / invisible tool windows
            if cls_name in ("GeminiAuroraOverlay", "AgyDesktopOverlay") or "GeminiOverlay" in raw_title:
                return

            # Capture-layer privacy guard on event metadata!
            proc_name = privacy_guard.get_process_name(root_hwnd) if root_hwnd else ""
            verdict = privacy_guard.check_window_privacy(hwnd=root_hwnd, title=raw_title, process_name=proc_name)
            if verdict.blocked:
                safe_title = "[PRIVACY_BLOCKED]"
                is_priv = True
            else:
                safe_title, _ = privacy_guard.redact_text(raw_title[:120])
                is_priv = False

            now_ts = time.time()
            with self._lock:
                self._seq += 1
                rec = {
                    "seq": self._seq,
                    "ts": round(now_ts, 3),
                    "event": ev_name,
                    "event_code": hex(int(event)),
                    "hwnd": h_int,
                    "root_hwnd": root_hwnd,
                    "id_object": int(id_object),
                    "id_child": int(id_child),
                    "title": safe_title,
                    "class_name": cls_name,
                    "process_name": proc_name,
                    "privacy_blocked": is_priv,
                }
                self._history.append(rec)
                self._last_event_ts = now_ts
                listeners = list(self._listeners)
                self._cond.notify_all()

            for cb in listeners:
                try:
                    cb(rec)
                except Exception:
                    pass
        except Exception:
            pass

    def _pump_loop(self) -> None:
        self._thread_id = int(kernel32.GetCurrentThreadId())
        self._started_at = time.time()
        cb = WINEVENTPROC(self._on_winevent)
        self._callback_ref = cb
        flags = WINEVENT_OUTOFCONTEXT | WINEVENT_SKIPOWNPROCESS

        # Install two compact ranges covering all System + Object WinEvents without hooking sound/reorder spam
        ranges = [
            (EVENT_SYSTEM_FOREGROUND, EVENT_SYSTEM_MINIMIZEEND),
            (EVENT_OBJECT_CREATE, EVENT_OBJECT_VALUECHANGE),
        ]
        hooks: list[int] = []
        for ev_min, ev_max in ranges:
            h = user32.SetWinEventHook(ev_min, ev_max, 0, cb, 0, 0, flags)
            if h:
                hooks.append(int(h))
        self._hook_handles = hooks
        self._ready.set()

        msg = wintypes.MSG()
        try:
            while self._running:
                ret = user32.GetMessageW(ctypes.byref(msg), 0, 0, 0)
                if ret <= 0:
                    break
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
        finally:
            for h in hooks:
                try:
                    user32.UnhookWinEvent(wintypes.HANDLE(h))
                except Exception:
                    pass
            self._hook_handles = []
            self._running = False
            self._thread_id = 0

    @staticmethod
    def _expand_event_types(event_types: Optional[list[str]]) -> Optional[set[str]]:
        if not event_types:
            return None
        allowed: set[str] = set()
        for t in event_types:
            k = (t or "").strip().lower()
            if not k:
                continue
            if k in EVENT_GROUPS:
                allowed.update(EVENT_GROUPS[k])
            else:
                allowed.add(k)
        return allowed or None

    @staticmethod
    def _matches(
        rec: dict[str, Any],
        hwnd: int,
        allowed: Optional[set[str]],
        title_kw_l: str,
    ) -> bool:
        if allowed is not None and rec["event"] not in allowed:
            return False
        if hwnd and rec["root_hwnd"] != hwnd and rec["hwnd"] != hwnd:
            return False
        if title_kw_l:
            hay = f"{rec.get('title', '')} {rec.get('class_name', '')} {rec.get('process_name', '')}".lower()
            if title_kw_l not in hay:
                return False
        return True

    def wait_event(
        self,
        hwnd: int = 0,
        event_types: Optional[list[str]] = None,
        title_keyword: str = "",
        timeout: float = 8.0,
        since_seq: int = 0,
        abort_fn: Optional[Callable[[], Any]] = None,
    ) -> dict[str, Any]:
        """Block with 0% CPU until a matching Win32 WinEvent arrives or timeout elapses."""
        if not self.is_running():
            self.start()

        allowed = self._expand_event_types(event_types)
        title_kw_l = (title_keyword or "").strip().lower()
        t0 = time.time()
        cap_to = max(0.05, min(float(timeout), 30.0))
        deadline = t0 + cap_to

        with self._lock:
            cursor = int(since_seq) if since_seq > 0 else self._seq

            while True:
                # Scan buffered events strictly newer than cursor
                for rec in self._history:
                    if rec["seq"] > cursor and self._matches(rec, hwnd, allowed, title_kw_l):
                        return {
                            "ok": True,
                            "triggered": True,
                            "elapsed_ms": int((time.time() - t0) * 1000),
                            "event": dict(rec),
                            "next_seq": rec["seq"],
                        }

                if abort_fn is not None and abort_fn():
                    return {"ok": False, "aborted": True, "triggered": False, "next_seq": self._seq}

                rem = deadline - time.time()
                if rem <= 0:
                    return {
                        "ok": True,
                        "triggered": False,
                        "timed_out": True,
                        "elapsed_ms": int((time.time() - t0) * 1000),
                        "next_seq": self._seq,
                    }
                # Wake up immediately on any WinEvent, or check abort flag every 0.35s
                self._cond.wait(timeout=min(rem, 0.35))

    def recent_events(
        self,
        limit: int = 25,
        hwnd: int = 0,
        event_types: Optional[list[str]] = None,
        title_keyword: str = "",
    ) -> list[dict[str, Any]]:
        allowed = self._expand_event_types(event_types)
        title_kw_l = (title_keyword or "").strip().lower()
        with self._lock:
            items = [
                dict(r) for r in self._history
                if self._matches(r, hwnd, allowed, title_kw_l)
            ]
        return items[-max(1, min(int(limit), 100)):]

    def status(self) -> dict[str, Any]:
        with self._lock:
            now = time.time()
            return {
                "running": self.is_running(),
                "hooks_installed": len(self._hook_handles),
                "current_seq": self._seq,
                "buffered_events": len(self._history),
                "dropped_noisy_events": self._dropped_noisy,
                "uptime_sec": round(now - self._started_at, 1) if (self._running and self._started_at) else 0.0,
                "last_event_age_ms": int((now - self._last_event_ts) * 1000) if self._last_event_ts else None,
            }


EVENT_BUS = WinEventBus()
atexit.register(EVENT_BUS.stop)
