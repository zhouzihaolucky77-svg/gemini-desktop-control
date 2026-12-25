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

import typing_engine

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
    "quit": False,
}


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


def _get_caret_screen_pos(hwnd: int, fallback_rect: tuple[int, int, int, int]) -> Optional[list[int]]:
    """Try to query the real blinking text caret position in screen coordinates via GetGUIThreadInfo."""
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
            fl, ft, fr, fb = fallback_rect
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


def _is_aborted() -> Optional[dict]:
    if os.path.exists(ABORT_FILE):
        try:
            with open(ABORT_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            return {"ok": False, "aborted": True, "reason": data.get("reason", "User pressed ESC")}
        except Exception:
            return {"ok": False, "aborted": True, "reason": "User pressed ESC"}
    return None


def _ensure_overlay(status: str = "Gemini 正在后台协助操作"):
    global _overlay_proc, _overlay_port
    _overlay_state["active"] = True
    _overlay_state["quit"] = False
    _overlay_state["status"] = status
    if _bound_hwnd and win32gui.IsWindow(_bound_hwnd):
        _overlay_state["target_hwnd"] = _bound_hwnd

    if _overlay_proc is None or _overlay_proc.poll() is not None:
        _overlay_port = 0
        try:
            if os.path.exists(PORT_FILE):
                os.remove(PORT_FILE)
        except Exception:
            pass
        _write_state(force_file=True)
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        _overlay_proc = subprocess.Popen(
            [sys.executable, OVERLAY_SCRIPT, STATE_FILE, ABORT_FILE],
            creationflags=creationflags,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        # Wait briefly for overlay UDP port to come online (~150-300ms)
        deadline = time.time() + 1.2
        while time.time() < deadline:
            if _refresh_overlay_port() > 0:
                break
            time.sleep(0.025)
        _write_state(force_file=True)
    else:
        _write_state()


def _stop_overlay():
    global _overlay_proc, _overlay_port
    _overlay_state["active"] = False
    _overlay_state["ime"] = None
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


def _glide_virtual_cursor(x: int, y: int, click_ripple: bool = False, duration: float = 0.0, dwell: float = 0.14):
    """Send exact target (x, y) over UDP so overlay.py glides along a 60FPS curved minimum-jerk Bezier path!

    When duration <= 0, automatically computes a graceful Fitts's-Law duration from travel distance (0.36s..0.82s).
    """
    cur = _overlay_state.get("cursor")
    if duration <= 0.0:
        if cur and len(cur) == 2:
            dist = ((float(x) - float(cur[0])) ** 2 + (float(y) - float(cur[1])) ** 2) ** 0.5
            import math as _m
            eff_dur = max(0.36, min(0.82, 0.32 + 0.17 * _m.log2(1.0 + dist / 110.0)))
        else:
            eff_dur = 0.20
    else:
        eff_dur = max(0.24, min(float(duration), 1.4))

    _overlay_state["cursor_visible"] = True
    _overlay_state["cursor"] = [int(x), int(y)]
    _overlay_state["cursor_duration"] = round(eff_dur, 3)
    _write_state()
    time.sleep(eff_dur + max(0.0, float(dwell)))
    if click_ripple:
        _overlay_state["click_pos"] = [int(x), int(y)]
        _overlay_state["click_ts"] = time.time()
        _write_state()
        time.sleep(0.18)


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
    _ensure_overlay(status)
    return {"ok": True, "overlay": "started", "status": status}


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
    return {
        "screen_width": w,
        "screen_height": h,
        "user_mouse": [mx, my],
        "foreground_window": _get_foreground_title(),
        "bound_hwnd": _bound_hwnd,
        "bound_title": win32gui.GetWindowText(_bound_hwnd) if (_bound_hwnd and win32gui.IsWindow(_bound_hwnd)) else "",
        "aborted": bool(_is_aborted()),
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
    ab = _is_aborted()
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
) -> dict:
    """Capture the primary monitor screenshot. Read with read_file to observe screen state."""
    if not save_path:
        save_path = os.path.join(SHOT_DIR, f"screen_{int(time.time() * 1000)}.png")
    os.makedirs(os.path.dirname(os.path.abspath(save_path)), exist_ok=True)

    with mss.MSS() as sct:
        raw = sct.grab(sct.monitors[1])
        img = Image.frombytes("RGB", raw.size, raw.rgb)

    orig_w, orig_h = img.size
    if grid and grid_step >= 50:
        overlay = img.convert("RGBA")
        draw = ImageDraw.Draw(overlay)
        for x in range(grid_step, orig_w, grid_step):
            draw.line([(x, 0), (x, orig_h)], fill=(120, 160, 255, 85), width=1)
            draw.rectangle([x + 2, 2, x + 46, 18], fill=(14, 16, 30, 175))
            draw.text((x + 4, 4), str(x), fill=(180, 215, 255, 255))
        for y in range(grid_step, orig_h, grid_step):
            draw.line([(0, y), (orig_w, y)], fill=(120, 160, 255, 85), width=1)
            draw.rectangle([2, y + 2, 46, y + 18], fill=(14, 16, 30, 175))
            draw.text((4, y + 4), str(y), fill=(180, 215, 255, 255))
        img = overlay.convert("RGB")

    if max_width > 0 and orig_w > max_width:
        img = img.resize((max_width, int(orig_h * max_width / orig_w)), Image.LANCZOS)

    img.save(save_path, optimize=True)
    return {
        "ok": True,
        "path": os.path.abspath(save_path),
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


@mcp.tool()
def ui_invoke(name_keyword: str, title_keyword: str = "") -> dict:
    """Click/invoke a UI control IN THE BACKGROUND via UI Automation InvokePattern — NEVER moves your real mouse or steals focus!"""
    import uiautomation as auto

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

    kw = name_keyword.lower()
    found = None
    deadline = time.time() + 2.8  # Prevent hang on giant Electron/Chrome/WPS trees

    def find_ctrl(ctrl, depth: int):
        nonlocal found
        if found is not None or depth > 7 or time.time() > deadline:
            return
        try:
            nm = (ctrl.Name or "").strip()
            if nm and kw in nm.lower():
                rect = ctrl.BoundingRectangle
                if rect.width() > 2 and rect.height() > 2:
                    found = ctrl
                    return
            for ch in ctrl.GetChildren():
                find_ctrl(ch, depth + 1)
                if found is not None:
                    return
        except Exception:
            return

    find_ctrl(target, 0)
    if found is None:
        return {"ok": False, "error": f"Control matching '{name_keyword}' not found"}

    rect = found.BoundingRectangle
    cx, cy = int((rect.left + rect.right) / 2), int((rect.top + rect.bottom) / 2)
    _ensure_overlay(f"后台点击：{found.Name[:24]}")
    _glide_virtual_cursor(cx, cy, click_ripple=True, duration=0.28)

    # Try silent UIA InvokePattern / SelectionItemPattern / TogglePattern first (zero mouse hijack!)
    invoked_by = None
    for pat_name, method in [
        ("GetInvokePattern", "Invoke"),
        ("GetSelectionItemPattern", "Select"),
        ("GetTogglePattern", "Toggle"),
        ("GetLegacyIAccessiblePattern", "DoDefaultAction"),
    ]:
        try:
            pat = getattr(found, pat_name)()
            if pat is not None:
                getattr(pat, method)()
                invoked_by = pat_name
                break
        except Exception:
            continue

    if not invoked_by:
        # Fallback: Win32 PostMessage click directly to child/target HWND (still zero mouse hijack!)
        hwnd = found.NativeWindowHandle or _bound_hwnd
        if hwnd:
            pt = win32gui.ScreenToClient(hwnd, (cx, cy))
            lp = win32api.MAKELONG(pt[0], pt[1])
            win32gui.PostMessage(hwnd, win32con.WM_LBUTTONDOWN, win32con.MK_LBUTTON, lp)
            time.sleep(0.03)
            win32gui.PostMessage(hwnd, win32con.WM_LBUTTONUP, 0, lp)
            invoked_by = "PostMessage"

    return {
        "ok": bool(invoked_by),
        "method": invoked_by,
        "name": found.Name,
        "pos": [cx, cy],
        "real_mouse_untouched": True,
    }


@mcp.tool()
def mouse_click(x: int, y: int, button: str = "left", clicks: int = 1, label: str = "", physical: bool = False) -> dict:
    """Click at (x, y) with Gemini virtual cursor & ripple.

    By default physical=False: sends background Win32 PostMessage directly to the window at (x, y)
    WITHOUT moving your real mouse or stealing focus! Set physical=True only for custom-drawn apps.
    """
    ab = _is_aborted()
    if ab:
        return ab

    _ensure_overlay(f"点击：{label or f'({x}, {y})'}")
    _glide_virtual_cursor(x, y, click_ripple=True, duration=0.28)

    if not physical:
        hwnd = win32gui.WindowFromPoint((x, y))
        if not hwnd and _bound_hwnd:
            hwnd = _bound_hwnd
        if hwnd:
            pt = win32gui.ScreenToClient(hwnd, (x, y))
            lp = win32api.MAKELONG(pt[0], pt[1])
            down_msg = win32con.WM_LBUTTONDOWN if button == "left" else win32con.WM_RBUTTONDOWN
            up_msg = win32con.WM_LBUTTONUP if button == "left" else win32con.WM_RBUTTONUP
            wparam = win32con.MK_LBUTTON if button == "left" else win32con.MK_RBUTTON
            for _ in range(max(1, clicks)):
                win32gui.PostMessage(hwnd, down_msg, wparam, lp)
                time.sleep(0.03)
                win32gui.PostMessage(hwnd, up_msg, 0, lp)
                time.sleep(0.05)
            return {"ok": True, "mode": "background_postmessage", "hwnd": hwnd, "x": x, "y": y, "real_mouse_untouched": True}

    pyautogui.moveTo(x, y, duration=0.12)
    pyautogui.click(x=x, y=y, clicks=clicks, button=button)
    return {"ok": True, "mode": "physical", "x": x, "y": y, "button": button, "clicks": clicks}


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
def mouse_drag(x1: int, y1: int, x2: int, y2: int, duration: float = 0.35, button: str = "left") -> dict:
    """Physical drag from (x1, y1) to (x2, y2) with Gemini virtual cursor animation."""
    ab = _is_aborted()
    if ab:
        return ab
    _ensure_overlay(f"拖拽 ({x1},{y1}) → ({x2},{y2})")
    _glide_virtual_cursor(x1, y1, duration=0.2)
    pyautogui.moveTo(x1, y1, duration=0.05)
    pyautogui.dragTo(x2, y2, duration=max(0.1, min(duration, 3.0)), button=button)
    _glide_virtual_cursor(x2, y2, duration=0.1)
    return {"ok": True, "from": [x1, y1], "to": [x2, y2]}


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
    physical: bool = False,
    human_like: bool = True,
    task_type: str = "auto",
    speed: float = 1.0,
) -> dict:
    """Type Unicode/Chinese/English text with a realistic Gemini Virtual IME & adaptive human typing cadence.

    - Shows a frosted Gemini Liquid-Glass Virtual IME Candidate Bar (live pinyin -> candidates -> Space commit)
      without ever touching the user's real OS IME state or stealing focus.
    - Typing speed is automatically balanced ('not too fast, not too slow') based on both task nature
      (auto / chat / document / search / form / code / fast) and total word count.
    - Press ESC anytime to abort immediately.
    """
    import uiautomation as auto

    ab = _is_aborted()
    if ab:
        return ab

    hwnd = _bound_hwnd
    if title_keyword:
        m = _find_window(title_keyword)
        if m:
            hwnd = m["hwnd"]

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

    # Resolve target edit_hwnd and delivery channel
    edit_hwnd = 0
    uia_vp = None
    uia_base_val = ""
    delivery_mode = "physical_ime"
    target_rect = (320, 220, 1280, 760)

    if not physical and hwnd and win32gui.IsWindow(hwnd):
        def find_edit_cb(ch, _):
            nonlocal edit_hwnd
            cls = (win32gui.GetClassName(ch) or "").lower()
            if any(k in cls for k in ["richedit", "edit", "scintilla"]):
                if win32gui.IsWindowVisible(ch):
                    edit_hwnd = ch
        try:
            win32gui.EnumChildWindows(hwnd, find_edit_cb, None)
        except Exception:
            pass

        target_for_rect = edit_hwnd or hwnd
        try:
            target_rect = win32gui.GetWindowRect(target_for_rect)
        except Exception:
            pass

        if edit_hwnd:
            delivery_mode = "background_wm_char"
        else:
            try:
                root = auto.ControlFromHandle(hwnd)
                for ctrl in [root.EditControl(searchDepth=6), root.DocumentControl(searchDepth=6)]:
                    if ctrl.Exists(0.3):
                        vp = ctrl.GetValuePattern()
                        if vp and not getattr(vp, "IsReadOnly", False):
                            uia_vp = vp
                            try:
                                uia_base_val = vp.Value or ""
                            except Exception:
                                uia_base_val = ""
                            delivery_mode = "uia_value_pattern"
                            break
            except Exception:
                pass
    elif hwnd and win32gui.IsWindow(hwnd):
        try:
            target_rect = win32gui.GetWindowRect(hwnd)
        except Exception:
            pass

    # Auto-match Light/Dark frosted glass to the target window's actual background
    _overlay_state["theme"] = _detect_window_theme(target_rect, hwnd=hwnd, win_title=win_title)

    # Glide Gemini virtual cursor smoothly along a curved arc to the entry point with a brief landing dwell,
    # then softly fade it out as typing starts so it never clutters the letters
    fl, ft, fr, fb = target_rect
    anchor_x = int(fl + min(140, max(28, (fr - fl) * 0.16)))
    anchor_y = int(ft + min(120, max(44, (fb - ft) * 0.22)))
    live_caret = _get_caret_screen_pos(edit_hwnd or hwnd, target_rect)
    init_pos = live_caret or [anchor_x, anchor_y]
    _glide_virtual_cursor(init_pos[0], init_pos[1], click_ripple=True, duration=0.0, dwell=0.22)

    # Safety guard: if we fell back to physical keyboard/paste (e.g. WeChat/QQ/WPS/Electron),
    # NEVER accidentally paste into the wrong foreground window when the target window is behind!
    if delivery_mode == "physical_ime" and hwnd and win32gui.IsWindow(hwnd) and not _is_bound_foreground(hwnd):
        if not physical:
            return {
                "ok": False,
                "error": "Target app (e.g. WeChat/QQ/WPS/Electron) does not support background WM_CHAR/UIA typing and is not currently in foreground. Pass physical=True (or ask user to focus it) to avoid typing into the wrong window.",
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

    def current_ime_pos(settle: bool = False) -> list[int]:
        nonlocal last_real_caret, had_live_caret_recently
        if settle:
            time.sleep(0.022)
        real_pos = _get_caret_screen_pos(edit_hwnd or hwnd, target_rect)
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

    def emit_chunk(chunk: str):
        nonlocal uia_acc, syn_col, syn_row, last_real_caret
        if not chunk:
            return
        if delivery_mode == "background_wm_char":
            for ch in chunk:
                if ch == "\n":
                    win32gui.PostMessage(edit_hwnd, win32con.WM_KEYDOWN, win32con.VK_RETURN, 0)
                    time.sleep(0.01)
                    win32gui.PostMessage(edit_hwnd, win32con.WM_KEYUP, win32con.VK_RETURN, 0)
                else:
                    _post_wm_char(edit_hwnd, ch)
                time.sleep(0.004)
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

            pos = current_ime_pos()

            if kind == "zh":
                en_preview_buf = ""
                syls = typing_engine.phrase_syllables(val)
                total_py = max(1, sum(len(s) for s in syls))
                step = profile.py_step

                # Type pinyin letters smoothly with subtle human syllable-boundary micro-cadence
                syl_bounds = set()
                acc = 0
                for s in syls[:-1]:
                    acc += len(s)
                    syl_bounds.add(acc)

                typed_k = 0
                while typed_k < total_py:
                    typed_k = min(total_py, typed_k + step)
                    disp_py, cands = typing_engine.build_candidates(val, syls, typed_k)
                    prog = (done_chars + len(val) * (typed_k / total_py) * 0.85) / total_chars
                    _set_ime("zh", disp_py, cands, pos, profile.badge, prog, selected=0, committed=False)
                    dt_k = typing_engine.jitter(profile.key_dt)
                    if typed_k in syl_bounds:
                        dt_k += random.uniform(0.012, 0.026)
                    if _sleep_abortable(dt_k):
                        return {"ok": False, "aborted": True, "reason": "User pressed ESC", "typed_chars": done_chars}

                # Brief human glance at candidate bar before pressing Space
                if _sleep_abortable(typing_engine.jitter(profile.commit_pause, 0.22)):
                    return {"ok": False, "aborted": True, "reason": "User pressed ESC", "typed_chars": done_chars}

                # Commit highlight stays stationary under the word being committed (never slides with old pinyin!),
                # then delivers the phrase cleanly; next word smoothly glides IME to the new caret!
                disp_py, cands = typing_engine.build_candidates(val, syls, total_py)
                done_chars += len(val)
                _set_ime("zh", disp_py, cands, pos, profile.badge, done_chars / total_chars, selected=0, committed=True)
                emit_chunk(val)

                if _sleep_abortable(typing_engine.jitter(profile.post_commit_pause, 0.20)):
                    return {"ok": False, "aborted": True, "reason": "User pressed ESC", "typed_chars": done_chars}
                # Pre-fetch updated caret silently so next token starts from the exact new position
                current_ime_pos(settle=True)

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
        # Let Virtual IME fade out gently (~150ms) without abruptly flashing the mouse cursor back in
        _clear_ime()
        if delivery_mode == "physical_ime" and old_clip is not None:
            try:
                time.sleep(0.05)
                pyperclip.copy(old_clip)
            except Exception:
                pass

    elapsed = round(max(0.01, time.time() - t_start), 2)
    return {
        "ok": True,
        "mode": delivery_mode,
        "human_like": True,
        "task_type": resolved_task,
        "task_badge": profile.badge,
        "length": len(text),
        "elapsed_sec": elapsed,
        "effective_cps": round(len(text) / elapsed, 2),
        "real_mouse_untouched": delivery_mode != "physical_ime",
        "focus_untouched": delivery_mode != "physical_ime",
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


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--selftest":
        print(json.dumps(desktop_info(), ensure_ascii=False, indent=2))
    else:
        mcp.run()
