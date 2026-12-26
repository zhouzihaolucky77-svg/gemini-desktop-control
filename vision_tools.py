#!/usr/bin/env python3
"""v4.0 Ultra Vision, Occlusion-Free Background Window Capture, WinRT OCR & Set-of-Mark (SoM) Grounding.

Zero heavy external dependencies:
- Occlusion-proof background window capture via Win32 PrintWindow (PW_RENDERFULLCONTENT) + DWM frame bounds
- Native offline Chinese/English OCR via Windows 10/11 WinRT Windows.Media.Ocr
- Set-of-Mark (SoM) visual grounding with crisp Google-palette numbered badges & live mark lookup table
- Multi-monitor enumeration & fast NumPy pixel-change waiting
"""
from __future__ import annotations

from collections import deque
import ctypes
from ctypes import wintypes
import json
import os
import subprocess
import tempfile
import time
from typing import Any, Optional

import mss
import numpy as np
from PIL import Image, ImageDraw, ImageFont
import win32con
import win32gui
import win32ui

from kernel import element_ir, privacy_guard

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
OCR_PS1 = os.path.join(BASE_DIR, "_winrt_ocr.ps1")
if not os.path.exists(OCR_PS1):
    _pkg_ocr = os.path.join(BASE_DIR, "gemini_desktop_control", "_winrt_ocr.ps1")
    if os.path.exists(_pkg_ocr):
        OCR_PS1 = _pkg_ocr

PW_RENDERFULLCONTENT = 0x00000002
DWMWA_EXTENDED_FRAME_BOUNDS = 9

user32 = ctypes.windll.user32
dwmapi = getattr(ctypes.windll, "dwmapi", None)

# Live Set-of-Mark registry populated by annotated_screenshot() and consumed by click_mark(id)
_SOM_MARKS: dict[int, dict[str, Any]] = {}
_SOM_TS: float = 0.0
_SOM_HWND: int = 0

_SOM_COLORS = [
    (66, 133, 244),   # Gemini Blue
    (219, 68, 55),    # Google Red
    (15, 157, 88),    # Google Green
    (155, 114, 203),  # Nebula Violet
    (227, 116, 0),    # Deep Amber
]

_INTERACTIVE_TYPES = {
    "ButtonControl", "HyperlinkControl", "EditControl", "DocumentControl",
    "MenuItemControl", "TabItemControl", "CheckBoxControl", "RadioButtonControl",
    "ComboBoxControl", "ListItemControl", "TreeItemControl", "SliderControl",
    "SplitButtonControl",
}


def get_dwm_bounds(hwnd: int) -> tuple[int, int, int, int]:
    """Return true visible window bounds (excluding invisible Win11 shadow margins)."""
    if dwmapi is not None:
        try:
            r = wintypes.RECT()
            hr = dwmapi.DwmGetWindowAttribute(
                wintypes.HWND(hwnd),
                wintypes.DWORD(DWMWA_EXTENDED_FRAME_BOUNDS),
                ctypes.byref(r),
                ctypes.sizeof(r),
            )
            if hr == 0 and (r.right - r.left) > 10 and (r.bottom - r.top) > 10:
                return (int(r.left), int(r.top), int(r.right), int(r.bottom))
        except Exception:
            pass
    l, t, r, b = win32gui.GetWindowRect(hwnd)
    return (int(l), int(t), int(r), int(b))


def list_monitors() -> list[dict[str, Any]]:
    """Enumerate all connected monitors with virtual desktop coordinates."""
    out = []
    with mss.MSS() as sct:
        for idx, mon in enumerate(sct.monitors):
            out.append({
                "index": idx,
                "label": "all_monitors_virtual" if idx == 0 else ("primary" if idx == 1 else f"monitor_{idx}"),
                "left": int(mon["left"]),
                "top": int(mon["top"]),
                "width": int(mon["width"]),
                "height": int(mon["height"]),
            })
    return out


