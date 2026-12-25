#!/usr/bin/env python3
"""Pro Input & Visual Analysis Engine for gemini-desktop-control (Games / 3D Modeling / Color Grading).

Zero extra dependencies — pure Win32 SendInput (hardware scan codes + relative mouse deltas) + PIL/NumPy:
1. Hardware Scan-Code Key Hold (DirectInput / 3D Games / Blender / Lightroom modifiers)
2. Smooth Minimum-Jerk Relative Mouse Delta (3D camera rotation / FPS look / 3D fly-mode)
3. Modifier-Aware Viewport & Precision Slider Drag (Blender Orbit/Pan/Zoom, Lightroom/PS fine sliders)
4. Pixel Eyedropper & Region Histogram Analyzer (RGB/HEX/HSL, Luma, Warm/Cool tint, Clipping %)
"""
from __future__ import annotations

import colorsys
import ctypes
from ctypes import wintypes
import math
import time
from typing import Callable, Optional

import mss
import numpy as np
from PIL import Image, ImageDraw

user32 = ctypes.windll.user32
winmm = getattr(ctypes.windll, "winmm", None)


class _HighResTimer:
    """Enable Windows 1ms timer resolution (eliminates default 15.6ms sleep quantization jitter)."""

    def __enter__(self):
        if winmm is not None:
            try:
                winmm.timeBeginPeriod(1)
            except Exception:
                pass
        return self

    def __exit__(self, *_exc):
        if winmm is not None:
            try:
                winmm.timeEndPeriod(1)
            except Exception:
                pass


def _wait_until(target_t: float):
    """Deadline-locked hybrid sleep + sub-ms spin-wait (<0.05ms timing jitter at 120-140Hz)."""
    rem = target_t - time.perf_counter()
    if rem > 0.0022:
        time.sleep(rem - 0.0016)
    while time.perf_counter() < target_t:
        pass


def _detect_input_hz(max_hz: int = 140) -> int:
    """Use 120-140Hz high-frequency motion pacing matched to display refresh."""
    try:
        import win32api
        import win32con
        dev = win32api.EnumDisplaySettings(None, win32con.ENUM_CURRENT_SETTINGS)
        hz = int(getattr(dev, "DisplayFrequency", 60) or 60)
        if hz >= 100:
            return min(max_hz, hz)
    except Exception:
        pass
    return 120

INPUT_MOUSE = 0
INPUT_KEYBOARD = 1

KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_SCANCODE = 0x0008

MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
MOUSEEVENTF_WHEEL = 0x0800

ULONG_PTR = ctypes.c_uint64 if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_uint32


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", wintypes.DWORD),
        ("wParamL", wintypes.WORD),
        ("wParamH", wintypes.WORD),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _anonymous_ = ("_u",)
    _fields_ = [("type", wintypes.DWORD), ("_u", _INPUT_UNION)]


