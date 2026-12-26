#!/usr/bin/env python3
"""Gemini Aurora Liquid-Glass Overlay v5 — Ultra-Fluid 140 FPS Dirty-Rect Compositor + DWM VSync.

Performance & Fluidity breakthroughs over v4:
- Procedural 4-Strip Aurora Border Engine: pre-bakes Win11 8px-rounded halo alpha masks ONCE per window size,
  then shades only the 4 thin perimeter strips in pure vectorized NumPy (<0.6ms vs 62.9ms — >100x faster!)
  delivering true continuous 60-140 FPS flowing aurora with ZERO multi-frame stutter spikes!
- Dirty-Rect Incremental Compositor + Win32 UpdateLayeredWindowIndirect (prcDirty):
  clears, composites, and uploads ONLY changed screen regions instead of copying 8.3MB 140 times/sec!
- Dual Cursor Kinematics:
  - 'glide': 4x-supersampled solid-delta cursor on curved Cubic Bezier + Minimum-Jerk S-curve
  - 'track': critically-damped zero-reset 140Hz live tracking for buttery smooth drags & viewport orbits
  - Time-based smooth trail decay (identical silky tail at 60Hz, 120Hz, and 140Hz)
- Smart Event-Driven Z-Order Occlusion (30Hz + instant trigger on foreground/rect change)
- DWM Hardware VSync (DwmFlush) + winmm 1ms precision hybrid fallback for tear-free, jitter-free motion.
"""
import ctypes
from ctypes import wintypes
import json
import math
import os
import socket
import sys
import threading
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
DWMWA_CLOAKED = 14
LWA_ALPHA = 0x2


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


class UPDATELAYEREDWINDOWINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("hdcDst", wintypes.HDC),
        ("pptDst", ctypes.POINTER(POINT)),
        ("psize", ctypes.POINTER(SIZE)),
        ("hdcSrc", wintypes.HDC),
        ("pptSrc", ctypes.POINTER(POINT)),
        ("crKey", wintypes.COLORREF),
        ("pblend", ctypes.POINTER(BLENDFUNCTION)),
        ("dwFlags", wintypes.DWORD),
        ("prcDirty", ctypes.POINTER(wintypes.RECT)),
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

# Pre-baked 1024-entry BGR lookup table for instant vectorized 1D aurora gradient shading
_LUT_N = 1024
_BGR_LUT = np.zeros((_LUT_N, 3), dtype=np.uint16)


def _init_bgr_lut():
    n = len(GEMINI_STOPS)
    for k in range(_LUT_N):
        pos = (k / float(_LUT_N)) * n
        i0 = int(pos) % n
        i1 = (i0 + 1) % n
        f = pos - int(pos)
        c0, c1 = GEMINI_STOPS[i0], GEMINI_STOPS[i1]
        r = int(round(c0[0] + (c1[0] - c0[0]) * f))
        g = int(round(c0[1] + (c1[1] - c0[1]) * f))
        b = int(round(c0[2] + (c1[2] - c0[2]) * f))
        _BGR_LUT[k] = (b, g, r)


_init_bgr_lut()


def lerp_rgb(t: float) -> tuple[int, int, int]:
    idx = int((t % 1.0) * _LUT_N) % _LUT_N
    b, g, r = _BGR_LUT[idx]
    return (int(r), int(g), int(b))


