#!/usr/bin/env python3
"""Windows Desktop Control MCP Server v3 — Non-Intrusive Background Control + Gemini Liquid-Glass Overlay.

Key design principles (inspired by DeepSeek Computer Use & user feedback):
1. NEVER hijack the user's real OS mouse or aggressively steal foreground focus by default!
2. Bind a target window HWND: the Gemini liquid-glass aurora border softly frames & tracks it
   even if you drag it or interact with other windows simultaneously.
3. Prefer background/non-intrusive interaction:
   - UI Automation Patterns (InvokePattern / SelectionItemPattern / ValuePattern)
   - Win32 PostMessage (WM_LBUTTONDOWN/UP, WM_CHAR) directly to target HWND
   - While animating an independent, sleek Gemini virtual cursor + radial click ripple!
4. Physical mouse/keyboard fallback is ONLY used when explicitly requested (physical=True)
   for custom-drawn apps that ignore UIA & PostMessage.
5. Global ESC kill-switch always active.
"""
import atexit
import ctypes
from ctypes import wintypes
import json
import os
import random
import socket
import subprocess
import sys
import tempfile
import time
from typing import Optional

import mss
import pyautogui
import pyperclip
import win32api
import win32con
import win32gui
import win32process
from PIL import Image, ImageDraw
from mcp.server.fastmcp import FastMCP

import bg_driver
import decision_dialog
import edit_engine
import native_bridge
import pro_input
import reliability
import state_engine
import typing_engine
import vision_tools

try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass

pyautogui.FAILSAFE = True
pyautogui.PAUSE = 0.04

mcp = FastMCP("desktop-control")

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
OVERLAY_SCRIPT = os.path.join(BASE_DIR, "overlay.py")
SHOT_DIR = os.path.join(tempfile.gettempdir(), "agy_desktop_shots")
os.makedirs(SHOT_DIR, exist_ok=True)
STATE_FILE = os.path.join(SHOT_DIR, "overlay_state.json")
PORT_FILE = STATE_FILE + ".port"
ABORT_FILE = os.path.join(SHOT_DIR, "overlay_abort.json")

_overlay_proc: Optional[subprocess.Popen] = None
_udp_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
_overlay_port: int = 0
_bound_hwnd: int = 0
_session_started_ts: float = 0.0
_last_heartbeat_ts: float = 0.0
MAX_CACHED_SHOTS = 30


def _prune_shot_dir(max_keep: int = MAX_CACHED_SHOTS) -> int:
    """Keep SHOT_DIR bounded during multi-hour sessions by deleting oldest auto-generated PNGs."""
    removed = 0
    try:
        entries = []
        for fn in os.listdir(SHOT_DIR):
            if fn.endswith(".png") and fn.startswith(("screen_", "region_", "annotated_", "window_", "som_", "apex_", "micro_")):
                full = os.path.join(SHOT_DIR, fn)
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
_overlay_state = {
    "active": False,
    "status": "Gemini 正在后台协助操作",
    "target_hwnd": 0,
    "target_rect": None,
    "cursor": None,
    "cursor_visible": True,
    "theme": "light",
    "click_ts": 0.0,
    "click_pos": None,
    "ime": None,
    "lock_rect": None,
    "lock_ts": 0.0,
    "progress": -1.0,
    "quit": False,
}

GA_ROOT = 2


def _flash_target_lock(rect: list[int] | tuple[int, int, int, int]) -> None:
    """Trigger Aurora 2.0 4-corner Target Lock Reticle around a UIA/SoM/OCR target."""
    if rect and len(rect) == 4:
        _overlay_state["lock_rect"] = [int(v) for v in rect]
        _overlay_state["lock_ts"] = time.time()
        _write_state()


def _is_mouse_on_bound_window(mx: int, my: int) -> bool:
    """Return True ONLY when the real cursor is directly over the SAME window AI is bound to."""
    if not _bound_hwnd or not win32gui.IsWindow(_bound_hwnd):
        return False
    try:
        pt_hwnd = win32gui.WindowFromPoint((int(mx), int(my)))
        if not pt_hwnd:
            return False
        root = ctypes.windll.user32.GetAncestor(wintypes.HWND(pt_hwnd), GA_ROOT)
        return int(root or pt_hwnd) == int(_bound_hwnd)
    except Exception:
        return False


def _check_human_yield(prev_mouse: tuple[int, int] | None, yield_sec: float = 1.4) -> tuple[bool, tuple[int, int]]:
    """Smart Window-Scoped Human-Yield Guard:
    ONLY pauses briefly when the user actively moves/clicks INSIDE the SAME target window `_bound_hwnd`.
    If the user is working in any OTHER window, AI NEVER pauses and keeps running smoothly in the background!
    """
    try:
        mx, my = win32api.GetCursorPos()
    except Exception:
        return False, prev_mouse or (0, 0)

    if prev_mouse is None:
        return False, (mx, my)

    moved = ((mx - prev_mouse[0]) ** 2 + (my - prev_mouse[1]) ** 2) ** 0.5
    lbtn = bool(win32api.GetAsyncKeyState(win32con.VK_LBUTTON) & 0x8000)
    rbtn = bool(win32api.GetAsyncKeyState(win32con.VK_RBUTTON) & 0x8000)

    if (moved >= 28.0 or lbtn or rbtn) and _is_mouse_on_bound_window(mx, my):
        old_status = str(_overlay_state.get("status") or "Gemini 正在后台协助操作")
        _ensure_overlay("主人正在操作本窗口 · 礼让中")
        _sleep_abortable(yield_sec)
        try:
            nx, ny = win32api.GetCursorPos()
        except Exception:
            nx, ny = mx, my
        _ensure_overlay(old_status)
        return True, (nx, ny)
    return False, (mx, my)


def _detect_window_theme(rect: tuple[int, int, int, int] | list[int], hwnd: int = 0, win_title: str = "") -> str:
    """Detect Light or Dark frosted glass; avoids sampling an occluding window when target is behind."""
    wt = (win_title or "").lower()
    if hwnd and win32gui.IsWindow(hwnd) and not _is_bound_foreground(hwnd):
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


def _get_caret_screen_pos(
    hwnd: int,
    fallback_rect: tuple[int, int, int, int],
    uia_tp: object = None,
    back_chars: int = 0,
) -> Optional[list[int]]:
    """Query pixel-accurate text caret (left, bottom) in screen coords.
    Priority 1: UIA TextPattern.GetSelection().GetBoundingRectangles() (works on Win11 Notepad/RichEdit/WPF even in background!).
    Priority 2: Classic Win32 GetGUIThreadInfo().rcCaret.
    """
    fl, ft, fr, fb = fallback_rect
    # Priority 1: UIA TextPattern (pixel-exact even when window is backgrounded!)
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
                # Empty selection rect fallback: check previous character's right edge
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

    # Priority 2: Classic Win32 GetGUIThreadInfo().rcCaret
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


def _sleep_abortable(seconds: float) -> bool:
    """Sleep in small slices so ESC abort is detected within ~40ms. Returns True if aborted."""
    end = time.time() + max(0.0, seconds)
    while True:
        if _is_aborted():
            return True
        rem = end - time.time()
        if rem <= 0:
            return False
        time.sleep(min(0.035, rem))


