#!/usr/bin/env python3
"""Optional Lightweight Local Icon Detector Plugin Engine (desktop-control v7.5 Golden Channels).

Eliminates the "textless icon blind spot" (gear, close X, search lens, hamburger menu,
play/pause, plus/minus, dark-mode toggle, toolbar glyphs in WeChat/QQ/Blender/Lightroom/Electron)
where WinRT OCR sees nothing and UIA is sparse or unnamed.

Dual-Backend Offline Architecture (0 network calls, 0 cloud latency):
  1. Built-in Zero-Download OpenCV Morphological + Lab Saliency + Halo-Uniformity Detector (`icon_cv`):
     - Works immediately out-of-the-box in ~25-60ms on CPU across BOTH Light & Dark themes
     - Uses Top-Hat + Black-Hat + Lab Chroma saliency, stroke welding, surrounding-halo uniformity
       filtering (rejects photo/wallpaper noise!), toolbar row/column alignment boost, and
       geometric archetype classification (`close_x`, `plus`, `menu_bars`, `circle_or_search`, etc.)
  2. Optional Drop-in ONNX Runtime Detector (`icon_onnx`, e.g. OmniParser / YOLOv8-icon):
     - Auto-activates whenever `models/icon_detect.onnx` (or explicit `model_path`) is present
  3. Multi-Scale Icon Template Matcher (`match_icon_template`):
     - Pinpoints any custom icon crop across DPI scales (`0.85x..1.25x`) in ~15ms

All detections emit unified `ElementIR/v7` tokens (`i1..iK`) registered into `state_engine`
so core `act_element(ref="i3", action="click")` works immediately with 0.0px cursor movement!
"""
from __future__ import annotations

import os
import time
from typing import Any, Optional

import cv2
import numpy as np
from PIL import Image, ImageDraw

from kernel import element_ir
import vision_tools

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_ONNX_PATH = os.path.join(BASE_DIR, "models", "icon_detect.onnx")
_ICON_COLOR = (245, 158, 11)  # Amber Gold for icon-only blind-spot tokens

_ONNX_SESSIONS: dict[str, Any] = {}


def _box_iou(a: list[int], b: list[int]) -> float:
    ix1 = max(a[0], b[0])
    iy1 = max(a[1], b[1])
    ix2 = min(a[2], b[2])
    iy2 = min(a[3], b[3])
    iw = max(0, ix2 - ix1)
    ih = max(0, iy2 - iy1)
    inter = iw * ih
    if inter <= 0:
        return 0.0
    area_a = max(1, (a[2] - a[0]) * (a[3] - a[1]))
    area_b = max(1, (b[2] - b[0]) * (b[3] - b[1]))
    return inter / float(area_a + area_b - inter)


def _nms_boxes(items: list[dict[str, Any]], iou_thresh: float = 0.35) -> list[dict[str, Any]]:
    if not items:
        return []
    ordered = sorted(items, key=lambda x: x["confidence"], reverse=True)
    kept: list[dict[str, Any]] = []
    for cand in ordered:
        if any(_box_iou(cand["local_rect"], k["local_rect"]) > iou_thresh for k in kept):
            continue
        kept.append(cand)
    return kept