# Standard US-QWERTY Hardware Scan Codes (Set 1) — recognized by DirectInput / RawInput games & 3D apps
SCAN_CODES: dict[str, tuple[int, bool]] = {
    # (scan_code, is_extended)
    "esc": (0x01, False), "escape": (0x01, False),
    "1": (0x02, False), "2": (0x03, False), "3": (0x04, False), "4": (0x05, False), "5": (0x06, False),
    "6": (0x07, False), "7": (0x08, False), "8": (0x09, False), "9": (0x0A, False), "0": (0x0B, False),
    "-": (0x0C, False), "=": (0x0D, False), "backspace": (0x0E, False), "tab": (0x0F, False),
    "q": (0x10, False), "w": (0x11, False), "e": (0x12, False), "r": (0x13, False), "t": (0x14, False),
    "y": (0x15, False), "u": (0x16, False), "i": (0x17, False), "o": (0x18, False), "p": (0x19, False),
    "[": (0x1A, False), "]": (0x1B, False), "enter": (0x1C, False), "return": (0x1C, False),
    "ctrl": (0x1D, False), "lctrl": (0x1D, False), "rctrl": (0x1D, True),
    "a": (0x1E, False), "s": (0x1F, False), "d": (0x20, False), "f": (0x21, False), "g": (0x22, False),
    "h": (0x23, False), "j": (0x24, False), "k": (0x25, False), "l": (0x26, False),
    ";": (0x27, False), "'": (0x28, False), "`": (0x29, False),
    "shift": (0x2A, False), "lshift": (0x2A, False), "rshift": (0x36, False),
    "\\": (0x2B, False),
    "z": (0x2C, False), "x": (0x2D, False), "c": (0x2E, False), "v": (0x2F, False), "b": (0x30, False),
    "n": (0x31, False), "m": (0x32, False), ",": (0x33, False), ".": (0x34, False), "/": (0x35, False),
    "alt": (0x38, False), "lalt": (0x38, False), "ralt": (0x38, True),
    "space": (0x39, False), "capslock": (0x3A, False),
    "f1": (0x3B, False), "f2": (0x3C, False), "f3": (0x3D, False), "f4": (0x3E, False),
    "f5": (0x3F, False), "f6": (0x40, False), "f7": (0x41, False), "f8": (0x42, False),
    "f9": (0x43, False), "f10": (0x44, False), "f11": (0x57, False), "f12": (0x58, False),
    # Extended navigation & arrow keys
    "up": (0x48, True), "down": (0x50, True), "left": (0x4B, True), "right": (0x4D, True),
    "home": (0x47, True), "end": (0x4F, True), "pageup": (0x49, True), "pagedown": (0x51, True),
    "insert": (0x52, True), "delete": (0x53, True), "del": (0x53, True),
    # Numpad (super handy for Blender camera presets: num1/num3/num7/num0/num5!)
    "num0": (0x52, False), "num1": (0x4F, False), "num2": (0x50, False), "num3": (0x51, False),
    "num4": (0x4B, False), "num5": (0x4C, False), "num6": (0x4D, False),
    "num7": (0x47, False), "num8": (0x48, False), "num9": (0x49, False),
    "num.": (0x53, False), "num+": (0x4E, False), "num-": (0x4A, False),
}


def _send_input_struct(inp: INPUT):
    user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))


def key_scancode(key_name: str, down: bool) -> bool:
    """Press or release a key using Win32 hardware scan code (works in DirectInput games & 3D apps)."""
    k = (key_name or "").strip().lower()
    entry = SCAN_CODES.get(k)
    if entry is None:
        return False
    code, is_ext = entry
    flags = KEYEVENTF_SCANCODE
    if is_ext:
        flags |= KEYEVENTF_EXTENDEDKEY
    if not down:
        flags |= KEYEVENTF_KEYUP
    inp = INPUT(type=INPUT_KEYBOARD)
    inp.ki = KEYBDINPUT(wVk=0, wScan=code, dwFlags=flags, time=0, dwExtraInfo=0)
    _send_input_struct(inp)
    return True


def hold_keys_scancode(
    keys: list[str],
    duration: float,
    is_aborted_fn: Callable[[], Optional[dict]],
) -> dict:
    """Hold one or more keys simultaneously via hardware scan codes; ALWAYS releases all keys safely."""
    valid = [k.strip().lower() for k in (keys or []) if k and k.strip().lower() in SCAN_CODES]
    unknown = [k for k in (keys or []) if k and k.strip().lower() not in SCAN_CODES]
    if not valid:
        return {"ok": False, "error": f"No recognized scan-code keys in {keys}", "unknown": unknown}

    dur = max(0.03, min(float(duration), 12.0))
    pressed: list[str] = []
    aborted = False
    t0 = time.perf_counter()
    try:
        for k in valid:
            key_scancode(k, down=True)
            pressed.append(k)
            time.sleep(0.008)

        end_t = time.perf_counter() + dur
        while True:
            if is_aborted_fn():
                aborted = True
                break
            rem = end_t - time.perf_counter()
            if rem <= 0:
                break
            time.sleep(min(0.025, rem))
    finally:
        # Release in reverse order so modifiers release cleanly after action keys
        for k in reversed(pressed):
            try:
                key_scancode(k, down=False)
                time.sleep(0.005)
            except Exception:
                pass

    elapsed = round(time.perf_counter() - t0, 3)
    if aborted:
        return {"ok": False, "aborted": True, "reason": "User pressed ESC", "released": pressed, "held_sec": elapsed}
    return {"ok": True, "keys": pressed, "unknown": unknown, "held_sec": elapsed}


