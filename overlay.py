#!/usr/bin/env python3
"""Gemini Aurora Liquid-Glass Overlay v4 — True 60 FPS Persistent-DIB Compositor + UDP IPC.

Engineering upgrades over v3:
- Persistent Win32 32-bit DIB section mapped directly as a zero-copy NumPy BGRA view (~2.5ms/frame vs ~70ms!)
- Pre-baked 24-frame 4x-supersampled Gemini aurora cursor cache (0.01ms lookup, pixel-exact hotspot (12, 10))
- Quarter-res feathered aurora halo + DWM pixel-exact window frame bounds (cached & smoothly animated)
- Compact dirty-box Virtual IME Candidate Bar & Dynamic Island sprites composited directly into DIB
- Non-blocking localhost UDP IPC (zero NTFS file-lock jitter / zero dropped frames) + JSON file fallback
- Frame-rate-independent critically-damped 60Hz spring interpolation for cursor & IME motion
"""
import ctypes
from ctypes import wintypes
import json
import math
import os
import socket
import sys
import time

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont
import win32api
import win32con
import win32gui

try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass

user32 = ctypes.windll.user32
gdi32 = ctypes.windll.gdi32
dwmapi = getattr(ctypes.windll, "dwmapi", None)
winmm = getattr(ctypes.windll, "winmm", None)

AC_SRC_OVER = 0x00
AC_SRC_ALPHA = 0x01
ULW_ALPHA = 0x02
DWMWA_EXTENDED_FRAME_BOUNDS = 9


class POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


class SIZE(ctypes.Structure):
    _fields_ = [("cx", ctypes.c_long), ("cy", ctypes.c_long)]


class BLENDFUNCTION(ctypes.Structure):
    _fields_ = [
        ("BlendOp", ctypes.c_byte),
        ("BlendFlags", ctypes.c_byte),
        ("SourceConstantAlpha", ctypes.c_byte),
        ("AlphaFormat", ctypes.c_byte),
    ]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", wintypes.LONG),
        ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", wintypes.LONG),
        ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


class BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", wintypes.DWORD * 3)]


GEMINI_STOPS = [
    (66, 133, 244),   # #4285F4 Gemini Blue
    (56, 189, 248),   # #38BDF8 Aurora Cyan
    (155, 114, 203),  # #9B72CB Nebula Purple
    (217, 101, 112),  # #D96570 Coral Pink
    (124, 92, 250),   # #7C5CFA Violet
]


def lerp_rgb(t: float) -> tuple[int, int, int]:
    n = len(GEMINI_STOPS)
    pos = (t % 1.0) * n
    i0 = int(pos) % n
    i1 = (i0 + 1) % n
    f = pos - int(pos)
    c0, c1 = GEMINI_STOPS[i0], GEMINI_STOPS[i1]
    return (
        int(c0[0] + (c1[0] - c0[0]) * f),
        int(c0[1] + (c1[1] - c0[1]) * f),
        int(c0[2] + (c1[2] - c0[2]) * f),
    )