def pil_to_pbgra(im: Image.Image) -> np.ndarray:
    """Convert PIL RGBA image into premultiplied BGRA uint8 NumPy array (via optional Rust PyO3 or fused NumPy)."""
    try:
        from kernel import native_accel
        return native_accel.fast_pil_to_pbgra(im)
    except Exception:
        arr = np.asarray(im, dtype=np.uint8)
        al = arr[:, :, 3:4].astype(np.uint16)
        out = np.empty_like(arr)
        out[:, :, 0:1] = ((arr[:, :, 2:3].astype(np.uint16) * al + 127) // 255).astype(np.uint8)
        out[:, :, 1:2] = ((arr[:, :, 1:2].astype(np.uint16) * al + 127) // 255).astype(np.uint8)
        out[:, :, 2:3] = ((arr[:, :, 0:1].astype(np.uint16) * al + 127) // 255).astype(np.uint8)
        out[:, :, 3:4] = arr[:, :, 3:4]
        return out


def blit_over(
    canvas_bgra: np.ndarray,
    sprite_pbgra: np.ndarray,
    x: int,
    y: int,
    opacity: float = 1.0,
    dirty_list: list[tuple[int, int, int, int]] | None = None,
):
    """Fast vectorized premultiplied-alpha Porter-Duff OVER blit; records tight dirty bbox."""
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
    roi[:] = src + ((roi.astype(np.uint16) * inv_a) >> 8).astype(np.uint8)
    if dirty_list is not None:
        dirty_list.append((x1, y1, x2, y2))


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


def _is_cloaked(hwnd: int) -> bool:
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
    """Collect on-screen window rects stacked ABOVE the target window for exact Z-order clipping."""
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


class FastAuroraBorder:
    """Ultra-fast 4-strip procedural aurora border (<0.6ms/frame at 1080p vs 62.9ms full-frame PIL!).

    Pre-bakes the rounded-rect halo + crisp 2px rim alpha masks ONCE whenever the target window rect changes,
    then shades ONLY the 4 thin perimeter strips with a vectorized 1D BGR LUT at full 60-140 FPS!
    """

    def __init__(self, sw: int, sh: int):
        self.sw = sw
        self.sh = sh
        self.pad = 16
        self.rect_key = None
        # Each strip: (x1, y1, x2, y2, alpha_u16_2d, phase_idx_1d_or_2d, is_horizontal)
        self.strips: list[tuple[int, int, int, int, np.ndarray, np.ndarray, bool]] = []

    def _rebuild_masks(self, rect: list[int] | None):
        sw, sh, pad = self.sw, self.sh, self.pad
        if rect:
            l = max(2, min(sw - 24, int(rect[0])))
            t = max(2, min(sh - 24, int(rect[1])))
            r = max(l + 24, min(sw - 3, int(rect[2])))
            b = max(t + 24, min(sh - 3, int(rect[3])))
            rad = 8
            rim_a = 128
            halo_a = 68
        else:
            l, t, r, b = 2, 2, sw - 3, sh - 3
            rad = 4
            rim_a = 110
            halo_a = 60

        # Tight bounding box around the border (never bigger than monitor)
        bx1 = max(0, l - pad)
        by1 = max(0, t - pad)
        bx2 = min(sw, r + pad + 1)
        by2 = min(sh, b + pad + 1)
        bw = bx2 - bx1
        bh = by2 - by1
        if bw <= 4 or bh <= 4:
            self.strips = []
            return

        # Bake alpha mask ONCE using quarter-res blur for outer halo + crisp 2px Win11 rounded rim
        qw, qh = max(16, bw // 4), max(16, bh // 4)
        rl, rt, rr, rb = l - bx1, t - by1, r - bx1, b - by1
        halo_q = Image.new("L", (qw, qh), 0)
        ImageDraw.Draw(halo_q).rounded_rectangle(
            [rl // 4, rt // 4, rr // 4, rb // 4],
            radius=max(1, rad // 4),
            outline=halo_a,
            width=2,
        )
        halo_q = halo_q.filter(ImageFilter.GaussianBlur(radius=3.0))
        mask_im = halo_q.resize((bw, bh), Image.BILINEAR)

        rim_im = Image.new("L", (bw, bh), 0)
        ImageDraw.Draw(rim_im).rounded_rectangle([rl, rt, rr, rb], radius=rad, outline=rim_a, width=2)
        mask_arr = np.maximum(np.asarray(mask_im, dtype=np.uint8), np.asarray(rim_im, dtype=np.uint8))

        # Slice into 4 non-overlapping thin strips covering ONLY the glowing perimeter (~5% of pixels!)
        band = min(pad + 14, bw // 2, bh // 2)
        self.strips = []

        # 1. Top strip (full width of bbox, height = band)
        th_s = min(band, bh)
        if th_s > 0:
            a_top = mask_arr[0:th_s, 0:bw].astype(np.uint16)
            idx_top = (np.linspace(0.0, 0.25, bw, endpoint=False) * _LUT_N).astype(np.int32)
            self.strips.append((bx1, by1, bx2, by1 + th_s, a_top, idx_top, True))

        # 2. Bottom strip (full width of bbox, height = band)
        by_bot = max(th_s, bh - band)
        if bh > by_bot:
            a_bot = mask_arr[by_bot:bh, 0:bw].astype(np.uint16)
            idx_bot = (np.linspace(0.75, 0.50, bw, endpoint=False) * _LUT_N).astype(np.int32)
            self.strips.append((bx1, by1 + by_bot, bx2, by2, a_bot, idx_bot, True))

        # 3 & 4. Left and Right strips (middle vertical span only, zero overlap with top/bottom!)
        mid_h = by_bot - th_s
        if mid_h > 0:
            lw_s = min(band, bw // 2)
            if lw_s > 0:
                a_left = mask_arr[th_s:by_bot, 0:lw_s].astype(np.uint16)
                idx_left = (np.linspace(1.0, 0.75, mid_h, endpoint=False) * _LUT_N).astype(np.int32)
                self.strips.append((bx1, by1 + th_s, bx1 + lw_s, by1 + by_bot, a_left, idx_left, False))

            rx_rel = max(lw_s, bw - band)
            if bw > rx_rel:
                a_right = mask_arr[th_s:by_bot, rx_rel:bw].astype(np.uint16)
                idx_right = (np.linspace(0.25, 0.50, mid_h, endpoint=False) * _LUT_N).astype(np.int32)
                self.strips.append((bx1 + rx_rel, by1 + th_s, bx2, by1 + by_bot, a_right, idx_right, False))

    def render_into(
        self,
        canvas_bgra: np.ndarray,
        phase: float,
        rect: list[int] | None,
        hidden: bool,
        dirty_list: list[tuple[int, int, int, int]],
    ):
        key = ("hidden",) if hidden else (tuple(rect) if rect else ("screen",))
        if key != self.rect_key:
            self.rect_key = key
            if hidden:
                self.strips = []
            else:
                self._rebuild_masks(rect)

        if not self.strips:
            return

        # Subtle calm breathing amplitude (±6%)
        pulse_u16 = int(round((0.94 + 0.06 * math.sin(phase * 4.0 * math.pi)) * 256))
        ph_off = int((phase % 1.0) * _LUT_N)

        for (x1, y1, x2, y2, a_mask, base_idx, is_horiz) in self.strips:
            lut_idx = (base_idx + ph_off) & (_LUT_N - 1)
            bgr = _BGR_LUT[lut_idx]  # (W, 3) or (H, 3) uint16
            a_eff = (a_mask * pulse_u16) >> 8  # (sh, sw) uint16 in 0..255
            roi = canvas_bgra[y1:y2, x1:x2]
            if is_horiz:
                # Broadcast (1, W, 3) * (H, W, 1) >> 8
                roi[:, :, :3] = ((bgr[None, :, :] * a_eff[:, :, None]) >> 8).astype(np.uint8)
            else:
                # Broadcast (H, 1, 3) * (H, W, 1) >> 8
                roi[:, :, :3] = ((bgr[:, None, :] * a_eff[:, :, None]) >> 8).astype(np.uint8)
            roi[:, :, 3] = a_eff.astype(np.uint8)
            dirty_list.append((x1, y1, x2, y2))


def _rounded_polyline_pts(verts: list[tuple[float, float]], radii: list[float], arc_steps: int = 10) -> list[tuple[float, float]]:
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

    glow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    c_glow = lerp_rgb(phase + 0.18)
    glow_fill = Image.new("RGBA", (W, H), c_glow + (135,))
    glow.paste(glow_fill, (0, 0), body_mask)
    glow = glow.filter(ImageFilter.GaussianBlur(radius=3.6 * S))
    im.alpha_composite(glow)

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


def build_pill_sprite(
    sw: int,
    phase: float,
    status: str,
    font_pill: ImageFont.FreeTypeFont,
    anchor_rect: list[int] | None = None,
    light_mode: bool = True,
    progress: float = -1.0,
) -> tuple[np.ndarray, int, int]:
    pill_text = f"{status} · ESC 终止"
    tmp_d = ImageDraw.Draw(Image.new("RGBA", (1, 1)))
    bbox = tmp_d.textbbox((0, 0), pill_text, font=font_pill)
    tw = bbox[2] - bbox[0]
    pill_w = min(sw - 120, tw + 46)
    pill_h = 26
    pad = 8
    im = Image.new("RGBA", (pill_w + pad * 2, pill_h + pad * 2), (0, 0, 0, 0))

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

    # Optional subtle 2px Gemini progress whisper bar along bottom of pill
    if 0.0 <= progress <= 1.0:
        bar_x1 = pad + 14
        bar_w = max(8, int((pill_w - 28) * progress))
        bar_y = pad + pill_h - 3
        c_bar = lerp_rgb(phase + 0.12)
        d.rounded_rectangle([bar_x1, bar_y, bar_x1 + bar_w, bar_y + 2], radius=1, fill=c_bar + (215,))

    if anchor_rect:
        al, at, ar, _ab = anchor_rect
        cx = (al + ar) // 2
        px = max(al + 12 - pad, min(ar - pill_w - 150 - pad, cx - pill_w // 2 - pad))
        if px < al + 8 - pad:
            px = al + 8 - pad
        py = at + 6 - pad
    else:
        px = (sw - pill_w) // 2 - pad
        py = 10 - pad
    return pil_to_pbgra(im), px, py


def build_reticle_sprite(rect: list[int], phase: float, prog: float) -> tuple[np.ndarray, int, int]:
    """Build sleek 4-corner Gemini Target Lock Reticle that contracts softly onto a target control."""
    x1, y1, x2, y2 = int(rect[0]), int(rect[1]), int(rect[2]), int(rect[3])
    rw = max(14, min(1400, x2 - x1))
    rh = max(14, min(700, y2 - y1))
    # Smooth ease-out contraction + fade out
    ease = 1.0 - (1.0 - min(1.0, prog / 0.45)) ** 3
    expand = int(round((1.0 - ease) * 9))
    fade = 1.0 if prog < 0.55 else max(0.0, 1.0 - (prog - 0.55) / 0.45)
    alpha_main = int(225 * fade)
    alpha_fill = int(26 * fade)

    pad = 14
    w = rw + pad * 2
    h = rh + pad * 2
    im = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)

    bx1 = pad - expand
    by1 = pad - expand
    bx2 = pad + rw + expand
    by2 = pad + rh + expand

    c1 = lerp_rgb(phase)
    c2 = lerp_rgb(phase + 0.38)
    d.rounded_rectangle([bx1, by1, bx2, by2], radius=6, fill=c1 + (alpha_fill,), outline=c1 + (int(alpha_main * 0.45),), width=1)

    clen = max(6, min(16, min(rw, rh) // 3))
    # 4 crisp corner brackets
    for (cx, cy, sx, sy, col) in (
        (bx1, by1, 1, 1, c1),
        (bx2, by1, -1, 1, c2),
        (bx1, by2, 1, -1, c2),
        (bx2, by2, -1, -1, c1),
    ):
        d.line([(cx, cy), (cx + sx * clen, cy)], fill=col + (alpha_main,), width=2)
        d.line([(cx, cy), (cx, cy + sy * clen)], fill=col + (alpha_main,), width=2)

    return pil_to_pbgra(im), x1 - pad, y1 - pad


def build_ripple_sprite(phase: float, ripple_prog: float) -> tuple[np.ndarray, int]:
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
    mode = str(ime.get("mode") or "zh")
    pinyin = str(ime.get("pinyin") or "")
    candidates = [str(c) for c in (ime.get("candidates") or []) if str(c).strip()][:5]
    selected = int(ime.get("selected") or 0)
    committed = bool(ime.get("committed"))
    py_font = font_pinyin or font_main

    pad_x = 12
    c_accent = (34, 184, 148) if committed else lerp_rgb(phase + 0.25)
    tmp_d = ImageDraw.Draw(Image.new("RGBA", (1, 1)))

    if mode == "zh_inline":
        # Compact single-row candidate-only Liquid-Glass bar glued right under the real inline pinyin in the textbox!
        cand_items = []
        cand_total_w = pad_x + 18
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
        card_w = int(max(168, min(sw - 40, cand_total_w)))
        card_h = 36
    elif mode == "zh":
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

    if mode == "zh_inline":
        draw_sparkle(d, x1 + pad_x + 4, y1 + card_h / 2, 5.0, c_accent + (235,))
        cx_cur = x1 + pad_x + 16
        cy_top = y1 + 5
        for idx, cand, cw, item_w in cand_items:
            if cx_cur + item_w > x2 - pad_x + 4:
                break
            if idx == selected:
                d.rounded_rectangle([cx_cur, cy_top, cx_cur + item_w, cy_top + 26], radius=6, fill=sel_bg, outline=sel_edge, width=1)
                d.text((cx_cur + 6, cy_top + 4), f"{idx + 1}", font=font_small, fill=sel_num)
                nb = d.textbbox((0, 0), f"{idx + 1} ", font=font_small)
                d.text((cx_cur + 6 + (nb[2] - nb[0]), cy_top + 2), cand, font=font_main, fill=sel_txt)
            else:
                d.text((cx_cur + 3, cy_top + 4), f"{idx + 1}", font=font_small, fill=num_col)
                nb = d.textbbox((0, 0), f"{idx + 1} ", font=font_small)
                d.text((cx_cur + 3 + (nb[2] - nb[0]), cy_top + 2), cand, font=font_main, fill=txt_col)
            cx_cur += item_w + 5
    elif mode == "zh":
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
    """Zero-allocation persistent 32-bit DIB section supporting Win32 dirty-rect UpdateLayeredWindowIndirect."""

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

        buf_type = ctypes.c_uint8 * (w * h * 4)
        self.arr = np.ctypeslib.as_array(buf_type.from_address(ppv.value)).reshape((h, w, 4))
        self.arr[:] = 0

        self.pt_dst = POINT(0, 0)
        self.sz = SIZE(w, h)
        self.pt_src = POINT(0, 0)
        self.blend = BLENDFUNCTION(AC_SRC_OVER, 0, 255, AC_SRC_ALPHA)
        self._dirty_rc = wintypes.RECT(0, 0, w, h)
        self._ulwi = UPDATELAYEREDWINDOWINFO()
        self._ulwi.cbSize = ctypes.sizeof(UPDATELAYEREDWINDOWINFO)
        self._ulwi.hdcDst = self.hdc_screen
        self._ulwi.pptDst = ctypes.pointer(self.pt_dst)
        self._ulwi.psize = ctypes.pointer(self.sz)
        self._ulwi.hdcSrc = self.hdc_mem
        self._ulwi.pptSrc = ctypes.pointer(self.pt_src)
        self._ulwi.crKey = 0
        self._ulwi.pblend = ctypes.pointer(self.blend)
        self._ulwi.dwFlags = ULW_ALPHA
        self._ulwi.prcDirty = ctypes.pointer(self._dirty_rc)
        self._has_indirect = hasattr(user32, "UpdateLayeredWindowIndirect")
        self._first_present = True

    def present(self, master_alpha: float = 1.0, dirty_rect: tuple[int, int, int, int] | None = None):
        self.blend.SourceConstantAlpha = max(0, min(255, int(round(master_alpha * 255))))
        if self._has_indirect and not self._first_present and dirty_rect is not None and master_alpha >= 0.995:
            x1, y1, x2, y2 = dirty_rect
            self._dirty_rc.left = max(0, min(self.w, x1))
            self._dirty_rc.top = max(0, min(self.h, y1))
            self._dirty_rc.right = max(self._dirty_rc.left, min(self.w, x2))
            self._dirty_rc.bottom = max(self._dirty_rc.top, min(self.h, y2))
            if self._dirty_rc.right > self._dirty_rc.left and self._dirty_rc.bottom > self._dirty_rc.top:
                ok = user32.UpdateLayeredWindowIndirect(self.hwnd, ctypes.byref(self._ulwi))
                if ok:
                    return
        self._first_present = False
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
    t = max(0.0, min(1.0, t))
    return t * t * t * (10.0 + t * (-15.0 + 6.0 * t))


def _make_bezier_path(x0: float, y0: float, x1: float, y1: float) -> tuple[tuple[float, float], tuple[float, float], float]:
    dx, dy = x1 - x0, y1 - y0
    dist = math.hypot(dx, dy)
    if dist < 4.0:
        return (x0, y0), (x1, y1), 0.14
    nx, ny = -dy / dist, dx / dist
    sign = 1.0 if (dx + dy * 0.5) >= 0 else -1.0
    bow = max(8.0, min(46.0, dist * 0.11)) * sign
    p1 = (x0 + dx * 0.30 + nx * bow, y0 + dy * 0.30 + ny * bow)
    p2 = (x0 + dx * 0.72 + nx * (bow * 0.55), y0 + dy * 0.72 + ny * (bow * 0.55))
    dur = max(0.32, min(0.76, 0.28 + 0.16 * math.log2(1.0 + dist / 110.0)))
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
    try:
        dev = win32api.EnumDisplaySettings(None, win32con.ENUM_CURRENT_SETTINGS)
        hz = int(getattr(dev, "DisplayFrequency", 60) or 60)
        if hz >= 30:
            return max(60, min(max_fps, hz))
    except Exception:
        pass
    return max_fps


def _union_rects(rects: list[tuple[int, int, int, int]]) -> tuple[int, int, int, int] | None:
    if not rects:
        return None
    x1 = min(r[0] for r in rects)
    y1 = min(r[1] for r in rects)
    x2 = max(r[2] for r in rects)
    y2 = max(r[3] for r in rects)
    return (x1, y1, x2, y2)


def build_pip_card_sprite(
    thumb_img: Image.Image | None,
    title: str,
    step_badge: str,
    progress: float,
    handoff_mode: str,
    countdown: float,
    fps_val: float,
    light_mode: bool,
    privacy_locked: bool,
    font_main,
    font_small,
    card_w: int = 316,
    card_h: int = 218,
) -> tuple[np.ndarray, int, int]:
    """Render a frosted Liquid-Glass Corner PiP Monitor sprite (premultiplied BGRA) with live preview,
    Co-Pilot Handoff status badge ('一碰即停 / 松手续跑'), and task_scratchpad progress bar!
    """
    pad = 12
    cw = max(240, min(480, int(card_w)))
    ch = max(168, min(340, int(card_h)))
    total_w = cw + pad * 2
    total_h = ch + pad * 2

    im = Image.new("RGBA", (total_w, total_h), (0, 0, 0, 0))
    # Soft drop shadow
    sh_im = Image.new("RGBA", (total_w, total_h), (0, 0, 0, 0))
    sh_d = ImageDraw.Draw(sh_im)
    sh_d.rounded_rectangle([pad + 1, pad + 3, pad + cw + 1, pad + ch + 3], radius=14, fill=(8, 12, 24, 105))
    sh_im = sh_im.filter(ImageFilter.GaussianBlur(radius=6))
    im.alpha_composite(sh_im)

    draw = ImageDraw.Draw(im)
    x0, y0, x1, y1 = pad, pad, pad + cw, pad + ch

    # Semantic accent palette matching live state
    if privacy_locked:
        accent = (244, 63, 94)      # Crimson privacy shield
        dot_txt = "PRIVACY SHIELD"
    elif handoff_mode in ("human_paused", "manual_paused"):
        accent = (245, 158, 11)     # Amber-Gold "一碰即停"
        dot_txt = "|| 主人接管中"
    elif handoff_mode == "resume_countdown":
        accent = (16, 185, 129)     # Emerald "松手续跑倒计时"
        dot_txt = f"▶ {max(0.0, countdown):.1f}s 续跑"
    elif handoff_mode == "resumed":
        accent = (16, 185, 129)
        dot_txt = "▶ 已丝滑续跑"
    else:
        accent = (56, 189, 248)     # Aurora Cyan live feed
        dot_txt = f"LIVE {fps_val:.1f}FPS"

    bg_fill = (248, 250, 255, 236) if light_mode else (15, 20, 34, 236)
    fg_main = (15, 23, 42, 255) if light_mode else (241, 245, 249, 255)
    fg_sub = (71, 85, 105, 255) if light_mode else (148, 163, 184, 255)
    inner_bg = (226, 232, 240, 255) if light_mode else (9, 13, 24, 255)

    draw.rounded_rectangle([x0, y0, x1, y1], radius=13, fill=bg_fill, outline=(*accent, 215), width=2)

    # Header bar (28px)
    hdr_h = 28
    draw.ellipse([x0 + 10, y0 + 9, x0 + 19, y0 + 18], fill=(*accent, 255))
    draw.text((x0 + 24, y0 + 6), dot_txt, fill=(*accent, 255), font=font_small)
    win_lbl = (title or "后台作业窗口")[:16]
    draw.text((x0 + 124, y0 + 6), win_lbl, fill=fg_main, font=font_small)

    # Live thumbnail viewport
    vx0, vy0 = x0 + 8, y0 + hdr_h + 2
    vx1, vy1 = x1 - 8, y1 - 30
    vw, vh = max(20, vx1 - vx0), max(20, vy1 - vy0)
    draw.rounded_rectangle([vx0, vy0, vx1, vy1], radius=8, fill=inner_bg)

    if privacy_locked:
        draw.rounded_rectangle([vx0 + 16, vy0 + vh // 2 - 22, vx1 - 16, vy0 + vh // 2 + 22], radius=8, fill=(30, 12, 24, 235), outline=(244, 63, 94, 240), width=1)
        lock_msg = "隐私窗口已自动遮罩"
        bb = draw.textbbox((0, 0), lock_msg, font=font_main)
        tw_m, th_m = bb[2] - bb[0], bb[3] - bb[1]
        draw.text((vx0 + (vw - tw_m) // 2, vy0 + (vh - th_m) // 2 - 1), lock_msg, fill=(254, 205, 211, 255), font=font_main)
    elif thumb_img is not None:
        tw, th_i = thumb_img.size
        scale = min(vw / float(max(1, tw)), vh / float(max(1, th_i)))
        nw, nh = max(8, int(round(tw * scale))), max(8, int(round(th_i * scale)))
        rs = thumb_img.resize((nw, nh), Image.Resampling.LANCZOS).convert("RGBA")
        # Rounded mask inside viewport
        ox = vx0 + (vw - nw) // 2
        oy = vy0 + (vh - nh) // 2
        rmask = Image.new("L", (nw, nh), 0)
        ImageDraw.Draw(rmask).rounded_rectangle([0, 0, nw - 1, nh - 1], radius=6, fill=255)
        im.paste(rs, (ox, oy), rmask)
        # Subtle amber translucent veil when human paused so status is unmistakable
        if handoff_mode in ("human_paused", "manual_paused"):
            veil = Image.new("RGBA", (total_w, total_h), (0, 0, 0, 0))
            ImageDraw.Draw(veil).rounded_rectangle([vx0, vy0, vx1, vy1], radius=8, fill=(245, 158, 11, 34))
            im.alpha_composite(veil)
    else:
        draw.text((vx0 + 62, vy0 + vh // 2 - 8), "等待后台画面帧…", fill=fg_sub, font=font_small)

    draw.rounded_rectangle([vx0, vy0, vx1, vy1], radius=8, outline=(148, 163, 184, 90), width=1)

    # Footer bar (24px): scratchpad step badge + sleek progress bar
    fy = y1 - 24
    foot_txt = (step_badge or "玻璃盒监控中 · ESC 随时急停")[:30]
    draw.text((x0 + 10, fy + 2), foot_txt, fill=fg_sub, font=font_small)
    if 0.0 <= progress <= 1.0:
        pb_x0, pb_x1 = x0 + 10, x1 - 10
        pb_y = y1 - 5
        draw.rounded_rectangle([pb_x0, pb_y - 2, pb_x1, pb_y + 1], radius=2, fill=(148, 163, 184, 70))
        fill_w = max(4, int((pb_x1 - pb_x0) * progress))
        draw.rounded_rectangle([pb_x0, pb_y - 2, pb_x0 + fill_w, pb_y + 1], radius=2, fill=(*accent, 240))

    return pil_to_pbgra(im), total_w, total_h


class _PiPCaptureWorker:
    """Low-FPS (2-6 FPS) background PrintWindow capturer for the Corner Glass-Box PiP Monitor.

    Runs only when `enabled=True` & a target HWND is bound; enforces capture-layer privacy_guard!
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._stop_ev = threading.Event()
        self._enabled = False
        self._target_hwnd = 0
        self._fps = 3.5
        self._frame_seq = 0
        self._thumb: Image.Image | None = None
        self._privacy_locked = False
        self._title = ""
        self._thread = threading.Thread(target=self._loop, name="OverlayPiPCapture", daemon=True)
        self._thread.start()

    def configure(self, enabled: bool, target_hwnd: int, fps: float = 3.5) -> None:
        with self._lock:
            self._enabled = bool(enabled)
            self._target_hwnd = int(target_hwnd or 0)
            self._fps = max(1.0, min(6.0, float(fps or 3.5)))
            if not self._enabled:
                self._thumb = None

    def latest(self) -> tuple[int, Image.Image | None, bool, str]:
        with self._lock:
            return self._frame_seq, self._thumb, self._privacy_locked, self._title

    def stop(self) -> None:
        self._stop_ev.set()

    def _loop(self) -> None:
        import vision_tools as _vt
        while not self._stop_ev.is_set():
            with self._lock:
                en = self._enabled
                th = self._target_hwnd
                fps = self._fps
            if not en or not th:
                self._stop_ev.wait(0.20)
                continue
            t0 = time.perf_counter()
            try:
                if win32gui.IsWindow(th):
                    title = (win32gui.GetWindowText(th) or "").strip()
                    img, _, mode = _vt.capture_window_image(th)
                    if str(mode).startswith("privacy_blocked"):
                        with self._lock:
                            self._thumb = None
                            self._privacy_locked = True
                            self._title = "[隐私保护]"
                            self._frame_seq += 1
                    elif img is not None:
                        tw, th_i = img.size
                        scale = min(320.0 / max(1, tw), 180.0 / max(1, th_i))
                        thumb = img.resize((max(16, int(tw * scale)), max(16, int(th_i * scale))), Image.Resampling.BILINEAR)
                        with self._lock:
                            self._thumb = thumb
                            self._privacy_locked = False
                            self._title = title[:24]
                            self._frame_seq += 1
            except Exception:
                pass
            dt = time.perf_counter() - t0
            sleep_s = max(0.05, (1.0 / fps) - dt)
            self._stop_ev.wait(sleep_s)


def run_overlay(state_file: str, abort_file: str):
    if winmm is not None:
        try:
            winmm.timeBeginPeriod(1)
        except Exception:
            pass

    target_fps = _detect_target_fps(max_fps=140)
    sw = user32.GetSystemMetrics(0)
    # 1px shorter than screen height avoids Win11 fullscreen taskbar glitch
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

    # Pre-bake 12 solid-delta cursor phase sprites once (~45ms startup, 3x faster cold boot!)
    cursor_cache = [pil_to_pbgra(build_cursor_sprite(i / 12.0)) for i in range(12)]

    surface = PersistentLayeredSurface(hwnd, sw, sh)
    border_engine = FastAuroraBorder(sw, sh)

    state = {
        "active": True,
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
        "pip": {"enabled": False, "corner": "bottom_right", "fps": 3.5, "width": 316, "height": 218},
        "handoff": {"mode": "running", "countdown": -1.0},
        "step_badge": "",
        "quit": False,
    }
    pip_worker = _PiPCaptureWorker()
    pip_cache = None
    last_pip_key = None
    last_pip_draw_pos = (0, 0)
    pip_alpha = 0.0
    pip_near_mouse = False
    pip_hover_check_frame = -100
    last_mtime = 0.0
    cur_x, cur_y = sw / 2.0, sh / 2.0
    cur_vx, cur_vy = 0.0, 0.0
    tgt_x, tgt_y = cur_x, cur_y
    has_cursor = False
    cursor_alpha = 0.0
    cursor_mode = "glide"

    path_active = False
    path_p0 = (cur_x, cur_y)
    path_p1 = (cur_x, cur_y)
    path_p2 = (cur_x, cur_y)
    path_p3 = (cur_x, cur_y)
    path_t0 = 0.0
    path_dur = 0.42
    # Time-stamped trail: list of (x, y, ts) -> constant 0.11s silky tail at 60/120/140 FPS!
    cursor_trail: list[tuple[float, float, float]] = []

    ime_x, ime_y = sw / 2.0, sh / 2.0
    ime_tgt_x, ime_tgt_y = ime_x, ime_y
    has_ime_pos = False
    ime_alpha = 0.0
    last_ime_draw_pos = (0, 0)
    ripple_start = -10.0
    ripple_pos = None
    last_click_ts = 0.0
    lock_start = -10.0
    lock_rect = None
    last_lock_ts = 0.0
    pill_alpha = 1.0
    pill_hover_check_frame = -100
    pill_near_mouse = False
    phase = 0.0

    # Smart caches
    pill_cache = None
    last_pill_key = None
    ime_cache = None
    last_ime_key = None
    prev_dirty: list[tuple[int, int, int, int]] = []
    cached_occluders: list[tuple[int, int, int, int]] = []
    last_occ_frame = -100
    last_fg_hwnd = 0
    last_occ_rect = None

    def apply_incoming(data: dict):
        nonlocal cur_x, cur_y, cur_vx, cur_vy, tgt_x, tgt_y, has_cursor, cursor_mode
        nonlocal path_active, path_p0, path_p1, path_p2, path_p3, path_t0, path_dur
        nonlocal ime_x, ime_y, ime_tgt_x, ime_tgt_y, has_ime_pos
        nonlocal last_click_ts, ripple_start, ripple_pos
        nonlocal last_lock_ts, lock_start, lock_rect
        state.update(data)
        mode = str(state.get("cursor_mode") or "glide").lower()
        cur = state.get("cursor")
        if cur and len(cur) == 2:
            nx, ny = float(cur[0]), float(cur[1])
            if not has_cursor or mode == "spawn":
                cur_x, cur_y = nx, ny
                tgt_x, tgt_y = nx, ny
                cur_vx = cur_vy = 0.0
                has_cursor = True
                path_active = False
                cursor_trail.clear()
                cursor_mode = "glide"
            elif mode == "track":
                # Live 140Hz tracking mode (for drags/sliders/viewports): NEVER reset velocity!
                cursor_mode = "track"
                tgt_x, tgt_y = nx, ny
                path_active = False
            elif math.hypot(nx - tgt_x, ny - tgt_y) >= 1.5:
                cursor_mode = "glide"
                tgt_x, tgt_y = nx, ny
                p1, p2, auto_dur = _make_bezier_path(cur_x, cur_y, nx, ny)
                req_dur = float(state.get("cursor_duration") or 0.0)
                path_p0 = (cur_x, cur_y)
                path_p1 = p1
                path_p2 = p2
                path_p3 = (nx, ny)
                path_t0 = time.perf_counter()
                path_dur = max(0.18, min(1.4, req_dur)) if req_dur > 0.05 else auto_dur
                path_active = True
        cts = float(state.get("click_ts") or 0.0)
        if cts > last_click_ts and state.get("click_pos"):
            last_click_ts = cts
            ripple_start = time.perf_counter()
            ripple_pos = (float(state["click_pos"][0]), float(state["click_pos"][1]))
        lts = float(state.get("lock_ts") or 0.0)
        if lts > last_lock_ts and state.get("lock_rect") and len(state["lock_rect"]) == 4:
            last_lock_ts = lts
            lock_start = time.perf_counter()
            lock_rect = [int(v) for v in state["lock_rect"]]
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
    pill_interval = max(6, int(target_fps / 10))
    ime_phase_interval = max(8, int(target_fps / 8))
    occ_interval = max(2, int(target_fps / 30))
    t_prev = time.perf_counter()
    master_alpha = 0.0
    closing = False

    # Check if hardware DwmFlush works smoothly on this display (syncs directly to monitor VSync!)
    use_dwm_vsync = False
    if dwmapi is not None and target_fps <= 140:
        try:
            t_v0 = time.perf_counter()
            if dwmapi.DwmFlush() == 0:
                t_v1 = time.perf_counter()
                if (t_v1 - t_v0) < 0.035:
                    use_dwm_vsync = True
        except Exception:
            pass

    dialog_lock_file = os.path.join(os.path.dirname(os.path.abspath(abort_file)), "dialog_active.lock")
    dialog_esc_grace_until = 0.0

    try:
        while True:
            t_frame_start = time.perf_counter()
            dt = min(0.05, max(0.001, t_frame_start - t_prev))
            t_prev = t_frame_start

            win32gui.PumpWaitingMessages()

            # Instant global ESC kill switch — suspended while a HITL decision dialog owns ESC!
            if win32api.GetAsyncKeyState(win32con.VK_ESCAPE) & 0x8000:
                if os.path.exists(dialog_lock_file):
                    dialog_esc_grace_until = t_frame_start + 0.45
                elif t_frame_start < dialog_esc_grace_until:
                    pass
                else:
                    try:
                        with open(abort_file, "w", encoding="utf-8") as f:
                            json.dump({"aborted": True, "ts": time.time(), "reason": "User pressed ESC"}, f)
                    except Exception:
                        pass
                    break

            # 1. Drain all pending UDP state packets (0.04ms)
            while True:
                try:
                    pkt, _ = udp_sock.recvfrom(65535)
                    apply_incoming(json.loads(pkt.decode("utf-8")))
                except BlockingIOError:
                    break
                except Exception:
                    break

            # 2. Fallback file check (~10Hz) for quit / legacy callers
            if frame_idx % max(6, target_fps // 10) == 0:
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

            if closing:
                master_alpha = max(0.0, master_alpha - dt * 5.4)
                if master_alpha <= 0.01:
                    break
            else:
                master_alpha = min(1.0, master_alpha + dt * 5.0)

            # 3. Live DWM window rect + event-driven Z-order occlusion (zero wasted 140Hz kernel loops!)
            th = int(state.get("target_hwnd") or 0)
            if th and win32gui.IsWindow(th):
                live_rect = get_dwm_window_rect(th)
                target_hidden = live_rect is None
                fg_now = win32gui.GetForegroundWindow()
                rect_key_occ = tuple(live_rect) if live_rect else None
                if target_hidden:
                    cached_occluders = []
                elif (
                    (frame_idx - last_occ_frame) >= occ_interval
                    or fg_now != last_fg_hwnd
                    or rect_key_occ != last_occ_rect
                ):
                    cached_occluders = get_occluders(th, hwnd, sw, sh)
                    last_occ_frame = frame_idx
                    last_fg_hwnd = fg_now
                    last_occ_rect = rect_key_occ
                occluders = cached_occluders
            else:
                th = 0
                live_rect = state.get("target_rect")
                target_hidden = False
                occluders = []

            # 4. Frame-rate-independent dual-mode cursor & IME kinematics
            phase = (phase + dt * 0.055) % 1.0
            if has_cursor:
                prev_cx, prev_cy = cur_x, cur_y
                if cursor_mode == "track":
                    # Critically-damped high-stiffness spring (omega=46 rad/s): ultra silky, <10ms lag, zero overshoot!
                    omega = 46.0
                    f_exp = math.exp(-omega * dt)
                    dx = cur_x - tgt_x
                    dy = cur_y - tgt_y
                    cur_x = tgt_x + (dx + (cur_vx + omega * dx) * dt) * f_exp
                    cur_y = tgt_y + (dy + (cur_vy + omega * dy) * dt) * f_exp
                    cur_vx = (cur_vx - omega * (cur_vx + omega * dx) * dt) * f_exp
                    cur_vy = (cur_vy - omega * (cur_vy + omega * dy) * dt) * f_exp
                    if math.hypot(cur_x - tgt_x, cur_y - tgt_y) < 0.25 and math.hypot(cur_vx, cur_vy) < 4.0:
                        cur_x, cur_y = tgt_x, tgt_y
                        cur_vx = cur_vy = 0.0
                elif path_active:
                    u = (t_frame_start - path_t0) / max(0.04, path_dur)
                    if u >= 1.0:
                        cur_x, cur_y = path_p3
                        path_active = False
                    else:
                        s = _minimum_jerk(u)
                        cur_x, cur_y = _eval_bezier(path_p0, path_p1, path_p2, path_p3, s)
                    cur_vx = (cur_x - prev_cx) / max(0.002, dt)
                    cur_vy = (cur_y - prev_cy) / max(0.002, dt)
                cur_speed = math.hypot(cur_x - prev_cx, cur_y - prev_cy) / max(0.002, dt)
                # Time-based silky motion trail (0.095s decay, uniform across 60/120/140 FPS!)
                if cur_speed > 90.0:
                    if not cursor_trail or math.hypot(cur_x - cursor_trail[-1][0], cur_y - cursor_trail[-1][1]) >= 4.0:
                        cursor_trail.append((cur_x, cur_y, t_frame_start))
                cutoff = t_frame_start - 0.095
                while cursor_trail and cursor_trail[0][2] < cutoff:
                    cursor_trail.pop(0)
                if len(cursor_trail) > 8:
                    cursor_trail = cursor_trail[-8:]

            if has_ime_pos:
                alpha_i = 1.0 - math.exp(-16.0 * dt)
                ime_x += (ime_tgt_x - ime_x) * alpha_i
                ime_y += (ime_tgt_y - ime_y) * alpha_i
                if abs(ime_tgt_x - ime_x) < 0.3:
                    ime_x = ime_tgt_x
                if abs(ime_tgt_y - ime_y) < 0.3:
                    ime_y = ime_tgt_y

            # 5. Clear ONLY previous frame's dirty rectangles (0.08ms vs 1.07ms full-screen copyto!)
            for (dx1, dy1, dx2, dy2) in prev_dirty:
                surface.arr[dy1:dy2, dx1:dx2] = 0

            curr_dirty: list[tuple[int, int, int, int]] = []

            # 6. 140Hz Procedural 4-Strip Aurora Border (<0.6ms vs 62.9ms!)
            border_engine.render_into(surface.arr, phase, live_rect, target_hidden, curr_dirty)

            # 7. Target Lock Reticle (0.48s futuristic corner-bracket lock on UIA/SoM/OCR targets)
            if lock_rect is not None and not target_hidden:
                l_prog = (t_frame_start - lock_start) / 0.48
                if 0.0 <= l_prog < 1.0:
                    ret_arr, rx, ry = build_reticle_sprite(lock_rect, phase, l_prog)
                    blit_over(surface.arr, ret_arr, rx, ry, dirty_list=curr_dirty)
                else:
                    lock_rect = None

            # 8. Radial click ripple
            if ripple_pos is not None and not target_hidden:
                r_prog = (t_frame_start - ripple_start) / 0.52
                if 0.0 <= r_prog < 1.0:
                    rip_arr, rip_half = build_ripple_sprite(phase, r_prog)
                    blit_over(surface.arr, rip_arr, int(ripple_pos[0]) - rip_half, int(ripple_pos[1]) - rip_half, dirty_list=curr_dirty)
                else:
                    ripple_pos = None

            # 9. Virtual IME Candidate Bar
            ime_state = state.get("ime") if isinstance(state.get("ime"), dict) else None
            ime_want_vis = bool(ime_state and ime_state.get("visible") and has_ime_pos and not target_hidden)
            if ime_want_vis:
                ime_alpha = min(1.0, ime_alpha + dt * 8.0)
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
                x1 = max(14, min(sw - card_w - 14, ax - 10))
                y1 = ay + 4
                if y1 + card_h > sh - 18:
                    y1 = max(56, ay - card_h - 32)
                y1 = max(44, min(sh - card_h - 14, y1))
                last_ime_draw_pos = (x1 - halo_pad, y1 - halo_pad)
                blit_over(surface.arr, ime_arr, last_ime_draw_pos[0], last_ime_draw_pos[1], opacity=ime_alpha, dirty_list=curr_dirty)
            else:
                ime_alpha = max(0.0, ime_alpha - dt * 7.5)
                if ime_alpha > 0.02 and ime_cache is not None:
                    blit_over(surface.arr, ime_cache[0], last_ime_draw_pos[0], last_ime_draw_pos[1], opacity=ime_alpha, dirty_list=curr_dirty)
                elif ime_alpha <= 0.02:
                    ime_cache = None
                    last_ime_key = None

            # 10. Solid-delta Gemini cursor + time-decayed smooth velocity trail
            cur_want_vis = bool(has_cursor and state.get("cursor_visible", True) and not target_hidden)
            if cur_want_vis:
                cursor_alpha = min(1.0, cursor_alpha + dt * 7.5)
            else:
                cursor_alpha = max(0.0, cursor_alpha - dt * 5.5)
            if cursor_alpha > 0.02 and has_cursor:
                c_idx = int((phase * 12) % 12)
                c_spr = cursor_cache[c_idx]
                for (tx_tr, ty_tr, ts_tr) in cursor_trail:
                    age = max(0.0, 1.0 - (t_frame_start - ts_tr) / 0.095)
                    tr_op = cursor_alpha * (0.20 * age * age)
                    if tr_op > 0.015:
                        blit_over(surface.arr, c_spr, int(round(tx_tr)) - 12, int(round(ty_tr)) - 10, opacity=tr_op, dirty_list=curr_dirty)
                blit_over(surface.arr, c_spr, int(round(cur_x)) - 12, int(round(cur_y)) - 10, opacity=cursor_alpha, dirty_list=curr_dirty)

            # 11. Z-order occlusion: clip ONLY window-bound visuals (border/reticle/IME/cursor) behind foreground apps!
            # The Top Dynamic Island Status Pill is drawn AFTER this so background status NEVER vanishes!
            fully_occluded = False
            if occluders and curr_dirty:
                u_curr = _union_rects(curr_dirty)
                if u_curr:
                    ux1, uy1, ux2, uy2 = u_curr
                    for (ol, ot, orr, ob) in occluders:
                        ix1, iy1 = max(ux1, ol), max(uy1, ot)
                        ix2, iy2 = min(ux2, orr), min(uy2, ob)
                        if ix2 > ix1 and iy2 > iy1:
                            surface.arr[iy1:iy2, ix1:ix2] = 0
                        if live_rect and ol <= live_rect[0] + 6 and ot <= live_rect[1] + 6 and orr >= live_rect[2] - 6 and ob >= live_rect[3] - 6:
                            fully_occluded = True

            # 12. Always-visible Dynamic Island Status Pill (drawn AFTER occlusion clipping + survives minimized/occluded background tasks!)
            light_mode = (str(state.get("theme") or "light").lower() != "dark")
            status_str = str(state.get("status") or "Gemini 正在后台协助操作")
            if (target_hidden or fully_occluded) and "后台" not in status_str:
                status_str = "后台运行 · " + status_str
            prog_val = float(state.get("progress", -1.0))
            pill_anchor = live_rect if (th and live_rect and not target_hidden and not fully_occluded) else None
            pill_key = (status_str, frame_idx // pill_interval, tuple(pill_anchor) if pill_anchor else None, light_mode, round(prog_val, 2))
            if pill_key != last_pill_key or pill_cache is None:
                pill_cache = build_pill_sprite(sw, phase, status_str, font_pill, pill_anchor, light_mode=light_mode, progress=prog_val)
                last_pill_key = pill_key
            p_arr, px, py = pill_cache
            if (frame_idx - pill_hover_check_frame) >= max(4, target_fps // 25):
                pill_hover_check_frame = frame_idx
                try:
                    mx, my = win32api.GetCursorPos()
                    ph_h, pw_w = p_arr.shape[:2]
                    pill_near_mouse = (px - 28 <= mx <= px + pw_w + 28) and (py - 24 <= my <= py + ph_h + 24)
                except Exception:
                    pill_near_mouse = False
            tgt_pa = 0.16 if pill_near_mouse else 1.0
            pill_alpha += (tgt_pa - pill_alpha) * min(1.0, dt * 10.0)
            blit_over(surface.arr, p_arr, px, py, opacity=pill_alpha, dirty_list=curr_dirty)

            # 13. Glass-Box Corner Low-FPS Picture-in-Picture Monitor (v8.0, drawn AFTER occlusion clipping!)
            pip_cfg = state.get("pip") if isinstance(state.get("pip"), dict) else {}
            pip_en = bool(pip_cfg.get("enabled", False))
            pip_fps = float(pip_cfg.get("fps") or 3.5)
            pip_worker.configure(pip_en, th, fps=pip_fps)
            if pip_en and (th > 0 or pip_cfg.get("always_show")):
                fseq, pthumb, plocked, ptitle = pip_worker.latest()
                ho = state.get("handoff") if isinstance(state.get("handoff"), dict) else {}
                ho_mode = str(ho.get("mode") or "running")
                ho_cd = float(ho.get("countdown") if ho.get("countdown") is not None else -1.0)
                sbadge = str(state.get("step_badge") or status_str)
                cw_req = int(pip_cfg.get("width") or 316)
                ch_req = int(pip_cfg.get("height") or 218)
                corner = str(pip_cfg.get("corner") or "bottom_right").lower()
                pip_key = (fseq, ptitle, sbadge, round(prog_val, 2), ho_mode, round(ho_cd, 1), light_mode, plocked, cw_req, ch_req)
                if pip_key != last_pip_key or pip_cache is None:
                    pip_cache = build_pip_card_sprite(
                        pthumb, ptitle, sbadge, prog_val, ho_mode, ho_cd, pip_fps,
                        light_mode, plocked, font_pill, font_ime_small, card_w=cw_req, card_h=ch_req,
                    )
                    last_pip_key = pip_key
                pip_arr, pip_tw, pip_th = pip_cache
                if corner == "top_right":
                    pip_x, pip_y = sw - pip_tw - 14, 52
                elif corner == "bottom_left":
                    pip_x, pip_y = 14, sh - pip_th - 54
                elif corner == "top_left":
                    pip_x, pip_y = 14, 52
                else:
                    pip_x, pip_y = sw - pip_tw - 14, sh - pip_th - 54

                if (frame_idx - pip_hover_check_frame) >= max(4, target_fps // 25):
                    pip_hover_check_frame = frame_idx
                    try:
                        mx, my = win32api.GetCursorPos()
                        pip_near_mouse = (pip_x <= mx <= pip_x + pip_tw) and (pip_y <= my <= pip_y + pip_th)
                    except Exception:
                        pip_near_mouse = False
                tgt_pip_a = 0.18 if pip_near_mouse else 0.96
                pip_alpha += (tgt_pip_a - pip_alpha) * min(1.0, dt * 8.0)
                last_pip_draw_pos = (pip_x, pip_y)
                blit_over(surface.arr, pip_arr, pip_x, pip_y, opacity=pip_alpha, dirty_list=curr_dirty)
            else:
                pip_alpha = max(0.0, pip_alpha - dt * 7.0)
                if pip_alpha > 0.02 and pip_cache is not None:
                    blit_over(surface.arr, pip_cache[0], last_pip_draw_pos[0], last_pip_draw_pos[1], opacity=pip_alpha, dirty_list=curr_dirty)
                elif pip_alpha <= 0.02:
                    pip_cache = None
                    last_pip_key = None

            # Present only the tight union of (prev_dirty + curr_dirty) via UpdateLayeredWindowIndirect!
            present_dirty = _union_rects(prev_dirty + curr_dirty)
            prev_dirty = curr_dirty
            smooth_a = master_alpha * master_alpha * (3.0 - 2.0 * master_alpha)
            surface.present(master_alpha=smooth_a, dirty_rect=present_dirty)
            frame_idx += 1

            # Hardware DWM VSync lock (zero phase beat stutter) or 1ms precision hybrid timer fallback
            if use_dwm_vsync:
                if dwmapi.DwmFlush() != 0:
                    use_dwm_vsync = False
            if not use_dwm_vsync:
                next_frame_t = t_frame_start + target_dt
                rem = next_frame_t - time.perf_counter()
                if rem > 0.0022:
                    time.sleep(rem - 0.0016)
                while time.perf_counter() < next_frame_t:
                    pass
    finally:
        pip_worker.stop()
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
    if len(sys.argv) > 1 and sys.argv[1] == "--bench":
        # Non-intrusive offline frame-pipeline micro-benchmark (creates zero visible windows!)
        sw, sh = 1920, 1079
        canvas = np.zeros((sh, sw, 4), dtype=np.uint8)
        be = FastAuroraBorder(sw, sh)
        c_spr = pil_to_pbgra(build_cursor_sprite(0.0))
        rect = [200, 120, 1400, 880]
        # Warmup mask bake
        d_init: list[tuple[int, int, int, int]] = []
        t_m0 = time.perf_counter()
        be.render_into(canvas, 0.0, rect, False, d_init)
        t_m1 = time.perf_counter()
        prev_d = d_init
        times = []
        for i in range(120):
            t0 = time.perf_counter()
            for (dx1, dy1, dx2, dy2) in prev_d:
                canvas[dy1:dy2, dx1:dx2] = 0
            cd: list[tuple[int, int, int, int]] = []
            be.render_into(canvas, (i * 0.008) % 1.0, rect, False, cd)
            blit_over(canvas, c_spr, 400 + i * 3, 300 + i, opacity=1.0, dirty_list=cd)
            prev_d = cd
            times.append((time.perf_counter() - t0) * 1000.0)
        arr_t = np.array(times)
        print(json.dumps({
            "mask_bake_once_ms": round((t_m1 - t_m0) * 1000.0, 2),
            "frame_mean_ms": round(float(arr_t.mean()), 3),
            "frame_p95_ms": round(float(np.percentile(arr_t, 95)), 3),
            "frame_max_ms": round(float(arr_t.max()), 3),
            "theoretical_max_fps": round(1000.0 / float(arr_t.mean()), 1),
        }, indent=2))
        sys.exit(0)
    if len(sys.argv) < 3:
        sys.exit(1)
    run_overlay(sys.argv[1], sys.argv[2])