def mouse_button_event(button: str, down: bool):
    b = (button or "left").strip().lower()
    flag_map = {
        ("left", True): MOUSEEVENTF_LEFTDOWN,
        ("left", False): MOUSEEVENTF_LEFTUP,
        ("right", True): MOUSEEVENTF_RIGHTDOWN,
        ("right", False): MOUSEEVENTF_RIGHTUP,
        ("middle", True): MOUSEEVENTF_MIDDLEDOWN,
        ("middle", False): MOUSEEVENTF_MIDDLEUP,
    }
    fl = flag_map.get((b, down))
    if not fl:
        return
    inp = INPUT(type=INPUT_MOUSE)
    inp.mi = MOUSEINPUT(dx=0, dy=0, mouseData=0, dwFlags=fl, time=0, dwExtraInfo=0)
    _send_input_struct(inp)


def _minimum_jerk(t: float) -> float:
    t = max(0.0, min(1.0, t))
    return t * t * t * (10.0 + t * (-15.0 + 6.0 * t))


def mouse_move_relative_smooth(
    dx: int,
    dy: int,
    duration: float,
    steps: int,
    is_aborted_fn: Callable[[], Optional[dict]],
    hold_button: str = "",
    modifiers: Optional[list[str]] = None,
) -> dict:
    """Send 120-140Hz deadline-locked S-curve relative mouse deltas via SendInput(MOUSEEVENTF_MOVE).

    Optionally holds a mouse button (e.g. 'right' for Unity/Unreal/RPG orbit, 'middle' for Blender)
    and/or modifier keys (e.g. ['alt'] for Maya/Substance viewport) and ALWAYS releases them safely.
    """
    dur = max(0.04, min(float(duration), 4.0))
    hz = _detect_input_hz(140)
    auto_steps = max(12, min(480, int(round(dur * hz))))
    n_steps = max(6, min(int(steps), 480)) if (steps and int(steps) > 0) else auto_steps
    step_dt = dur / n_steps
    btn = (hold_button or "").strip().lower()
    mods = [m.strip().lower() for m in (modifiers or []) if m and m.strip().lower() in SCAN_CODES]

    held_mods: list[str] = []
    btn_down = False
    aborted = False
    sent_x = 0
    sent_y = 0

    with _HighResTimer():
        try:
            for m in mods:
                key_scancode(m, down=True)
                held_mods.append(m)
                time.sleep(0.008)
            if btn in ("left", "right", "middle"):
                mouse_button_event(btn, down=True)
                btn_down = True
                time.sleep(0.016)

            t0 = time.perf_counter()
            for i in range(1, n_steps + 1):
                if is_aborted_fn():
                    aborted = True
                    break
                s = _minimum_jerk(i / n_steps)
                target_x = int(round(dx * s))
                target_y = int(round(dy * s))
                ddx = target_x - sent_x
                ddy = target_y - sent_y
                if ddx != 0 or ddy != 0:
                    inp = INPUT(type=INPUT_MOUSE)
                    inp.mi = MOUSEINPUT(dx=ddx, dy=ddy, mouseData=0, dwFlags=MOUSEEVENTF_MOVE, time=0, dwExtraInfo=0)
                    _send_input_struct(inp)
                    sent_x += ddx
                    sent_y += ddy
                _wait_until(t0 + i * step_dt)

            if not aborted and (btn_down or held_mods):
                time.sleep(0.025)
        finally:
            if btn_down:
                try:
                    mouse_button_event(btn, down=False)
                    time.sleep(0.010)
                except Exception:
                    pass
            for m in reversed(held_mods):
                try:
                    key_scancode(m, down=False)
                    time.sleep(0.006)
                except Exception:
                    pass

    if aborted:
        return {"ok": False, "aborted": True, "reason": "User pressed ESC", "sent_dx": sent_x, "sent_dy": sent_y}
    return {
        "ok": True,
        "dx": sent_x,
        "dy": sent_y,
        "duration": dur,
        "steps": n_steps,
        "effective_hz": round(n_steps / dur, 1),
        "hold_button": btn,
        "modifiers": held_mods,
    }