def capture_window_image(hwnd: int) -> tuple[Optional[Image.Image], tuple[int, int, int, int], str]:
    """Capture a window EVEN WHEN OCCLUDED behind other windows using PrintWindow(PW_RENDERFULLCONTENT).

    Returns (PIL.Image | None, (left, top, right, bottom), capture_mode).
    """
    if not hwnd or not win32gui.IsWindow(hwnd):
        return None, (0, 0, 0, 0), "invalid_hwnd"
    verdict = privacy_guard.check_window_privacy(hwnd)
    if verdict.blocked:
        return None, (0, 0, 0, 0), f"privacy_blocked:{verdict.reason}"
    if win32gui.IsIconic(hwnd):
        return None, (0, 0, 0, 0), "minimized"

    wl, wt, wr, wb = win32gui.GetWindowRect(hwnd)
    dl, dt, dr, db = get_dwm_bounds(hwnd)
    w, h = wr - wl, wb - wt
    if w <= 10 or h <= 10:
        return None, (dl, dt, dr, db), "empty_rect"

    img: Optional[Image.Image] = None
    mode = "printwindow_fullcontent"
    hwnd_dc = mfc_dc = save_dc = save_bmp = None
    try:
        hwnd_dc = win32gui.GetWindowDC(hwnd)
        mfc_dc = win32ui.CreateDCFromHandle(hwnd_dc)
        save_dc = mfc_dc.CreateCompatibleDC()
        save_bmp = win32ui.CreateBitmap()
        save_bmp.CreateCompatibleBitmap(mfc_dc, w, h)
        save_dc.SelectObject(save_bmp)

        ok = user32.PrintWindow(wintypes.HWND(hwnd), save_dc.GetSafeHdc(), PW_RENDERFULLCONTENT)
        if not ok:
            ok = user32.PrintWindow(wintypes.HWND(hwnd), save_dc.GetSafeHdc(), 0)
            mode = "printwindow_legacy"

        if ok:
            bmpinfo = save_bmp.GetInfo()
            bmpstr = save_bmp.GetBitmapBits(True)
            raw_img = Image.frombuffer(
                "RGB",
                (bmpinfo["bmWidth"], bmpinfo["bmHeight"]),
                bmpstr,
                "raw",
                "BGRX",
                0,
                1,
            ).copy()
            # Crop invisible Win11 shadow padding using DWM bounds
            cx1 = max(0, dl - wl)
            cy1 = max(0, dt - wt)
            cx2 = min(raw_img.width, dr - wl)
            cy2 = min(raw_img.height, db - wt)
            if (cx2 - cx1) > 20 and (cy2 - cy1) > 20:
                raw_img = raw_img.crop((cx1, cy1, cx2, cy2))
            # Check for rare all-black exclusive-DX result
            arr = np.asarray(raw_img)
            if float(arr.mean()) > 1.2 or float(arr.std()) > 2.0:
                img = raw_img
    except Exception:
        img = None
    finally:
        try:
            if save_bmp is not None:
                win32gui.DeleteObject(save_bmp.GetHandle())
            if save_dc is not None:
                save_dc.DeleteDC()
            if mfc_dc is not None:
                mfc_dc.DeleteDC()
            if hwnd_dc:
                win32gui.ReleaseDC(hwnd, hwnd_dc)
        except Exception:
            pass

    # Fallback to screen-region grab if PrintWindow failed or returned black
    if img is None:
        try:
            with mss.MSS() as sct:
                reg = {"left": dl, "top": dt, "width": max(1, dr - dl), "height": max(1, db - dt)}
                raw = sct.grab(reg)
                img = Image.frombytes("RGB", raw.size, raw.rgb)
                mode = "mss_fallback"
        except Exception:
            return None, (dl, dt, dr, db), "failed"

    return img, (dl, dt, dr, db), mode