def pil_to_pbgra(im: Image.Image) -> np.ndarray:
    """Convert PIL RGBA image into premultiplied BGRA uint8 NumPy array."""
    arr = np.asarray(im, dtype=np.uint8)
    al = arr[:, :, 3:4].astype(np.uint16)
    out = np.empty_like(arr)
    out[:, :, 0:1] = (arr[:, :, 2:3].astype(np.uint16) * al // 255).astype(np.uint8)
    out[:, :, 1:2] = (arr[:, :, 1:2].astype(np.uint16) * al // 255).astype(np.uint8)
    out[:, :, 2:3] = (arr[:, :, 0:1].astype(np.uint16) * al // 255).astype(np.uint8)
    out[:, :, 3:4] = arr[:, :, 3:4]
    return out


def blit_over(canvas_bgra: np.ndarray, sprite_pbgra: np.ndarray, x: int, y: int, opacity: float = 1.0):
    """Fast vectorized premultiplied-alpha Porter-Duff OVER blit with optional smooth fade opacity."""
    if opacity <= 0.01:
        return
    sh_s, sw_s, _ = sprite_pbgra.shape
    ch, cw, _ = canvas_bgra.shape
    x1, y1 = max(0, x), max(0, y)
    x2, y2 = min(cw, x + sw_s), min(ch, y + sh_s)
    if x2 <= x1 or y2 <= y1:
        return
    sx1, sy1 = x1 - x, y1 - y
    src = sprite_pbgra[sy1:sy1 + (y2 - y1), sx1:sx1 + (x2 - x1)]
    if opacity < 0.995:
        op_u16 = int(round(max(0.0, min(1.0, opacity)) * 256))
        src = ((src.astype(np.uint16) * op_u16) >> 8).astype(np.uint8)
    roi = canvas_bgra[y1:y2, x1:x2]
    inv_a = (255 - src[:, :, 3:4]).astype(np.uint16)
    roi[:] = src + ((roi.astype(np.uint16) * inv_a) // 255).astype(np.uint8)


def get_dwm_window_rect(hwnd: int) -> list[int] | None:
    """Get exact visible Win11 window bounds (excluding invisible drop-shadow padding)."""
    if not hwnd or not win32gui.IsWindow(hwnd) or not win32gui.IsWindowVisible(hwnd) or win32gui.IsIconic(hwnd):
        return None
    if dwmapi is not None:
        try:
            rc = wintypes.RECT()
            res = dwmapi.DwmGetWindowAttribute(
                wintypes.HWND(hwnd),
                wintypes.DWORD(DWMWA_EXTENDED_FRAME_BOUNDS),
                ctypes.byref(rc),
                ctypes.sizeof(rc),
            )
            if res == 0 and (rc.right - rc.left) > 40 and (rc.bottom - rc.top) > 40:
                return [rc.left, rc.top, rc.right, rc.bottom]
        except Exception:
            pass
    try:
        l, t, r, b = win32gui.GetWindowRect(hwnd)
        if r - l > 40 and b - t > 40:
            return [l + 7, t, r - 7, b - 7]
    except Exception:
        pass
    return None


DWMWA_CLOAKED = 14
LWA_ALPHA = 0x2


def _is_cloaked(hwnd: int) -> bool:
    """UWP / other-virtual-desktop windows report IsWindowVisible=True but are cloaked (not on screen)."""
    if dwmapi is None:
        return False
    try:
        val = ctypes.c_int(0)
        res = dwmapi.DwmGetWindowAttribute(
            wintypes.HWND(hwnd), wintypes.DWORD(DWMWA_CLOAKED), ctypes.byref(val), ctypes.sizeof(val)
        )
        return res == 0 and val.value != 0
    except Exception:
        return False


def _raw_visible_rect(hwnd: int) -> list[int] | None:
    if dwmapi is not None:
        try:
            rc = wintypes.RECT()
            res = dwmapi.DwmGetWindowAttribute(
                wintypes.HWND(hwnd), wintypes.DWORD(DWMWA_EXTENDED_FRAME_BOUNDS),
                ctypes.byref(rc), ctypes.sizeof(rc),
            )
            if res == 0 and rc.right > rc.left and rc.bottom > rc.top:
                return [rc.left, rc.top, rc.right, rc.bottom]
        except Exception:
            pass
    try:
        l, t, r, b = win32gui.GetWindowRect(hwnd)
        if r > l and b > t:
            return [l, t, r, b]
    except Exception:
        pass
    return None


def get_occluders(target: int, self_hwnd: int, sw: int, sh: int) -> list[tuple[int, int, int, int]]:
    """Walk the Z-order upward from the target window and collect every on-screen window rect
    that sits ABOVE it. Overlay pixels inside these rects get erased, so the aurora / IME / cursor
    behave as if they live on the target window's own layer (hidden exactly where it is covered).
    """
    rects: list[tuple[int, int, int, int]] = []
    if not target:
        return rects
    try:
        h = win32gui.GetWindow(target, win32con.GW_HWNDPREV)
    except Exception:
        return rects
    guard = 0
    while h and guard < 600:
        guard += 1
        try:
            if h != self_hwnd and win32gui.IsWindowVisible(h) and not win32gui.IsIconic(h):
                ex = win32gui.GetWindowLong(h, win32con.GWL_EXSTYLE)
                skip = False
                # Click-through layered overlays (recording indicators, other HUDs) don't visually block
                if (ex & win32con.WS_EX_LAYERED) and (ex & win32con.WS_EX_TRANSPARENT):
                    skip = True
                elif ex & win32con.WS_EX_LAYERED:
                    try:
                        _key, alpha, flags = win32gui.GetLayeredWindowAttributes(h)
                        if (flags & LWA_ALPHA) and alpha == 0:
                            skip = True
                    except Exception:
                        pass
                if not skip:
                    cls = win32gui.GetClassName(h) or ""
                    if cls.startswith("GeminiAuroraOverlay"):
                        skip = True
                if not skip and not _is_cloaked(h):
                    r = _raw_visible_rect(h)
                    if r:
                        l, t, rr, b = max(0, r[0]), max(0, r[1]), min(sw, r[2]), min(sh, r[3])
                        if rr - l > 1 and b - t > 1:
                            rects.append((l, t, rr, b))
            h = win32gui.GetWindow(h, win32con.GW_HWNDPREV)
        except Exception:
            break
    return rects


def _rounded_polyline_pts(verts: list[tuple[float, float]], radii: list[float], arc_steps: int = 10) -> list[tuple[float, float]]:
    """Build a closed smooth contour with rounded corners at every vertex."""
    n = len(verts)
    pts: list[tuple[float, float]] = []
    for i in range(n):
        p_prev = verts[(i - 1) % n]
        p_curr = verts[i]
        p_next = verts[(i + 1) % n]
        r = radii[i]
        v1x, v1y = p_prev[0] - p_curr[0], p_prev[1] - p_curr[1]
        v2x, v2y = p_next[0] - p_curr[0], p_next[1] - p_curr[1]
        l1 = math.hypot(v1x, v1y) or 1.0
        l2 = math.hypot(v2x, v2y) or 1.0
        d = min(r, l1 * 0.42, l2 * 0.42)
        a_x, a_y = p_curr[0] + v1x / l1 * d, p_curr[1] + v1y / l1 * d
        b_x, b_y = p_curr[0] + v2x / l2 * d, p_curr[1] + v2y / l2 * d
        for k in range(arc_steps + 1):
            t = k / arc_steps
            mt = 1.0 - t
            qx = mt * mt * a_x + 2 * mt * t * p_curr[0] + t * t * b_x
            qy = mt * mt * a_y + 2 * mt * t * p_curr[1] + t * t * b_y
            pts.append((qx, qy))
    return pts


def build_cursor_sprite(phase: float) -> Image.Image:
    """Build a 4x-supersampled SOLID FILLED rounded-delta Gemini aurora cursor (64x64 RGBA, hotspot (12, 10))."""
    S = 4
    W, H = 64 * S, 64 * S
    im = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ox, oy = 12.0 * S, 10.0 * S

    # Sleek modern rounded-delta silhouette (exact hotspot at top-left tip (ox, oy))
    outer_verts = [
        (ox, oy),
        (ox + 22.0 * S, oy + 16.0 * S),
        (ox + 10.5 * S, oy + 18.2 * S),
        (ox, oy + 26.8 * S),
    ]
    outer_radii = [2.6 * S, 3.0 * S, 5.2 * S, 2.6 * S]
    outer_poly = _rounded_polyline_pts(outer_verts, outer_radii, arc_steps=12)

    body_mask = Image.new("L", (W, H), 0)
    ImageDraw.Draw(body_mask).polygon(outer_poly, fill=255)
    body_arr = np.asarray(body_mask, dtype=np.uint8)

    # 1. Soft colored outer aura shadow behind the solid delta pointer
    glow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    c_glow = lerp_rgb(phase + 0.18)
    glow_fill = Image.new("RGBA", (W, H), c_glow + (135,))
    glow.paste(glow_fill, (0, 0), body_mask)
    glow = glow.filter(ImageFilter.GaussianBlur(radius=3.6 * S))
    im.alpha_composite(glow)

    # 2. Smooth 3-stop Gemini Aurora gradient fill across the entire solid delta body
    c_top = lerp_rgb(phase)
    c_mid = lerp_rgb(phase + 0.22)
    c_bot = lerp_rgb(phase + 0.42)
    yy = np.linspace(0.0, 1.0, H, dtype=np.float32)[:, None]
    xx = np.linspace(0.0, 1.0, W, dtype=np.float32)[None, :]
    t = np.clip((yy * 0.65 + xx * 0.35 - 0.14) * 2.1, 0.0, 1.0)
    grad = np.zeros((H, W, 4), dtype=np.uint8)
    t1 = np.clip(t * 2.0, 0.0, 1.0)
    t2 = np.clip((t - 0.5) * 2.0, 0.0, 1.0)
    for ch in range(3):
        v1 = c_top[ch] * (1.0 - t1) + c_mid[ch] * t1
        v2 = c_mid[ch] * (1.0 - t2) + c_bot[ch] * t2
        grad[:, :, ch] = np.where(t < 0.5, v1, v2).astype(np.uint8)
    grad[:, :, 3] = body_arr
    im.alpha_composite(Image.fromarray(grad, "RGBA"))

    # 3. Crisp translucent white glassy rim for clean separation on both dark & white apps
    d = ImageDraw.Draw(im)
    d.line(outer_poly + [outer_poly[0]], fill=(255, 255, 255, 235), width=int(1.4 * S), joint="curve")

    return im.resize((64, 64), Image.LANCZOS)


def draw_sparkle(draw: ImageDraw.ImageDraw, cx: float, cy: float, r: float, rgba: tuple[int, int, int, int]):
    inner = r * 0.26
    pts = [
        (cx, cy - r), (cx + inner, cy - inner),
        (cx + r, cy), (cx + inner, cy + inner),
        (cx, cy + r), (cx - inner, cy + inner),
        (cx - r, cy), (cx - inner, cy - inner),
    ]
    draw.polygon(pts, fill=rgba)


def draw_aurora_rect(draw_obj, l, t, r, b, width, alpha, segs=16, ph=0.0, radius: int = 0):
    """Draw a smooth gradient-stroked rectangle (with optional Win11 rounded corners)."""
    rad = max(0, min(int(radius), int((r - l) / 4), int((b - t) / 4)))
    lx0, lx1 = l + rad, r - rad
    ty0, ty1 = t + rad, b - rad
    for i in range(segs):
        x0 = lx0 + (lx1 - lx0) * i / segs
        x1 = lx0 + (lx1 - lx0) * (i + 1) / segs
        c = lerp_rgb(ph + i / (segs * 4)) + (alpha,)
        draw_obj.line([(x0, t), (x1, t)], fill=c, width=width)
    for i in range(segs):
        y0 = ty0 + (ty1 - ty0) * i / segs
        y1 = ty0 + (ty1 - ty0) * (i + 1) / segs
        c = lerp_rgb(ph + 0.25 + i / (segs * 4)) + (alpha,)
        draw_obj.line([(r, y0), (r, y1)], fill=c, width=width)
    for i in range(segs):
        x0 = lx1 - (lx1 - lx0) * i / segs
        x1 = lx1 - (lx1 - lx0) * (i + 1) / segs
        c = lerp_rgb(ph + 0.50 + i / (segs * 4)) + (alpha,)
        draw_obj.line([(x0, b), (x1, b)], fill=c, width=width)
    for i in range(segs):
        y0 = ty1 - (ty1 - ty0) * i / segs
        y1 = ty1 - (ty1 - ty0) * (i + 1) / segs
        c = lerp_rgb(ph + 0.75 + i / (segs * 4)) + (alpha,)
        draw_obj.line([(l, y0), (l, y1)], fill=c, width=width)
    if rad >= 2:
        d2 = rad * 2
        draw_obj.arc([l, t, l + d2, t + d2], 180, 270, fill=lerp_rgb(ph) + (alpha,), width=width)
        draw_obj.arc([r - d2, t, r, t + d2], 270, 360, fill=lerp_rgb(ph + 0.25) + (alpha,), width=width)
        draw_obj.arc([r - d2, b - d2, r, b], 0, 90, fill=lerp_rgb(ph + 0.50) + (alpha,), width=width)
        draw_obj.arc([l, b - d2, l + d2, b], 90, 180, fill=lerp_rgb(ph + 0.75) + (alpha,), width=width)


def build_border_layer(sw: int, sh: int, phase: float, target_rect: list[int] | None) -> np.ndarray:
    """Fast quarter-res blurred aurora halo + crisp 2px rim -> premultiplied BGRA."""
    qw, qh = max(64, sw // 4), max(64, sh // 4)
    glow_layer = Image.new("RGBA", (qw, qh), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow_layer)
    # Very gentle breathing (~0.1 Hz, small amplitude) so it never flickers in peripheral vision
    pulse = 0.5 + 0.5 * math.sin(phase * 2.0 * math.pi * 2.0)

    if target_rect:
        l = max(2, min(sw - 10, int(target_rect[0])))
        t = max(2, min(sh - 10, int(target_rect[1])))
        r = max(l + 20, min(sw - 3, int(target_rect[2])))
        b = max(t + 20, min(sh - 3, int(target_rect[3])))
        # Ultra-gentle, refined halo matching Win11 rounded corners
        draw_aurora_rect(gd, l // 4, t // 4, r // 4, b // 4, width=2, alpha=int(56 + 10 * pulse), segs=14, ph=phase, radius=2)
    else:
        draw_aurora_rect(gd, 2, 2, qw - 3, qh - 3, width=2, alpha=int(52 + 8 * pulse), segs=16, ph=phase)

    glow_layer = glow_layer.filter(ImageFilter.GaussianBlur(radius=3.0))
    canvas = glow_layer.resize((sw, sh), Image.BILINEAR)
    d = ImageDraw.Draw(canvas)

    if target_rect:
        l = max(2, min(sw - 10, int(target_rect[0])))
        t = max(2, min(sh - 10, int(target_rect[1])))
        r = max(l + 20, min(sw - 3, int(target_rect[2])))
        b = max(t + 20, min(sh - 3, int(target_rect[3])))
        draw_aurora_rect(d, l, t, r, b, width=2, alpha=120, segs=20, ph=phase, radius=8)
    else:
        draw_aurora_rect(d, 2, 2, sw - 3, sh - 3, width=2, alpha=105, segs=20, ph=phase, radius=4)

    return pil_to_pbgra(canvas)


def build_pill_sprite(
    sw: int,
    phase: float,
    status: str,
    font_pill: ImageFont.FreeTypeFont,
    anchor_rect: list[int] | None = None,
    light_mode: bool = True,
) -> tuple[np.ndarray, int, int]:
    """Build a compact, unobtrusive status whisper pill tucked INSIDE the target window's top edge."""
    pill_text = f"{status} · ESC 终止"
    tmp_d = ImageDraw.Draw(Image.new("RGBA", (1, 1)))
    bbox = tmp_d.textbbox((0, 0), pill_text, font=font_pill)
    tw = bbox[2] - bbox[0]
    pill_w = min(sw - 120, tw + 46)
    pill_h = 26
    pad = 8
    im = Image.new("RGBA", (pill_w + pad * 2, pill_h + pad * 2), (0, 0, 0, 0))

    # Soft shadow
    sh_im = Image.new("RGBA", im.size, (0, 0, 0, 0))
    ImageDraw.Draw(sh_im).rounded_rectangle(
        [pad, pad + 2, pad + pill_w, pad + pill_h + 2],
        radius=13,
        fill=(15, 23, 42, 32 if light_mode else 80),
    )
    im.alpha_composite(sh_im.filter(ImageFilter.GaussianBlur(radius=3.5)))

    d = ImageDraw.Draw(im)
    c_star = lerp_rgb(phase + 0.35)
    if light_mode:
        fill_col = (248, 250, 254, 236)
        edge_col = (196, 208, 230, 210)
        txt_col = (51, 65, 85, 245)
    else:
        fill_col = (24, 27, 40, 232)
        edge_col = (96, 112, 152, 165)
        txt_col = (222, 230, 246, 245)

    d.rounded_rectangle([pad, pad, pad + pill_w, pad + pill_h], radius=13, fill=fill_col, outline=edge_col, width=1)
    draw_sparkle(d, pad + 15, pad + pill_h / 2, 5.5, c_star + (225,))
    d.text((pad + 27, pad + 5), pill_text, font=font_pill, fill=txt_col)

    if anchor_rect:
        al, at, ar, _ab = anchor_rect
        # Tuck neatly INSIDE the target window's top edge (never bleeding onto windows behind!)
        cx = (al + ar) // 2
        px = max(al + 12 - pad, min(ar - pill_w - 150 - pad, cx - pill_w // 2 - pad))
        if px < al + 8 - pad:
            px = al + 8 - pad
        py = at + 6 - pad
    else:
        px = (sw - pill_w) // 2 - pad
        py = 10 - pad
    return pil_to_pbgra(im), px, py


def build_ripple_sprite(phase: float, ripple_prog: float) -> tuple[np.ndarray, int]:
    """Build compact click ripple sprite (centered at half size)."""
    size = 116
    half = size // 2
    im = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    a1 = int(220 * (1.0 - ripple_prog) ** 1.4)
    rad1 = 8 + ripple_prog * 44
    c1 = lerp_rgb(phase)
    c2 = lerp_rgb(phase + 0.45)
    d.ellipse([half - rad1, half - rad1, half + rad1, half + rad1], outline=c1 + (a1,), width=3)
    if ripple_prog < 0.7:
        p2 = ripple_prog / 0.7
        a2 = int(170 * (1.0 - p2))
        rad2 = 4 + p2 * 24
        d.ellipse([half - rad2, half - rad2, half + rad2, half + rad2], fill=c2 + (int(a2 * 0.25),), outline=c2 + (a2,), width=2)
    return pil_to_pbgra(im), half


def build_ime_sprite(
    sw: int,
    sh: int,
    phase: float,
    ime: dict,
    blink_on: bool,
    font_main: ImageFont.FreeTypeFont,
    font_small: ImageFont.FreeTypeFont,
    font_mono: ImageFont.FreeTypeFont,
    light_mode: bool = True,
    font_pinyin: ImageFont.FreeTypeFont | None = None,
) -> tuple[np.ndarray, int, int, int]:
    """Build a clean, native-grade adaptive Light/Dark frosted-glass IME candidate bar (zero HUD clutter)."""
    mode = str(ime.get("mode") or "zh")
    pinyin = str(ime.get("pinyin") or "")
    candidates = [str(c) for c in (ime.get("candidates") or []) if str(c).strip()][:5]
    selected = int(ime.get("selected") or 0)
    committed = bool(ime.get("committed"))
    py_font = font_pinyin or font_main

    pad_x = 12
    c_accent = (34, 184, 148) if committed else lerp_rgb(phase + 0.25)
    tmp_d = ImageDraw.Draw(Image.new("RGBA", (1, 1)))

    if mode == "zh":
        top_py = pinyin[-26:] if len(pinyin) > 26 else pinyin
        py_bbox = tmp_d.textbbox((0, 0), (top_py or " ") + "|", font=py_font)
        py_w = py_bbox[2] - py_bbox[0]
        top_w = pad_x + 18 + 6 + py_w + pad_x + 6

        cand_items = []
        cand_total_w = pad_x
        if not candidates:
            candidates = ["…"]
        for idx, cand in enumerate(candidates):
            label = f"{idx + 1} {cand}"
            cb = tmp_d.textbbox((0, 0), label, font=font_main)
            cw = cb[2] - cb[0]
            item_w = cw + (14 if idx == selected else 8)
            cand_items.append((idx, cand, cw, item_w))
            cand_total_w += item_w + 5
        cand_total_w += pad_x - 5

        card_w = int(max(188, min(sw - 40, max(top_w, cand_total_w))))
        card_h = 68
    else:
        badge_txt = "</>" if mode == "code" else "EN"
        snip = pinyin[-24:] if len(pinyin) > 24 else pinyin
        sp_bbox = tmp_d.textbbox((0, 0), (snip or " ") + "|", font=font_mono)
        sp_w = sp_bbox[2] - sp_bbox[0]
        badge_w = 30 if mode == "code" else 24
        card_w = int(max(130, min(sw - 40, pad_x + badge_w + 8 + sp_w + pad_x + 4)))
        card_h = 34

    halo_pad = 16
    im = Image.new("RGBA", (card_w + halo_pad * 2, card_h + halo_pad * 2), (0, 0, 0, 0))

    # Soft diffused native OS drop shadow (looks like Win11 Fluent / macOS acrylic floating card)
    shadow = Image.new("RGBA", im.size, (0, 0, 0, 0))
    ImageDraw.Draw(shadow).rounded_rectangle(
        [halo_pad, halo_pad + 3, halo_pad + card_w, halo_pad + card_h + 3],
        radius=11,
        fill=(15, 23, 42, 34 if light_mode else 105),
    )
    im.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(radius=7.0)))

    d = ImageDraw.Draw(im)
    x1, y1, x2, y2 = halo_pad, halo_pad, halo_pad + card_w, halo_pad + card_h

    if light_mode:
        card_bg = (251, 252, 255, 246)
        card_edge = (118, 210, 182, 210) if committed else (196, 208, 228, 220)
        py_col = (30, 41, 59, 255)
        caret_col = (59, 130, 246, 240)
        div_col = (224, 230, 240, 220)
        sel_bg = (218, 246, 236, 252) if committed else (228, 239, 255, 252)
        sel_edge = (110, 212, 180, 190) if committed else (165, 198, 248, 190)
        sel_num = (24, 128, 98, 245) if committed else (52, 108, 210, 245)
        sel_txt = (15, 88, 70, 255) if committed else (22, 66, 156, 255)
        num_col = (148, 163, 184, 235)
        txt_col = (58, 70, 88, 250)
        en_badge_bg = (234, 240, 250, 250)
        en_badge_txt = (52, 92, 168, 250)
    else:
        card_bg = (26, 29, 42, 244)
        card_edge = (82, 196, 164, 190) if committed else (86, 98, 132, 185)
        py_col = (232, 238, 250, 255)
        caret_col = (110, 205, 255, 245)
        div_col = (58, 66, 92, 210)
        sel_bg = (30, 96, 86, 248) if committed else (48, 78, 136, 248)
        sel_edge = (88, 205, 174, 180) if committed else (112, 158, 236, 175)
        sel_num = (146, 236, 208, 245) if committed else (168, 206, 255, 245)
        sel_txt = (248, 255, 252, 255) if committed else (255, 255, 255, 255)
        num_col = (130, 142, 172, 230)
        txt_col = (206, 214, 232, 248)
        en_badge_bg = (44, 52, 76, 248)
        en_badge_txt = (176, 204, 250, 250)

    d.rounded_rectangle([x1, y1, x2, y2], radius=10, fill=card_bg, outline=card_edge, width=1)

    if mode == "zh":
        # Subtle Gemini mini sparkle + crisp proportional pinyin buffer (native Win11 MS Pinyin look)
        draw_sparkle(d, x1 + pad_x + 5, y1 + 16, 5.2, c_accent + (235,))
        py_x, py_y = x1 + pad_x + 17, y1 + 7
        d.text((py_x, py_y), top_py, font=py_font, fill=py_col)
        if blink_on and not committed:
            tb_py = d.textbbox((py_x, py_y), top_py, font=py_font)
            cx = tb_py[2] + 1 if top_py else py_x
            d.line([(cx, py_y + 2), (cx, py_y + 16)], fill=caret_col, width=2)

        div_y = y1 + 31
        d.line([(x1 + 10, div_y), (x2 - 10, div_y)], fill=div_col, width=1)

        cx_cur = x1 + pad_x - 2
        cy_top = div_y + 5
        for idx, cand, cw, item_w in cand_items:
            if cx_cur + item_w > x2 - pad_x + 4:
                break
            if idx == selected:
                d.rounded_rectangle([cx_cur, cy_top, cx_cur + item_w, cy_top + 25], radius=6, fill=sel_bg, outline=sel_edge, width=1)
                d.text((cx_cur + 6, cy_top + 4), f"{idx + 1}", font=font_small, fill=sel_num)
                nb = d.textbbox((0, 0), f"{idx + 1} ", font=font_small)
                d.text((cx_cur + 6 + (nb[2] - nb[0]), cy_top + 2), cand, font=font_main, fill=sel_txt)
            else:
                d.text((cx_cur + 3, cy_top + 4), f"{idx + 1}", font=font_small, fill=num_col)
                nb = d.textbbox((0, 0), f"{idx + 1} ", font=font_small)
                d.text((cx_cur + 3 + (nb[2] - nb[0]), cy_top + 2), cand, font=font_main, fill=txt_col)
            cx_cur += item_w + 5
    else:
        badge_w = 30 if mode == "code" else 24
        bx1, by1, bx2, by2 = x1 + pad_x, y1 + 7, x1 + pad_x + badge_w, y1 + 26
        d.rounded_rectangle([bx1, by1, bx2, by2], radius=5, fill=en_badge_bg)
        d.text((bx1 + 5, by1 + 2), badge_txt, font=font_small, fill=en_badge_txt)

        sp_x, sp_y = bx2 + 8, y1 + 9
        d.text((sp_x, sp_y), snip, font=font_mono, fill=py_col)
        if blink_on:
            tb_sp = d.textbbox((sp_x, sp_y), snip, font=font_mono)
            cx = tb_sp[2] + 1 if snip else sp_x
            d.line([(cx, sp_y + 1), (cx, sp_y + 14)], fill=caret_col, width=2)

    return pil_to_pbgra(im), card_w, card_h, halo_pad


class PersistentLayeredSurface:
    """Zero-allocation persistent 32-bit DIB section for 60 FPS UpdateLayeredWindow."""

    def __init__(self, hwnd: int, w: int, h: int):
        self.hwnd = hwnd
        self.w = w
        self.h = h
        self.hdc_screen = user32.GetDC(0)
        self.hdc_mem = gdi32.CreateCompatibleDC(self.hdc_screen)

        bmi = BITMAPINFO()
        bmi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bmi.bmiHeader.biWidth = w
        bmi.bmiHeader.biHeight = -h
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 32
        bmi.bmiHeader.biCompression = 0

        ppv = ctypes.c_void_p()
        self.hbmp = gdi32.CreateDIBSection(self.hdc_mem, ctypes.byref(bmi), 0, ctypes.byref(ppv), None, 0)
        self.old_bmp = gdi32.SelectObject(self.hdc_mem, self.hbmp)

        # Wrap DIB memory directly as a writable NumPy (h, w, 4) BGRA array (zero copy!)
        buf_type = ctypes.c_uint8 * (w * h * 4)
        self.arr = np.ctypeslib.as_array(buf_type.from_address(ppv.value)).reshape((h, w, 4))

        self.pt_dst = POINT(0, 0)
        self.sz = SIZE(w, h)
        self.pt_src = POINT(0, 0)
        self.blend = BLENDFUNCTION(AC_SRC_OVER, 0, 255, AC_SRC_ALPHA)

    def present(self, master_alpha: float = 1.0):
        self.blend.SourceConstantAlpha = max(0, min(255, int(round(master_alpha * 255))))
        user32.UpdateLayeredWindow(
            self.hwnd, self.hdc_screen, ctypes.byref(self.pt_dst), ctypes.byref(self.sz),
            self.hdc_mem, ctypes.byref(self.pt_src), 0, ctypes.byref(self.blend), ULW_ALPHA
        )

    def close(self):
        try:
            gdi32.SelectObject(self.hdc_mem, self.old_bmp)
            gdi32.DeleteObject(self.hbmp)
            gdi32.DeleteDC(self.hdc_mem)
            user32.ReleaseDC(0, self.hdc_screen)
        except Exception:
            pass


def _minimum_jerk(t: float) -> float:
    """Human arm/hand minimum-jerk S-curve (zero velocity & zero acceleration at both ends)."""
    t = max(0.0, min(1.0, t))
    return t * t * t * (10.0 + t * (-15.0 + 6.0 * t))


def _make_bezier_path(x0: float, y0: float, x1: float, y1: float) -> tuple[tuple[float, float], tuple[float, float], float]:
    """Compute organic curved cubic Bezier control points & Fitts's-Law duration for a human-like mouse glide."""
    dx, dy = x1 - x0, y1 - y0
    dist = math.hypot(dx, dy)
    if dist < 4.0:
        return (x0, y0), (x1, y1), 0.14
    # Perpendicular unit vector for subtle natural hand-sweep arc
    nx, ny = -dy / dist, dx / dist
    # Bow direction alternates gently based on travel direction so it feels organic & balanced
    sign = 1.0 if (dx + dy * 0.5) >= 0 else -1.0
    bow = max(8.0, min(46.0, dist * 0.11)) * sign
    p1 = (x0 + dx * 0.30 + nx * bow, y0 + dy * 0.30 + ny * bow)
    p2 = (x0 + dx * 0.72 + nx * (bow * 0.55), y0 + dy * 0.72 + ny * (bow * 0.55))
    # Fitts's Law adaptive duration: unhurried, graceful, readable
    dur = max(0.36, min(0.82, 0.32 + 0.17 * math.log2(1.0 + dist / 110.0)))
    return p1, p2, dur


def _eval_bezier(
    p0: tuple[float, float],
    p1: tuple[float, float],
    p2: tuple[float, float],
    p3: tuple[float, float],
    s: float,
) -> tuple[float, float]:
    u = 1.0 - s
    u2, s2 = u * u, s * s
    u3, s3 = u2 * u, s2 * s
    x = u3 * p0[0] + 3.0 * u2 * s * p1[0] + 3.0 * u * s2 * p2[0] + s3 * p3[0]
    y = u3 * p0[1] + 3.0 * u2 * s * p1[1] + 3.0 * u * s2 * p2[1] + s3 * p3[1]
    return x, y


def _detect_target_fps(max_fps: int = 140) -> int:
    """Query the primary monitor's native refresh rate via Win32 EnumDisplaySettings, capped at max_fps (140)."""
    try:
        dev = win32api.EnumDisplaySettings(None, win32con.ENUM_CURRENT_SETTINGS)
        hz = int(getattr(dev, "DisplayFrequency", 60) or 60)
        if hz >= 30:
            return max(60, min(max_fps, hz))
    except Exception:
        pass
    return max_fps


def run_overlay(state_file: str, abort_file: str):
    # Enable Windows 1ms high-resolution timer so high-FPS pacing (up to 140 FPS) never stutters!
    if winmm is not None:
        try:
            winmm.timeBeginPeriod(1)
        except Exception:
            pass

    target_fps = _detect_target_fps(max_fps=140)
    sw = user32.GetSystemMetrics(0)
    # IMPORTANT: one pixel shorter than the monitor. A topmost window that exactly covers the monitor
    # is treated by Windows as a "fullscreen app": the taskbar auto-hides / glitches (black bar) and
    # shell z-order gets shuffled. Staying 1px short avoids that detection entirely.
    sh = user32.GetSystemMetrics(1) - 1

    wc = win32gui.WNDCLASS()
    wc.hInstance = win32api.GetModuleHandle(None)
    wc.lpszClassName = f"GeminiAuroraOverlay_{os.getpid()}"
    wc.lpfnWndProc = win32gui.DefWindowProc
    cls_atom = win32gui.RegisterClass(wc)

    ex_style = (
        win32con.WS_EX_LAYERED
        | win32con.WS_EX_TRANSPARENT
        | win32con.WS_EX_TOPMOST
        | win32con.WS_EX_TOOLWINDOW
        | win32con.WS_EX_NOACTIVATE
    )
    hwnd = win32gui.CreateWindowEx(
        ex_style, cls_atom, "GeminiAuroraOverlay",
        win32con.WS_POPUP, 0, 0, sw, sh, 0, 0, wc.hInstance, None
    )
    win32gui.ShowWindow(hwnd, win32con.SW_SHOWNOACTIVATE)

    # Bind fast non-blocking localhost UDP IPC socket (zero NTFS file locks!)
    udp_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    udp_sock.bind(("127.0.0.1", 0))
    udp_sock.setblocking(False)
    udp_port = udp_sock.getsockname()[1]
    port_file = state_file + ".port"
    try:
        with open(port_file, "w", encoding="utf-8") as pf:
            pf.write(str(udp_port))
    except Exception:
        pass

    try:
        font_pill = ImageFont.truetype(r"C:\Windows\Fonts\msyh.ttc", 12)
        font_ime_main = ImageFont.truetype(r"C:\Windows\Fonts\msyh.ttc", 15)
        font_ime_small = ImageFont.truetype(r"C:\Windows\Fonts\msyh.ttc", 12)
        font_ime_mono = ImageFont.truetype(r"C:\Windows\Fonts\consola.ttf", 14)
        try:
            font_ime_pinyin = ImageFont.truetype(r"C:\Windows\Fonts\segoeui.ttf", 14)
        except Exception:
            font_ime_pinyin = ImageFont.truetype(r"C:\Windows\Fonts\msyh.ttc", 14)
    except Exception:
        font_pill = ImageFont.load_default()
        font_ime_main = font_pill
        font_ime_small = font_pill
        font_ime_mono = font_pill
        font_ime_pinyin = font_pill

    # Pre-bake 24 Gemini cursor phase sprites once (~110ms total, 0.005ms per frame afterwards!)
    cursor_cache = [pil_to_pbgra(build_cursor_sprite(i / 24.0)) for i in range(24)]

    surface = PersistentLayeredSurface(hwnd, sw, sh)

    state = {
        "active": True,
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
    last_mtime = 0.0
    cur_x, cur_y = sw / 2.0, sh / 2.0
    tgt_x, tgt_y = cur_x, cur_y
    has_cursor = False
    cursor_alpha = 0.0
    # Curved Bezier minimum-jerk trajectory state + velocity trail history
    path_active = False
    path_p0 = (cur_x, cur_y)
    path_p1 = (cur_x, cur_y)
    path_p2 = (cur_x, cur_y)
    path_p3 = (cur_x, cur_y)
    path_t0 = 0.0
    path_dur = 0.45
    cursor_trail: list[tuple[float, float]] = []
    ime_x, ime_y = sw / 2.0, sh / 2.0
    ime_tgt_x, ime_tgt_y = ime_x, ime_y
    has_ime_pos = False
    ime_alpha = 0.0
    last_ime_draw_pos = (0, 0)
    ripple_start = -10.0
    ripple_pos = None
    last_click_ts = 0.0
    phase = 0.0

    # Render caches
    border_base = np.zeros((sh, sw, 4), dtype=np.uint8)
    last_border_rect = None
    last_border_frame = -10
    pill_cache = None
    last_pill_key = None
    ime_cache = None
    last_ime_key = None

    def apply_incoming(data: dict):
        nonlocal cur_x, cur_y, tgt_x, tgt_y, has_cursor
        nonlocal path_active, path_p0, path_p1, path_p2, path_p3, path_t0, path_dur
        nonlocal ime_x, ime_y, ime_tgt_x, ime_tgt_y, has_ime_pos
        nonlocal last_click_ts, ripple_start, ripple_pos
        state.update(data)
        cur = state.get("cursor")
        if cur and len(cur) == 2:
            nx, ny = float(cur[0]), float(cur[1])
            if not has_cursor:
                cur_x, cur_y = nx, ny
                tgt_x, tgt_y = nx, ny
                has_cursor = True
                path_active = False
            elif math.hypot(nx - tgt_x, ny - tgt_y) >= 1.5:
                tgt_x, tgt_y = nx, ny
                p1, p2, auto_dur = _make_bezier_path(cur_x, cur_y, nx, ny)
                req_dur = float(state.get("cursor_duration") or 0.0)
                path_p0 = (cur_x, cur_y)
                path_p1 = p1
                path_p2 = p2
                path_p3 = (nx, ny)
                path_t0 = time.perf_counter()
                path_dur = max(0.26, min(1.4, req_dur)) if req_dur > 0.05 else auto_dur
                path_active = True
        cts = float(state.get("click_ts") or 0.0)
        if cts > last_click_ts and state.get("click_pos"):
            last_click_ts = cts
            ripple_start = time.perf_counter()
            ripple_pos = (float(state["click_pos"][0]), float(state["click_pos"][1]))
        ime_data = state.get("ime")
        if isinstance(ime_data, dict) and ime_data.get("visible") and ime_data.get("pos"):
            ip = ime_data["pos"]
            if len(ip) == 2:
                if not has_ime_pos:
                    ime_x, ime_y = float(ip[0]), float(ip[1])
                    has_ime_pos = True
                ime_tgt_x, ime_tgt_y = float(ip[0]), float(ip[1])
        elif not (isinstance(ime_data, dict) and ime_data.get("visible")):
            has_ime_pos = False

    frame_idx = 0
    target_dt = 1.0 / float(target_fps)
    border_interval = max(6, int(target_fps / 12))
    pill_interval = max(6, int(target_fps / 10))
    ime_phase_interval = max(8, int(target_fps / 8))
    trail_cap = 6 if target_fps >= 100 else 4
    t_prev = time.perf_counter()
    master_alpha = 0.0
    closing = False

    try:
        while True:
            t_frame_start = time.perf_counter()
            dt = min(0.05, max(0.002, t_frame_start - t_prev))
            t_prev = t_frame_start

            win32gui.PumpWaitingMessages()

            # 60Hz global ESC kill switch
            if win32api.GetAsyncKeyState(win32con.VK_ESCAPE) & 0x8000:
                try:
                    with open(abort_file, "w", encoding="utf-8") as f:
                        json.dump({"aborted": True, "ts": time.time(), "reason": "User pressed ESC"}, f)
                except Exception:
                    pass
                break

            # 1. Drain all pending UDP state packets (0.05ms, zero contention!)
            while True:
                try:
                    pkt, _ = udp_sock.recvfrom(65535)
                    apply_incoming(json.loads(pkt.decode("utf-8")))
                except BlockingIOError:
                    break
                except Exception:
                    break

            # 2. Fallback file check (every 6th frame / ~10Hz) for quit or legacy callers
            if frame_idx % 6 == 0:
                try:
                    if os.path.exists(state_file):
                        mt = os.path.getmtime(state_file)
                        if mt != last_mtime:
                            last_mtime = mt
                            with open(state_file, "r", encoding="utf-8") as f:
                                apply_incoming(json.load(f))
                except Exception:
                    pass

            if state.get("quit"):
                closing = True

            # Smooth zero-CPU hardware DWM bloom-in (220ms) & dissolve-out (200ms)
            if closing:
                master_alpha = max(0.0, master_alpha - dt * 5.2)
                if master_alpha <= 0.01:
                    break
            else:
                master_alpha = min(1.0, master_alpha + dt * 4.8)

            # 3. Live pixel-accurate DWM window rect tracking + Z-order occlusion
            th = int(state.get("target_hwnd") or 0)
            if th and win32gui.IsWindow(th):
                live_rect = get_dwm_window_rect(th)   # None when minimized / hidden -> draw nothing on it
                target_hidden = live_rect is None
                occluders = [] if target_hidden else get_occluders(th, hwnd, sw, sh)
            else:
                th = 0
                live_rect = state.get("target_rect")
                target_hidden = False
                occluders = []

            # 4. Frame-rate-independent smooth 60Hz curved minimum-jerk motion
            phase = (phase + dt * 0.05) % 1.0
            cur_speed = 0.0
            if has_cursor:
                prev_cx, prev_cy = cur_x, cur_y
                if path_active:
                    u = (t_frame_start - path_t0) / max(0.05, path_dur)
                    if u >= 1.0:
                        cur_x, cur_y = path_p3
                        path_active = False
                    else:
                        s = _minimum_jerk(u)
                        cur_x, cur_y = _eval_bezier(path_p0, path_p1, path_p2, path_p3, s)
                cur_speed = math.hypot(cur_x - prev_cx, cur_y - prev_cy) / max(0.004, dt)
                if cur_speed > 95.0:
                    cursor_trail.append((cur_x, cur_y))
                    if len(cursor_trail) > trail_cap:
                        cursor_trail.pop(0)
                elif cursor_trail:
                    cursor_trail.pop(0)
            if has_ime_pos:
                alpha_i = 1.0 - math.exp(-14.0 * dt)
                ime_x += (ime_tgt_x - ime_x) * alpha_i
                ime_y += (ime_tgt_y - ime_y) * alpha_i
                if abs(ime_tgt_x - ime_x) < 0.35:
                    ime_x = ime_tgt_x
                if abs(ime_tgt_y - ime_y) < 0.35:
                    ime_y = ime_tgt_y

            # 5. Rebuild border base only on window move or ~12Hz (zero frame-time spikes at 140 FPS!)
            rect_tuple = ("hidden",) if target_hidden else (tuple(live_rect) if live_rect else None)
            if rect_tuple != last_border_rect or (frame_idx - last_border_frame) >= border_interval:
                if target_hidden:
                    border_base = np.zeros((sh, sw, 4), dtype=np.uint8)
                else:
                    border_base = build_border_layer(sw, sh, phase, live_rect)
                last_border_rect = rect_tuple
                last_border_frame = frame_idx

            # Start frame from cached border base (0.4ms memcpy!)
            np.copyto(surface.arr, border_base)

            # 6. Compact status whisper pill (tucked inside target window's top edge)
            light_mode = (str(state.get("theme") or "light").lower() != "dark")
            status_str = str(state.get("status") or "Gemini 正在后台协助操作")
            pill_anchor = live_rect if (th and live_rect) else None
            if not target_hidden:
                pill_key = (status_str, frame_idx // pill_interval, tuple(pill_anchor) if pill_anchor else None, light_mode)
                if pill_key != last_pill_key or pill_cache is None:
                    pill_cache = build_pill_sprite(sw, phase, status_str, font_pill, pill_anchor, light_mode=light_mode)
                    last_pill_key = pill_key
                blit_over(surface.arr, pill_cache[0], pill_cache[1], pill_cache[2])

            # 7. Radial click ripple (60Hz smooth expansion)
            if ripple_pos is not None:
                r_prog = (t_frame_start - ripple_start) / 0.55
                if 0.0 <= r_prog < 1.0:
                    rip_arr, rip_half = build_ripple_sprite(phase, r_prog)
                    blit_over(surface.arr, rip_arr, int(ripple_pos[0]) - rip_half, int(ripple_pos[1]) - rip_half)
                else:
                    ripple_pos = None

            # 8. Virtual IME Candidate Bar with silky 150ms fade-in / fade-out
            ime_state = state.get("ime") if isinstance(state.get("ime"), dict) else None
            ime_want_vis = bool(ime_state and ime_state.get("visible") and has_ime_pos and not target_hidden)
            if ime_want_vis:
                ime_alpha = min(1.0, ime_alpha + dt * 7.5)
                blink_on = (math.sin(t_frame_start * 6.0) >= -0.15)
                ime_key = (
                    ime_state.get("mode"),
                    ime_state.get("pinyin"),
                    tuple(ime_state.get("candidates") or ()),
                    ime_state.get("selected"),
                    bool(ime_state.get("committed")),
                    blink_on,
                    light_mode,
                    frame_idx // ime_phase_interval,
                )
                if ime_key != last_ime_key or ime_cache is None:
                    ime_cache = build_ime_sprite(
                        sw, sh, phase, ime_state, blink_on,
                        font_ime_main, font_ime_small, font_ime_mono,
                        light_mode=light_mode,
                        font_pinyin=font_ime_pinyin,
                    )
                    last_ime_key = ime_key
                ime_arr, card_w, card_h, halo_pad = ime_cache
                ax, ay = int(round(ime_x)), int(round(ime_y))
                x1 = max(14, min(sw - card_w - 14, ax - 8))
                y1 = ay + 8
                if y1 + card_h > sh - 18:
                    y1 = max(62, ay - card_h - 24)
                y1 = max(44, min(sh - card_h - 14, y1))
                last_ime_draw_pos = (x1 - halo_pad, y1 - halo_pad)
                blit_over(surface.arr, ime_arr, last_ime_draw_pos[0], last_ime_draw_pos[1], opacity=ime_alpha)
            else:
                ime_alpha = max(0.0, ime_alpha - dt * 7.0)
                if ime_alpha > 0.02 and ime_cache is not None:
                    blit_over(surface.arr, ime_cache[0], last_ime_draw_pos[0], last_ime_draw_pos[1], opacity=ime_alpha)
                elif ime_alpha <= 0.02:
                    ime_cache = None
                    last_ime_key = None

            # 9. Pre-baked solid-delta Gemini virtual cursor + subtle velocity-reactive motion trail
            cur_want_vis = bool(has_cursor and state.get("cursor_visible", True) and not target_hidden)
            if cur_want_vis:
                cursor_alpha = min(1.0, cursor_alpha + dt * 6.5)
            else:
                cursor_alpha = max(0.0, cursor_alpha - dt * 5.0)
            if cursor_alpha > 0.02 and has_cursor:
                c_idx = int((phase * 24) % 24)
                c_spr = cursor_cache[c_idx]
                if cursor_trail:
                    n_tr = len(cursor_trail)
                    for idx_t, (tx_tr, ty_tr) in enumerate(cursor_trail):
                        tr_op = cursor_alpha * (0.06 + 0.14 * ((idx_t + 1) / (n_tr + 1)))
                        blit_over(surface.arr, c_spr, int(round(tx_tr)) - 12, int(round(ty_tr)) - 10, opacity=tr_op)
                blit_over(surface.arr, c_spr, int(round(cur_x)) - 12, int(round(cur_y)) - 10, opacity=cursor_alpha)

            # 10. Z-order occlusion: erase every pixel covered by a window stacked above the target,
            #     so effects show only where the target window (and its surroundings) is actually visible.
            for (ol, ot, orr, ob) in occluders:
                surface.arr[ot:ob, ol:orr] = 0

            surface.present(master_alpha=master_alpha * master_alpha * (3.0 - 2.0 * master_alpha))
            frame_idx += 1

            # Precision high-FPS (up to 140 FPS) hybrid sleep + sub-ms spin wait
            next_frame_t = t_frame_start + target_dt
            rem = next_frame_t - time.perf_counter()
            if rem > 0.0022:
                time.sleep(rem - 0.0016)
            while time.perf_counter() < next_frame_t:
                pass
    finally:
        if winmm is not None:
            try:
                winmm.timeEndPeriod(1)
            except Exception:
                pass
        surface.close()
        try:
            udp_sock.close()
        except Exception:
            pass
        try:
            if os.path.exists(port_file):
                os.remove(port_file)
        except Exception:
            pass
        try:
            win32gui.DestroyWindow(hwnd)
        except Exception:
            pass


if __name__ == "__main__":
    if len(sys.argv) < 3:
        sys.exit(1)
    run_overlay(sys.argv[1], sys.argv[2])