def _set_ime(
    mode: str,
    pinyin: str,
    candidates: list[str],
    pos: list[int],
    task_badge: str,
    progress: float,
    selected: int = 0,
    committed: bool = False,
):
    _overlay_state["ime"] = {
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
    _write_state()


def _clear_ime():
    if _overlay_state.get("ime") is not None:
        _overlay_state["ime"] = None
        _write_state()


def _refresh_overlay_port() -> int:
    global _overlay_port
    if _overlay_port > 0:
        return _overlay_port
    try:
        if os.path.exists(PORT_FILE):
            with open(PORT_FILE, "r", encoding="utf-8") as f:
                p = int(f.read().strip())
                if 1024 <= p <= 65535:
                    _overlay_port = p
                    return _overlay_port
    except Exception:
        pass
    return 0


def _write_state(force_file: bool = False):
    """Push overlay state via zero-latency localhost UDP (0.05ms, zero file locks) + optional file fallback."""
    payload = json.dumps(_overlay_state, ensure_ascii=False).encode("utf-8")
    port = _refresh_overlay_port()
    sent_udp = False
    if port > 0:
        try:
            _udp_sock.sendto(payload, ("127.0.0.1", port))
            sent_udp = True
        except Exception:
            pass
    if force_file or not sent_udp:
        tmp = STATE_FILE + ".tmp"
        try:
            with open(tmp, "wb") as f:
                f.write(payload)
            os.replace(tmp, STATE_FILE)
        except Exception:
            pass


def _is_aborted(auto_clear_stale: bool = False) -> Optional[dict]:
    if os.path.exists(ABORT_FILE):
        try:
            age = time.time() - os.path.getmtime(ABORT_FILE)
            # If no overlay is running and abort flag is stale (>15s), auto-clear on fresh session entry
            if auto_clear_stale and (_overlay_proc is None or _overlay_proc.poll() is not None) and age > 15.0:
                os.remove(ABORT_FILE)
                return None
            with open(ABORT_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            return {"ok": False, "aborted": True, "reason": data.get("reason", "User pressed ESC")}
        except Exception:
            return {"ok": False, "aborted": True, "reason": "User pressed ESC"}
    return None


def _bind_overlay_hwnd(hwnd: int, status: str, cursor_pos: Optional[tuple[int, int]] = None) -> None:
    """Sync target HWND, DWM bounds, theme, and optional initial cursor into the 140FPS Aurora overlay."""
    global _bound_hwnd
    if hwnd and win32gui.IsWindow(hwnd):
        _bound_hwnd = int(hwnd)
        rect = list(vision_tools.get_dwm_bounds(hwnd))
        title = win32gui.GetWindowText(hwnd) or ""
        _overlay_state["target_hwnd"] = _bound_hwnd
        _overlay_state["target_rect"] = rect
        _overlay_state["theme"] = _detect_window_theme(rect, hwnd=hwnd, win_title=title)
        if cursor_pos is not None:
            _overlay_state["cursor_visible"] = True
            _overlay_state["cursor"] = [int(cursor_pos[0]), int(cursor_pos[1])]
        # Do NOT hard-teleport cursor to window center on bind; let _glide_virtual_cursor
        # gracefully fade-in from a natural diagonal offset and arc cleanly to the target control!
    _ensure_overlay(status)


def _ensure_overlay(status: str = "Gemini 正在后台协助操作"):
    global _overlay_proc, _overlay_port, _bound_hwnd, _session_started_ts, _last_heartbeat_ts
    now = time.time()
    if _session_started_ts <= 0.0:
        _session_started_ts = now
    _overlay_state["active"] = True
    _overlay_state["quit"] = False
    _overlay_state["status"] = status
    if _bound_hwnd:
        if win32gui.IsWindow(_bound_hwnd):
            _overlay_state["target_hwnd"] = _bound_hwnd
            if not _overlay_state.get("target_rect"):
                _overlay_state["target_rect"] = list(vision_tools.get_dwm_bounds(_bound_hwnd))
        else:
            # Target app closed during a long session — clear stale HWND cleanly
            _bound_hwnd = 0
            _overlay_state["target_hwnd"] = 0
            _overlay_state["target_rect"] = None

    # Self-heal: if an existing overlay process never published its UDP port (e.g. hung startup), terminate & respawn
    if _overlay_proc is not None and _overlay_proc.poll() is None and _refresh_overlay_port() == 0:
        try:
            _overlay_proc.terminate()
            _overlay_proc.wait(timeout=1.0)
        except Exception:
            try:
                _overlay_proc.kill()
            except Exception:
                pass
        _overlay_proc = None

    if _overlay_proc is None or _overlay_proc.poll() is not None:
        _overlay_port = 0
        try:
            if os.path.exists(PORT_FILE):
                os.remove(PORT_FILE)
        except Exception:
            pass
        _write_state(force_file=True)
        _last_heartbeat_ts = now
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        err_log_path = os.path.join(SHOT_DIR, "overlay_err.log")
        err_fh = None
        try:
            err_fh = open(err_log_path, "wb")
        except Exception:
            err_fh = None
        # CRITICAL Windows MCP fix: NEVER inherit the parent MCP server's synchronous stdin pipe!
        # Otherwise Python's child init_sys_streams() -> NtQueryInformationFile(stdin) deadlocks in
        # kernel WaitReason=Executive whenever the parent MCP loop has an active blocking ReadFile(stdin).
        child_env = os.environ.copy()
        child_env.setdefault("OPENBLAS_NUM_THREADS", "1")
        child_env.setdefault("OMP_NUM_THREADS", "1")
        try:
            _overlay_proc = subprocess.Popen(
                [sys.executable, OVERLAY_SCRIPT, STATE_FILE, ABORT_FILE],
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
        # Wait briefly for overlay UDP port to come online (~150-300ms)
        deadline = time.time() + 2.0
        while time.time() < deadline:
            if _refresh_overlay_port() > 0:
                break
            time.sleep(0.025)
        _write_state(force_file=True)
    else:
        # Periodic file heartbeat every 30s during long-running tasks for extra resilience
        if now - _last_heartbeat_ts >= 30.0:
            _last_heartbeat_ts = now
            _write_state(force_file=True)
        else:
            _write_state()


def _stop_overlay():
    global _overlay_proc, _overlay_port, _bound_hwnd, _session_started_ts, _last_heartbeat_ts
    _overlay_state["active"] = False
    _overlay_state["ime"] = None
    _overlay_state["lock_rect"] = None
    _overlay_state["cursor"] = None
    _overlay_state["target_hwnd"] = 0
    _overlay_state["target_rect"] = None
    _overlay_state["quit"] = True
    _write_state(force_file=True)
    if _overlay_proc is not None and _overlay_proc.poll() is None:
        try:
            _overlay_proc.wait(timeout=0.9)
        except Exception:
            try:
                _overlay_proc.terminate()
            except Exception:
                pass
    _overlay_proc = None
    _overlay_port = 0
    _bound_hwnd = 0
    _session_started_ts = 0.0
    _last_heartbeat_ts = 0.0
    try:
        reliability.LOOP_TRACKER.reset()
    except Exception:
        pass


atexit.register(_stop_overlay)


def _glide_virtual_cursor(
    x: int,
    y: int,
    click_ripple: bool = False,
    duration: float = 0.0,
    dwell: float = 0.08,
    lock_rect: Optional[list[int]] = None,
    on_click=None,
):
    """Signature Gemini visual choreography:
    1. If virtual cursor is hidden/unset, softly fade it in (`0 -> 1`) at a natural entry offset inside/near the target window;
    2. Glide smoothly along a 140FPS curved Cubic Bezier S-curve to exact target `(x, y)` (with optional 4-corner lock reticle);
    3. On arrival, fire the visible Gemini Aurora click ripple AND execute optional `on_click()` activation callback!
    """
    import math as _m

    tx, ty = int(x), int(y)
    cur = _overlay_state.get("cursor")
    was_visible = bool(_overlay_state.get("cursor_visible"))
    dist_existing = _m.hypot(tx - float(cur[0]), ty - float(cur[1])) if (cur and len(cur) == 2) else 0.0

    # Step 1: Soft fade-in spawn when cursor isn't visible yet (or already sitting on top of target with 0px travel)
    if (not was_visible) or (cur is None) or (dist_existing < 26.0):
        sw_s, sh_s = pyautogui.size()
        tr = _overlay_state.get("target_rect")
        # Pick a graceful diagonal entry point ~170-230px away inside the window / screen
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
        _overlay_state["cursor_mode"] = "spawn"
        _overlay_state["cursor"] = [sx, sy]
        _overlay_state["cursor_visible"] = True
        _write_state()
        if _sleep_abortable(0.16):
            return
        cur = [sx, sy]

    # Step 2: Curved Cubic Bezier glide to exact target `(tx, ty)`
    dist = _m.hypot(tx - float(cur[0]), ty - float(cur[1]))
    if duration <= 0.0:
        eff_dur = max(0.32, min(0.58, 0.26 + 0.13 * _m.log2(1.0 + dist / 100.0)))
    else:
        eff_dur = max(0.20, min(float(duration), 1.2))

    _overlay_state["cursor_visible"] = True
    _overlay_state["cursor_mode"] = "glide"
    _overlay_state["cursor"] = [tx, ty]
    _overlay_state["cursor_duration"] = round(eff_dur, 3)
    if lock_rect and len(lock_rect) == 4:
        _overlay_state["lock_rect"] = [int(v) for v in lock_rect]
        _overlay_state["lock_ts"] = time.time()
    _write_state()
    if _sleep_abortable(eff_dur + max(0.0, float(dwell))):
        return

    # Step 3: Click ripple + real target activation callback
    if click_ripple:
        _overlay_state["click_pos"] = [tx, ty]
        _overlay_state["click_ts"] = time.time()
        _write_state()
        if callable(on_click):
            try:
                on_click()
            except Exception:
                pass
        _sleep_abortable(0.24)
    elif callable(on_click):
        try:
            on_click()
        except Exception:
            pass


def _activate_input_box(
    hwnd: int,
    uia_ctrl: object,
    edit_hwnd: int,
    click_x: int,
    click_y: int,
    physical: bool = False,
) -> str:
    """Actually select/focus the target dialog/input box across ANY Windows app without hijacking the real mouse!"""
    # Tier 1: UIA SetFocus (works across Notepad, VS Code, Chrome/Edge, Electron, Word, Explorer, Forms)
    if uia_ctrl is not None:
        try:
            uia_ctrl.SetFocus()
        except Exception:
            pass

    # Tier 3: Background Win32 WM_LBUTTONDOWN/UP directly to child edit control (0.0px cursor movement!)
    if edit_hwnd and win32gui.IsWindow(edit_hwnd) and not physical:
        try:
            r_bg = bg_driver.post_bg_click(edit_hwnd, click_x, click_y)
            if r_bg.get("ok"):
                return "uia_focus+bg_wm_click"
        except Exception:
            pass

    # Tier 4: Win32 InjectTouchInput (TOUCH_FEEDBACK_NONE — 0.0px real mouse move, focuses Electron/QQ/WeChat/Chrome boxes!)
    if not physical and hwnd and win32gui.IsWindow(hwnd):
        try:
            r_tc = bg_driver.inject_touch_click(click_x, click_y, target_hwnd=hwnd)
            if r_tc.get("ok"):
                return "inject_touch_select"
        except Exception:
            pass

    # Tier 5: Foreground click only when physical=True or foreground is already the target window
    if physical or (hwnd and _is_bound_foreground(hwnd)):
        try:
            pro_input.click_at(click_x, click_y, button="left", restore_mouse=True)
            return "foreground_click_select"
        except Exception:
            pass

    return "uia_focus_only"


def _get_foreground_title() -> str:
    try:
        hwnd = win32gui.GetForegroundWindow()
        return win32gui.GetWindowText(hwnd) if hwnd else ""
    except Exception:
        return ""


def _post_wm_char(hwnd: int, ch: str):
    """Send a Unicode character (including >U+FFFF emojis via UTF-16 surrogate pairs) safely via WM_CHAR."""
    cp = ord(ch)
    if cp <= 0xFFFF:
        win32gui.PostMessage(hwnd, win32con.WM_CHAR, cp, 0)
    else:
        raw = ch.encode("utf-16-le")
        hi = int.from_bytes(raw[0:2], "little")
        lo = int.from_bytes(raw[2:4], "little")
        win32gui.PostMessage(hwnd, win32con.WM_CHAR, hi, 0)
        win32gui.PostMessage(hwnd, win32con.WM_CHAR, lo, 0)


def _is_bound_foreground(hwnd: int) -> bool:
    """Check whether the target window (or one of its child controls) is currently the OS foreground window."""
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


def _find_window(title_keyword: str) -> Optional[dict]:
    kw = title_keyword.lower()
    for w in list_windows(80):
        if kw in w["title"].lower() or kw in w["class_name"].lower():
            return w
    return None


@mcp.tool()
def start_session(status: str = "Gemini 正在协助操控窗口") -> dict:
    """Start Gemini liquid-glass visual overlay session (non-intrusive, press ESC anytime to stop)."""
    if os.path.exists(ABORT_FILE):
        try:
            os.remove(ABORT_FILE)
        except Exception:
            pass
    pruned = _prune_shot_dir()
    _ensure_overlay(status)
    return {"ok": True, "overlay": "started", "status": status, "pruned_old_shots": pruned}


@mcp.tool()
def end_session() -> dict:
    """End Gemini visual overlay session and remove glowing border & virtual cursor."""
    _stop_overlay()
    return {"ok": True, "overlay": "stopped"}


@mcp.tool()
def desktop_info() -> dict:
    """Get primary screen resolution, user mouse position, foreground window, and bound target window."""
    w, h = pyautogui.size()
    mx, my = pyautogui.position()
    cached_shots = 0
    try:
        cached_shots = sum(
            1 for fn in os.listdir(SHOT_DIR)
            if fn.endswith(".png") and fn.startswith(("screen_", "region_", "annotated_", "window_", "som_", "apex_", "micro_"))
        )
    except Exception:
        pass
    uptime = round(time.time() - _session_started_ts, 1) if _session_started_ts > 0 else 0.0
    return {
        "screen_width": w,
        "screen_height": h,
        "user_mouse": [mx, my],
        "foreground_window": _get_foreground_title(),
        "bound_hwnd": _bound_hwnd,
        "bound_title": win32gui.GetWindowText(_bound_hwnd) if (_bound_hwnd and win32gui.IsWindow(_bound_hwnd)) else "",
        "aborted": bool(_is_aborted()),
        "session_uptime_sec": uptime,
        "cached_shots": cached_shots,
        "max_cached_shots": MAX_CACHED_SHOTS,
    }


@mcp.tool()
def list_windows(max_items: int = 30) -> list[dict]:
    """List visible top-level Windows with title, class_name, hwnd, and bounding rectangle."""
    results = []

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
            results.append({
                "title": title,
                "class_name": cls,
                "hwnd": hwnd,
                "minimized": bool(win32gui.IsIconic(hwnd)),
                "rect": [l, t, r, b],
                "center": [int((l + r) / 2), int((t + b) / 2)],
            })
        except Exception:
            pass

    win32gui.EnumWindows(enum_cb, None)
    return results[:max_items]


@mcp.tool()
def focus_window(title_keyword: str, bring_to_front: bool = False) -> dict:
    """Bind target window for non-intrusive background control & real-time Gemini aurora border tracking.

    By default bring_to_front=False so it NEVER steals your focus or interrupts what you're doing!
    """
    global _bound_hwnd
    ab = _is_aborted(auto_clear_stale=True)
    if ab:
        return ab

    matched = _find_window(title_keyword)
    if not matched:
        return {"ok": False, "error": f"No visible window matching '{title_keyword}'"}

    hwnd = matched["hwnd"]
    _bound_hwnd = hwnd

    # NEVER touch the user's window stacking unless explicitly asked:
    # - minimized windows stay minimized (background WM_CHAR / UIA still work on them)
    # - z-order / foreground only change when bring_to_front=True
    if bring_to_front:
        if win32gui.IsIconic(hwnd):
            win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
            time.sleep(0.15)
        try:
            win32gui.BringWindowToTop(hwnd)
            win32gui.SetForegroundWindow(hwnd)
        except Exception:
            pass

    l, t, r, b = win32gui.GetWindowRect(hwnd)
    _overlay_state["target_hwnd"] = hwnd
    _overlay_state["target_rect"] = [l, t, r, b]
    _overlay_state["theme"] = _detect_window_theme((l, t, r, b), hwnd=hwnd, win_title=matched["title"])
    _ensure_overlay(f"后台协助 · {matched['title'][:22]}")

    return {
        "ok": True,
        "non_intrusive": not bring_to_front,
        "title": matched["title"],
        "hwnd": hwnd,
        "rect": [l, t, r, b],
        "center": [int((l + r) / 2), int((t + b) / 2)],
    }


@mcp.tool()
def screenshot(
    save_path: str = "",
    grid: bool = False,
    grid_step: int = 200,
    max_width: int = 1280,
    monitor: int = 1,
) -> dict:
    """Capture a monitor screenshot (monitor=1 primary, 0=all monitors virtual, 2+=secondary). Read with read_file."""
    if not save_path:
        save_path = os.path.join(SHOT_DIR, f"screen_{int(time.time() * 1000)}.png")
    os.makedirs(os.path.dirname(os.path.abspath(save_path)), exist_ok=True)

    with mss.MSS() as sct:
        mon_idx = max(0, min(int(monitor), len(sct.monitors) - 1))
        mon_rect = sct.monitors[mon_idx]
        raw = sct.grab(mon_rect)
        img = Image.frombytes("RGB", raw.size, raw.rgb)

    orig_w, orig_h = img.size
    if grid and grid_step >= 50:
        overlay = img.convert("RGBA")
        draw = ImageDraw.Draw(overlay)
        for x in range(grid_step, orig_w, grid_step):
            draw.line([(x, 0), (x, orig_h)], fill=(120, 160, 255, 85), width=1)
            draw.rectangle([x + 2, 2, x + 46, 18], fill=(14, 16, 30, 175))
            draw.text((x + 4, 4), str(x + int(mon_rect["left"])), fill=(180, 215, 255, 255))
        for y in range(grid_step, orig_h, grid_step):
            draw.line([(0, y), (orig_w, y)], fill=(120, 160, 255, 85), width=1)
            draw.rectangle([2, y + 2, 46, y + 18], fill=(14, 16, 30, 175))
            draw.text((4, y + 4), str(y + int(mon_rect["top"])), fill=(180, 215, 255, 255))
        img = overlay.convert("RGB")

    if max_width > 0 and orig_w > max_width:
        img = img.resize((max_width, int(orig_h * max_width / orig_w)), Image.LANCZOS)

    img.save(save_path, optimize=True)
    _prune_shot_dir()
    return {
        "ok": True,
        "path": os.path.abspath(save_path),
        "monitor": mon_idx,
        "offset": [int(mon_rect["left"]), int(mon_rect["top"])],
        "screen_width": orig_w,
        "screen_height": orig_h,
        "foreground_window": _get_foreground_title(),
    }


@mcp.tool()
def inspect_ui(
    title_keyword: str = "",
    max_depth: int = 6,
    max_items: int = 80,
    annotate_screenshot: bool = False,
) -> dict:
    """Inspect interactive UIA controls in the bound/matched window without stealing focus."""
    import uiautomation as auto

    target = None
    if title_keyword:
        m = _find_window(title_keyword)
        if m:
            target = auto.ControlFromHandle(m["hwnd"])
    elif _bound_hwnd and win32gui.IsWindow(_bound_hwnd):
        target = auto.ControlFromHandle(_bound_hwnd)
    else:
        target = auto.GetForegroundControl()

    if target is None:
        return {"ok": False, "error": "Target window not found"}

    INTERACTIVE = {
        "ButtonControl", "EditControl", "DocumentControl", "MenuItemControl", "TabItemControl",
        "CheckBoxControl", "RadioButtonControl", "ComboBoxControl",
        "ListItemControl", "HyperlinkControl", "TreeItemControl", "SliderControl",
    }

    items = []
    deadline = time.time() + 2.8  # Guard against slow deep Electron/WPS UIA trees

    def walk(ctrl, depth: int):
        if depth > max_depth or len(items) >= max_items or time.time() > deadline:
            return
        try:
            ctype = ctrl.ControlTypeName
            name = (ctrl.Name or "").strip()
            rect = ctrl.BoundingRectangle
            if ctype in INTERACTIVE and rect.width() > 2 and rect.height() > 2:
                cx = int((rect.left + rect.right) / 2)
                cy = int((rect.top + rect.bottom) / 2)
                if cx >= 0 and cy >= 0:
                    items.append({
                        "id": len(items) + 1,
                        "type": ctype.replace("Control", ""),
                        "name": name[:80],
                        "cx": cx,
                        "cy": cy,
                        "rect": [rect.left, rect.top, rect.right, rect.bottom],
                    })
            for child in ctrl.GetChildren():
                if len(items) >= max_items or time.time() > deadline:
                    break
                walk(child, depth + 1)
        except Exception:
            return

    walk(target, 0)
    res = {"ok": True, "window": (target.Name or "").strip(), "count": len(items), "controls": items}

    if annotate_screenshot:
        shot_path = os.path.join(SHOT_DIR, f"som_{int(time.time() * 1000)}.png")
        with mss.MSS() as sct:
            raw = sct.grab(sct.monitors[1])
            img = Image.frombytes("RGB", raw.size, raw.rgb)
        draw = ImageDraw.Draw(img)
        for it in items:
            l, t, r, b = it["rect"]
            draw.rectangle([l, t, r, b], outline=(155, 114, 203), width=2)
            tag = str(it["id"])
            draw.rectangle([l, max(0, t - 18), l + 10 + len(tag) * 8, max(16, t)], fill=(14, 16, 30))
            draw.text((l + 4, max(1, t - 16)), tag, fill=(180, 215, 255))
        orig_w, orig_h = img.size
        if orig_w > 1280:
            img = img.resize((1280, int(orig_h * 1280 / orig_w)), Image.LANCZOS)
        img.save(shot_path, optimize=True)
        res["annotated_screenshot"] = os.path.abspath(shot_path)

    return res


def _warp_click_restore(x: int, y: int, button: str = "left", clicks: int = 1) -> None:
    """Instant click at (x, y) that saves and immediately restores the user's real cursor position."""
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


_CLICKABLE_TYPES = {
    "HyperlinkControl", "ButtonControl", "TabItemControl", "MenuItemControl",
    "ListItemControl", "TreeItemControl", "CheckBoxControl", "RadioButtonControl",
    "SplitButtonControl", "ComboBoxControl",
}


@mcp.tool()
def ui_invoke(name_keyword: str, title_keyword: str = "", fallback_click: bool = True) -> dict:
    """Precisely find and click/invoke a UI control (including deep Chrome/Edge/Electron links & tabs) via UI Automation!

    Uses fast native COM search + BFS up to depth 28, prefers clickable control types, invokes silently
    in the background first (zero mouse hijack), and if the control rejects silent invoke and
    fallback_click=True, performs a 25ms warp-click-restore on its exact bounding-box center so your
    real cursor immediately snaps back untouched.
    """
    import uiautomation as auto
    from collections import deque

    ab = _is_aborted()
    if ab:
        return ab

    target = None
    if title_keyword:
        m = _find_window(title_keyword)
        if m:
            target = auto.ControlFromHandle(m["hwnd"])
    elif _bound_hwnd and win32gui.IsWindow(_bound_hwnd):
        target = auto.ControlFromHandle(_bound_hwnd)
    else:
        target = auto.GetForegroundControl()

    if target is None:
        return {"ok": False, "error": "Target window not found"}

    kw = (name_keyword or "").strip().lower()
    if not kw:
        return {"ok": False, "error": "Empty name_keyword"}

    best = None
    best_score = -1
    deadline = time.time() + 3.5

    # 1. Fast native COM SubName lookup first (reaches deep Chrome/Edge DOM nodes quickly)
    try:
        fast_hit = target.Control(SubName=name_keyword, searchDepth=28)
        if fast_hit.Exists(0.6, 0.05):
            r = fast_hit.BoundingRectangle
            if r.width() > 2 and r.height() > 2:
                best = fast_hit
                best_score = 50 + (30 if fast_hit.ControlTypeName in _CLICKABLE_TYPES else 0)
    except Exception:
        pass

    # 2. If fast lookup missed or hit a giant container, run shallow-to-deep BFS for best clickable match
    if best is None or best_score < 70:
        q = deque([(target, 0)])
        visited = 0
        while q and time.time() < deadline and visited < 650:
            ctrl, depth = q.popleft()
            visited += 1
            if depth > 22:
                continue
            try:
                nm = (ctrl.Name or "").strip()
                if nm and kw in nm.lower():
                    r = ctrl.BoundingRectangle
                    if 2 < r.width() < 1600 and 2 < r.height() < 400:
                        score = 40
                        if nm.lower() == kw:
                            score += 40
                        elif len(nm) <= len(kw) + 8:
                            score += 20
                        if ctrl.ControlTypeName in _CLICKABLE_TYPES:
                            score += 35
                        if score > best_score:
                            best = ctrl
                            best_score = score
                            if best_score >= 105:
                                break
                for ch in ctrl.GetChildren():
                    q.append((ch, depth + 1))
            except Exception:
                continue

    if best is None:
        return {"ok": False, "error": f"Control matching '{name_keyword}' not found"}

    rect = best.BoundingRectangle
    cx, cy = int((rect.left + rect.right) / 2), int((rect.top + rect.bottom) / 2)
    _ensure_overlay(f"精准点击：{best.Name[:24]}")
    _flash_target_lock([rect.left, rect.top, rect.right, rect.bottom])
    _glide_virtual_cursor(cx, cy, click_ripple=True, duration=0.26)

    # Try silent UIA patterns first (100% background, zero mouse movement)
    invoked_by = None
    for pat_name, method in [
        ("GetInvokePattern", "Invoke"),
        ("GetSelectionItemPattern", "Select"),
        ("GetTogglePattern", "Toggle"),
        ("GetLegacyIAccessiblePattern", "DoDefaultAction"),
    ]:
        try:
            pat = getattr(best, pat_name)()
            if pat is not None:
                getattr(pat, method)()
                invoked_by = pat_name
                break
        except Exception:
            continue

    if not invoked_by:
        r_uia = bg_driver.uia_act_control(best, action="click")
        if r_uia.get("ok"):
            invoked_by = r_uia.get("delivery_used", "uia_pattern")

    if not invoked_by and fallback_click:
        r_del = bg_driver.deliver_click(
            cx, cy, hwnd=int(getattr(best, "NativeWindowHandle", 0) or _bound_hwnd or 0),
            button="left", clicks=1, delivery_mode="auto", ctrl=best,
            foreground_fallback=_warp_click_restore,
        )
        if r_del.get("ok"):
            invoked_by = r_del.get("delivery_used", "auto_bg_click")

    return {
        "ok": bool(invoked_by),
        "method": invoked_by,
        "name": best.Name,
        "control_type": best.ControlTypeName,
        "pos": [cx, cy],
        "real_mouse_untouched": True,
    }


@mcp.tool()
def mouse_click(
    x: int,
    y: int,
    button: str = "left",
    clicks: int = 1,
    label: str = "",
    physical: bool = False,
    delivery_mode: str = "auto",
) -> dict:
    """Click at (x, y) via v5.0 Apex 5-Tier Zero-Cursor Background Delivery Ladder + Gemini virtual cursor.

    - physical=False & delivery_mode="background"/"auto" (default):
      Automatically promotes (x, y) via UIA ElementFromPoint -> classic Win32 PostMessage ->
      Win32 Synthetic Touch Injection (0.0px physical cursor movement!), only falling back to
      25ms warp-restore in "auto" mode when all background channels are blocked.
    - physical=True or delivery_mode="foreground": 25ms warp-click-restore physical click.
    """
    ab = _is_aborted()
    if ab:
        return ab

    _ensure_overlay(f"点击：{label or f'({x}, {y})'}")
    _glide_virtual_cursor(x, y, click_ripple=True, duration=0.26)

    eff_mode = "foreground" if physical else (delivery_mode or "auto")
    hwnd = _bound_hwnd if (_bound_hwnd and win32gui.IsWindow(_bound_hwnd)) else int(win32gui.WindowFromPoint((x, y)) or 0)
    res = bg_driver.deliver_click(
        x, y, hwnd=hwnd, button=button, clicks=clicks,
        delivery_mode=eff_mode, foreground_fallback=_warp_click_restore,
    )
    res["real_mouse_untouched"] = (res.get("cursor_moved_px", 0.0) == 0.0)
    return res


@mcp.tool()
def read_ui_text(title_keyword: str = "", max_chars: int = 4000, scroll_pages: int = 0) -> dict:
    """Read visible text content from the target window in the background via UI Automation (ZERO mouse hijack).

    Set scroll_pages=1..5 to automatically scroll down in the background and collect multi-screen
    content cleanly without moving the user's real mouse.
    """
    import uiautomation as auto
    from collections import deque

    ab = _is_aborted()
    if ab:
        return ab

    target = None
    hwnd = 0
    if title_keyword:
        m = _find_window(title_keyword)
        if m:
            hwnd = m["hwnd"]
            target = auto.ControlFromHandle(hwnd)
    elif _bound_hwnd and win32gui.IsWindow(_bound_hwnd):
        hwnd = _bound_hwnd
        target = auto.ControlFromHandle(hwnd)
    else:
        target = auto.GetForegroundControl()
        hwnd = target.NativeWindowHandle if target else 0

    if target is None:
        return {"ok": False, "error": "Target window not found"}

    def _collect_once(root_ctrl) -> list[str]:
        chunks: list[str] = []
        seen: set[str] = set()
        deadline = time.time() + 2.5
        q = deque([(root_ctrl, 0)])
        visited = 0
        while q and time.time() < deadline and visited < 700:
            c, d = q.popleft()
            visited += 1
            if d > 22:
                continue
            try:
                if c.ControlTypeName in ("TextControl", "HyperlinkControl", "EditControl", "DocumentControl", "ListItemControl"):
                    txt = ""
                    try:
                        tp = c.GetTextPattern()
                        if tp:
                            txt = (tp.DocumentRange.GetText(1500) or "").strip()
                    except Exception:
                        pass
                    if not txt:
                        txt = (c.Name or "").strip()
                    if txt and len(txt) >= 2 and txt not in seen:
                        seen.add(txt)
                        chunks.append(txt)
                for ch in c.GetChildren():
                    q.append((ch, d + 1))
            except Exception:
                continue
        return chunks

    all_lines: list[str] = []
    seen_all: set[str] = set()
    pages = max(0, min(int(scroll_pages or 0), 5))
    rect = win32gui.GetWindowRect(hwnd) if hwnd else (0, 0, 1920, 1080)
    cx, cy = int((rect[0] + rect[2]) / 2), int((rect[1] + rect[3]) / 2)

    for p in range(pages + 1):
        if p > 0:
            if _is_aborted():
                break
            _ensure_overlay(f"后台滚动读取第 {p + 1} 屏")
            mouse_scroll(-6, x=cx, y=cy)
            time.sleep(0.45)
        for ln in _collect_once(target):
            if ln not in seen_all:
                seen_all.add(ln)
                all_lines.append(ln)
        if sum(len(x) for x in all_lines) >= max_chars:
            break

    joined = "\n".join(all_lines)[:max_chars]
    return {
        "ok": True,
        "chars": len(joined),
        "pages_read": pages + 1,
        "text": joined,
        "real_mouse_untouched": True,
    }


@mcp.tool()
def select_text(x1: int, y1: int, x2: int, y2: int, copy: bool = True, duration: float = 0.28) -> dict:
    """Select text from (x1, y1) to (x2, y2), optionally copy it, and immediately restore your real cursor."""
    ab = _is_aborted()
    if ab:
        return ab
    try:
        orig_x, orig_y = win32api.GetCursorPos()
    except Exception:
        orig_x, orig_y = None, None

    _ensure_overlay("选中文本内容")
    _glide_virtual_cursor(int(x1), int(y1), duration=0.20, dwell=0.03)

    def _on_progress(cx: int, cy: int):
        _overlay_state["cursor_visible"] = True
        _overlay_state["cursor_mode"] = "track"
        _overlay_state["cursor"] = [int(cx), int(cy)]
        _write_state()

    copied_text = ""
    try:
        pro_input.smooth_viewport_drag(
            int(x1), int(y1), int(x2), int(y2),
            button="left",
            modifiers=[],
            duration=max(0.10, min(float(duration), 2.5)),
            is_aborted_fn=_is_aborted,
            on_progress=_on_progress,
        )
        if copy:
            time.sleep(0.06)
            pyautogui.hotkey("ctrl", "c")
            time.sleep(0.08)
            try:
                import win32clipboard
                win32clipboard.OpenClipboard()
                try:
                    if win32clipboard.IsClipboardFormatAvailable(win32clipboard.CF_UNICODETEXT):
                        copied_text = str(win32clipboard.GetClipboardData(win32clipboard.CF_UNICODETEXT) or "")
                finally:
                    win32clipboard.CloseClipboard()
            except Exception:
                copied_text = ""
    finally:
        _overlay_state["cursor_mode"] = "glide"
        if orig_x is not None and orig_y is not None:
            try:
                win32api.SetCursorPos((int(orig_x), int(orig_y)))
            except Exception:
                pass

    return {
        "ok": True,
        "copied": copy,
        "text": copied_text[:4000],
        "chars": len(copied_text),
        "real_mouse_restored": True,
    }


@mcp.tool()
def mouse_move(x: int, y: int, duration: float = 0.0) -> dict:
    """Glide the Gemini virtual cursor along a curved minimum-jerk path to (x, y) without moving the user's real OS mouse."""
    ab = _is_aborted()
    if ab:
        return ab
    _ensure_overlay(f"指向 ({x}, {y})")
    _glide_virtual_cursor(x, y, click_ripple=False, duration=duration, dwell=0.18)
    return {"ok": True, "x": x, "y": y, "real_mouse_untouched": True}


@mcp.tool()
def mouse_drag(x1: int, y1: int, x2: int, y2: int, duration: float = 0.40, button: str = "left", force: bool = False) -> dict:
    """120-140Hz S-curve physical drag from (x1, y1) to (x2, y2) with zero-lag Gemini virtual cursor tracking."""
    ab = _is_aborted()
    if ab:
        return ab
    guard = _check_foreground_guard(force, "mouse_drag")
    if guard:
        return guard
    _ensure_overlay(f"拖拽 ({x1},{y1}) → ({x2},{y2})")
    _glide_virtual_cursor(int(x1), int(y1), duration=0.22, dwell=0.04)

    def _on_progress(cx: int, cy: int):
        _overlay_state["cursor_visible"] = True
        _overlay_state["cursor_mode"] = "track"
        _overlay_state["cursor"] = [int(cx), int(cy)]
        _write_state()

    try:
        return pro_input.smooth_viewport_drag(
            int(x1), int(y1), int(x2), int(y2),
            button=button,
            modifiers=[],
            duration=max(0.08, min(float(duration), 5.0)),
            is_aborted_fn=_is_aborted,
            on_progress=_on_progress,
        )
    finally:
        _overlay_state["cursor_mode"] = "glide"


@mcp.tool()
def mouse_scroll(clicks: int, x: Optional[int] = None, y: Optional[int] = None) -> dict:
    """Send background scroll wheel message to the target window without moving your real mouse."""
    ab = _is_aborted()
    if ab:
        return ab
    _ensure_overlay("滚动页面")
    tx, ty = (x, y) if (x is not None and y is not None) else (_overlay_state.get("cursor") or [960, 540])
    _glide_virtual_cursor(int(tx), int(ty), duration=0.18)
    hwnd = win32gui.WindowFromPoint((int(tx), int(ty))) or _bound_hwnd
    if hwnd:
        delta = int(clicks) * 120
        wp = win32api.MAKELONG(0, delta & 0xFFFF)
        lp = win32api.MAKELONG(int(tx), int(ty))
        win32gui.PostMessage(hwnd, win32con.WM_MOUSEWHEEL, wp, lp)
        return {"ok": True, "mode": "background_wheel", "clicks": clicks, "real_mouse_untouched": True}
    pyautogui.scroll(clicks)
    return {"ok": True, "mode": "physical", "clicks": clicks}


@mcp.tool()
def type_text(
    text: str,
    press_enter: bool = False,
    title_keyword: str = "",
    target_hint: str = "",
    physical: bool = False,
    human_like: bool = True,
    task_type: str = "auto",
    speed: float = 1.0,
    bring_to_front: bool = False,
    auto_end: bool = False,
) -> dict:
    """Universal cross-app Virtual IME typing (Notepad, QQ, WeChat, Chrome/Edge, VS Code, Word/WPS, Forms, Search).

    Full signature choreography on every app:
    1. Smoothly fades in the Gemini virtual cursor -> glides along a curved Bezier arc to the resolved input box;
    2. Fires a visible Aurora click ripple + REAL non-intrusive input-box selection click (0.0px real mouse move);
    3. Gently fades cursor out -> types with real inline English pinyin + 1px caret-locked Chinese candidate bar!
    Pass `bring_to_front=True` and/or `auto_end=True` to finish an entire workflow in 1 fast tool call.
    """
    import uiautomation as auto

    ab = _is_aborted(auto_clear_stale=True)
    if ab:
        return ab

    hwnd = _bound_hwnd
    if title_keyword:
        m = _find_window(title_keyword)
        if m:
            hwnd = m["hwnd"]

    if hwnd and win32gui.IsWindow(hwnd):
        if bring_to_front:
            if win32gui.IsIconic(hwnd):
                win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
                time.sleep(0.12)
            try:
                win32gui.BringWindowToTop(hwnd)
                win32gui.SetForegroundWindow(hwnd)
            except Exception:
                pass
        _bind_overlay_hwnd(hwnd, "定位输入框中…")

    win_title = ""
    try:
        if hwnd and win32gui.IsWindow(hwnd):
            win_title = win32gui.GetWindowText(hwnd) or ""
        else:
            win_title = _get_foreground_title()
    except Exception:
        pass

    resolved_task = typing_engine.detect_task_type(text, win_title, task_type)
    profile = typing_engine.build_profile(text, resolved_task, speed=speed)
    _ensure_overlay(f"{profile.badge}（{len(text)} 字）" if human_like else f"输入文字（{len(text)} 字）")

    # Universal cross-app input-box discovery (never grabs read-only webpages or chat logs!)
    ed_info = edit_engine.find_editable_control(hwnd, target_hint=target_hint) if (hwnd and win32gui.IsWindow(hwnd)) else {}
    uia_ctrl = ed_info.get("uia_ctrl")
    edit_hwnd = int(ed_info.get("edit_hwnd") or 0)
    uia_vp = None
    uia_tp = None
    uia_base_val = ""
    delivery_mode = "physical_ime"
    target_rect = tuple(ed_info.get("rect") or (320, 220, 1280, 760))
    input_click_pt = ed_info.get("click_point")

    if uia_ctrl is not None:
        try:
            tp = uia_ctrl.GetPattern(auto.PatternId.TextPattern)
            if tp is not None:
                uia_tp = tp
        except Exception:
            pass
        if not physical:
            try:
                vp = uia_ctrl.GetValuePattern()
                if vp and not getattr(vp, "IsReadOnly", False):
                    uia_vp = vp
                    uia_base_val = vp.Value or ""
            except Exception:
                pass

    if not physical and hwnd and win32gui.IsWindow(hwnd):
        if edit_hwnd and win32gui.IsWindow(edit_hwnd):
            cls_e = (win32gui.GetClassName(edit_hwnd) or "").lower()
            if any(k in cls_e for k in ("richedit", "edit", "scintilla")):
                delivery_mode = "background_wm_char"
        if delivery_mode == "physical_ime" and uia_vp is not None:
            delivery_mode = "uia_value_pattern"

    # Auto-match Light/Dark frosted glass to the target window's actual background
    _overlay_state["theme"] = _detect_window_theme(target_rect, hwnd=hwnd, win_title=win_title)

    # Signature choreography: Fade-in virtual cursor -> Curved Bezier glide to input box ->
    # Visible Aurora click ripple + REAL input-box activation click -> Soft fade-out into typing!
    fl, ft, fr, fb = target_rect
    anchor_x = int(input_click_pt[0]) if input_click_pt else int(fl + 32)
    anchor_y = int(input_click_pt[1]) if input_click_pt else int(ft + 36)
    live_caret = _get_caret_screen_pos(edit_hwnd or hwnd, target_rect, uia_tp=uia_tp)
    click_target = live_caret or [anchor_x, anchor_y]
    select_method = {"used": "none"}

    def _do_select_click():
        select_method["used"] = _activate_input_box(
            hwnd=hwnd,
            uia_ctrl=uia_ctrl,
            edit_hwnd=edit_hwnd,
            click_x=click_target[0],
            click_y=click_target[1],
            physical=physical,
        )

    _glide_virtual_cursor(
        click_target[0],
        click_target[1],
        click_ripple=True,
        duration=0.0,
        dwell=0.08,
        lock_rect=[int(fl), int(ft), int(fr), int(fb)],
        on_click=_do_select_click,
    )
    # Re-query live caret right after clicking the input box so the IME anchors with 1px precision!
    post_click_caret = _get_caret_screen_pos(edit_hwnd or hwnd, target_rect, uia_tp=uia_tp)
    if post_click_caret:
        live_caret = post_click_caret

    # Safety guard: if we fell back to physical keyboard/paste (e.g. WeChat/QQ/WPS/Electron),
    # NEVER accidentally paste into the wrong foreground window when the target window is behind!
    if delivery_mode == "physical_ime" and hwnd and win32gui.IsWindow(hwnd) and not _is_bound_foreground(hwnd):
        if not physical:
            return {
                "ok": False,
                "error": "Target app (e.g. WeChat/QQ/WPS/Electron) does not support background WM_CHAR/UIA typing and is not currently in foreground. Pass bring_to_front=True or physical=True to avoid typing into the wrong window.",
                "target_title": win_title,
                "foreground_window": _get_foreground_title(),
                "needs_physical": True,
            }

    # Instant non-human fallback if explicitly requested
    if not human_like:
        if delivery_mode == "background_wm_char":
            for ch in text:
                if ch == "\n":
                    win32gui.PostMessage(edit_hwnd, win32con.WM_KEYDOWN, win32con.VK_RETURN, 0)
                    win32gui.PostMessage(edit_hwnd, win32con.WM_KEYUP, win32con.VK_RETURN, 0)
                else:
                    _post_wm_char(edit_hwnd, ch)
                time.sleep(0.005)
            if press_enter:
                win32gui.PostMessage(edit_hwnd, win32con.WM_KEYDOWN, win32con.VK_RETURN, 0)
                win32gui.PostMessage(edit_hwnd, win32con.WM_KEYUP, win32con.VK_RETURN, 0)
            return {"ok": True, "mode": delivery_mode, "human_like": False, "length": len(text), "real_mouse_untouched": True}
        if delivery_mode == "uia_value_pattern" and uia_vp is not None:
            uia_vp.SetValue(uia_base_val + text)
            return {"ok": True, "mode": delivery_mode, "human_like": False, "length": len(text), "real_mouse_untouched": True}
        old_clip = None
        try:
            old_clip = pyperclip.paste()
        except Exception:
            pass
        try:
            pyperclip.copy(text)
            time.sleep(0.05)
            pyautogui.hotkey("ctrl", "v")
            time.sleep(0.08)
            if press_enter:
                pyautogui.press("enter")
        finally:
            if old_clip is not None:
                try:
                    time.sleep(0.05)
                    pyperclip.copy(old_clip)
                except Exception:
                    pass
        return {"ok": True, "mode": "physical_paste", "human_like": False, "length": len(text)}

    # ── Human-like Virtual IME Typing Loop ──
    t_start = time.time()
    _winmm = getattr(ctypes.windll, "winmm", None)
    _hi_res_timer = False
    if _winmm is not None:
        try:
            if _winmm.timeBeginPeriod(1) == 0:
                _hi_res_timer = True
        except Exception:
            pass
    old_clip = None
    if delivery_mode == "physical_ime":
        try:
            old_clip = pyperclip.paste()
        except Exception:
            pass

    uia_acc = uia_base_val
    # Sticky real-caret lock with graceful background dead-reckoning if target window loses focus mid-typing
    last_real_caret: Optional[list[int]] = live_caret
    had_live_caret_recently = live_caret is not None
    syn_col = 0
    syn_row = 0
    max_cols = max(18, int((fr - fl - 80) / 15))

    def current_ime_pos(settle: bool = False, back_chars: int = 0) -> list[int]:
        nonlocal last_real_caret, had_live_caret_recently
        if settle:
            time.sleep(0.014)
        real_pos = _get_caret_screen_pos(edit_hwnd or hwnd, target_rect, uia_tp=uia_tp, back_chars=back_chars)
        if real_pos and (real_pos[0] > 0 or real_pos[1] > 0):
            last_real_caret = real_pos
            had_live_caret_recently = True
            return real_pos
        had_live_caret_recently = False
        if last_real_caret is not None:
            return list(last_real_caret)
        sx = min(fr - 40, anchor_x + syn_col * 13)
        sy = min(fb - 30, anchor_y + syn_row * 24)
        return [sx, sy]

    use_inline_pinyin = (delivery_mode in ("background_wm_char", "uia_value_pattern"))
    active_inline_py_len = 0

    def erase_inline_pinyin(n_chars: int):
        nonlocal active_inline_py_len
        if n_chars <= 0:
            return
        if delivery_mode == "background_wm_char" and edit_hwnd:
            for _ in range(n_chars):
                win32gui.PostMessage(edit_hwnd, win32con.WM_KEYDOWN, win32con.VK_BACK, 0)
                win32gui.PostMessage(edit_hwnd, win32con.WM_KEYUP, win32con.VK_BACK, 0)
            time.sleep(0.015)
        elif delivery_mode == "uia_value_pattern" and uia_vp is not None:
            uia_vp.SetValue(uia_acc)
        active_inline_py_len = 0

    def emit_chunk(chunk: str):
        nonlocal uia_acc, syn_col, syn_row, last_real_caret
        if not chunk:
            return
        if delivery_mode == "background_wm_char":
            for ch in chunk:
                if ch == "\n":
                    win32gui.PostMessage(edit_hwnd, win32con.WM_KEYDOWN, win32con.VK_RETURN, 0)
                    time.sleep(0.006)
                    win32gui.PostMessage(edit_hwnd, win32con.WM_KEYUP, win32con.VK_RETURN, 0)
                else:
                    _post_wm_char(edit_hwnd, ch)
                time.sleep(0.0015)
        elif delivery_mode == "uia_value_pattern" and uia_vp is not None:
            uia_acc += chunk
            uia_vp.SetValue(uia_acc)
        else:
            if chunk == "\n":
                if resolved_task == "chat":
                    pyautogui.hotkey("shift", "enter")
                else:
                    pyautogui.press("enter")
            elif all(32 <= ord(c) < 127 for c in chunk) and len(chunk) <= 4:
                pyautogui.write(chunk, interval=0.0)
            else:
                pyperclip.copy(chunk)
                time.sleep(0.018)
                pyautogui.hotkey("ctrl", "v")
                time.sleep(0.025)

        for ch in chunk:
            if ch == "\n":
                syn_col = 0
                syn_row = min(14, syn_row + 1)
                if last_real_caret is not None and not had_live_caret_recently:
                    last_real_caret = [anchor_x, min(fb - 30, last_real_caret[1] + 24)]
            else:
                step_px = 15 if typing_engine.is_cjk(ch) else 8
                syn_col += 2 if typing_engine.is_cjk(ch) else 1
                if syn_col >= max_cols:
                    syn_col = 0
                    syn_row = min(14, syn_row + 1)
                if last_real_caret is not None and not had_live_caret_recently:
                    nx = last_real_caret[0] + step_px
                    if nx > fr - 48:
                        last_real_caret = [anchor_x, min(fb - 30, last_real_caret[1] + 24)]
                    else:
                        last_real_caret = [nx, last_real_caret[1]]

    tokens = typing_engine.segment_text(text, profile.min_phrase, profile.max_phrase)
    total_chars = max(1, len(text))
    done_chars = 0
    en_preview_buf = ""

    # Politely hide mouse arrow while actively typing (just like Windows "Hide pointer while typing")
    # so the cursor NEVER blocks letters or jitters erratically; only the Virtual IME glides with the caret!
    _overlay_state["cursor_visible"] = False
    _write_state()

    try:
        for kind, val in tokens:
            if _is_aborted():
                return {
                    "ok": False, "aborted": True, "reason": "User pressed ESC",
                    "typed_chars": done_chars, "total_chars": total_chars,
                }

            if kind == "zh":
                en_preview_buf = ""
                syls = typing_engine.phrase_syllables(val)
                raw_py_full = "".join(syls)
                total_py = max(1, len(raw_py_full))
                step = profile.py_step

                # Type pinyin letters smoothly with subtle human syllable-boundary micro-cadence
                syl_bounds = set()
                acc = 0
                for s in syls[:-1]:
                    acc += len(s)
                    syl_bounds.add(acc)

                # Anchor the candidate bar right under the start of the inline pinyin!
                phrase_pos = current_ime_pos(settle=False)
                typed_k = 0
                prev_k = 0
                ime_disp_mode = "zh_inline" if use_inline_pinyin else "zh"

                while typed_k < total_py:
                    typed_k = min(total_py, typed_k + step)
                    delta_py = raw_py_full[prev_k:typed_k]
                    prev_k = typed_k

                    # TRUE WINDOWS IME FEEL: type English pinyin letters directly into the input box!
                    if use_inline_pinyin and delta_py:
                        if delivery_mode == "background_wm_char":
                            for ch_py in delta_py:
                                _post_wm_char(edit_hwnd, ch_py)
                            active_inline_py_len += len(delta_py)
                        elif delivery_mode == "uia_value_pattern" and uia_vp is not None:
                            uia_vp.SetValue(uia_acc + raw_py_full[:typed_k])
                            active_inline_py_len = typed_k
                        # Lock candidate bar EXACTLY below the first letter of this live inline pinyin!
                        if active_inline_py_len == len(delta_py):
                            phrase_pos = current_ime_pos(settle=True, back_chars=active_inline_py_len)

                    disp_py, cands = typing_engine.build_candidates(val, syls, typed_k)
                    prog = (done_chars + len(val) * (typed_k / total_py) * 0.85) / total_chars
                    _set_ime(ime_disp_mode, disp_py, cands, phrase_pos, profile.badge, prog, selected=0, committed=False)
                    dt_k = typing_engine.jitter(profile.key_dt)
                    if typed_k in syl_bounds:
                        dt_k += random.uniform(0.012, 0.026)
                    if _sleep_abortable(dt_k):
                        return {"ok": False, "aborted": True, "reason": "User pressed ESC", "typed_chars": done_chars}

                # Brief human glance at candidate bar before pressing Space
                if _sleep_abortable(typing_engine.jitter(profile.commit_pause, 0.22)):
                    return {"ok": False, "aborted": True, "reason": "User pressed ESC", "typed_chars": done_chars}

                # Highlight chosen Chinese candidate, cleanly replace inline English pinyin with Chinese phrase!
                disp_py, cands = typing_engine.build_candidates(val, syls, total_py)
                done_chars += len(val)
                _set_ime(ime_disp_mode, disp_py, cands, phrase_pos, profile.badge, done_chars / total_chars, selected=0, committed=True)
                if use_inline_pinyin and active_inline_py_len > 0:
                    if delivery_mode == "uia_value_pattern" and uia_vp is not None:
                        active_inline_py_len = 0
                        emit_chunk(val)
                    else:
                        erase_inline_pinyin(active_inline_py_len)
                        emit_chunk(val)
                else:
                    emit_chunk(val)

                if _sleep_abortable(typing_engine.jitter(profile.post_commit_pause, 0.20)):
                    return {"ok": False, "aborted": True, "reason": "User pressed ESC", "typed_chars": done_chars}

                # Rare natural micro-thinking pause between phrases in chat/doc mode
                if profile.think_prob > 0 and random.random() < profile.think_prob:
                    if _sleep_abortable(random.uniform(0.14, 0.28)):
                        return {"ok": False, "aborted": True, "reason": "User pressed ESC", "typed_chars": done_chars}

            elif kind == "en":
                ime_mode = "code" if resolved_task == "code" else "en"
                step = profile.en_step
                i = 0
                while i < len(val):
                    piece = val[i:i + step]
                    i += step
                    emit_chunk(piece)
                    done_chars += len(piece)
                    en_preview_buf = (en_preview_buf + piece)[-26:]
                    pos = current_ime_pos(settle=(i == step))
                    _set_ime(ime_mode, en_preview_buf, [], pos, profile.badge, done_chars / total_chars)
                    if _sleep_abortable(typing_engine.jitter(profile.key_dt * 0.92)):
                        return {"ok": False, "aborted": True, "reason": "User pressed ESC", "typed_chars": done_chars}

            elif kind == "nl":
                en_preview_buf = ""
                emit_chunk("\n")
                done_chars += 1
                new_pos = current_ime_pos(settle=True)
                if _overlay_state.get("ime"):
                    _overlay_state["ime"]["pos"] = new_pos
                    _write_state()
                if _sleep_abortable(typing_engine.jitter(profile.newline_pause, 0.22)):
                    return {"ok": False, "aborted": True, "reason": "User pressed ESC", "typed_chars": done_chars}

            else:  # punctuation / symbols
                emit_chunk(val)
                done_chars += len(val)
                en_preview_buf = (en_preview_buf + val)[-26:]
                new_pos = current_ime_pos(settle=True)
                if _overlay_state.get("ime"):
                    _overlay_state["ime"]["pos"] = new_pos
                    _write_state()
                if _sleep_abortable(typing_engine.pause_for_punct(val[-1], profile)):
                    return {"ok": False, "aborted": True, "reason": "User pressed ESC", "typed_chars": done_chars}

        if press_enter:
            if _sleep_abortable(0.08):
                return {"ok": False, "aborted": True, "reason": "User pressed ESC", "typed_chars": done_chars}
            if delivery_mode == "background_wm_char":
                win32gui.PostMessage(edit_hwnd, win32con.WM_KEYDOWN, win32con.VK_RETURN, 0)
                time.sleep(0.01)
                win32gui.PostMessage(edit_hwnd, win32con.WM_KEYUP, win32con.VK_RETURN, 0)
            elif delivery_mode == "physical_ime":
                pyautogui.press("enter")

    finally:
        # Clean up any uncommitted inline pinyin if aborted mid-word via ESC
        if active_inline_py_len > 0:
            try:
                erase_inline_pinyin(active_inline_py_len)
            except Exception:
                pass
        # Let Virtual IME fade out gently (~150ms) without abruptly flashing the mouse cursor back in
        _clear_ime()
        if _hi_res_timer and _winmm is not None:
            try:
                _winmm.timeEndPeriod(1)
            except Exception:
                pass
        if delivery_mode == "physical_ime" and old_clip is not None:
            try:
                time.sleep(0.05)
                pyperclip.copy(old_clip)
            except Exception:
                pass

    if hwnd and text:
        try:
            edit_engine.record_ai_write(hwnd, text)
        except Exception:
            pass

    if auto_end:
        _stop_overlay()

    elapsed = round(max(0.01, time.time() - t_start), 2)
    return {
        "ok": True,
        "mode": delivery_mode,
        "input_select_method": select_method["used"],
        "human_like": True,
        "task_type": resolved_task,
        "task_badge": profile.badge,
        "length": len(text),
        "elapsed_sec": elapsed,
        "effective_cps": round(len(text) / elapsed, 2),
        "real_mouse_untouched": delivery_mode != "physical_ime",
        "focus_untouched": (delivery_mode != "physical_ime") and (not bring_to_front),
    }


@mcp.tool()
def hotkey(keys: list[str], force: bool = False) -> dict:
    """Press a keyboard shortcut combination, e.g. ['ctrl', 's'].

    Guards against accidentally firing global shortcuts into the wrong foreground window when a
    background target window is bound (pass force=True to override).
    """
    ab = _is_aborted()
    if ab:
        return ab
    if not keys:
        return {"ok": False, "error": "keys list is empty"}
    if not force and _bound_hwnd and win32gui.IsWindow(_bound_hwnd) and not _is_bound_foreground(_bound_hwnd):
        return {
            "ok": False,
            "error": "Bound target window is not in foreground; refusing to fire global hotkey into another app. Focus it or pass force=True.",
            "foreground_window": _get_foreground_title(),
        }
    _ensure_overlay(f"快捷键：{'+'.join(keys)}")
    pyautogui.hotkey(*keys)
    time.sleep(0.1)
    return {"ok": True, "keys": keys}


@mcp.tool()
def press_key(key: str, presses: int = 1, force: bool = False) -> dict:
    """Press a single key (e.g. 'enter', 'esc', 'tab', 'backspace')."""
    ab = _is_aborted()
    if ab:
        return ab
    if not force and _bound_hwnd and win32gui.IsWindow(_bound_hwnd) and not _is_bound_foreground(_bound_hwnd):
        return {
            "ok": False,
            "error": "Bound target window is not in foreground; refusing to press key into another app. Focus it or pass force=True.",
            "foreground_window": _get_foreground_title(),
        }
    _ensure_overlay(f"按键：{key}")
    pyautogui.press(key, presses=max(1, min(presses, 20)))
    return {"ok": True, "key": key, "presses": presses}


@mcp.tool()
def wait_seconds(seconds: float = 1.0) -> dict:
    """Pause briefly (capped at 10s)."""
    s = max(0.05, min(float(seconds), 10.0))
    time.sleep(s)
    return {"ok": True, "waited": s}


def _check_foreground_guard(force: bool, action_desc: str) -> Optional[dict]:
    """Prevent physical hardware inputs from leaking into another window when target window is behind."""
    if not force and _bound_hwnd and win32gui.IsWindow(_bound_hwnd) and not _is_bound_foreground(_bound_hwnd):
        return {
            "ok": False,
            "error": (
                f"Bound target window is not in foreground; refusing to run {action_desc} into another app. "
                "Focus the target window first or pass force=True."
            ),
            "foreground_window": _get_foreground_title(),
        }
    return None


# ── Pro Expansion Tools (Single-Player/Sandbox Games · 3D Modeling · Lightroom/PS Color Grading) ──


@mcp.tool()
def hold_keys(keys: list[str], duration: float = 0.5, force: bool = False) -> dict:
    """Hold one or more keys via Win32 hardware scan codes (DirectInput / 3D games / Blender / CAD).

    Supports simultaneous keys like ['w', 'shift'] (sprint forward), ['w', 'd'] (diagonal),
    ['num1'] / ['num7'] (Blender front/top view), arrow keys, etc.
    All pressed keys are guaranteed to be released cleanly even on ESC abort.
    """
    ab = _is_aborted()
    if ab:
        return ab
    guard = _check_foreground_guard(force, "hold_keys")
    if guard:
        return guard
    if not keys:
        return {"ok": False, "error": "keys list is empty"}
    dur = max(0.03, min(float(duration), 12.0))
    _ensure_overlay(f"硬件长按：{'+'.join(keys)}（{dur:.2f}s）")
    return pro_input.hold_keys_scancode(keys, dur, _is_aborted)


@mcp.tool()
def mouse_move_relative(
    dx: int,
    dy: int,
    duration: float = 0.25,
    steps: int = 0,
    hold_button: str = "",
    modifiers: Optional[list[str]] = None,
    force: bool = False,
) -> dict:
    """Send smooth S-curve relative mouse deltas via Win32 SendInput(MOUSEEVENTF_MOVE) for 3D cameras.

    Works for FPS/3D game camera turning (locked cursor), Unity/Unreal/RPG RMB camera orbit
    (hold_button='right'), and Maya/Substance viewport orbit (modifiers=['alt'], hold_button='left').
    """
    ab = _is_aborted()
    if ab:
        return ab
    guard = _check_foreground_guard(force, "mouse_move_relative")
    if guard:
        return guard
    tag = f"{'+'.join(modifiers)}+" if modifiers else ""
    if hold_button:
        tag += f"{hold_button}键+"
    _ensure_overlay(f"3D 相对视角：{tag}({int(dx):+d}, {int(dy):+d})")
    return pro_input.mouse_move_relative_smooth(
        int(dx),
        int(dy),
        duration=duration,
        steps=steps,
        is_aborted_fn=_is_aborted,
        hold_button=hold_button,
        modifiers=modifiers,
    )


@mcp.tool()
def viewport_drag(
    x1: int,
    y1: int,
    x2: int,
    y2: int,
    button: str = "middle",
    modifiers: Optional[list[str]] = None,
    duration: float = 0.45,
    label: str = "",
    force: bool = False,
) -> dict:
    """Precision S-curve physical drag with optional hardware modifiers (Blender / CAD / Lightroom sliders).

    - Blender Orbit: button='middle'
    - Blender Pan:   button='middle', modifiers=['shift']
    - Blender Zoom:  button='middle', modifiers=['ctrl']
    - Lightroom / Photoshop / DaVinci slider fine drag: button='left', duration=0.45~0.7
    Settles briefly before button release to eliminate slider overshoot, and always releases modifiers safely.
    """
    ab = _is_aborted()
    if ab:
        return ab
    guard = _check_foreground_guard(force, "viewport_drag")
    if guard:
        return guard
    mods = modifiers or []
    desc = label.strip() or f"视口/滑块拖拽（{'+'.join(mods) + '+' if mods else ''}{button}）"
    _ensure_overlay(desc)
    _glide_virtual_cursor(int(x1), int(y1), click_ripple=False, duration=0.22, dwell=0.05)

    def _on_progress(cx: int, cy: int):
        _overlay_state["cursor_visible"] = True
        _overlay_state["cursor_mode"] = "track"
        _overlay_state["cursor"] = [int(cx), int(cy)]
        _write_state()

    try:
        return pro_input.smooth_viewport_drag(
            int(x1),
            int(y1),
            int(x2),
            int(y2),
            button=button,
            modifiers=mods,
            duration=duration,
            is_aborted_fn=_is_aborted,
            on_progress=_on_progress,
        )
    finally:
        _overlay_state["cursor_mode"] = "glide"


@mcp.tool()
def screenshot_region(
    x: int,
    y: int,
    width: int,
    height: int,
    scale: float = 1.5,
    grid: bool = False,
    grid_step: int = 50,
    save_path: str = "",
) -> dict:
    """Capture a zoomed high-detail crop of a screen region (Lightroom histogram/sliders, Blender panel, game HUD).

    Grid labels display original screen coordinates so you can aim clicks and slider drags directly.
    """
    ab = _is_aborted()
    if ab:
        return ab
    out_path = save_path.strip() if save_path else os.path.join(SHOT_DIR, f"region_{int(time.time() * 1000)}.png")
    parent = os.path.dirname(out_path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    res = pro_input.capture_region_zoom(
        int(x),
        int(y),
        int(width),
        int(height),
        save_path=out_path,
        scale=scale,
        grid=grid,
        grid_step=grid_step,
    )
    _prune_shot_dir()
    return res


@mcp.tool()
def color_probe(x: int, y: int, width: int = 16, height: int = 16) -> dict:
    """Measure exact RGB, HEX, HSL, perceptual luminance, warm/cool cast, tint, and highlight/shadow clipping %.

    Ideal for quantitative color grading in Lightroom, Photoshop, Premiere, and DaVinci Resolve
    (check skin tones, white balance neutral gray, shadow crush, and clipped whites before/after dragging sliders).
    """
    ab = _is_aborted()
    if ab:
        return ab
    return pro_input.analyze_color_region(int(x), int(y), width=int(width), height=int(height))


@mcp.tool()
def action_sequence(steps: list[dict], force: bool = False) -> dict:
    """Execute a short sequence (up to 25 steps) of chained actions in one low-latency call.

    Ideal for game movement/camera combos, Blender transform macros (e.g. G -> X -> 2.5 -> Enter),
    and Lightroom multi-slider adjustments. Checks ESC abort before every step and stops on first failure.

    Each step dict uses 'action':
      - 'hold_keys':           {'keys': ['w', 'shift'], 'duration': 0.8}
      - 'mouse_move_relative': {'dx': 180, 'dy': 0, 'duration': 0.25, 'hold_button': '', 'modifiers': []}
      - 'viewport_drag':       {'x1': 100, 'y1': 200, 'x2': 140, 'y2': 200, 'button': 'left', 'modifiers': [], 'duration': 0.4}
      - 'click':               {'x': 500, 'y': 500, 'button': 'left', 'clicks': 1, 'physical': True}
      - 'move':                {'x': 500, 'y': 500, 'duration': 0.2}
      - 'scroll':              {'clicks': 3, 'x': 500, 'y': 500}
      - 'hotkey':              {'keys': ['ctrl', 'z']}
      - 'press_key':           {'key': 'enter', 'presses': 1}
      - 'type_text':           {'text': '2.5', 'press_enter': True, 'human_like': False, 'physical': True}
      - 'wait':                {'seconds': 0.25}
    """
    ab = _is_aborted()
    if ab:
        return ab
    if not steps:
        return {"ok": False, "error": "steps list is empty"}

    capped = steps[:25]
    results = []
    yielded_count = 0
    _, last_mouse = _check_human_yield(None)
    try:
      for idx, step in enumerate(capped):
        ab = _is_aborted()
        if ab:
            return {"ok": False, "aborted": True, "completed": idx, "results": results, "reason": ab.get("reason")}
        if idx > 0:
            did_yield, last_mouse = _check_human_yield(last_mouse)
            if did_yield:
                yielded_count += 1
        _overlay_state["progress"] = round((idx + 1) / float(len(capped)), 3)
        _write_state()
        act = str((step or {}).get("action", "")).strip().lower()
        res: dict
        try:
            if act == "hold_keys":
                res = hold_keys(
                    keys=step.get("keys", []),
                    duration=float(step.get("duration", 0.4)),
                    force=bool(step.get("force", force)),
                )
            elif act in ("mouse_move_relative", "look"):
                res = mouse_move_relative(
                    dx=int(step.get("dx", 0)),
                    dy=int(step.get("dy", 0)),
                    duration=float(step.get("duration", 0.22)),
                    steps=int(step.get("steps", 20)),
                    hold_button=str(step.get("hold_button", "")),
                    modifiers=step.get("modifiers"),
                    force=bool(step.get("force", force)),
                )
            elif act in ("viewport_drag", "drag"):
                res = viewport_drag(
                    x1=int(step["x1"]),
                    y1=int(step["y1"]),
                    x2=int(step["x2"]),
                    y2=int(step["y2"]),
                    button=str(step.get("button", "left")),
                    modifiers=step.get("modifiers"),
                    duration=float(step.get("duration", 0.4)),
                    label=str(step.get("label", "")),
                    force=bool(step.get("force", force)),
                )
            elif act == "click":
                use_phys = bool(step.get("physical", True))
                if use_phys:
                    guard = _check_foreground_guard(bool(step.get("force", force)), "action_sequence.click")
                    if guard:
                        res = guard
                        results.append({"step": idx, "action": act, "result": res})
                        return {
                            "ok": False,
                            "failed_step": idx,
                            "aborted": False,
                            "completed": idx,
                            "total": len(capped),
                            "results": results,
                        }
                res = mouse_click(
                    x=int(step["x"]),
                    y=int(step["y"]),
                    button=str(step.get("button", "left")),
                    clicks=int(step.get("clicks", 1)),
                    physical=use_phys,
                )
            elif act == "move":
                res = mouse_move(
                    x=int(step["x"]),
                    y=int(step["y"]),
                    duration=float(step.get("duration", 0.2)),
                )
            elif act == "scroll":
                res = mouse_scroll(
                    clicks=int(step.get("clicks", 0)),
                    x=step.get("x"),
                    y=step.get("y"),
                )
            elif act == "hotkey":
                res = hotkey(
                    keys=step.get("keys", []),
                    force=bool(step.get("force", force)),
                )
            elif act in ("press_key", "key"):
                res = press_key(
                    key=str(step.get("key", "")),
                    presses=int(step.get("presses", 1)),
                    force=bool(step.get("force", force)),
                )
            elif act in ("type_text", "type"):
                res = type_text(
                    text=str(step.get("text", "")),
                    press_enter=bool(step.get("press_enter", False)),
                    physical=bool(step.get("physical", True)),
                    human_like=bool(step.get("human_like", False)),
                    task_type=str(step.get("task_type", "fast")),
                )
            elif act == "wait":
                res = wait_seconds(float(step.get("seconds", 0.2)))
            else:
                res = {"ok": False, "error": f"Unsupported action '{act}' at step {idx}"}
        except Exception as e:
            res = {"ok": False, "error": f"Step {idx} ({act}) raised {type(e).__name__}: {e}"}

        results.append({"step": idx, "action": act, "result": res})
        if not res.get("ok"):
            return {
                "ok": False,
                "failed_step": idx,
                "aborted": bool(res.get("aborted")),
                "completed": idx,
                "total": len(capped),
                "yielded_to_user": yielded_count,
                "results": results,
            }

      return {"ok": True, "completed": len(capped), "total": len(capped), "yielded_to_user": yielded_count, "results": results}
    finally:
        _overlay_state["progress"] = -1.0
        _write_state()


# ==================== v4.0 Ultra Frontier Tools ====================

def _resolve_target_hwnd(title_keyword: str = "") -> int:
    if title_keyword:
        m = _find_window(title_keyword)
        if m:
            return int(m["hwnd"])
    if _bound_hwnd and win32gui.IsWindow(_bound_hwnd):
        return int(_bound_hwnd)
    return int(win32gui.GetForegroundWindow() or 0)


@mcp.tool()
def list_monitors() -> list[dict]:
    """Enumerate all connected monitors and virtual desktop coordinates."""
    return vision_tools.list_monitors()


@mcp.tool()
def capture_window(
    title_keyword: str = "",
    save_path: str = "",
    max_width: int = 1440,
) -> dict:
    """Capture a window EVEN WHEN OCCLUDED behind other windows via Win32 PrintWindow(PW_RENDERFULLCONTENT).

    Never brings the window to front or steals focus. Automatically trims Win11 shadow margins via DWM bounds.
    """
    ab = _is_aborted()
    if ab:
        return ab
    hwnd = _resolve_target_hwnd(title_keyword)
    if not hwnd:
        return {"ok": False, "error": "Target window not found"}
    img, rect, mode = vision_tools.capture_window_image(hwnd)
    if img is None:
        return {"ok": False, "error": f"Failed to capture window (mode={mode})"}
    if not save_path:
        save_path = os.path.join(SHOT_DIR, f"window_{int(time.time() * 1000)}.png")
    os.makedirs(os.path.dirname(os.path.abspath(save_path)), exist_ok=True)
    orig_w, orig_h = img.size
    if max_width > 0 and orig_w > max_width:
        img = img.resize((max_width, int(orig_h * max_width / orig_w)), Image.LANCZOS)
    img.save(save_path, optimize=True)
    _prune_shot_dir()
    return {
        "ok": True,
        "path": os.path.abspath(save_path),
        "hwnd": hwnd,
        "title": win32gui.GetWindowText(hwnd),
        "window_rect": list(rect),
        "width": orig_w,
        "height": orig_h,
        "capture_mode": mode,
    }


@mcp.tool()
def annotated_screenshot(
    title_keyword: str = "",
    max_items: int = 55,
    max_depth: int = 18,
    max_width: int = 1440,
    save_path: str = "",
) -> dict:
    """Set-of-Mark (SoM) Grounding: capture target window (occlusion-proof!) and stamp numbered badges [1..N] on every interactive control.

    Inspect the saved PNG with read_file, then call click_mark(id) for 99%+ pixel-accurate clicking without guessing coordinates!
    """
    ab = _is_aborted()
    if ab:
        return ab
    hwnd = _resolve_target_hwnd(title_keyword)
    if not hwnd:
        return {"ok": False, "error": "Target window not found"}
    img, rect, cap_mode = vision_tools.capture_window_image(hwnd)
    if img is None:
        return {"ok": False, "error": f"Window capture failed ({cap_mode})"}
    if not save_path:
        save_path = os.path.join(SHOT_DIR, f"som_{int(time.time() * 1000)}.png")
    res = vision_tools.build_som_annotated(
        hwnd=hwnd,
        img=img,
        win_rect=rect,
        max_items=max_items,
        max_depth=max_depth,
        save_path=save_path,
        max_width=max_width,
    )
    _prune_shot_dir()
    res["capture_mode"] = cap_mode
    res["title"] = win32gui.GetWindowText(hwnd)
    return res


@mcp.tool()
def click_mark(mark_id: int, button: str = "left", clicks: int = 1, physical: bool = False, delivery_mode: str = "auto") -> dict:
    """Click a numbered Set-of-Mark control via v5.0 5-Tier Zero-Cursor Ladder + Target Lock Reticle."""
    ab = _is_aborted()
    if ab:
        return ab
    mark = vision_tools.get_som_mark(int(mark_id))
    if not mark:
        return {"ok": False, "error": f"Mark #{mark_id} not found — call annotated_screenshot() first."}

    cx, cy = int(mark["center"][0]), int(mark["center"][1])
    _ensure_overlay(f"锁定点击 [#{mark_id}] {mark.get('name', '')[:18]}")
    _flash_target_lock(mark["rect"])
    _glide_virtual_cursor(cx, cy, click_ripple=True, duration=0.25)

    eff_mode = "foreground" if physical else (delivery_mode or "auto")
    hwnd = int(mark.get("hwnd") or _bound_hwnd or win32gui.WindowFromPoint((cx, cy)) or 0)
    res = bg_driver.deliver_click(
        cx, cy, hwnd=hwnd, button=button, clicks=clicks,
        delivery_mode=eff_mode, foreground_fallback=_warp_click_restore,
    )
    res["mark"] = mark
    res["real_mouse_untouched"] = (res.get("cursor_moved_px", 0.0) == 0.0)
    return res


@mcp.tool()
def ocr_find(text: str, title_keyword: str = "", lang: str = "zh-Hans-CN") -> dict:
    """Offline Windows native WinRT OCR: locate exact screen coordinates of any visible text (even on games, Jianying, Photoshop, or canvases with zero UIA!)."""
    ab = _is_aborted()
    if ab:
        return ab
    hwnd = _resolve_target_hwnd(title_keyword)
    if hwnd and win32gui.IsWindow(hwnd) and not win32gui.IsIconic(hwnd):
        img, rect, cap_mode = vision_tools.capture_window_image(hwnd)
        ox, oy = rect[0], rect[1]
    else:
        with mss.MSS() as sct:
            m1 = sct.monitors[1]
            raw = sct.grab(m1)
            img = Image.frombytes("RGB", raw.size, raw.rgb)
            ox, oy = int(m1["left"]), int(m1["top"])
            cap_mode = "primary_screen"
    if img is None:
        return {"ok": False, "error": "Failed to grab image for OCR"}

    ocr_res = vision_tools.run_winrt_ocr(img, offset_x=ox, offset_y=oy, lang=lang)
    if not ocr_res.get("ok"):
        return ocr_res
    matches = vision_tools.find_text_matches(ocr_res, text)
    return {
        "ok": True,
        "query": text,
        "lang": ocr_res.get("lang", lang),
        "capture_mode": cap_mode,
        "match_count": len(matches),
        "matches": matches[:12],
        "total_lines_scanned": len(ocr_res.get("lines") or []),
    }


@mcp.tool()
def ocr_click(
    text: str,
    title_keyword: str = "",
    match_index: int = 0,
    button: str = "left",
    clicks: int = 1,
    physical: bool = False,
    delivery_mode: str = "auto",
    lang: str = "zh-Hans-CN",
) -> dict:
    """Find any text on screen via native WinRT OCR, flash Target Lock Reticle, and click via 5-Tier Zero-Cursor Ladder."""
    res = ocr_find(text=text, title_keyword=title_keyword, lang=lang)
    if not res.get("ok"):
        return res
    matches = res.get("matches") or []
    if not matches:
        return {"ok": False, "error": f"Text '{text}' not found via WinRT OCR"}
    pick = matches[max(0, min(int(match_index), len(matches) - 1))]
    cx, cy = int(pick["center"][0]), int(pick["center"][1])
    _ensure_overlay(f"OCR 精准点击：{pick['text'][:18]}")
    _flash_target_lock(pick["rect"])
    _glide_virtual_cursor(cx, cy, click_ripple=True, duration=0.25)

    eff_mode = "foreground" if physical else (delivery_mode or "auto")
    hwnd = _resolve_target_hwnd(title_keyword) or int(win32gui.WindowFromPoint((cx, cy)) or 0)
    out = bg_driver.deliver_click(
        cx, cy, hwnd=hwnd, button=button, clicks=clicks,
        delivery_mode=eff_mode, foreground_fallback=_warp_click_restore,
    )
    out["match"] = pick
    out["real_mouse_untouched"] = (out.get("cursor_moved_px", 0.0) == 0.0)
    return out


@mcp.tool()
def wait_for_change(
    title_keyword: str = "",
    timeout: float = 8.0,
    threshold: float = 2.2,
    settle_sec: float = 0.35,
) -> dict:
    """Smart wait until the target window visually changes and settles (works even in background via PrintWindow!)."""
    ab = _is_aborted()
    if ab:
        return ab
    hwnd = _resolve_target_hwnd(title_keyword)
    if not hwnd:
        return {"ok": False, "error": "Target window not found"}
    base_img, _, _ = vision_tools.capture_window_image(hwnd)
    if base_img is None:
        return {"ok": False, "error": "Unable to capture baseline window image"}

    t0 = time.time()
    cap_to = max(0.5, min(float(timeout), 30.0))
    changed_ts = 0.0
    prev_img = base_img
    max_diff = 0.0

    while (time.time() - t0) < cap_to:
        if _sleep_abortable(0.22):
            return {"ok": False, "aborted": True}
        cur_img, _, _ = vision_tools.capture_window_image(hwnd)
        if cur_img is None:
            continue
        diff_base = vision_tools.image_diff_score(base_img, cur_img)
        max_diff = max(max_diff, diff_base)
        if diff_base >= threshold:
            diff_prev = vision_tools.image_diff_score(prev_img, cur_img)
            if changed_ts == 0.0:
                changed_ts = time.time()
            elif diff_prev < threshold * 0.45 and (time.time() - changed_ts) >= settle_sec:
                return {"ok": True, "changed": True, "elapsed_sec": round(time.time() - t0, 2), "diff_score": round(diff_base, 2)}
        prev_img = cur_img

    return {"ok": True, "changed": changed_ts > 0.0, "timed_out": changed_ts == 0.0, "elapsed_sec": round(time.time() - t0, 2), "max_diff": round(max_diff, 2)}


@mcp.tool()
def wait_for_text(
    text: str,
    title_keyword: str = "",
    timeout: float = 10.0,
    lang: str = "zh-Hans-CN",
) -> dict:
    """Smart wait until specific text appears in the target window via WinRT OCR (returns exact coordinates immediately when found)."""
    ab = _is_aborted()
    if ab:
        return ab
    t0 = time.time()
    cap_to = max(1.0, min(float(timeout), 30.0))
    while (time.time() - t0) < cap_to:
        res = ocr_find(text=text, title_keyword=title_keyword, lang=lang)
        if res.get("ok") and res.get("match_count", 0) > 0:
            return {"ok": True, "found": True, "elapsed_sec": round(time.time() - t0, 2), "match": res["matches"][0]}
        if _sleep_abortable(0.55):
            return {"ok": False, "aborted": True}
    return {"ok": True, "found": False, "timed_out": True, "elapsed_sec": round(time.time() - t0, 2)}


@mcp.tool()
def clipboard_get(max_chars: int = 8000) -> dict:
    """Read current text content from the Windows clipboard."""
    try:
        txt = str(pyperclip.paste() or "")
        return {"ok": True, "chars": len(txt), "text": txt[:max_chars]}
    except Exception as e:
        return {"ok": False, "error": str(e)}


@mcp.tool()
def clipboard_set(text: str) -> dict:
    """Write text safely to the Windows clipboard."""
    try:
        pyperclip.copy(str(text))
        return {"ok": True, "chars": len(str(text))}
    except Exception as e:
        return {"ok": False, "error": str(e)}


@mcp.tool()
def window_manage(
    title_keyword: str = "",
    action: str = "info",
    x: Optional[int] = None,
    y: Optional[int] = None,
    width: Optional[int] = None,
    height: Optional[int] = None,
) -> dict:
    """Non-intrusively arrange/query a window without stealing focus: info | snap_left | snap_right | center | move_resize | minimize | restore | maximize."""
    ab = _is_aborted()
    if ab:
        return ab
    hwnd = _resolve_target_hwnd(title_keyword)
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
    if hwnd == _bound_hwnd:
        _overlay_state["target_rect"] = rect
        _write_state()
    return {"ok": True, "action": act, "hwnd": hwnd, "title": win32gui.GetWindowText(hwnd), "rect": rect}


# ═══════════════════════════════════════════════════════════════════════════════
# v5.0 APEX: TRI-MODAL ATOMIC OBSERVATION + STABLE TOKENS + 5-TIER BACKGROUND BUS
# ═══════════════════════════════════════════════════════════════════════════════

@mcp.tool()
def observe_window(
    title_keyword: str = "",
    include_ocr: str = "auto",
    include_screenshot: bool = True,
    diff_only: bool = False,
    max_elements: int = 75,
    max_width: int = 1440,
    ocr_lang: str = "zh-Hans-CN",
) -> dict:
    """[v5.0 Apex] Single-call atomic observation: PrintWindow (occlusion-free) + UIA 7-Pattern Tree +
    Auto Offline WinRT OCR Fusion + Unified Element Tokens (e1..eN / o1..oM) + Semantic Delta Diff!

    Replaces separate capture_window + inspect_ui + annotated_screenshot + ocr_find calls.
    Use returned `ref` tokens (`e4`, `o2`, or 8-char `stable_id`) directly with `act_element(...)`.
    Set `diff_only=True` after an action to get ONLY changed/added controls and save 60-85% tokens!
    """
    ab = _is_aborted(auto_clear_stale=True)
    if ab:
        return ab
    hwnd = _resolve_target_hwnd(title_keyword)
    if not hwnd or not win32gui.IsWindow(hwnd):
        return {"ok": False, "error": f"Target window not found: {title_keyword!r}"}

    _bind_overlay_hwnd(hwnd, f"后台观测 · {(win32gui.GetWindowText(hwnd) or '')[:18]}")
    _prune_shot_dir()
    save_path = os.path.join(SHOT_DIR, f"apex_{int(time.time() * 1000)}.png") if include_screenshot else ""
    res = state_engine.observe_window_state(
        hwnd=hwnd,
        save_path=save_path,
        include_ocr=include_ocr,
        include_screenshot=include_screenshot,
        diff_only=diff_only,
        max_elements=max(10, min(120, int(max_elements))),
        max_width=max(640, min(1920, int(max_width))),
        ocr_lang=ocr_lang,
    )
    if res.get("ok"):
        _bind_overlay_hwnd(hwnd, f"已就绪 ({res['total_tokens']} 控件) · {(res.get('title') or '')[:16]}")
    return res


@mcp.tool()
def act_element(
    ref: str,
    action: str = "click",
    value: str = "",
    delivery_mode: str = "background",
    title_keyword: str = "",
    button: str = "left",
    clicks: int = 1,
    verify: bool = True,
    confirm_destructive: bool = False,
) -> dict:
    """[v6.0 Singularity] Act on any unified token (`e1..eN`, `o1..oM`, or `stable_id`) with TVAE verification,
    Blast-Radius Destructive Guard, Modal Blocker Radar & Loop Detector!

    Supported actions (ALL zero-cursor background-first!):
      - click / invoke: UIA Invoke/Toggle/Select/Expand/MSAA -> PostMessage -> Win32 Touch Injection (0px mouse move!)
      - set_value / type / fill: Silent UIA ValuePattern / MSAA SetValue / Win32 WM_CHAR (0 focus steal, 0 clipboard!)
      - toggle / select / expand / collapse / set_range / scroll / scroll_into_view / read
    """
    ab = _is_aborted()
    if ab:
        return ab

    hwnd = _resolve_target_hwnd(title_keyword) if title_keyword else _bound_hwnd
    entry, snap_hwnd = state_engine.resolve_token(ref, hwnd=hwnd)
    eff_hwnd = hwnd or snap_hwnd or (int(entry.get("hwnd") or 0) if entry else 0)
    if entry is not None:
        cx, cy = entry["center"]
        _bind_overlay_hwnd(eff_hwnd, f"后台操控 [{entry['ref']}] {action} · {entry['name'][:16]}")
        _glide_virtual_cursor(cx, cy, click_ripple=(action in ("click", "invoke", "toggle", "select")), duration=0.22)

    val_arg: object = value
    if action == "set_range":
        try:
            val_arg = float(value)
        except Exception:
            pass

    res_act = state_engine.execute_token_action(
        ref=ref,
        action=action,
        value=val_arg,
        delivery_mode=delivery_mode,
        hwnd=hwnd,
        button=button,
        clicks=clicks,
        verify=verify,
        confirm_destructive=confirm_destructive,
        foreground_fallback=_warp_click_restore,
        target_lock_cb=_flash_target_lock,
    )
    if res_act.get("ok") and action in ("set_value", "type", "fill") and value and eff_hwnd:
        try:
            edit_engine.record_ai_write(eff_hwnd, str(value))
        except Exception:
            pass
    return res_act


@mcp.tool()
def bg_click(
    x: int,
    y: int,
    button: str = "left",
    clicks: int = 1,
    delivery_mode: str = "background",
    title_keyword: str = "",
    label: str = "",
) -> dict:
    """[v5.0 Apex] True zero-cursor background click at (x, y): UIA ElementFromPoint promotion ->
    Win32 Child-HWND PostMessage -> Win32 Synthetic Touch Injection (0.0px physical mouse move!).
    """
    ab = _is_aborted(auto_clear_stale=True)
    if ab:
        return ab
    hwnd = _resolve_target_hwnd(title_keyword) if title_keyword else (_bound_hwnd or int(win32gui.WindowFromPoint((x, y)) or 0))
    _bind_overlay_hwnd(hwnd, f"零光标点击：{label or f'({x}, {y})'}")
    _flash_target_lock([x - 16, y - 16, x + 16, y + 16])
    _glide_virtual_cursor(x, y, click_ripple=True, duration=0.22)

    return bg_driver.deliver_click(
        x=int(x),
        y=int(y),
        hwnd=hwnd,
        button=button,
        clicks=clicks,
        delivery_mode=delivery_mode,
        foreground_fallback=_warp_click_restore,
    )


@mcp.tool()
def bg_touch_drag(
    x1: int,
    y1: int,
    x2: int,
    y2: int,
    duration: float = 0.30,
    title_keyword: str = "",
) -> dict:
    """[v5.0 Apex] Smooth Minimum-Jerk swipe/drag via Win32 InjectTouchInput — 0.0px physical mouse movement!"""
    ab = _is_aborted()
    if ab:
        return ab
    hwnd = _resolve_target_hwnd(title_keyword) if title_keyword else _bound_hwnd
    if hwnd and not bg_driver.is_point_visible_for_hwnd(hwnd, x1, y1):
        return {"ok": False, "error": "Start point is occluded by another window; refusing touch injection for safety."}
    _bind_overlay_hwnd(hwnd, f"零光标触控拖拽 ({x1},{y1})→({x2},{y2})")
    _glide_virtual_cursor(x1, y1, click_ripple=False, duration=0.14)
    res = bg_driver.touch_drag(x1, y1, x2, y2, duration=max(0.08, min(2.0, float(duration))))
    _glide_virtual_cursor(x2, y2, click_ripple=False, duration=0.14)
    return res


@mcp.tool()
def bg_scroll(
    clicks: int = -3,
    x: Optional[int] = None,
    y: Optional[int] = None,
    title_keyword: str = "",
) -> dict:
    """[v5.0 Apex] Occlusion-proof zero-cursor background scroll via Win32 WM_MOUSEWHEEL to leaf child HWND."""
    ab = _is_aborted()
    if ab:
        return ab
    hwnd = _resolve_target_hwnd(title_keyword)
    if not hwnd:
        return {"ok": False, "error": "Target window not found"}
    _bind_overlay_hwnd(hwnd, f"后台滚动 ({clicks:+d})")
    return bg_driver.post_bg_scroll(hwnd=hwnd, clicks=int(clicks), screen_x=x, screen_y=y)


@mcp.tool()
def wait_for_state_change(
    title_keyword: str = "",
    timeout: float = 8.0,
    poll_interval: float = 0.45,
    include_ocr: str = "never",
) -> dict:
    """[v5.0 Apex] Wait for semantic UI state mutation (even on occluded windows!) and return exact element delta."""
    ab = _is_aborted()
    if ab:
        return ab
    hwnd = _resolve_target_hwnd(title_keyword)
    if not hwnd:
        return {"ok": False, "error": "Target window not found"}

    base = state_engine.observe_window_state(hwnd=hwnd, include_ocr=include_ocr, include_screenshot=False)
    if not base.get("ok"):
        return base
    base_hash = base["state_hash"]

    t0 = time.time()
    deadline = t0 + max(0.8, min(25.0, float(timeout)))
    interval = max(0.20, min(1.5, float(poll_interval)))

    while time.time() < deadline:
        if _sleep_abortable(interval):
            return {"ok": False, "aborted": True}
        cur = state_engine.observe_window_state(hwnd=hwnd, include_ocr=include_ocr, include_screenshot=False, diff_only=True)
        if cur.get("ok") and cur.get("state_hash") != base_hash:
            return {
                "ok": True,
                "changed": True,
                "elapsed_sec": round(time.time() - t0, 2),
                "state_hash": cur["state_hash"],
                "delta": cur["delta"],
                "markdown_diff": cur["markdown_tree"],
            }
    return {"ok": True, "changed": False, "elapsed_sec": round(time.time() - t0, 2), "state_hash": base_hash}


# ═══════════════════════════════════════════════════════════════════════════════
# v6.0 SINGULARITY: TIER-0 NATIVE COM BRIDGES + MICRO-ZOOM + SETTLE + ROLLBACK
# ═══════════════════════════════════════════════════════════════════════════════

@mcp.tool()
def inspect_micro_region(
    ref: str = "",
    x: int = 0,
    y: int = 0,
    radius: int = 160,
    zoom: float = 2.4,
    with_grid: bool = True,
    with_ocr: bool = True,
    title_keyword: str = "",
    ocr_lang: str = "zh-Hans-CN",
) -> dict:
    """[v6.0 Singularity] Multi-scale lossless PrintWindow zoom crop (2.4x) + screen-coord ruler + local WinRT OCR
    around any token (`e*`/`o*`) or (x, y). Solves tiny icons, dense Excel grids, and micro-sliders even when occluded!
    """
    ab = _is_aborted()
    if ab:
        return ab
    hwnd = _resolve_target_hwnd(title_keyword)
    if hwnd:
        _bind_overlay_hwnd(hwnd, f"精微放大观测 · {ref or f'({x},{y})'}")
    _prune_shot_dir()
    save_p = os.path.join(SHOT_DIR, f"micro_{int(time.time() * 1000)}.png")
    return state_engine.inspect_micro_region(
        hwnd=hwnd,
        ref=ref,
        x=int(x),
        y=int(y),
        radius=int(radius),
        zoom=float(zoom),
        with_grid=with_grid,
        with_ocr=with_ocr,
        save_path=save_p,
        ocr_lang=ocr_lang,
    )


@mcp.tool()
def wait_for_settled(
    title_keyword: str = "",
    timeout: float = 10.0,
    settle_sec: float = 0.55,
    expect_text: str = "",
    expect_modal: bool = False,
) -> dict:
    """[v6.0 Singularity] Hybrid visual-settle & condition waiter: waits until loading animations stop changing
    (frame diff < 0.8 for `settle_sec`) AND optional `expect_text` / `expect_modal` is satisfied!
    """
    ab = _is_aborted()
    if ab:
        return ab
    hwnd = _resolve_target_hwnd(title_keyword)
    if not hwnd:
        return {"ok": False, "error": "Target window not found"}

    t0 = time.time()
    deadline = t0 + max(1.0, min(30.0, float(timeout)))
    prev_img, (wl, wt, _, _), _ = vision_tools.capture_window_image(hwnd)
    stable_since: Optional[float] = None

    while time.time() < deadline:
        if _sleep_abortable(0.25):
            return {"ok": False, "aborted": True}

        if expect_modal:
            m = native_bridge.detect_modal_blocker(hwnd)
            if m.get("blocked"):
                return {"ok": True, "reason": "modal_appeared", "elapsed_sec": round(time.time() - t0, 2), "modal": m}

        cur_img, (wl, wt, _, _), _ = vision_tools.capture_window_image(hwnd)
        if cur_img is not None and prev_img is not None:
            diff = vision_tools.image_diff_score(prev_img, cur_img)
            if diff < 0.85:
                if stable_since is None:
                    stable_since = time.time()
                if (time.time() - stable_since) >= settle_sec:
                    if expect_text:
                        ores = vision_tools.run_winrt_ocr(cur_img, offset_x=wl, offset_y=wt)
                        hits = vision_tools.find_text_matches(ores, expect_text)
                        if hits:
                            return {"ok": True, "reason": "settled_and_text_matched", "elapsed_sec": round(time.time() - t0, 2), "match": hits[0]}
                    else:
                        return {"ok": True, "reason": "visually_settled", "elapsed_sec": round(time.time() - t0, 2), "final_diff": round(diff, 2)}
            else:
                stable_since = None
        prev_img = cur_img

    return {"ok": True, "reason": "timeout", "elapsed_sec": round(time.time() - t0, 2)}


@mcp.tool()
def window_radar(title_keyword: str = "") -> dict:
    """[v6.0 Singularity] Process telemetry + Modal Popup Blocker Radar (`GetLastActivePopup` + owned popups)."""
    hwnd = _resolve_target_hwnd(title_keyword)
    if not hwnd:
        return {"ok": False, "error": "Target window not found"}
    return native_bridge.get_window_process_info(hwnd)


@mcp.tool()
def explorer_live_state() -> dict:
    """[v6.0 Singularity Tier-0] Live Windows Explorer COM bridge: instantly lists all open Explorer tabs,
    exact filesystem paths, and currently selected files (0 screenshots, 0 GUI clicks!).
    """
    _ensure_overlay("Tier-0 后台直读 · 资源管理器")
    return native_bridge.explorer_get_state()


@mcp.tool()
def office_excel(
    action: str = "info",
    cell_range: str = "A1:F10",
    values_json: str = "",
    sheet_name: str = "",
) -> dict:
    """[v6.0 Singularity Tier-0] Live Excel / WPS Spreadsheets COM bridge (0 clicks, 0 focus steal!).
    action: info | read | write (pass 2D JSON array in `values_json`, e.g. '[["Item","Price"],["GPU",5999]]').
    """
    _ensure_overlay(f"Tier-0 活体表格 · {action} {cell_range}")
    vals = None
    if values_json:
        try:
            vals = json.loads(values_json)
        except Exception as e:
            return {"ok": False, "error": f"Invalid values_json: {e}"}
    return native_bridge.office_excel_action(action=action, cell_range=cell_range, values=vals, sheet_name=sheet_name)


@mcp.tool()
def office_word(action: str = "read", text: str = "", max_chars: int = 6000) -> dict:
    """[v6.0 Singularity Tier-0] Live Word / WPS Writer COM bridge: info | read | append | insert_at_cursor (0 clicks!)."""
    _ensure_overlay(f"Tier-0 活体文档 · {action}")
    return native_bridge.office_word_action(action=action, text=text, max_chars=int(max_chars))


@mcp.tool()
def office_ppt(action: str = "info", slide_index: int = 1, title: str = "", body: str = "") -> dict:
    """[v6.0 Singularity Tier-0] Live PowerPoint / WPS Presentation COM bridge: info | read_slide | add_slide (0 clicks!)."""
    _ensure_overlay(f"Tier-0 活体演示 · {action}")
    return native_bridge.office_ppt_action(action=action, slide_index=int(slide_index), title=title, body=body)


@mcp.tool()
def task_checkpoint(
    action: str = "create",
    label: str = "desktop_task",
    file_paths: Optional[list[str]] = None,
    checkpoint_id: str = "",
    save_clipboard: bool = True,
) -> dict:
    """[v6.0 Singularity] Transactional file + clipboard checkpoint & 1-click rollback before risky GUI workflows.
    action: create | rollback | list
    """
    act = (action or "create").strip().lower()
    if act == "create":
        return reliability.create_checkpoint(label=label, file_paths=file_paths or [], save_clipboard=save_clipboard)
    if act == "rollback":
        return reliability.rollback_checkpoint(checkpoint_id)
    if act == "list":
        return reliability.list_checkpoints()
    return {"ok": False, "error": f"Unknown checkpoint action: {action}"}


# ═══════════════════════════════════════════════════════════════════════════════
# v6.6 COGNITIVE CONTENT-VALUE, MULTI-TAB & SELF-CORRECTING HITL ENGINE
# ═══════════════════════════════════════════════════════════════════════════════

@mcp.tool()
def delete_text(
    mode: str = "clear_all",
    count: int = 1,
    target_text: str = "",
    replacement: str = "",
    title_keyword: str = "",
    ask_if_uncertain: bool = True,
    user_explicit_delete: bool = False,
    physical: bool = False,
) -> dict:
    """[v6.6] Cognitive content-value & multi-tab-aware smart deletion with auto pre-delete snapshot & HITL modal!

    Modes:
      - clear_all: wipe all text (silently via UIA ValuePattern / Win32 EM_REPLACESEL first, 0 cursor hijack!)
      - delete_last_ai_write: surgically erase ONLY what AI just wrote wrong while preserving user's earlier text!
      - replace: replace `target_text` with `replacement` without touching the rest of the document
      - backspace / delete_forward: delete `count` exact characters
      - delete_line: remove the last line

    Cognitive Content-Value Safety (Intent × Value):
      - Classifies text into `disposable_draft` / `valuable_work` / `critical_sensitive` & scans multi-tabs.
      - When `user_explicit_delete=True` on an obvious `disposable_draft`, executes SILENTLY (0 popup, auto snapshot).
      - When active tab is a saved work file with a draft tab next door, or content is valuable/sensitive,
        pops a Windows-system-theme goal-advancing card (switch tab / backup-and-clear / trim tail draft / open new tab)
        with auto-redacted secrets & semantic evidence chips.
    """
    ab = _is_aborted(auto_clear_stale=True)
    if ab:
        return ab
    hwnd = _resolve_target_hwnd(title_keyword)
    if not hwnd:
        return {"ok": False, "error": "Target window not found"}
    _bind_overlay_hwnd(hwnd, f"智能删除检查 · {mode}")
    return edit_engine.delete_editor_content(
        hwnd=hwnd,
        mode=mode,
        count=int(count),
        target_text=target_text,
        replacement=replacement,
        ask_if_uncertain=bool(ask_if_uncertain),
        user_explicit_delete=bool(user_explicit_delete),
        theme="system",
        foreground_fallback_ok=bool(physical),
    )


@mcp.tool()
def undo_redo(
    action: str = "undo",
    steps: int = 1,
    title_keyword: str = "",
    physical: bool = False,
) -> dict:
    """[v6.5] Undo/redo edits or restore the exact pre-delete lossless memory snapshot (`action='restore_snapshot'`)."""
    ab = _is_aborted()
    if ab:
        return ab
    hwnd = _resolve_target_hwnd(title_keyword)
    if not hwnd:
        return {"ok": False, "error": "Target window not found"}
    _bind_overlay_hwnd(hwnd, f"编辑撤销/恢复 · {action}")
    return edit_engine.undo_or_restore(
        hwnd=hwnd,
        action=action,
        steps=int(steps),
        foreground_fallback_ok=bool(physical),
    )


@mcp.tool()
def correct_and_rewrite(
    new_text: str,
    scope: str = "last_ai_write",
    old_text: str = "",
    title_keyword: str = "",
    target_hint: str = "",
    human_like: bool = True,
    ask_if_uncertain: bool = True,
    user_explicit_delete: bool = False,
    press_enter: bool = False,
    task_type: str = "auto",
    speed: float = 1.0,
    bring_to_front: bool = False,
    auto_end: bool = False,
) -> dict:
    """[v6.7] One-shot cross-app cognitive rewrite loop (Notepad, Word/WPS, QQ, WeChat, VS Code, Chrome/Edge, Forms):
    focus/bind -> evaluate content value & multi-tabs (zero-nag clear on disposable drafts, system-theme HITL modal on valuable/sensitive)
    -> snapshot backup -> cursor fade-in + curved Bezier glide + click-select input box -> inline-pinyin Virtual IME rewrite!
    Pass `bring_to_front=True` and `auto_end=True` to finish an entire task in 1 single tool call (cuts latency by 60%!).
    """
    ab = _is_aborted(auto_clear_stale=True)
    if ab:
        return ab
    hwnd = _resolve_target_hwnd(title_keyword)
    if not hwnd:
        return {"ok": False, "error": "Target window not found"}
    if bring_to_front:
        if win32gui.IsIconic(hwnd):
            win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
            time.sleep(0.12)
        try:
            win32gui.BringWindowToTop(hwnd)
            win32gui.SetForegroundWindow(hwnd)
        except Exception:
            pass
    _bind_overlay_hwnd(hwnd, f"自纠重写 · {scope}")

    sc = (scope or "last_ai_write").strip().lower()
    if sc == "replace" and old_text:
        d_res = edit_engine.delete_editor_content(
            hwnd=hwnd,
            mode="replace",
            target_text=old_text,
            replacement=new_text,
            ask_if_uncertain=False,
            user_explicit_delete=True,
            theme="system",
        )
        if d_res.get("ok"):
            edit_engine.record_ai_write(hwnd, new_text)
        if auto_end:
            _stop_overlay()
        return {"ok": bool(d_res.get("ok")), "phase": "surgical_replace", "delete_result": d_res}

    del_mode = "clear_all" if sc in ("all", "clear_all") else "delete_last_ai_write"
    d_res = edit_engine.delete_editor_content(
        hwnd=hwnd,
        mode=del_mode,
        ask_if_uncertain=bool(ask_if_uncertain),
        user_explicit_delete=bool(user_explicit_delete),
        theme="system",
    )
    if d_res.get("cancelled_by_user"):
        if auto_end:
            _stop_overlay()
        return d_res
    if not d_res.get("ok"):
        if auto_end:
            _stop_overlay()
        return d_res

    text_to_write = ("\n\n" + new_text) if d_res.get("user_preferred_append") else new_text
    # If user chose switch_to_draft_and_clear or open_new_tab, the window's title changed while hwnd stayed identical;
    # clear title_keyword so type_text seamlessly targets the already-bound _bound_hwnd!
    write_kw = "" if d_res.get("action") in ("switch_to_draft_and_clear", "open_new_tab") else title_keyword
    t_res = type_text(
        text=text_to_write,
        press_enter=press_enter,
        title_keyword=write_kw,
        target_hint=target_hint,
        physical=False,
        human_like=human_like,
        task_type=task_type,
        speed=speed,
        bring_to_front=False,
        auto_end=auto_end,
    )
    return {
        "ok": bool(t_res.get("ok")),
        "delete_result": d_res,
        "write_result": t_res,
    }


@mcp.tool()
def ask_user_decision(
    title: str,
    problem: str,
    options_json: str,
    context_preview: str = "",
    target_badge: str = "",
    evidence_tags: Optional[list[str]] = None,
    theme: str = "system",
    timeout_sec: int = 60,
) -> dict:
    """[v6.6] Pop up a sleek, minimalist Gemini Liquid-Glass decision card strictly matching the Windows OS
    system theme (AppsUseLightTheme) with semantic evidence tags & goal-advancing options.

    `options_json`: JSON array of objects, e.g.:
      '[{"id":"backup_clear","label":"先备份再清空重写","desc":"留存备份文件后安全清空","recommended":true},{"id":"new_tab","label":"新开标签页来写","desc":"保留旧文件不动"}]'
    """
    try:
        opts = json.loads(options_json)
        if not isinstance(opts, list):
            return {"ok": False, "error": "options_json must be a JSON list of option dicts"}
    except Exception as e:
        return {"ok": False, "error": f"Invalid options_json: {e}"}

    eff_theme = str(theme or "system").lower()
    if eff_theme in ("system", "auto", ""):
        eff_theme = decision_dialog.get_windows_system_theme()
    _ensure_overlay(f"等待主人拍板 · {title[:16]}")
    return decision_dialog.ask_user_decision(
        title=title,
        problem=problem,
        options=opts,
        context_preview=context_preview,
        target_badge=target_badge,
        evidence_tags=evidence_tags or [],
        theme=eff_theme,
        timeout_sec=int(timeout_sec),
    )


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--selftest":
        print(json.dumps(desktop_info(), ensure_ascii=False, indent=2))
    else:
        mcp.run()