def run_winrt_ocr(img: Image.Image, offset_x: int = 0, offset_y: int = 0, lang: str = "zh-Hans-CN") -> dict[str, Any]:
    """Run offline Windows native WinRT OCR on a PIL image and map bounding boxes to screen coords."""
    if not os.path.exists(OCR_PS1):
        return {"ok": False, "error": "_winrt_ocr.ps1 missing", "lines": []}

    tmp_path = ""
    try:
        fd, tmp_path = tempfile.mkstemp(prefix="agy_ocr_", suffix=".png")
        os.close(fd)
        img.save(tmp_path, format="PNG")
        creation = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        proc = subprocess.run(
            ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", OCR_PS1, "-ImagePath", tmp_path, "-Lang", lang],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=12.0,
            creationflags=creation,
            close_fds=True,
        )
        raw = (proc.stdout or "").strip()
        if not raw.startswith("{"):
            return {"ok": False, "error": f"Unexpected OCR output: {raw[:160]}", "lines": []}
        parsed = json.loads(raw)
        if not parsed.get("ok"):
            return parsed

        mapped_lines = []
        redacted_lines = 0
        for ln in parsed.get("lines") or []:
            r = ln.get("rect") or [0, 0, 0, 0]
            sx1, sy1, sx2, sy2 = int(r[0]) + offset_x, int(r[1]) + offset_y, int(r[2]) + offset_x, int(r[3]) + offset_y
            m_words = []
            for w in ln.get("words") or []:
                wr = w.get("rect") or [0, 0, 0, 0]
                wx1, wy1, wx2, wy2 = int(wr[0]) + offset_x, int(wr[1]) + offset_y, int(wr[2]) + offset_x, int(wr[3]) + offset_y
                w_txt, _ = privacy_guard.redact_text(str(w.get("text", "")))
                m_words.append({
                    "text": w_txt,
                    "rect": [wx1, wy1, wx2, wy2],
                    "center": [int((wx1 + wx2) / 2), int((wy1 + wy2) / 2)],
                })
            l_txt, l_tags = privacy_guard.redact_text(str(ln.get("text", "")))
            if l_tags:
                redacted_lines += 1
            mapped_lines.append({
                "text": l_txt,
                "rect": [sx1, sy1, sx2, sy2],
                "center": [int((sx1 + sx2) / 2), int((sy1 + sy2) / 2)],
                "words": m_words,
                "redacted": bool(l_tags),
            })
        return {"ok": True, "lang": parsed.get("lang", lang), "lines": mapped_lines, "redacted_lines": redacted_lines}
    except Exception as e:
        return {"ok": False, "error": str(e), "lines": []}
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except Exception:
                pass


def find_text_matches(ocr_res: dict[str, Any], keyword: str) -> list[dict[str, Any]]:
    """Find best screen bounding boxes matching keyword (checks both exact word spans & full lines)."""
    kw = (keyword or "").strip().lower()
    kw_nospace = kw.replace(" ", "")
    if not kw or not ocr_res.get("ok"):
        return []

    matches = []
    for ln in ocr_res.get("lines") or []:
        ltxt = str(ln.get("text") or "")
        l_low = ltxt.lower()
        l_nosp = l_low.replace(" ", "")
        if kw not in l_low and kw_nospace not in l_nosp:
            continue

        # Try tight sub-span match across words inside this line for pinpoint click accuracy!
        words = ln.get("words") or []
        best_span = None
        if words:
            n = len(words)
            for i in range(n):
                joined = ""
                for j in range(i, min(n, i + 12)):
                    joined += str(words[j].get("text") or "").lower().replace(" ", "")
                    if kw_nospace in joined:
                        x1 = min(w["rect"][0] for w in words[i : j + 1])
                        y1 = min(w["rect"][1] for w in words[i : j + 1])
                        x2 = max(w["rect"][2] for w in words[i : j + 1])
                        y2 = max(w["rect"][3] for w in words[i : j + 1])
                        span_txt = "".join(str(w.get("text") or "") for w in words[i : j + 1])
                        best_span = {
                            "text": span_txt,
                            "line": ltxt,
                            "rect": [x1, y1, x2, y2],
                            "center": [int((x1 + x2) / 2), int((y1 + y2) / 2)],
                            "exact": (joined == kw_nospace),
                        }
                        break
                if best_span is not None:
                    break

        if best_span is not None:
            matches.append(best_span)
        else:
            matches.append({
                "text": ltxt,
                "line": ltxt,
                "rect": ln["rect"],
                "center": ln["center"],
                "exact": (l_nosp == kw_nospace),
            })

    matches.sort(key=lambda m: (not m["exact"], len(m["text"])))
    return matches