def smooth_viewport_drag(
    x1: int,
    y1: int,
    x2: int,
    y2: int,
    button: str,
    modifiers: list[str],
    duration: float,
    is_aborted_fn: Callable[[], Optional[dict]],
    on_progress: Optional[Callable[[int, int], None]] = None,
) -> dict:
    """120-140Hz precision deadline-locked S-curve drag with hardware modifiers (Blender / CAD / Lightroom)."""
    dur = max(0.08, min(float(duration), 5.0))
    mods = [m.strip().lower() for m in (modifiers or []) if m and m.strip().lower() in SCAN_CODES]
    hz = _detect_input_hz(140)
    n_steps = max(16, min(560, int(round(dur * hz))))
    step_dt = dur / n_steps

    held_mods: list[str] = []
    btn_down = False
    aborted = False

    with _HighResTimer():
        try:
            user32.SetCursorPos(int(x1), int(y1))
            if on_progress:
                on_progress(int(x1), int(y1))
            time.sleep(0.024)

            for m in mods:
                key_scancode(m, down=True)
                held_mods.append(m)
                time.sleep(0.010)

            mouse_button_event(button, down=True)
            btn_down = True
            time.sleep(0.024)

            t0 = time.perf_counter()
            last_x, last_y = int(x1), int(y1)
            for i in range(1, n_steps + 1):
                if is_aborted_fn():
                    aborted = True
                    break
                s = _minimum_jerk(i / n_steps)
                cx = int(round(x1 + (x2 - x1) * s))
                cy = int(round(y1 + (y2 - y1) * s))
                if cx != last_x or cy != last_y or i == n_steps:
                    user32.SetCursorPos(cx, cy)
                    if on_progress:
                        on_progress(cx, cy)
                    last_x, last_y = cx, cy
                _wait_until(t0 + i * step_dt)

            # Brief settle before releasing button so Lightroom/Blender registers exact final value without overshoot
            if not aborted:
                time.sleep(0.040)
        finally:
            if btn_down:
                try:
                    mouse_button_event(button, down=False)
                    time.sleep(0.012)
                except Exception:
                    pass
            for m in reversed(held_mods):
                try:
                    key_scancode(m, down=False)
                    time.sleep(0.006)
                except Exception:
                    pass

    if aborted:
        return {"ok": False, "aborted": True, "reason": "User pressed ESC"}
    return {
        "ok": True,
        "from": [int(x1), int(y1)],
        "to": [int(x2), int(y2)],
        "button": button,
        "modifiers": held_mods,
        "duration": dur,
        "effective_hz": round(n_steps / dur, 1),
    }