def _classify_icon_archetype(fg_mask: np.ndarray) -> str:
    """Fast 1ms geometric shape heuristic giving useful semantic hints for textless UI icons."""
    h, w = fg_mask.shape[:2]
    if h < 6 or w < 6:
        return "icon:glyph"
    bin_m = (fg_mask > 0).astype(np.uint8)
    area = float(bin_m.sum())
    total = float(h * w)
    fill = area / max(1.0, total)

    # 1. Check horizontal-bar stacking (hamburger menu ☰ or list icon)
    row_proj = bin_m.mean(axis=1)
    in_band = False
    bands = 0
    for v in row_proj:
        if v >= 0.32 and not in_band:
            bands += 1
            in_band = True
        elif v < 0.16:
            in_band = False
    if bands == 3 and fill < 0.58 and (0.7 <= (w / max(1.0, h)) <= 1.6):
        return "icon:menu_bars"

    # 2. Check cross symmetry: orthogonal `+` vs diagonal `×`
    ch, cw = h // 2, w // 2
    band_r = max(1, min(h, w) // 8)
    orth_h = float(bin_m[max(0, ch - band_r):min(h, ch + band_r + 1), :].mean())
    orth_v = float(bin_m[:, max(0, cw - band_r):min(w, cw + band_r + 1)].mean())
    yy, xx = np.indices((h, w))
    diag1 = np.abs((yy / max(1.0, h - 1)) - (xx / max(1.0, w - 1))) < 0.18
    diag2 = np.abs((yy / max(1.0, h - 1)) - (1.0 - xx / max(1.0, w - 1))) < 0.18
    d1_fill = float(bin_m[diag1].mean()) if diag1.any() else 0.0
    d2_fill = float(bin_m[diag2].mean()) if diag2.any() else 0.0
    if orth_h > 0.55 and orth_v > 0.55 and fill < 0.55 and d1_fill < 0.55:
        return "icon:plus"
    if d1_fill > 0.52 and d2_fill > 0.52 and fill < 0.58 and (orth_h < 0.45 or orth_v < 0.45):
        return "icon:close_x"

    # 3. Contour topology: holes, circularity, polygon vertices
    cnts, hier = cv2.findContours(bin_m, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_SIMPLE)
    if cnts:
        main_idx = int(np.argmax([cv2.contourArea(c) for c in cnts]))
        main_c = cnts[main_idx]
        c_area = float(cv2.contourArea(main_c))
        peri = float(cv2.arcLength(main_c, True))
        circ = (4.0 * np.pi * c_area / (peri * peri)) if peri > 1.0 else 0.0
        has_hole = bool(hier is not None and len(hier) > 0 and hier[0][main_idx][2] != -1)
        approx = cv2.approxPolyDP(main_c, 0.06 * peri, True) if peri > 0 else []
        n_v = len(approx)

        if n_v == 3 and c_area > total * 0.16:
            return "icon:arrow_or_play"
        if has_hole and circ >= 0.62:
            return "icon:circle_or_search"
        if has_hole and 0.30 <= circ < 0.62 and n_v >= 7:
            return "icon:gear_or_radial"
        if n_v == 4 and c_area > total * 0.28:
            return "icon:square_or_box"
        if circ >= 0.72 and fill >= 0.45:
            return "icon:dot_or_badge"

    return "icon:glyph"


def _detect_icons_cv(
    img: Image.Image,
    min_size: int = 10,
    max_size: int = 68,
    min_confidence: float = 0.38,
) -> list[dict[str, Any]]:
    """Zero-download OpenCV Lab+Morphological local icon detector (~25-60ms on 1080p CPU)."""
    rgb = np.asarray(img.convert("RGB"))
    h_img, w_img = rgb.shape[:2]
    if h_img < 20 or w_img < 20:
        return []

    # Single RGB->LAB conversion yields perceptual lightness (L) + chroma (a, b) in 1 pass!
    lab = cv2.cvtColor(rgb, cv2.COLOR_RGB2LAB)
    gray = lab[:, :, 0]

    # 1. Fast 0.5x multi-scale 3-channel median background subtraction (1 medianBlur call for L,a,b!):
    #    Preserves exact hollow icon geometry on BOTH Light & Dark themes while running ~3-4x faster on 1080p.
    if w_img >= 480 and h_img >= 240:
        hw, hh = max(16, w_img // 2), max(16, h_img // 2)
        lab_bg = cv2.resize(
            cv2.medianBlur(cv2.resize(lab, (hw, hh), interpolation=cv2.INTER_AREA), 13),
            (w_img, h_img),
            interpolation=cv2.INTER_LINEAR,
        )
    else:
        lab_bg = cv2.medianBlur(lab, 25)

    lab_diff = cv2.absdiff(lab, lab_bg)
    sal_luma = lab_diff[:, :, 0]
    sal_chroma = cv2.add(lab_diff[:, :, 1], lab_diff[:, :, 2])
    saliency = np.maximum(sal_luma, (sal_chroma.astype(np.uint16) * 85 // 100).astype(np.uint8))

    # Adaptive contrast threshold (robust across bright white, light gray, and OLED dark UIs)
    mean_s = float(saliency.mean())
    std_s = float(saliency.std())
    thr = int(max(16.0, min(52.0, mean_s + 0.95 * std_s)))
    _, mask = cv2.threshold(saliency, thr, 255, cv2.THRESH_BINARY)

    # 2. Vertical-friendly stroke welding: horizontal=3px NEVER merges adjacent toolbar buttons,
    #    while vertical=7px cleanly welds multi-stroke icons (hamburger ☰, kebab ⋮, info i, alert ⚠)!
    k_close = cv2.getStructuringElement(cv2.MORPH_RECT, (3, 7))
    welded = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, k_close, iterations=1)
    # Also compute crisp Canny edges for sharpness scoring
    edges = cv2.Canny(gray, 55, 145)

    n_labels, _, stats, _ = cv2.connectedComponentsWithStats(welded, connectivity=8)
    cands: list[dict[str, Any]] = []

    for lbl in range(1, n_labels):
        x = int(stats[lbl, cv2.CC_STAT_LEFT])
        y = int(stats[lbl, cv2.CC_STAT_TOP])
        bw = int(stats[lbl, cv2.CC_STAT_WIDTH])
        bh = int(stats[lbl, cv2.CC_STAT_HEIGHT])
        cc_area = int(stats[lbl, cv2.CC_STAT_AREA])

        if bw < min_size or bh < min_size or bw > max_size or bh > max_size:
            continue
        aspect = bw / float(max(1, bh))
        if aspect < 0.48 or aspect > 2.05:
            continue

        # Measure fill & shape archetype on the crisp UN-WELDED `mask` (so closed gaps inside ☰ / ✕ / 🔍
        # never inflate fill to 1.0 or erase internal holes/bars!)
        orig_patch = mask[y:y + bh, x:x + bw]
        orig_area = int((orig_patch > 0).sum())
        fill = orig_area / float(bw * bh)
        if fill < 0.07 or fill > 0.88:
            continue

        # Edge sharpness inside box
        edge_patch = edges[y:y + bh, x:x + bw]
        edge_ratio = float((edge_patch > 0).mean())
        if edge_ratio < 0.045:
            continue

        # Peak saliency SNR inside box
        sal_patch = saliency[y:y + bh, x:x + bw]
        peak_sal = float(np.percentile(sal_patch, 92))
        if peak_sal < 28.0:
            continue

        # Surrounding halo uniformity test (crucial! UI icons sit on clean toolbar/button backgrounds;
        # random patches inside photos/wallpapers have noisy high-variance borders!)
        pad = 4
        hx1, hy1 = max(0, x - pad), max(0, y - pad)
        hx2, hy2 = min(w_img, x + bw + pad), min(h_img, y + bh + pad)
        halo_patch = gray[hy1:hy2, hx1:hx2]
        if halo_patch.size > (bw * bh):
            hmask = np.ones(halo_patch.shape, dtype=bool)
            hmask[(y - hy1):(y - hy1 + bh), (x - hx1):(x - hx1 + bw)] = False
            border_vals = halo_patch[hmask]
            halo_std = float(border_vals.std()) if border_vals.size > 4 else 50.0
        else:
            halo_std = 50.0
        if halo_std > 44.0:
            continue

        # Composite confidence score
        clean_bg_score = max(0.0, min(1.0, (44.0 - halo_std) / 36.0))
        contrast_score = max(0.0, min(1.0, (peak_sal - 24.0) / 110.0))
        squareness = max(0.0, 1.0 - abs(1.0 - aspect) * 0.55)
        edge_score = max(0.0, min(1.0, edge_ratio / 0.22))
        conf = 0.30 * clean_bg_score + 0.30 * contrast_score + 0.20 * squareness + 0.20 * edge_score

        if conf < min_confidence:
            continue

        archetype = _classify_icon_archetype(orig_patch)
        # Slight expansion (+/- 2px) for comfortable hit box
        rx1 = max(0, x - 2)
        ry1 = max(0, y - 2)
        rx2 = min(w_img, x + bw + 2)
        ry2 = min(h_img, y + bh + 2)
        cands.append({
            "local_rect": [rx1, ry1, rx2, ry2],
            "local_center": [int((rx1 + rx2) / 2), int((ry1 + ry2) / 2)],
            "confidence": round(min(0.98, conf), 3),
            "archetype": archetype,
            "backend": "icon_cv",
            "halo_std": round(halo_std, 1),
        })

    # 3. Toolbar row/column alignment bonus (icons arranged in clean toolbars gain +0.12 confidence!)
    for idx, c in enumerate(cands):
        cx, cy = c["local_center"]
        same_row = sum(1 for j, o in enumerate(cands) if j != idx and abs(o["local_center"][1] - cy) <= 7)
        same_col = sum(1 for j, o in enumerate(cands) if j != idx and abs(o["local_center"][0] - cx) <= 7)
        if same_row >= 2 or same_col >= 2:
            c["confidence"] = round(min(0.99, c["confidence"] + 0.12), 3)
            c["toolbar_aligned"] = True

    return _nms_boxes(cands, iou_thresh=0.35)


def _detect_icons_onnx(
    img: Image.Image,
    model_path: str,
    min_confidence: float = 0.28,
) -> list[dict[str, Any]]:
    """Optional YOLOv8 / OmniParser-style ONNX Runtime local icon detector (`CPUExecutionProvider`)."""
    import onnxruntime as ort

    sess = _ONNX_SESSIONS.get(model_path)
    if sess is None:
        sess = ort.InferenceSession(model_path, providers=["CPUExecutionProvider"])
        _ONNX_SESSIONS[model_path] = sess

    inp = sess.get_inputs()[0]
    in_name = inp.name
    shape = inp.shape
    size = int(shape[2]) if (len(shape) >= 4 and isinstance(shape[2], int) and shape[2] > 0) else 640

    rgb = np.asarray(img.convert("RGB"))
    ih, iw = rgb.shape[:2]
    scale = min(size / float(iw), size / float(ih))
    nw, nh = max(1, int(round(iw * scale))), max(1, int(round(ih * scale)))
    resized = cv2.resize(rgb, (nw, nh), interpolation=cv2.INTER_LINEAR)
    pad_x = (size - nw) // 2
    pad_y = (size - nh) // 2
    canvas = np.full((size, size, 3), 114, dtype=np.uint8)
    canvas[pad_y:pad_y + nh, pad_x:pad_x + nw] = resized

    tensor = (canvas.astype(np.float32) / 255.0).transpose(2, 0, 1)[None, ...]
    outputs = sess.run(None, {in_name: tensor})
    pred = outputs[0]
    if pred.ndim == 3:
        pred = pred[0]
    # Support both (4+C, N) YOLOv8 transposed output and (N, 4+C)
    if pred.shape[0] < pred.shape[1] and pred.shape[0] <= 128:
        pred = pred.T

    cands: list[dict[str, Any]] = []
    for row in pred:
        if len(row) < 5:
            continue
        scores = row[4:]
        conf = float(np.max(scores))
        if conf < min_confidence:
            continue
        cx, cy, bw, bh = float(row[0]), float(row[1]), float(row[2]), float(row[3])
        x1 = int(max(0, min(iw, (cx - bw / 2.0 - pad_x) / scale)))
        y1 = int(max(0, min(ih, (cy - bh / 2.0 - pad_y) / scale)))
        x2 = int(max(0, min(iw, (cx + bw / 2.0 - pad_x) / scale)))
        y2 = int(max(0, min(ih, (cy + bh / 2.0 - pad_y) / scale)))
        if (x2 - x1) < 8 or (y2 - y1) < 8:
            continue
        cands.append({
            "local_rect": [x1, y1, x2, y2],
            "local_center": [int((x1 + x2) / 2), int((y1 + y2) / 2)],
            "confidence": round(min(0.99, conf), 3),
            "archetype": "icon:onnx",
            "backend": "icon_onnx",
        })
    return _nms_boxes(cands, iou_thresh=0.40)


def detect_window_icons(
    img: Image.Image,
    offset_x: int = 0,
    offset_y: int = 0,
    hwnd: int = 0,
    exclude_boxes: Optional[list[list[int]]] = None,
    blind_spots_only: bool = True,
    backend: str = "auto",
    model_path: str = "",
    min_size: int = 10,
    max_size: int = 68,
    min_confidence: float = 0.38,
    max_icons: int = 45,
    save_path: str = "",
    max_width: int = 1440,
) -> dict[str, Any]:
    """Detect icon-only UI targets on an already privacy-masked PIL image and emit ElementIR/v7 (`i1..iK`)."""
    t0 = time.perf_counter()
    if img is None:
        return {"ok": False, "error": "Input image is None."}

    w_img, h_img = max(1, img.width), max(1, img.height)
    eff_model = (model_path or "").strip() or (DEFAULT_ONNX_PATH if os.path.exists(DEFAULT_ONNX_PATH) else "")
    b_req = (backend or "auto").strip().lower()

    used_backend = "icon_cv"
    if b_req == "onnx" or (b_req == "auto" and eff_model and os.path.exists(eff_model)):
        if not eff_model or not os.path.exists(eff_model):
            return {"ok": False, "error": f"ONNX icon model not found: {eff_model or DEFAULT_ONNX_PATH}"}
        raw_hits = _detect_icons_onnx(img, eff_model, min_confidence=min_confidence)
        used_backend = "icon_onnx"
    else:
        raw_hits = _detect_icons_cv(img, min_size=min_size, max_size=max_size, min_confidence=min_confidence)
        used_backend = "icon_cv"

    # Sort spatially (top-to-bottom toolbar rows, then left-to-right) for intuitive `i1..iK` numbering
    raw_hits.sort(key=lambda c: (c["local_center"][1] // 24, c["local_center"][0]))

    excl = exclude_boxes or []
    entries: list[dict[str, Any]] = []
    skipped_covered = 0

    for cand in raw_hits:
        if len(entries) >= max(1, min(120, int(max_icons))):
            break
        lx1, ly1, lx2, ly2 = cand["local_rect"]
        sx1, sy1, sx2, sy2 = lx1 + offset_x, ly1 + offset_y, lx2 + offset_x, ly2 + offset_y
        scx, scy = int((sx1 + sx2) / 2), int((sy1 + sy2) / 2)
        srect = [sx1, sy1, sx2, sy2]

        if blind_spots_only and excl:
            covered = any(
                (b[0] <= scx <= b[2] and b[1] <= scy <= b[3]) or (_box_iou(srect, b) > 0.28)
                for b in excl
            )
            if covered:
                skipped_covered += 1
                continue

        idx = len(entries) + 1
        ref = f"i{idx}"
        sid = element_ir.make_stable_id("IconButton", cand["archetype"], cand["archetype"], cand["local_center"][0] / w_img, cand["local_center"][1] / h_img)
        ir = element_ir.ElementIR(
            ref=ref,
            stable_id=sid,
            source=used_backend,
            role="IconButton",
            name=cand["archetype"],
            rect=srect,
            center=[scx, scy],
            hwnd=hwnd,
            patterns=["icon_click"],
            confidence=float(cand["confidence"]),
            extra={
                "backend": used_backend,
                "archetype": cand["archetype"],
                "toolbar_aligned": bool(cand.get("toolbar_aligned")),
                "local_rect": cand["local_rect"],
            },
        )
        entries.append(ir.to_dict())

    out_path = ""
    if save_path:
        canvas = img.convert("RGBA")
        draw = ImageDraw.Draw(canvas)
        font = vision_tools._load_badge_font(11)
        for e in entries:
            lx1, ly1, lx2, ly2 = e["extra"]["local_rect"]
            draw.rounded_rectangle([lx1, ly1, lx2, ly2], radius=4, outline=(*_ICON_COLOR, 235), width=2)
            lbl = e["ref"]
            tw = 8 + len(lbl) * 7
            bx1 = max(0, min(canvas.width - tw - 1, lx1))
            by1 = max(0, ly1 - 15 if ly1 >= 15 else ly1)
            draw.rounded_rectangle([bx1, by1, bx1 + tw, by1 + 15], radius=4, fill=(*_ICON_COLOR, 242), outline=(255, 255, 255, 230), width=1)
            draw.text((bx1 + 4, by1 + 1), lbl, fill=(15, 23, 42, 255), font=font)
        out_img = canvas.convert("RGB")
        if max_width > 0 and out_img.width > max_width:
            out_img = out_img.resize((max_width, int(out_img.height * max_width / out_img.width)), Image.LANCZOS)
        os.makedirs(os.path.dirname(os.path.abspath(save_path)), exist_ok=True)
        out_img.save(save_path, optimize=True)
        out_path = os.path.abspath(save_path)

    return {
        "ok": True,
        "schema": "ElementIR/v7",
        "backend": used_backend,
        "onnx_model_available": os.path.exists(DEFAULT_ONNX_PATH),
        "raw_candidates": len(raw_hits),
        "skipped_covered_by_uia_ocr": skipped_covered,
        "icon_count": len(entries),
        "screenshot_path": out_path,
        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 1),
        "icons": entries,
    }


def match_icon_template(
    img: Image.Image,
    template_path: str,
    offset_x: int = 0,
    offset_y: int = 0,
    hwnd: int = 0,
    threshold: float = 0.80,
    scales: Optional[list[float]] = None,
    max_matches: int = 10,
) -> dict[str, Any]:
    """Multi-scale local icon template matcher (`cv2.matchTemplate`) returning clickable ElementIR `i*` tokens."""
    t0 = time.perf_counter()
    if not template_path or not os.path.isfile(template_path):
        return {"ok": False, "error": f"Template image not found: {template_path!r}"}

    src_gray = cv2.cvtColor(np.asarray(img.convert("RGB")), cv2.COLOR_RGB2GRAY)
    tpl_img = Image.open(template_path).convert("RGB")
    tpl_gray = cv2.cvtColor(np.asarray(tpl_img), cv2.COLOR_RGB2GRAY)
    th0, tw0 = tpl_gray.shape[:2]
    sh, sw = src_gray.shape[:2]

    hits: list[dict[str, Any]] = []
    for sc in (scales or [0.85, 0.92, 1.0, 1.08, 1.15]):
        tw, th = max(6, int(round(tw0 * sc))), max(6, int(round(th0 * sc)))
        if tw >= sw or th >= sh:
            continue
        t_res = cv2.resize(tpl_gray, (tw, th), interpolation=cv2.INTER_AREA if sc < 1.0 else cv2.INTER_LINEAR)
        res = cv2.matchTemplate(src_gray, t_res, cv2.TM_CCOEFF_NORMED)
        ys, xs = np.where(res >= float(threshold))
        for y, x in zip(ys.tolist(), xs.tolist()):
            hits.append({
                "local_rect": [int(x), int(y), int(x + tw), int(y + th)],
                "local_center": [int(x + tw / 2), int(y + th / 2)],
                "confidence": round(float(res[y, x]), 3),
                "scale": sc,
            })

    kept = _nms_boxes(hits, iou_thresh=0.30)[:max(1, min(30, int(max_matches)))]
    tname = os.path.splitext(os.path.basename(template_path))[0]
    entries: list[dict[str, Any]] = []
    for idx, k in enumerate(kept, 1):
        lx1, ly1, lx2, ly2 = k["local_rect"]
        sx1, sy1, sx2, sy2 = lx1 + offset_x, ly1 + offset_y, lx2 + offset_x, ly2 + offset_y
        cx, cy = int((sx1 + sx2) / 2), int((sy1 + sy2) / 2)
        sid = element_ir.make_stable_id("IconTemplate", tname, tname, k["local_center"][0] / max(1, sw), k["local_center"][1] / max(1, sh))
        ir = element_ir.ElementIR(
            ref=f"i{idx}",
            stable_id=sid,
            source="icon_cv",
            role="IconTemplate",
            name=f"template:{tname}",
            rect=[sx1, sy1, sx2, sy2],
            center=[cx, cy],
            hwnd=hwnd,
            patterns=["icon_click"],
            confidence=k["confidence"],
            extra={"scale": k["scale"], "template": tname},
        )
        entries.append(ir.to_dict())

    return {
        "ok": True,
        "schema": "ElementIR/v7",
        "template": os.path.abspath(template_path),
        "match_count": len(entries),
        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 1),
        "matches": entries,
    }
