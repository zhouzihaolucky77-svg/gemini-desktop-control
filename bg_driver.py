#!/usr/bin/env python3
"""v5.0 Apex Background Computer-Use Driver for Windows (bg_driver.py).

Transplants and surpasses cua-driver's Windows background automation architecture:
  Tier 1: Full UIA + MSAA Direct Pattern Bus (Invoke / Toggle / Value / SelectionItem /
          ExpandCollapse / Scroll / RangeValue / ScrollItem / LegacyIAccessible)
          -> Works EVEN WHEN OCCLUDED, 0px cursor movement, 0 foreground focus steal.
  Tier 2: UIA Coordinate Promotion (ElementFromPoint + up-to-3 ancestor walk for text-in-button)
          -> Automatically upgrades raw (x, y) pixel clicks into silent Tier-1 UIA calls.
  Tier 3: Recursive Child-HWND Win32 PostMessage Router (WM_LBUTTONDOWN/UP, WM_RBUTTONDOWN/UP,
          WM_MOUSEWHEEL, UTF-16 WM_CHAR)
          -> Works EVEN WHEN OCCLUDED on classic Win32 / child controls, 0px cursor movement.
  Tier 4: Win32 Synthetic Touch Pointer Injection (InitializeTouchInjection + InjectTouchInput,
          TOUCH_FEEDBACK_NONE) with occlusion safety check (WindowFromPoint == target HWND)
          -> Independent pointer channel for modern XAML/Electron/canvas controls, 0px mouse movement!
  Tier 5: Caller-supplied fallback (e.g. 25ms _warp_click_restore) only when delivery_mode allows.
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes
import math
import time
from typing import Any, Callable, Optional

import win32api
import win32con
import win32gui

user32 = ctypes.WinDLL("user32", use_last_error=True)

# ─── Win32 Constants ──────────────────────────────────────────────────────────
GA_ROOT = 2
CWP_SKIPINVISIBLE = 0x0001
CWP_SKIPDISABLED = 0x0002

PT_TOUCH = 0x00000002
TOUCH_FEEDBACK_NONE = 0x00000003
TOUCH_FLAG_NONE = 0x00000000
TOUCH_MASK_CONTACTAREA = 0x00000001
TOUCH_MASK_ORIENTATION = 0x00000002
TOUCH_MASK_PRESSURE = 0x00000004
TOUCH_MASK_ALL = TOUCH_MASK_CONTACTAREA | TOUCH_MASK_ORIENTATION | TOUCH_MASK_PRESSURE

POINTER_FLAG_NONE = 0x00000000
POINTER_FLAG_INRANGE = 0x00000002
POINTER_FLAG_INCONTACT = 0x00000004
POINTER_FLAG_PRIMARY = 0x00002000
POINTER_FLAG_DOWN = 0x00010000
POINTER_FLAG_UPDATE = 0x00020000
POINTER_FLAG_UP = 0x00040000

WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
WM_LBUTTONDBLCLK = 0x0203
WM_RBUTTONDOWN = 0x0204
WM_RBUTTONUP = 0x0205
WM_MOUSEMOVE = 0x0200
WM_MOUSEWHEEL = 0x020A
WM_CHAR = 0x0102
WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101
MK_LBUTTON = 0x0001
MK_RBUTTON = 0x0002


# ─── Win32 x64 ABI-Verified Touch Structures (96B / 144B) ─────────────────────
class POINT(ctypes.Structure):
    _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]


class RECT(ctypes.Structure):
    _fields_ = [
        ("left", wintypes.LONG),
        ("top", wintypes.LONG),
        ("right", wintypes.LONG),
        ("bottom", wintypes.LONG),
    ]


class POINTER_INFO(ctypes.Structure):
    _fields_ = [
        ("pointerType", wintypes.DWORD),
        ("pointerId", wintypes.UINT),
        ("frameId", wintypes.UINT),
        ("pointerFlags", wintypes.UINT),
        ("sourceDevice", wintypes.HANDLE),
        ("hwndTarget", wintypes.HWND),
        ("ptPixelLocation", POINT),
        ("ptHimetricLocation", POINT),
        ("ptPixelLocationRaw", POINT),
        ("ptHimetricLocationRaw", POINT),
        ("dwTime", wintypes.DWORD),
        ("historyCount", wintypes.UINT),
        ("inputData", wintypes.INT),
        ("dwKeyStates", wintypes.DWORD),
        ("PerformanceCount", ctypes.c_uint64),
        ("ButtonChangeType", ctypes.c_int),
    ]


class POINTER_TOUCH_INFO(ctypes.Structure):
    _fields_ = [
        ("pointerInfo", POINTER_INFO),
        ("touchFlags", wintypes.UINT),
        ("touchMask", wintypes.UINT),
        ("rcContact", RECT),
        ("rcContactRaw", RECT),
        ("orientation", wintypes.UINT),
        ("pressure", wintypes.UINT),
    ]


user32.InitializeTouchInjection.argtypes = [wintypes.UINT, wintypes.DWORD]
user32.InitializeTouchInjection.restype = wintypes.BOOL
user32.InjectTouchInput.argtypes = [wintypes.UINT, ctypes.POINTER(POINTER_TOUCH_INFO)]
user32.InjectTouchInput.restype = wintypes.BOOL
user32.GetCursorPos.argtypes = [ctypes.POINTER(POINT)]
user32.GetCursorPos.restype = wintypes.BOOL
user32.WindowFromPoint.argtypes = [POINT]
user32.WindowFromPoint.restype = wintypes.HWND
user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
user32.GetAncestor.restype = wintypes.HWND
user32.ChildWindowFromPointEx.argtypes = [wintypes.HWND, POINT, wintypes.UINT]
user32.ChildWindowFromPointEx.restype = wintypes.HWND
user32.ScreenToClient.argtypes = [wintypes.HWND, ctypes.POINTER(POINT)]
user32.ScreenToClient.restype = wintypes.BOOL

_TOUCH_INITIALIZED = False


def get_cursor_pos() -> tuple[int, int]:
    pt = POINT()
    if user32.GetCursorPos(ctypes.byref(pt)):
        return (int(pt.x), int(pt.y))
    return (0, 0)


def _cursor_dist(p0: tuple[int, int], p1: tuple[int, int]) -> float:
    return round(math.hypot(p1[0] - p0[0], p1[1] - p0[1]), 2)


def get_root_hwnd(hwnd: int) -> int:
    if not hwnd:
        return 0
    try:
        r = user32.GetAncestor(wintypes.HWND(hwnd), GA_ROOT)
        return int(r or hwnd)
    except Exception:
        return int(hwnd)


def is_point_visible_for_hwnd(hwnd: int, x: int, y: int) -> bool:
    """Return True iff screen pixel (x, y) is currently exposed on `hwnd` (not occluded by another window)."""
    if not hwnd or not win32gui.IsWindow(hwnd) or win32gui.IsIconic(hwnd):
        return False
    hit = user32.WindowFromPoint(POINT(int(x), int(y)))
    if not hit:
        return False
    return get_root_hwnd(int(hit)) == get_root_hwnd(int(hwnd))


def ensure_touch_injection() -> bool:
    """Lazily initialize silent Win32 Touch Injection (TOUCH_FEEDBACK_NONE)."""
    global _TOUCH_INITIALIZED
    if _TOUCH_INITIALIZED:
        return True
    try:
        ok = bool(user32.InitializeTouchInjection(10, TOUCH_FEEDBACK_NONE))
        if ok:
            _TOUCH_INITIALIZED = True
            return True
    except Exception:
        pass
    return False


def _make_touch(x: int, y: int, flags: int, pointer_id: int = 0) -> POINTER_TOUCH_INFO:
    ti = POINTER_TOUCH_INFO()
    ti.pointerInfo.pointerType = PT_TOUCH
    ti.pointerInfo.pointerId = pointer_id
    ti.pointerInfo.pointerFlags = flags
    ti.pointerInfo.ptPixelLocation = POINT(int(x), int(y))
    ti.touchFlags = TOUCH_FLAG_NONE
    ti.touchMask = TOUCH_MASK_ALL
    ti.rcContact = RECT(int(x) - 2, int(y) - 2, int(x) + 2, int(y) + 2)
    ti.orientation = 90
    ti.pressure = 32000
    return ti


def touch_tap(x: int, y: int, clicks: int = 1, pointer_id: int = 0) -> dict[str, Any]:
    """Perform a silent zero-cursor tap via Win32 InjectTouchInput. Physical mouse cursor stays 0px moved."""
    p0 = get_cursor_pos()
    fg0 = win32gui.GetForegroundWindow()
    if not ensure_touch_injection():
        return {"ok": False, "error": "InitializeTouchInjection unavailable", "delivery_used": "none"}

    x, y = int(x), int(y)
    for i in range(max(1, int(clicks))):
        t_down = _make_touch(x, y, POINTER_FLAG_DOWN | POINTER_FLAG_INRANGE | POINTER_FLAG_INCONTACT, pointer_id)
        if not user32.InjectTouchInput(1, ctypes.byref(t_down)):
            err = ctypes.get_last_error()
            return {"ok": False, "error": f"InjectTouchInput DOWN failed (winerr={err})", "delivery_used": "win32_touch_injection"}
        time.sleep(0.022)
        t_up = _make_touch(x, y, POINTER_FLAG_UP, pointer_id)
        if not user32.InjectTouchInput(1, ctypes.byref(t_up)):
            err = ctypes.get_last_error()
            return {"ok": False, "error": f"InjectTouchInput UP failed (winerr={err})", "delivery_used": "win32_touch_injection"}
        if i + 1 < clicks:
            time.sleep(0.055)

    p1 = get_cursor_pos()
    fg1 = win32gui.GetForegroundWindow()
    return {
        "ok": True,
        "delivery_used": "win32_touch_injection",
        "physical_cursor_hijacked": False,
        "x": x,
        "y": y,
        "clicks": clicks,
        "cursor_moved_px": _cursor_dist(p0, p1),
        "focus_stolen": (fg1 != fg0),
    }


def touch_drag(x1: int, y1: int, x2: int, y2: int, duration: float = 0.30, pointer_id: int = 0) -> dict[str, Any]:
    """Perform a smooth Minimum-Jerk S-curve touch drag/swipe without moving physical mouse cursor."""
    p0 = get_cursor_pos()
    fg0 = win32gui.GetForegroundWindow()
    if not ensure_touch_injection():
        return {"ok": False, "error": "InitializeTouchInjection unavailable", "delivery_used": "none"}

    x1, y1, x2, y2 = int(x1), int(y1), int(x2), int(y2)
    steps = max(8, min(48, int(max(0.08, duration) * 60)))

    t_down = _make_touch(x1, y1, POINTER_FLAG_DOWN | POINTER_FLAG_INRANGE | POINTER_FLAG_INCONTACT, pointer_id)
    if not user32.InjectTouchInput(1, ctypes.byref(t_down)):
        return {"ok": False, "error": f"Touch drag DOWN failed (winerr={ctypes.get_last_error()})"}

    dt = max(0.008, duration / steps)
    for k in range(1, steps + 1):
        u = k / steps
        # Minimum-jerk polynomial: 10u^3 - 15u^4 + 6u^5
        s = u * u * u * (10.0 + u * (-15.0 + 6.0 * u))
        cx = int(round(x1 + (x2 - x1) * s))
        cy = int(round(y1 + (y2 - y1) * s))
        t_upd = _make_touch(cx, cy, POINTER_FLAG_UPDATE | POINTER_FLAG_INRANGE | POINTER_FLAG_INCONTACT, pointer_id)
        user32.InjectTouchInput(1, ctypes.byref(t_upd))
        time.sleep(dt)

    t_up = _make_touch(x2, y2, POINTER_FLAG_UP, pointer_id)
    user32.InjectTouchInput(1, ctypes.byref(t_up))

    p1 = get_cursor_pos()
    fg1 = win32gui.GetForegroundWindow()
    return {
        "ok": True,
        "delivery_used": "win32_touch_drag",
        "physical_cursor_hijacked": False,
        "from": [x1, y1],
        "to": [x2, y2],
        "cursor_moved_px": _cursor_dist(p0, p1),
        "focus_stolen": (fg1 != fg0),
    }


# ─── Tier 3: Recursive Child-HWND Win32 PostMessage Router ────────────────────
def resolve_child_hwnd(root_hwnd: int, screen_x: int, screen_y: int) -> tuple[int, int, int]:
    """Walk down child HWNDs at screen (x, y) and return (leaf_hwnd, client_x, client_y)."""
    cur = int(root_hwnd)
    for _ in range(12):
        pt = POINT(int(screen_x), int(screen_y))
        if not user32.ScreenToClient(wintypes.HWND(cur), ctypes.byref(pt)):
            break
        nxt = user32.ChildWindowFromPointEx(wintypes.HWND(cur), pt, CWP_SKIPINVISIBLE | CWP_SKIPDISABLED)
        if not nxt or int(nxt) == cur:
            return (cur, int(pt.x), int(pt.y))
        cur = int(nxt)
    pt = POINT(int(screen_x), int(screen_y))
    user32.ScreenToClient(wintypes.HWND(cur), ctypes.byref(pt))
    return (cur, int(pt.x), int(pt.y))


def post_bg_click(hwnd: int, screen_x: int, screen_y: int, button: str = "left", clicks: int = 1) -> dict[str, Any]:
    """Send background Win32 mouse click messages directly to leaf child HWND (0px cursor move, occlusion-proof)."""
    if not hwnd or not win32gui.IsWindow(hwnd):
        return {"ok": False, "error": "Invalid hwnd"}
    p0 = get_cursor_pos()
    fg0 = win32gui.GetForegroundWindow()

    leaf, cx, cy = resolve_child_hwnd(hwnd, screen_x, screen_y)
    lparam = win32api.MAKELONG(cx & 0xFFFF, cy & 0xFFFF)

    if button == "right":
        dn, up, mk = WM_RBUTTONDOWN, WM_RBUTTONUP, MK_RBUTTON
    else:
        dn, up, mk = WM_LBUTTONDOWN, WM_LBUTTONUP, MK_LBUTTON

    try:
        win32gui.PostMessage(leaf, WM_MOUSEMOVE, 0, lparam)
        for i in range(max(1, int(clicks))):
            msg_dn = WM_LBUTTONDBLCLK if (i == 1 and button == "left") else dn
            win32gui.PostMessage(leaf, msg_dn, mk, lparam)
            time.sleep(0.025)
            win32gui.PostMessage(leaf, up, 0, lparam)
            if i + 1 < clicks:
                time.sleep(0.04)
    except Exception as e:
        return {"ok": False, "error": str(e), "delivery_used": "win32_postmessage"}

    p1 = get_cursor_pos()
    fg1 = win32gui.GetForegroundWindow()
    return {
        "ok": True,
        "delivery_used": "win32_postmessage",
        "physical_cursor_hijacked": False,
        "target_hwnd": leaf,
        "client_pos": [cx, cy],
        "cursor_moved_px": _cursor_dist(p0, p1),
        "focus_stolen": (fg1 != fg0),
    }


def post_bg_scroll(hwnd: int, clicks: int, screen_x: Optional[int] = None, screen_y: Optional[int] = None) -> dict[str, Any]:
    """Send background WM_MOUSEWHEEL to target HWND (works even when occluded, 0px cursor move)."""
    if not hwnd or not win32gui.IsWindow(hwnd):
        return {"ok": False, "error": "Invalid hwnd"}
    p0 = get_cursor_pos()
    fg0 = win32gui.GetForegroundWindow()

    if screen_x is None or screen_y is None:
        l, t, r, b = win32gui.GetWindowRect(hwnd)
        screen_x = int((l + r) / 2)
        screen_y = int((t + b) / 2)

    leaf, _, _ = resolve_child_hwnd(hwnd, screen_x, screen_y)
    delta = int(clicks) * 120
    wparam = ((delta & 0xFFFF) << 16)
    lparam = win32api.MAKELONG(int(screen_x) & 0xFFFF, int(screen_y) & 0xFFFF)
    try:
        win32gui.PostMessage(leaf, WM_MOUSEWHEEL, wparam, lparam)
    except Exception as e:
        return {"ok": False, "error": str(e), "delivery_used": "win32_postmessage_scroll"}

    p1 = get_cursor_pos()
    fg1 = win32gui.GetForegroundWindow()
    return {
        "ok": True,
        "delivery_used": "win32_postmessage_scroll",
        "physical_cursor_hijacked": False,
        "target_hwnd": leaf,
        "clicks": clicks,
        "cursor_moved_px": _cursor_dist(p0, p1),
        "focus_stolen": (fg1 != fg0),
    }


def post_bg_text(hwnd: int, text: str, press_enter: bool = False) -> dict[str, Any]:
    """Post UTF-16 WM_CHAR sequence directly to background Win32 edit HWND (0px cursor move, 0 focus steal)."""
    if not hwnd or not win32gui.IsWindow(hwnd):
        return {"ok": False, "error": "Invalid hwnd"}
    p0 = get_cursor_pos()
    fg0 = win32gui.GetForegroundWindow()
    try:
        for ch in text:
            if ch == "\n":
                win32gui.PostMessage(hwnd, WM_CHAR, 0x0D, 0)
            else:
                raw = ch.encode("utf-16-le")
                for i in range(0, len(raw), 2):
                    code_unit = int.from_bytes(raw[i : i + 2], "little")
                    win32gui.PostMessage(hwnd, WM_CHAR, code_unit, 0)
        if press_enter:
            win32gui.PostMessage(hwnd, WM_KEYDOWN, win32con.VK_RETURN, 0)
            win32gui.PostMessage(hwnd, WM_KEYUP, win32con.VK_RETURN, 0)
    except Exception as e:
        return {"ok": False, "error": str(e), "delivery_used": "win32_postmessage_char"}

    p1 = get_cursor_pos()
    fg1 = win32gui.GetForegroundWindow()
    return {
        "ok": True,
        "delivery_used": "win32_postmessage_char",
        "physical_cursor_hijacked": False,
        "target_hwnd": hwnd,
        "chars": len(text),
        "cursor_moved_px": _cursor_dist(p0, p1),
        "focus_stolen": (fg1 != fg0),
    }


# ─── Tier 1 & Tier 2: Full UIA + MSAA Direct Pattern Bus ──────────────────────
_PATTERN_PROBES = [
    ("invoke", "InvokePattern"),
    ("value", "ValuePattern"),
    ("toggle", "TogglePattern"),
    ("select", "SelectionItemPattern"),
    ("expand", "ExpandCollapsePattern"),
    ("scroll", "ScrollPattern"),
    ("range", "RangeValuePattern"),
]

_CLASSIC_WIN32_CLASSES = {
    "Notepad", "Edit", "RichEditD2DPT", "Scintilla", "#32770",
    "Button", "Static", "ListBox", "ComboBox", "SysListView32", "SysTreeView32",
}


def inspect_control_patterns(ctrl: Any) -> tuple[list[str], dict[str, Any]]:
    """Inspect supported UIA patterns & current semantic state (value/toggle/selected/expanded/range) of a control."""
    import uiautomation as auto

    pats: list[str] = []
    state: dict[str, Any] = {}
    for short, pname in _PATTERN_PROBES:
        try:
            pid = getattr(auto.PatternId, pname, None)
            if pid is None:
                continue
            p = ctrl.GetPattern(pid)
            if p is None:
                continue
            pats.append(short)
            if short == "value":
                try:
                    v = p.Value
                    if v is not None:
                        state["value"] = str(v)[:120]
                    state["readonly"] = bool(getattr(p, "IsReadOnly", False))
                except Exception:
                    pass
            elif short == "toggle":
                try:
                    ts = int(p.ToggleState)
                    state["toggle"] = {0: "off", 1: "on", 2: "indeterminate"}.get(ts, str(ts))
                except Exception:
                    pass
            elif short == "select":
                try:
                    state["selected"] = bool(p.IsSelected)
                except Exception:
                    pass
            elif short == "expand":
                try:
                    es = int(p.ExpandCollapseState)
                    state["expanded"] = {0: "collapsed", 1: "expanded", 2: "partial", 3: "leaf"}.get(es, str(es))
                except Exception:
                    pass
            elif short == "range":
                try:
                    state["range"] = [float(p.Minimum), float(p.Value), float(p.Maximum)]
                except Exception:
                    pass
        except Exception:
            continue
    return pats, state


def uia_control_from_point(x: int, y: int, expected_hwnd: int = 0) -> Any:
    """Tier 2: UIA ElementFromPoint with smart ancestor promotion (Text inside Button -> Button)."""
    import uiautomation as auto

    try:
        ctrl = auto.ControlFromPoint(int(x), int(y))
        if ctrl is None:
            return None
        if expected_hwnd:
            root_exp = get_root_hwnd(expected_hwnd)
            nh = int(getattr(ctrl, "NativeWindowHandle", 0) or 0)
            if nh and get_root_hwnd(nh) != root_exp:
                # Walk up to confirm root membership
                cur_chk = ctrl
                matched = False
                for _ in range(12):
                    c_nh = int(getattr(cur_chk, "NativeWindowHandle", 0) or 0)
                    if c_nh and get_root_hwnd(c_nh) == root_exp:
                        matched = True
                        break
                    cur_chk = cur_chk.GetParentControl()
                    if cur_chk is None:
                        break
                if not matched:
                    return None

        # Promote non-actionable inner text/image up to nearest interactive ancestor (max 3 hops)
        cur = ctrl
        for _ in range(4):
            if cur is None:
                break
            pats, _ = inspect_control_patterns(cur)
            if pats:
                return cur
            ctype = getattr(cur, "ControlTypeName", "")
            if ctype in ("WindowControl", "PaneControl", "GroupControl"):
                break
            cur = cur.GetParentControl()
        return ctrl
    except Exception:
        return None


def uia_act_control(ctrl: Any, action: str = "click", value: Any = None) -> dict[str, Any]:
    """Tier 1: Execute semantic action directly through Windows UIA / MSAA Pattern Bus (0px cursor, 0 focus steal)."""
    import uiautomation as auto

    if ctrl is None:
        return {"ok": False, "error": "Null UIA control"}

    p0 = get_cursor_pos()
    fg0 = win32gui.GetForegroundWindow()
    act = (action or "click").strip().lower()

    def _ok(method: str, extra: Optional[dict[str, Any]] = None) -> dict[str, Any]:
        p1 = get_cursor_pos()
        fg1 = win32gui.GetForegroundWindow()
        res: dict[str, Any] = {
            "ok": True,
            "delivery_used": method,
            "physical_cursor_hijacked": False,
            "control_type": getattr(ctrl, "ControlTypeName", ""),
            "name": (getattr(ctrl, "Name", "") or "")[:80],
            "cursor_moved_px": _cursor_dist(p0, p1),
            "focus_stolen": (fg1 != fg0),
        }
        if extra:
            res.update(extra)
        return res

    # Always scroll virtualized item into view first if supported
    if act in ("click", "invoke", "select", "toggle", "scroll_into_view"):
        try:
            sip = ctrl.GetPattern(auto.PatternId.ScrollItemPattern)
            if sip is not None:
                sip.ScrollIntoView()
                if act == "scroll_into_view":
                    return _ok("uia_scroll_into_view")
        except Exception:
            pass

    if act in ("click", "invoke"):
        # 1. InvokePattern
        try:
            p = ctrl.GetPattern(auto.PatternId.InvokePattern)
            if p is not None:
                p.Invoke()
                return _ok("uia_invoke")
        except Exception:
            pass
        # 2. TogglePattern
        try:
            p = ctrl.GetPattern(auto.PatternId.TogglePattern)
            if p is not None:
                p.Toggle()
                ts = int(p.ToggleState)
                return _ok("uia_toggle", {"toggle_state": {0: "off", 1: "on", 2: "indeterminate"}.get(ts, str(ts))})
        except Exception:
            pass
        # 3. SelectionItemPattern
        try:
            p = ctrl.GetPattern(auto.PatternId.SelectionItemPattern)
            if p is not None:
                p.Select()
                return _ok("uia_select")
        except Exception:
            pass
        # 4. ExpandCollapsePattern
        try:
            p = ctrl.GetPattern(auto.PatternId.ExpandCollapsePattern)
            if p is not None:
                st = int(p.ExpandCollapseState)
                if st == 0:
                    p.Expand()
                    return _ok("uia_expand")
                p.Collapse()
                return _ok("uia_collapse")
        except Exception:
            pass
        # 5. LegacyIAccessiblePattern (MSAA DoDefaultAction!)
        try:
            p = ctrl.GetPattern(auto.PatternId.LegacyIAccessiblePattern)
            if p is not None and (getattr(p, "DefaultAction", "") or "").strip():
                p.DoDefaultAction()
                return _ok("msaa_default_action", {"default_action": str(p.DefaultAction)})
        except Exception:
            pass
        return {"ok": False, "error": "Control exposes no clickable UIA/MSAA pattern"}

    if act == "toggle":
        try:
            p = ctrl.GetPattern(auto.PatternId.TogglePattern)
            if p is not None:
                p.Toggle()
                ts = int(p.ToggleState)
                return _ok("uia_toggle", {"toggle_state": {0: "off", 1: "on", 2: "indeterminate"}.get(ts, str(ts))})
        except Exception as e:
            return {"ok": False, "error": str(e)}
        return {"ok": False, "error": "TogglePattern not supported"}

    if act == "select":
        try:
            p = ctrl.GetPattern(auto.PatternId.SelectionItemPattern)
            if p is not None:
                p.Select()
                return _ok("uia_select")
        except Exception as e:
            return {"ok": False, "error": str(e)}
        return {"ok": False, "error": "SelectionItemPattern not supported"}

    if act in ("expand", "collapse"):
        try:
            p = ctrl.GetPattern(auto.PatternId.ExpandCollapsePattern)
            if p is not None:
                if act == "expand":
                    p.Expand()
                else:
                    p.Collapse()
                return _ok(f"uia_{act}")
        except Exception as e:
            return {"ok": False, "error": str(e)}
        return {"ok": False, "error": "ExpandCollapsePattern not supported"}

    if act in ("set_value", "type", "fill"):
        txt = "" if value is None else str(value)
        try:
            p = ctrl.GetPattern(auto.PatternId.ValuePattern)
            if p is not None and not bool(getattr(p, "IsReadOnly", False)):
                p.SetValue(txt)
                return _ok("uia_value_set", {"value_len": len(txt)})
        except Exception:
            pass
        try:
            p = ctrl.GetPattern(auto.PatternId.LegacyIAccessiblePattern)
            if p is not None:
                p.SetValue(txt)
                return _ok("msaa_value_set", {"value_len": len(txt)})
        except Exception:
            pass
        return {"ok": False, "error": "ValuePattern/MSAA SetValue not supported or read-only"}

    if act == "set_range":
        try:
            p = ctrl.GetPattern(auto.PatternId.RangeValuePattern)
            if p is not None and not bool(getattr(p, "IsReadOnly", False)):
                v = float(value)
                v = max(float(p.Minimum), min(float(p.Maximum), v))
                p.SetValue(v)
                return _ok("uia_range_set", {"value": v, "min": float(p.Minimum), "max": float(p.Maximum)})
        except Exception as e:
            return {"ok": False, "error": str(e)}
        return {"ok": False, "error": "RangeValuePattern not supported"}

    if act == "scroll":
        # value can be "up" | "down" | "page_up" | "page_down" | float(0..100 percent)
        try:
            p = ctrl.GetPattern(auto.PatternId.ScrollPattern)
            if p is not None:
                if isinstance(value, (int, float)):
                    pct = max(0.0, min(100.0, float(value)))
                    p.SetScrollPercent(-1.0, pct)
                    return _ok("uia_scroll_percent", {"vertical_percent": pct})
                sval = str(value or "down").lower()
                # ScrollAmount: LargeDecrement=0, SmallDecrement=1, NoAmount=2, LargeIncrement=3, SmallIncrement=4
                mapping = {"page_up": 0, "up": 1, "page_down": 3, "down": 4}
                amt = mapping.get(sval, 4)
                p.Scroll(2, amt)
                return _ok("uia_scroll", {"direction": sval})
        except Exception as e:
            return {"ok": False, "error": str(e)}
        return {"ok": False, "error": "ScrollPattern not supported"}

    if act == "read":
        pats, st = inspect_control_patterns(ctrl)
        return _ok("uia_read", {"patterns": pats, "state": st})

    return {"ok": False, "error": f"Unknown action: {action}"}


# ─── Unified 5-Tier Adaptive Background Delivery Ladder ───────────────────────
def deliver_click(
    x: int,
    y: int,
    hwnd: int = 0,
    button: str = "left",
    clicks: int = 1,
    delivery_mode: str = "background",
    ctrl: Any = None,
    foreground_fallback: Optional[Callable[[int, int, str, int], None]] = None,
) -> dict[str, Any]:
    """Execute a click through the 5-Tier Adaptive Delivery Ladder.

    delivery_mode:
      - "background": Strict zero-cursor-hijack (Tier 1 UIA -> Tier 2 ElementFromPoint ->
                      Tier 3 Win32 PostMessage [classic Win32] -> Tier 4 TouchInjection [if unoccluded]).
                      Never warps physical mouse cursor!
      - "auto":       Tries Tier 1..4 first; falls back to Tier 5 (25ms warp) only if all background tiers fail.
      - "foreground": Goes directly to Tier 5 physical foreground click.
    """
    mode = (delivery_mode or "background").strip().lower()
    x, y = int(x), int(y)
    attempts: list[str] = []

    if mode == "foreground" and foreground_fallback is not None:
        p0 = get_cursor_pos()
        fg0 = win32gui.GetForegroundWindow()
        foreground_fallback(x, y, button, clicks)
        return {
            "ok": True,
            "delivery_used": "foreground_physical",
            "x": x,
            "y": y,
            "cursor_moved_px": _cursor_dist(p0, get_cursor_pos()),
            "focus_stolen": (win32gui.GetForegroundWindow() != fg0),
        }

    # Tier 1: Explicit UIA control already resolved (left single click)
    if button == "left" and clicks == 1 and ctrl is not None:
        r1 = uia_act_control(ctrl, "click")
        if r1.get("ok"):
            r1["x"], r1["y"] = x, y
            return r1
        attempts.append(f"tier1_uia:{r1.get('error', 'no_pattern')}")

    # Tier 2: Coordinate Promotion via UIA ElementFromPoint (when visible)
    if button == "left" and clicks == 1 and (not hwnd or is_point_visible_for_hwnd(hwnd, x, y)):
        pt_ctrl = uia_control_from_point(x, y, expected_hwnd=hwnd)
        if pt_ctrl is not None:
            r2 = uia_act_control(pt_ctrl, "click")
            if r2.get("ok"):
                r2["delivery_used"] = "promoted_" + r2["delivery_used"]
                r2["x"], r2["y"] = x, y
                return r2
            attempts.append(f"tier2_efp:{r2.get('error', 'no_pattern')}")

    # Determine if target HWND is a classic Win32 window (where PostMessage works reliably even occluded)
    cls_name = ""
    if hwnd and win32gui.IsWindow(hwnd):
        try:
            leaf, _, _ = resolve_child_hwnd(hwnd, x, y)
            cls_name = win32gui.GetClassName(leaf) or win32gui.GetClassName(hwnd) or ""
        except Exception:
            cls_name = ""
    is_classic_win32 = cls_name in _CLASSIC_WIN32_CLASSES or cls_name.startswith("Sys")

    # Tier 3: Classic Win32 PostMessage (works EVEN WHEN OCCLUDED, 0px cursor move)
    if hwnd and is_classic_win32:
        r3 = post_bg_click(hwnd, x, y, button=button, clicks=clicks)
        if r3.get("ok"):
            r3["x"], r3["y"] = x, y
            r3["attempts"] = attempts
            return r3
        attempts.append(f"tier3_postmsg:{r3.get('error', 'failed')}")

    # Tier 4: Win32 Synthetic Touch Injection (independent pointer channel, 0px physical mouse movement!)
    # SAFETY GUARD: Only inject touch if screen (x, y) actually belongs to `hwnd` (never tap an occluding window!)
    visible_ok = (not hwnd) or is_point_visible_for_hwnd(hwnd, x, y)
    if button == "left" and visible_ok:
        r4 = touch_tap(x, y, clicks=clicks)
        if r4.get("ok"):
            r4["attempts"] = attempts
            return r4
        attempts.append(f"tier4_touch:{r4.get('error', 'failed')}")
    elif hwnd and not visible_ok:
        attempts.append("tier4_touch:skipped_occluded")

    # Tier 3b: Occluded non-classic window PostMessage best-effort in strict background mode
    if hwnd and not is_classic_win32 and mode == "background":
        r3b = post_bg_click(hwnd, x, y, button=button, clicks=clicks)
        if r3b.get("ok"):
            r3b["x"], r3b["y"] = x, y
            r3b["note"] = "Window occluded & no UIA InvokePattern; delivered best-effort Win32 PostMessage."
            r3b["attempts"] = attempts
            return r3b

    # Tier 5: 25ms warp fallback (only in "auto" mode when background channels cannot reach)
    if mode == "auto" and foreground_fallback is not None:
        p0 = get_cursor_pos()
        fg0 = win32gui.GetForegroundWindow()
        foreground_fallback(x, y, button, clicks)
        return {
            "ok": True,
            "delivery_used": "tier5_warp_fallback",
            "x": x,
            "y": y,
            "attempts": attempts,
            "cursor_moved_px": _cursor_dist(p0, get_cursor_pos()),
            "focus_stolen": (win32gui.GetForegroundWindow() != fg0),
        }

    return {
        "ok": False,
        "error": "Strict background delivery could not reach target (window occluded or right-click requires foreground).",
        "attempts": attempts,
        "delivery_used": "none",
    }