def _load_badge_font(size: int = 13):
    for p in (r"C:\Windows\Fonts\segoeuib.ttf", r"C:\Windows\Fonts\msyhbd.ttc", r"C:\Windows\Fonts\arialbd.ttf"):
        if os.path.exists(p):
            try:
                return ImageFont.truetype(p, size)
            except Exception:
                pass
    return ImageFont.load_default()


def build_som_annotated(
    hwnd: int,
    img: Image.Image,
    win_rect: tuple[int, int, int, int],
    max_items: int = 55,
    max_depth: int = 18,
    save_path: str = "",
    max_width: int = 1440,
) -> dict[str, Any]:
    """Scan interactive UIA elements via fast BFS, draw crisp Set-of-Mark numbered tags, and cache coordinates."""
    global _SOM_MARKS, _SOM_TS, _SOM_HWND
    import uiautomation as auto

    if hwnd:
        verdict = privacy_guard.check_window_privacy(hwnd)
        if verdict.blocked:
            return {"ok": False, "privacy_blocked": True, "error": verdict.reason, "privacy": verdict.to_dict()}

    wl, wt, wr, wb = win_rect
    ww, wh = max(1, wr - wl), max(1, wb - wt)
    target = auto.ControlFromHandle(hwnd) if hwnd else auto.GetForegroundControl()
    if target is None:
        return {"ok": False, "error": "Target window not found for SoM"}

    deadline = time.time() + 3.4
    q = deque([(target, 0)])
    visited = 0
    raw_items: list[dict[str, Any]] = []
    sensitive_rects: list[list[int]] = []
    seen_centers: list[tuple[int, int]] = []

    while q and time.time() < deadline and visited < 750 and len(raw_items) < max_items:
        ctrl, depth = q.popleft()
        visited += 1
        if depth > max_depth:
            continue
        try:
            ctype = ctrl.ControlTypeName
            if ctype in _INTERACTIVE_TYPES:
                r = ctrl.BoundingRectangle
                rw, rh = r.width(), r.height()
                if 6 <= rw <= (wr - wl) * 0.92 and 6 <= rh <= 320:
                    cx = int((r.left + r.right) / 2)
                    cy = int((r.top + r.bottom) / 2)
                    if wl <= cx <= wr and wt <= cy <= wb:
                        # Deduplicate controls stacked within 14px of an existing mark
                        if not any(abs(cx - px) < 14 and abs(cy - py) < 14 for px, py in seen_centers):
                            seen_centers.append((cx, cy))
                            nm_raw = (ctrl.Name or "").strip()
                            aid = (getattr(ctrl, "AutomationId", "") or "").strip()[:48]
                            role = ctype.replace("Control", "")
                            rect_l = [int(r.left), int(r.top), int(r.right), int(r.bottom)]
                            sens, sens_tags = privacy_guard.is_sensitive_control(ctrl, nm_raw, aid, role, rect=rect_l)
                            nm, txt_tags = privacy_guard.redact_text(nm_raw[:52])
                            if sens and (("uia_password" in sens_tags) or (rh <= 96)):
                                sensitive_rects.append(rect_l)
                            sid = element_ir.make_stable_id(role, aid, nm, (cx - wl) / ww, (cy - wt) / wh)
                            ir = element_ir.ElementIR(
                                ref="",
                                stable_id=sid,
                                source="som",
                                role=role,
                                name=nm,
                                automation_id=aid,
                                rect=rect_l,
                                center=[cx, cy],
                                hwnd=int(ctrl.NativeWindowHandle or hwnd),
                                redacted=bool(sens or txt_tags),
                                privacy_tags=list(dict.fromkeys(sens_tags + txt_tags)),
                            )
                            raw_items.append(ir.to_dict())
            for ch in ctrl.GetChildren():
                q.append((ch, depth + 1))
        except Exception:
            continue

    # Capture-layer pixel masking BEFORE drawing badges or writing PNG to disk
    safe_img, masked_cnt = privacy_guard.mask_sensitive_regions(img, win_rect, sensitive_rects)
    canvas = (safe_img or img).convert("RGBA")
    draw = ImageDraw.Draw(canvas)
    font = _load_badge_font(13)

    marks_map: dict[int, dict[str, Any]] = {}
    summary: list[dict[str, Any]] = []
    for idx, it in enumerate(raw_items, 1):
        col = _SOM_COLORS[(idx - 1) % len(_SOM_COLORS)]
        rx1 = max(0, it["rect"][0] - wl)
        ry1 = max(0, it["rect"][1] - wt)
        rx2 = min(canvas.width - 1, it["rect"][2] - wl)
        ry2 = min(canvas.height - 1, it["rect"][3] - wt)
        # Subtle thin highlight outline around control
        draw.rounded_rectangle([rx1, ry1, rx2, ry2], radius=4, outline=(*col, 215), width=2)
        # Compact numbered pill tag at top-left corner of control
        lbl = str(idx)
        tw = 10 + len(lbl) * 8
        th = 18
        bx1 = max(0, min(canvas.width - tw - 1, rx1))
        by1 = max(0, ry1 - 9 if ry1 >= 10 else ry1)
        draw.rounded_rectangle([bx1, by1, bx1 + tw, by1 + th], radius=5, fill=(*col, 240), outline=(255, 255, 255, 230), width=1)
        draw.text((bx1 + 5, by1 + 1), lbl, fill=(255, 255, 255, 255), font=font)

        rec = {"id": idx, **it, "ref": f"m{idx}"}
        marks_map[idx] = rec
        summary.append({
            "id": idx,
            "ref": f"m{idx}",
            "stable_id": it.get("stable_id", ""),
            "role": it.get("role", it["type"]),
            "type": it["type"],
            "name": it["name"],
            "center": it["center"],
            **({"redacted": True} if it.get("redacted") else {}),
        })

    _SOM_MARKS = marks_map
    _SOM_TS = time.time()
    _SOM_HWND = hwnd

    out_img = canvas.convert("RGB")
    if max_width > 0 and out_img.width > max_width:
        out_img = out_img.resize((max_width, int(out_img.height * max_width / out_img.width)), Image.LANCZOS)
    if save_path:
        os.makedirs(os.path.dirname(os.path.abspath(save_path)), exist_ok=True)
        out_img.save(save_path, optimize=True)

    return {
        "ok": True,
        "schema": "ElementIR/v7",
        "path": os.path.abspath(save_path) if save_path else "",
        "window_rect": [wl, wt, wr, wb],
        "mark_count": len(summary),
        "masked_pixel_regions": masked_cnt,
        "marks": summary,
    }


def get_som_mark(mark_id: int) -> Optional[dict[str, Any]]:
    return _SOM_MARKS.get(int(mark_id))


def image_diff_score(img_a: Image.Image, img_b: Image.Image) -> float:
    """Sub-millisecond mean absolute pixel diff (0..255) via native_accel (Rust PyO3 or C-NEAREST fast path)."""
    from kernel import native_accel
    return native_accel.fast_image_diff_score(img_a, img_b)