def capture_region_zoom(
    x: int,
    y: int,
    width: int,
    height: int,
    save_path: str,
    scale: float = 1.5,
    grid: bool = False,
    grid_step: int = 50,
) -> dict:
    """Capture a zoomed high-detail crop of any region (e.g. Lightroom sliders/histogram, Blender properties, game HUD)."""
    with mss.MSS() as sct:
        mon = sct.monitors[1]
        ml, mt, mw, mh = mon["left"], mon["top"], mon["width"], mon["height"]
        rx = max(ml, min(ml + mw - 16, int(x)))
        ry = max(mt, min(mt + mh - 16, int(y)))
        rw = max(16, min(ml + mw - rx, int(width)))
        rh = max(16, min(mt + mh - ry, int(height)))
        raw = sct.grab({"left": rx, "top": ry, "width": rw, "height": rh})
        img = Image.frombytes("RGB", raw.size, raw.rgb)

    sc = max(0.5, min(float(scale or 1.5), 3.0))
    if abs(sc - 1.0) > 0.05:
        img = img.resize((int(rw * sc), int(rh * sc)), Image.LANCZOS)

    if grid and grid_step >= 20:
        ov = img.convert("RGBA")
        d = ImageDraw.Draw(ov)
        iw, ih = ov.size
        for gx in range(grid_step, rw, grid_step):
            px = int(gx * sc)
            d.line([(px, 0), (px, ih)], fill=(80, 170, 255, 110), width=1)
            d.rectangle([px + 2, 2, px + 44, 17], fill=(14, 16, 30, 185))
            d.text((px + 4, 3), str(rx + gx), fill=(195, 225, 255, 255))
        for gy in range(grid_step, rh, grid_step):
            py = int(gy * sc)
            d.line([(0, py), (iw, py)], fill=(80, 170, 255, 110), width=1)
            d.rectangle([2, py + 2, 44, py + 17], fill=(14, 16, 30, 185))
            d.text((4, py + 3), str(ry + gy), fill=(195, 225, 255, 255))
        img = ov.convert("RGB")

    img.save(save_path, optimize=True)
    return {
        "ok": True,
        "path": save_path,
        "region": [rx, ry, rw, rh],
        "output_size": list(img.size),
        "scale": sc,
    }


def analyze_color_region(x: int, y: int, width: int = 16, height: int = 16) -> dict:
    """Measure exact RGB/HEX/HSL, perceptual luminance, warm/cool cast & highlight/shadow clipping for color grading."""
    with mss.MSS() as sct:
        mon = sct.monitors[1]
        ml, mt, mw, mh = mon["left"], mon["top"], mon["width"], mon["height"]
        rw = max(1, min(600, int(width)))
        rh = max(1, min(600, int(height)))
        rx = max(ml, min(ml + mw - rw, int(x) - rw // 2))
        ry = max(mt, min(mt + mh - rh, int(y) - rh // 2))
        raw = sct.grab({"left": rx, "top": ry, "width": rw, "height": rh})
        arr = np.frombuffer(raw.rgb, dtype=np.uint8).reshape((rh, rw, 3)).astype(np.float32)

    r_m, g_m, b_m = float(arr[:, :, 0].mean()), float(arr[:, :, 1].mean()), float(arr[:, :, 2].mean())
    h, l, s = colorsys.rgb_to_hls(r_m / 255.0, g_m / 255.0, b_m / 255.0)
    luma = 0.2126 * arr[:, :, 0] + 0.7152 * arr[:, :, 1] + 0.0722 * arr[:, :, 2]

    shadows_pct = float((luma < 45.0).mean() * 100.0)
    highlights_pct = float((luma > 210.0).mean() * 100.0)
    clipped_white_pct = float((luma >= 250.0).mean() * 100.0)
    crushed_black_pct = float((luma <= 8.0).mean() * 100.0)
    contrast_std = float(luma.std())

    warm_cool = round(r_m - b_m, 1)  # >0 warm/yellow-red cast, <0 cool/blue cast
    tint_gm = round(g_m - (r_m + b_m) * 0.5, 1)  # >0 green tint, <0 magenta tint

    return {
        "ok": True,
        "center": [int(x), int(y)],
        "sample_box": [rx, ry, rw, rh],
        "rgb": [round(r_m, 1), round(g_m, 1), round(b_m, 1)],
        "hex": f"#{int(round(r_m)):02X}{int(round(g_m)):02X}{int(round(b_m)):02X}",
        "hsl": {"hue_deg": round(h * 360.0, 1), "sat_pct": round(s * 100.0, 1), "light_pct": round(l * 100.0, 1)},
        "luma_avg": round(float(luma.mean()), 1),
        "contrast_std": round(contrast_std, 1),
        "warm_cool_bias": warm_cool,
        "green_magenta_tint": tint_gm,
        "exposure_dist_pct": {
            "crushed_black": round(crushed_black_pct, 1),
            "shadows": round(shadows_pct, 1),
            "highlights": round(highlights_pct, 1),
            "clipped_white": round(clipped_white_pct, 1),
        },
    }
