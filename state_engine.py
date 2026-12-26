#!/usr/bin/env python3
"""v5.0 Apex Tri-Modal Atomic State Fusion, Stable Element Tokens & Semantic Delta Diff Engine.

Surpasses cua-driver's get_window_state + element_token loop by:
  1. Fusing PrintWindow (occlusion-free) + Full UIA Pattern Tree + Offline WinRT OCR (auto-activated
     when UIA nodes are sparse on self-drawn/Electron/creative/game apps) into ONE unified token space
     (`e1..eN` for UIA, `o1..oM` for OCR).
  2. Assigning cross-frame stable fingerprints (`stable_id`) resilient to window moves and list reflows.
  3. Computing Semantic Delta Diffs (`added`, `removed`, `changed` states/values/toggles) against the
     previous snapshot for the same HWND — enabling 60-85% token reduction (`diff_only=True`) and
     instant closed-loop action verification.
"""
from __future__ import annotations

from collections import deque
import hashlib
import os
import time
from typing import Any, Callable, Optional

from PIL import Image, ImageDraw
import win32gui

import bg_driver
from kernel import element_ir, privacy_guard
import native_bridge
import reliability
import vision_tools

_INTERACTIVE_AND_STATE_TYPES = {
    "ButtonControl", "HyperlinkControl", "EditControl", "DocumentControl",
    "MenuItemControl", "TabItemControl", "CheckBoxControl", "RadioButtonControl",
    "ComboBoxControl", "ListItemControl", "TreeItemControl", "SliderControl",
    "SplitButtonControl", "SpinnerControl", "DataItemControl", "MenuBarControl",
}

_UIA_COLORS = [
    (66, 133, 244),   # Gemini Blue
    (139, 92, 246),   # Nebula Violet
    (14, 165, 233),   # Aurora Cyan
    (16, 185, 129),   # Emerald
]
_OCR_COLOR = (236, 72, 153)  # Magenta-Pink for self-drawn OCR tokens
_ICON_COLOR = (245, 158, 11)   # Amber-Gold for local icon-detector tokens

# Per-HWND snapshot registry: hwnd -> {ts, state_hash, win_rect, tokens: {ref: entry}, by_stable: {sid: entry}}
_SNAPSHOTS: dict[int, dict[str, Any]] = {}
_EXTERNAL_SNAPSHOTS: dict[str, dict[str, Any]] = {}
_LAST_HWND: int = 0
_LAST_EXT_KEY: str = ""


def register_external_tokens(
    source_key: int | str,
    entries: list[dict[str, Any]],
    title: str = "",
    win_rect: Optional[list[int]] = None,
    state_hash: str = "",
    merge_into_hwnd: bool = False,
    replace_prefix: str = "",
) -> None:
    """Register CDP (`c*`) or Icon-Detector (`i*`) ElementIR tokens so core `act_element(ref=...)` works seamlessly!

    When `merge_into_hwnd=True`, stale tokens sharing `replace_prefix` (or auto-inferred letter prefixes of
    incoming `entries`, e.g. `i` for `i1..iK`) are purged BEFORE inserting fresh entries so rescans with fewer
    or zero matches never leave ghost tokens behind.
    """
    global _LAST_HWND, _LAST_EXT_KEY
    if merge_into_hwnd and isinstance(source_key, int) and source_key > 0:
        snap = _SNAPSHOTS.get(source_key)
        if snap is None:
            snap = {
                "ts": time.time(),
                "hwnd": source_key,
                "title": title,
                "state_hash": state_hash,
                "win_rect": list(win_rect or [0, 0, 0, 0]),
                "tokens": {},
                "by_stable": {},
                "status_texts": [],
            }
            _SNAPSHOTS[source_key] = snap

        # Determine which token ref prefixes to purge before merging fresh tokens
        purge_prefixes: set[str] = set()
        if replace_prefix:
            purge_prefixes.add(str(replace_prefix).strip())
        for e in entries:
            ref = str(e.get("ref") or "")
            pfx = ""
            for ch in ref:
                if ch.isalpha():
                    pfx += ch
                else:
                    break
            if pfx and ref[len(pfx):].isdigit():
                purge_prefixes.add(pfx)

        if purge_prefixes:
            stale_refs = [
                k for k in list(snap["tokens"].keys())
                if any(k.startswith(p) and k[len(p):].isdigit() for p in purge_prefixes)
            ]
            for k in stale_refs:
                old_e = snap["tokens"].pop(k, None)
                if old_e is not None:
                    sid = old_e.get("stable_id")
                    if sid and snap["by_stable"].get(sid) is old_e:
                        snap["by_stable"].pop(sid, None)

        for e in entries:
            snap["tokens"][e["ref"]] = e
            snap["by_stable"][e["stable_id"]] = e
        snap["ts"] = time.time()
        _LAST_HWND = source_key
        return

    skey = str(source_key)
    _EXTERNAL_SNAPSHOTS[skey] = {
        "ts": time.time(),
        "source_key": skey,
        "title": title,
        "state_hash": state_hash,
        "tokens": {e["ref"]: e for e in entries},
        "by_stable": {e["stable_id"]: e for e in entries},
    }
    _LAST_EXT_KEY = skey


def get_known_element_boxes(hwnd: int, max_age_sec: float = 6.0) -> list[list[int]]:
    snap = _SNAPSHOTS.get(int(hwnd or 0))
    if not snap or (time.time() - float(snap.get("ts") or 0.0)) > max_age_sec:
        return []
    return [
        e["rect"] for e in (snap.get("tokens") or {}).values()
        if e.get("source") in ("uia", "winrt_ocr") and e.get("rect")
    ]


def _make_stable_id(ctype: str, auto_id: str, name: str, rel_cx: float, rel_cy: float) -> str:
    return element_ir.make_stable_id(ctype, auto_id, name, rel_cx, rel_cy)


def _compute_state_hash(entries: list[dict[str, Any]]) -> str:
    parts = []
    for e in entries:
        st = e.get("state") or {}
        parts.append(f"{e['stable_id']}:{e['name']}:{st.get('value', '')}:{st.get('toggle', '')}:{st.get('selected', '')}:{st.get('expanded', '')}:{st.get('range', '')}")
    return hashlib.sha1("\n".join(parts).encode("utf-8", errors="ignore")).hexdigest()[:12]


def _diff_snapshots(prev: Optional[dict[str, Any]], curr_entries: list[dict[str, Any]]) -> dict[str, Any]:
    if not prev:
        return {"is_initial": True, "added_count": len(curr_entries), "removed_count": 0, "changed_count": 0, "added": [], "removed": [], "changed": []}

    prev_map: dict[str, dict[str, Any]] = prev.get("by_stable") or {}
    curr_map: dict[str, dict[str, Any]] = {e["stable_id"]: e for e in curr_entries}

    added = []
    changed = []
    removed = []

    for sid, e in curr_map.items():
        if sid not in prev_map:
            added.append({"ref": e["ref"], "type": e["type"], "name": e["name"], "source": e["source"]})
        else:
            pe = prev_map[sid]
            st0 = pe.get("state") or {}
            st1 = e.get("state") or {}
            if st0 != st1 or pe.get("name") != e.get("name"):
                changed.append({
                    "ref": e["ref"],
                    "type": e["type"],
                    "name": e["name"],
                    "before": {"name": pe.get("name"), **st0},
                    "after": {"name": e.get("name"), **st1},
                })

    for sid, pe in prev_map.items():
        if sid not in curr_map:
            removed.append({"prev_ref": pe["ref"], "type": pe["type"], "name": pe["name"]})

    return {
        "is_initial": False,
        "added_count": len(added),
        "removed_count": len(removed),
        "changed_count": len(changed),
        "added": added[:20],
        "removed": removed[:20],
        "changed": changed[:20],
    }


def _format_entry_md(e: dict[str, Any]) -> str:
    st = e.get("state") or {}
    st_parts = []
    if "value" in st and st["value"] != "":
        st_parts.append(f'val="{str(st["value"])[:36]}"')
    if "toggle" in st:
        st_parts.append(f"toggle={st['toggle']}")
    if "selected" in st and st["selected"]:
        st_parts.append("selected")
    if "expanded" in st and st["expanded"] != "leaf":
        st_parts.append(st["expanded"])
    if "range" in st:
        r = st["range"]
        st_parts.append(f"range={r[1]:.1f}[{r[0]:.0f}..{r[2]:.0f}]")

    pats = e.get("patterns") or []
    meta = ",".join(pats + st_parts) if (pats or st_parts) else e.get("source", "")
    cx, cy = e["center"]
    nm = e["name"] or "(unnamed)"
    return f'- [{e["ref"]}] {e["type"]} "{nm}" ({meta}) @({cx},{cy})'


def observe_window_state(
    hwnd: int,
    save_path: str = "",
    include_ocr: str = "auto",
    include_icons: str = "off",
    include_screenshot: bool = True,
    diff_only: bool = False,
    max_elements: int = 75,
    max_depth: int = 20,
    max_width: int = 1440,
    ocr_lang: str = "zh-Hans-CN",
) -> dict[str, Any]:
    """Single-call atomic observation: PrintWindow + UIA Full Patterns + Auto WinRT OCR + Stable Tokens + Semantic Diff."""
    global _LAST_HWND
    import uiautomation as auto

    t0 = time.time()
    if not hwnd or not win32gui.IsWindow(hwnd):
        return {"ok": False, "error": "Invalid target HWND"}

    title = win32gui.GetWindowText(hwnd) or ""
    cls_name = ""
    try:
        cls_name = win32gui.GetClassName(hwnd) or ""
    except Exception:
        pass

    # Capture-layer privacy blacklist check BEFORE grabbing pixels or UIA tree
    verdict = privacy_guard.check_window_privacy(hwnd, title=title)
    if verdict.blocked:
        return {
            "ok": False,
            "schema": "ElementIR/v7",
            "hwnd": hwnd,
            "title": title,
            "process_name": verdict.process_name,
            "privacy_blocked": True,
            "error": verdict.reason,
            "privacy": verdict.to_dict(),
        }

    img, win_rect, cap_mode = vision_tools.capture_window_image(hwnd)
    wl, wt, wr, wb = win_rect
    ww = max(1, wr - wl)
    wh = max(1, wb - wt)

    # 1. Fast BFS over UIA tree extracting unified ElementIR, live states, and capture-layer redactions
    ir_elements: list[element_ir.ElementIR] = []
    entries: list[dict[str, Any]] = []
    status_texts: list[dict[str, Any]] = []
    seen_centers: list[tuple[int, int]] = []
    uia_boxes: list[list[int]] = []
    sensitive_rects: list[list[int]] = []
    redacted_count = 0

    target = auto.ControlFromHandle(hwnd)
    if target is not None:
        deadline = time.time() + 3.2
        q = deque([(target, 0)])
        visited = 0
        e_idx = 0

        while q and time.time() < deadline and visited < 820 and len(entries) < max_elements:
            ctrl, depth = q.popleft()
            visited += 1
            if depth > max_depth:
                continue
            try:
                ctype = ctrl.ControlTypeName
                if ctype == "TextControl" and len(status_texts) < 16:
                    nm_raw_t = (ctrl.Name or "").strip()
                    aid_t = (getattr(ctrl, "AutomationId", "") or "").strip()
                    if nm_raw_t and (aid_t or len(nm_raw_t) <= 80):
                        if aid_t:
                            nm_t, st_tags = privacy_guard.redact_text(nm_raw_t[:120])
                            if st_tags:
                                redacted_count += 1
                            if not any(st["automation_id"] == aid_t and st["text"] == nm_t for st in status_texts):
                                status_texts.append({"automation_id": aid_t[:48], "text": nm_t, **({"redacted": True} if st_tags else {})})
                if ctype in _INTERACTIVE_AND_STATE_TYPES:
                    r = ctrl.BoundingRectangle
                    rw, rh = r.width(), r.height()
                    is_editor = ctype in ("EditControl", "DocumentControl")
                    max_rw = ww * 1.03 if is_editor else ww * 0.96
                    max_rh = wh * 1.03 if is_editor else max(360, int(wh * 0.65))
                    if 6 <= rw <= max_rw and 6 <= rh <= max_rh:
                        cx = int((r.left + r.right) / 2)
                        cy = int((r.top + r.bottom) / 2)
                        if wl - 4 <= cx <= wr + 4 and wt - 4 <= cy <= wb + 4:
                            if not any(abs(cx - px) < 12 and abs(cy - py) < 12 for px, py in seen_centers):
                                seen_centers.append((cx, cy))
                                nm_raw = (ctrl.Name or "").strip()[:64]
                                aid = (getattr(ctrl, "AutomationId", "") or "").strip()[:48]
                                short_type = ctype.replace("Control", "")
                                rect_l = [int(r.left), int(r.top), int(r.right), int(r.bottom)]
                                pats, state = bg_driver.inspect_control_patterns(ctrl)

                                sens, sens_tags = privacy_guard.is_sensitive_control(ctrl, nm_raw, aid, short_type, rect=rect_l)
                                nm, nm_tags = privacy_guard.redact_text(nm_raw)
                                val_tags: list[str] = []
                                if sens:
                                    # Mask pixels for real password controls or compact secret inputs
                                    if ("uia_password" in sens_tags) or (rh <= 96):
                                        sensitive_rects.append(rect_l)
                                    if "value" in state and state["value"]:
                                        state["value"] = "[REDACTED]"
                                elif "value" in state and isinstance(state["value"], str) and state["value"]:
                                    red_val, val_tags = privacy_guard.redact_text(state["value"])
                                    state["value"] = red_val
                                    # Only pixel-blur compact single-line inputs; large editors keep text redacted
                                    # in ElementIR without blurring the entire editor pane!
                                    if val_tags and rh <= 72:
                                        sensitive_rects.append(rect_l)

                                all_ptags = list(dict.fromkeys(sens_tags + nm_tags + val_tags))
                                if all_ptags:
                                    redacted_count += 1

                                e_idx += 1
                                rel_cx = (cx - wl) / ww
                                rel_cy = (cy - wt) / wh
                                sid = _make_stable_id(short_type, aid, nm, rel_cx, rel_cy)
                                uia_boxes.append(rect_l)
                                ir = element_ir.ElementIR(
                                    ref=f"e{e_idx}",
                                    stable_id=sid,
                                    source="uia",
                                    role=short_type,
                                    name=nm,
                                    automation_id=aid,
                                    patterns=pats,
                                    state=state,
                                    rect=rect_l,
                                    center=[cx, cy],
                                    hwnd=int(ctrl.NativeWindowHandle or hwnd),
                                    confidence=1.0,
                                    redacted=bool(all_ptags),
                                    privacy_tags=all_ptags,
                                    _ctrl=ctrl,
                                )
                                ir_elements.append(ir)
                                entries.append(ir.to_dict(include_ctrl=True))
                for ch in ctrl.GetChildren():
                    q.append((ch, depth + 1))
            except Exception:
                continue

    # Capture-layer pixel masking BEFORE OCR or saving screenshot to disk!
    masked_pixel_regions = 0
    if img is not None and sensitive_rects:
        img, masked_pixel_regions = privacy_guard.mask_sensitive_regions(img, win_rect, sensitive_rects)

    uia_count = len(entries)

    # 2. Tri-Modal Auto WinRT OCR Fusion (runs on ALREADY pixel-masked image!)
    ocr_mode = (include_ocr or "auto").strip().lower()
    ocr_ran = False
    ocr_added = 0
    if img is not None and (ocr_mode == "always" or (ocr_mode == "auto" and uia_count < 10)):
        ocr_ran = True
        ocr_res = vision_tools.run_winrt_ocr(img, offset_x=wl, offset_y=wt, lang=ocr_lang)
        if ocr_res.get("ok"):
            o_idx = 0
            for ln in ocr_res.get("lines") or []:
                if len(entries) >= max_elements + 30:
                    break
                ltxt = (ln.get("text") or "").strip()[:56]
                if not ltxt:
                    continue
                cx, cy = ln["center"]
                covered = any(b[0] <= cx <= b[2] and b[1] <= cy <= b[3] for b in uia_boxes)
                if covered:
                    continue
                if any(abs(cx - px) < 12 and abs(cy - py) < 12 for px, py in seen_centers):
                    continue
                seen_centers.append((cx, cy))
                o_idx += 1
                ocr_added += 1
                rel_cx = (cx - wl) / ww
                rel_cy = (cy - wt) / wh
                sid = _make_stable_id("OCRText", "", ltxt, rel_cx, rel_cy)
                was_red = bool(ln.get("redacted"))
                if was_red:
                    redacted_count += 1
                ir_o = element_ir.ElementIR(
                    ref=f"o{o_idx}",
                    stable_id=sid,
                    source="winrt_ocr",
                    role="OCRText",
                    name=ltxt,
                    rect=ln["rect"],
                    center=[cx, cy],
                    hwnd=hwnd,
                    confidence=0.92,
                    redacted=was_red,
                    privacy_tags=["ocr_redacted"] if was_red else [],
                )
                ir_elements.append(ir_o)
                entries.append(ir_o.to_dict(include_ctrl=True))

    # 2b. Optional Lightweight Local Icon Detector Fusion (runs on ALREADY pixel-masked image!)
    icon_mode = (include_icons or "off").strip().lower()
    icon_ran = False
    icon_added = 0
    if img is not None and (icon_mode == "always" or (icon_mode == "auto" and uia_count < 12)):
        try:
            import icon_detector
            icon_ran = True
            known_boxes = [e["rect"] for e in entries if e.get("rect")]
            ires = icon_detector.detect_window_icons(
                img=img,
                offset_x=wl,
                offset_y=wt,
                hwnd=hwnd,
                exclude_boxes=known_boxes,
                blind_spots_only=True,
                max_icons=28,
            )
            if ires.get("ok"):
                for ic in (ires.get("icons") or []):
                    if len(entries) >= max_elements + 50:
                        break
                    icon_added += 1
                    entries.append(ic)
        except Exception:
            pass

    # 3. Compute State Hash & Semantic Delta Diff against prior snapshot of this HWND
    prev_snap = _SNAPSHOTS.get(hwnd)
    status_sig = "|".join(f"{s['automation_id']}={s['text']}" for s in status_texts)
    state_hash = hashlib.sha1((_compute_state_hash(entries) + "\n" + status_sig).encode("utf-8", errors="ignore")).hexdigest()[:12]
    delta = _diff_snapshots(prev_snap, entries)
    prev_status = {s["automation_id"]: s["text"] for s in (prev_snap.get("status_texts") or [])} if prev_snap else {}
    status_changes = []
    for s in status_texts:
        aid = s["automation_id"]
        if aid in prev_status and prev_status[aid] != s["text"]:
            status_changes.append({"automation_id": aid, "before": prev_status[aid], "after": s["text"]})
    if status_changes:
        delta["status_changed"] = status_changes
        delta["changed_count"] += len(status_changes)

    # 4. Draw color-coded Token Grounding Overlay on screenshot
    out_path = ""
    if include_screenshot and img is not None and save_path:
        canvas = img.convert("RGBA")
        draw = ImageDraw.Draw(canvas)
        font = vision_tools._load_badge_font(12)
        for idx, e in enumerate(entries):
            if e["source"] == "winrt_ocr":
                col = _OCR_COLOR
            elif str(e["source"]).startswith("icon_"):
                col = _ICON_COLOR
            else:
                col = _UIA_COLORS[idx % len(_UIA_COLORS)]
            rx1 = max(0, e["rect"][0] - wl)
            ry1 = max(0, e["rect"][1] - wt)
            rx2 = min(canvas.width - 1, e["rect"][2] - wl)
            ry2 = min(canvas.height - 1, e["rect"][3] - wt)
            draw.rounded_rectangle([rx1, ry1, rx2, ry2], radius=4, outline=(*col, 215), width=2)
            lbl = e["ref"]
            tw = 10 + len(lbl) * 7
            th = 17
            bx1 = max(0, min(canvas.width - tw - 1, rx1))
            by1 = max(0, ry1 - 9 if ry1 >= 10 else ry1)
            draw.rounded_rectangle([bx1, by1, bx1 + tw, by1 + th], radius=5, fill=(*col, 242), outline=(255, 255, 255, 230), width=1)
            draw.text((bx1 + 5, by1 + 1), lbl, fill=(255, 255, 255, 255), font=font)

        out_img = canvas.convert("RGB")
        if max_width > 0 and out_img.width > max_width:
            out_img = out_img.resize((max_width, int(out_img.height * max_width / out_img.width)), Image.LANCZOS)
        os.makedirs(os.path.dirname(os.path.abspath(save_path)), exist_ok=True)
        out_img.save(save_path, optimize=True)
        out_path = os.path.abspath(save_path)

    # 5. Update Snapshot Registry
    tokens_map = {e["ref"]: e for e in entries}
    stable_map = {e["stable_id"]: e for e in entries}
    _SNAPSHOTS[hwnd] = {
        "ts": time.time(),
        "hwnd": hwnd,
        "title": title,
        "state_hash": state_hash,
        "win_rect": [wl, wt, wr, wb],
        "tokens": tokens_map,
        "by_stable": stable_map,
        "status_texts": status_texts,
    }
    _LAST_HWND = hwnd

    # 6. Build ultra-compact Markdown representation (supports diff_only token savings!)
    if diff_only and prev_snap is not None:
        changed_refs = {c["ref"] for c in delta["changed"]} | {a["ref"] for a in delta["added"]}
        md_lines = [_format_entry_md(e) for e in entries if e["ref"] in changed_refs]
        for sc in delta.get("status_changed") or []:
            md_lines.append(f'- [status:{sc["automation_id"]}] "{sc["before"]}" -> "{sc["after"]}"')
        if not md_lines:
            md_lines = ["(no semantic UI change since previous snapshot)"]
    else:
        md_lines = [f'- [status:{s["automation_id"]}] "{s["text"]}"' for s in status_texts[:8]]
        md_lines.extend(_format_entry_md(e) for e in entries)

    # Strip non-JSON-serializable _ctrl handle from returned summaries
    clean_elements = [
        {k: v for k, v in e.items() if k != "_ctrl"}
        for e in entries
    ]

    return {
        "ok": True,
        "schema": "ElementIR/v7",
        "hwnd": hwnd,
        "title": title,
        "class_name": cls_name,
        "process_name": verdict.process_name,
        "window_rect": [wl, wt, wr, wb],
        "capture_mode": cap_mode,
        "screenshot_path": out_path,
        "state_hash": state_hash,
        "unchanged": (prev_snap is not None and prev_snap.get("state_hash") == state_hash),
        "uia_count": uia_count,
        "ocr_ran": ocr_ran,
        "ocr_count": ocr_added,
        "icon_ran": icon_ran,
        "icon_count": icon_added,
        "total_tokens": len(entries),
        "status_texts": status_texts,
        "modal_blocker": native_bridge.detect_modal_blocker(hwnd),
        "privacy": {
            "blocked": False,
            "redacted_count": redacted_count,
            "masked_pixel_regions": masked_pixel_regions,
        },
        "elapsed_ms": int((time.time() - t0) * 1000),
        "delta": delta,
        "markdown_tree": "\n".join(md_lines),
        "elements": clean_elements,
    }


def resolve_token(ref: str, hwnd: int = 0) -> tuple[Optional[dict[str, Any]], int]:
    """Resolve an element token (`e4`, `o2`, or 8-char `stable_id`) from the snapshot registry."""
    key = (ref or "").strip()
    if not key:
        return None, 0
    search_hwnds = []
    if hwnd and hwnd in _SNAPSHOTS:
        search_hwnds.append(hwnd)
    if _LAST_HWND and _LAST_HWND not in search_hwnds and _LAST_HWND in _SNAPSHOTS:
        search_hwnds.append(_LAST_HWND)
    for h in _SNAPSHOTS:
        if h not in search_hwnds:
            search_hwnds.append(h)

    for h in search_hwnds:
        snap = _SNAPSHOTS[h]
        if key in snap["tokens"]:
            return snap["tokens"][key], h
        if key in snap["by_stable"]:
            return snap["by_stable"][key], h

    # Fallback: search external registries (e.g. Tier 0.5 CDP `c*` tokens)
    ext_keys = []
    if _LAST_EXT_KEY and _LAST_EXT_KEY in _EXTERNAL_SNAPSHOTS:
        ext_keys.append(_LAST_EXT_KEY)
    for k in _EXTERNAL_SNAPSHOTS:
        if k not in ext_keys:
            ext_keys.append(k)
    for k in ext_keys:
        esnap = _EXTERNAL_SNAPSHOTS[k]
        if key in esnap["tokens"]:
            return esnap["tokens"][key], 0
        if key in esnap["by_stable"]:
            return esnap["by_stable"][key], 0
    return None, 0


def inspect_micro_region(
    hwnd: int,
    ref: str = "",
    x: int = 0,
    y: int = 0,
    radius: int = 160,
    zoom: float = 2.4,
    with_grid: bool = True,
    with_ocr: bool = True,
    save_path: str = "",
    ocr_lang: str = "zh-Hans-CN",
) -> dict[str, Any]:
    """Multi-scale precision zoom crop around any token or screen (x, y) from lossless PrintWindow capture."""
    cx, cy = int(x), int(y)
    target_meta: Optional[dict[str, Any]] = None
    if ref:
        entry, snap_hwnd = resolve_token(ref, hwnd=hwnd)
        if entry is None:
            return {"ok": False, "error": f"Token '{ref}' not found in live registry."}
        cx, cy = int(entry["center"][0]), int(entry["center"][1])
        hwnd = hwnd or snap_hwnd or int(entry.get("hwnd") or 0)
        target_meta = {"ref": entry["ref"], "name": entry["name"], "type": entry["type"], "rect": entry["rect"]}

    if not hwnd or not win32gui.IsWindow(hwnd):
        return {"ok": False, "error": "Invalid target HWND for micro-region inspection."}

    img, (wl, wt, wr, wb), cap_mode = vision_tools.capture_window_image(hwnd)
    if img is None:
        return {"ok": False, "error": f"Capture failed ({cap_mode})"}

    rad = max(48, min(480, int(radius)))
    lx1 = max(0, cx - wl - rad)
    ly1 = max(0, cy - wt - rad)
    lx2 = min(img.width, cx - wl + rad)
    ly2 = min(img.height, cy - wt + rad)
    if (lx2 - lx1) < 16 or (ly2 - ly1) < 16:
        return {"ok": False, "error": "Target center lies outside captured window bounds."}

    crop = img.crop((lx1, ly1, lx2, ly2))
    screen_origin = (wl + lx1, wt + ly1)

    ocr_lines = []
    if with_ocr:
        ores = vision_tools.run_winrt_ocr(crop, offset_x=screen_origin[0], offset_y=screen_origin[1], lang=ocr_lang)
        if ores.get("ok"):
            ocr_lines = [{"text": ln["text"], "center": ln["center"], "rect": ln["rect"]} for ln in (ores.get("lines") or [])]

    z = max(1.0, min(4.0, float(zoom)))
    zoomed = crop.resize((int(crop.width * z), int(crop.height * z)), Image.Resampling.LANCZOS).convert("RGBA")
    if with_grid:
        draw = ImageDraw.Draw(zoomed)
        font = vision_tools._load_badge_font(11)
        step = 40
        for gx in range(0, crop.width, step):
            px = int(gx * z)
            draw.line([(px, 0), (px, zoomed.height)], fill=(56, 189, 248, 105), width=1)
            lbl_x = str(screen_origin[0] + gx)
            draw.rectangle([px + 2, 1, px + 8 + len(lbl_x) * 7, 15], fill=(15, 23, 42, 195))
            draw.text((px + 4, 2), lbl_x, fill=(248, 250, 252, 245), font=font)
        for gy in range(0, crop.height, step):
            py = int(gy * z)
            draw.line([(0, py), (zoomed.width, py)], fill=(56, 189, 248, 105), width=1)
            lbl_y = str(screen_origin[1] + gy)
            draw.rectangle([2, py + 2, 8 + len(lbl_y) * 7, py + 16], fill=(15, 23, 42, 195))
            draw.text((4, py + 3), lbl_y, fill=(248, 250, 252, 245), font=font)
        # Crosshair on exact target center
        tcx = int((cx - screen_origin[0]) * z)
        tcy = int((cy - screen_origin[1]) * z)
        draw.line([(tcx - 16, tcy), (tcx + 16, tcy)], fill=(236, 72, 153, 240), width=2)
        draw.line([(tcx, tcy - 16), (tcx, tcy + 16)], fill=(236, 72, 153, 240), width=2)

    out_p = ""
    if save_path:
        os.makedirs(os.path.dirname(os.path.abspath(save_path)), exist_ok=True)
        zoomed.convert("RGB").save(save_path, optimize=True)
        out_p = os.path.abspath(save_path)

    return {
        "ok": True,
        "path": out_p,
        "capture_mode": cap_mode,
        "focus_center": [cx, cy],
        "screen_rect": [screen_origin[0], screen_origin[1], wl + lx2, wt + ly2],
        "zoom": z,
        "target": target_meta,
        "ocr_lines": ocr_lines[:24],
    }


def execute_token_action(
    ref: str,
    action: str = "click",
    value: Any = None,
    delivery_mode: str = "background",
    hwnd: int = 0,
    button: str = "left",
    clicks: int = 1,
    verify: bool = True,
    confirm_destructive: bool = False,
    foreground_fallback: Optional[Callable[[int, int, str, int], None]] = None,
    target_lock_cb: Optional[Callable[[list[int]], None]] = None,
) -> dict[str, Any]:
    """Execute any semantic or spatial action on a unified `e*`/`o*` token with TVAE verification,
    blast-radius destructive guard, modal blocker radar, and multi-tier loop detection!"""
    entry, snap_hwnd = resolve_token(ref, hwnd=hwnd)
    if entry is None:
        return {
            "ok": False,
            "error": f"Token '{ref}' not found in live registry. Call observe_window() or cdp_observe() first.",
        }

    # Tier 0.5 CDP unified dispatch: `act_element(ref="c3", ...)` routes straight to CDP bridge!
    if entry.get("source") == "cdp":
        import cdp_bridge
        extra = entry.get("extra") or {}
        return cdp_bridge.act_cdp_target(
            action=action,
            ref=entry["ref"],
            value="" if value is None else str(value),
            target=str(extra.get("cdp_target_id") or ""),
            port=int(extra.get("cdp_port") or 0),
            confirm_destructive=confirm_destructive,
        )

    target_hwnd = snap_hwnd or entry.get("hwnd", 0)
    cx, cy = entry["center"]
    rect = entry["rect"]
    ctrl = entry.get("_ctrl")
    act = (action or "click").strip().lower()

    # 1. Pre-Action Destructive Blast-Radius Guard
    guard_hit = reliability.check_destructive_guard(entry.get("name", ""), action=act, confirm_destructive=confirm_destructive)
    if guard_hit is not None:
        guard_hit["ref"] = entry["ref"]
        return guard_hit

    # 2. Pre-Action Modal Blocker Radar (avoid blindly clicking a frozen parent window!)
    modal_pre = native_bridge.detect_modal_blocker(target_hwnd) if target_hwnd else {"blocked": False}

    # 3. Pre-Action Local Patch & State Snapshot (for TVAE post-action verification)
    patch_pre = None
    state_pre = None
    snap_hash = (_SNAPSHOTS.get(target_hwnd) or {}).get("state_hash", "")
    if verify and act not in ("read", "scroll_into_view"):
        patch_pre = reliability.grab_local_patch(target_hwnd, rect, pad=56)
        if ctrl is not None:
            try:
                _, state_pre = bg_driver.inspect_control_patterns(ctrl)
            except Exception:
                state_pre = None

    if target_lock_cb is not None and rect:
        try:
            target_lock_cb(rect)
        except Exception:
            pass

    def _finalize(res: dict[str, Any]) -> dict[str, Any]:
        res["ref"] = entry["ref"]
        res["stable_id"] = entry["stable_id"]
        res["target_name"] = entry["name"]
        res["source"] = entry["source"]
        if modal_pre.get("blocked"):
            res["modal_warning"] = f"Target window had an active modal popup before action: {modal_pre.get('active_popup')}"

        if verify and res.get("ok") and act not in ("read", "scroll_into_view"):
            time.sleep(0.14)
            patch_post = reliability.grab_local_patch(target_hwnd, rect, pad=56)
            pdiff = reliability.patch_diff_score(patch_pre, patch_post)
            modal_post = native_bridge.detect_modal_blocker(target_hwnd) if target_hwnd else {"blocked": False}
            new_popup = (not modal_pre.get("blocked")) and bool(modal_post.get("blocked"))

            sem_changed = False
            state_post = None
            if ctrl is not None:
                try:
                    _, state_post = bg_driver.inspect_control_patterns(ctrl)
                    if state_pre is not None and state_post != state_pre:
                        sem_changed = True
                except Exception:
                    pass

            # In background UIA value_set/toggle/invoke, semantic change or pixel delta or popup confirms effect
            verified_effect = bool(
                sem_changed
                or new_popup
                or (pdiff >= 1.2)
                or (res.get("delivery_used") in ("uia_invoke", "uia_toggle", "uia_select", "uia_value_set", "uia_range_set", "uia_expand", "uia_collapse"))
            )
            res["verified_effect"] = verified_effect
            res["local_pixel_diff"] = pdiff
            if sem_changed:
                res["state_transition"] = {"before": state_pre, "after": state_post}
            if new_popup:
                res["opened_modal_popup"] = modal_post.get("active_popup")
            if not verified_effect:
                res["verification_warning"] = (
                    "No visual or semantic state delta detected around target control; "
                    "control may be disabled, require foreground focus, or be blocked."
                )

            loop_info = reliability.LOOP_TRACKER.record_and_check(
                hwnd=target_hwnd,
                action=act,
                target=entry["stable_id"],
                state_hash=snap_hash,
                effect_detected=(sem_changed or new_popup or pdiff >= 1.2),
            )
            if loop_info.get("loop_detected"):
                res["loop_guard"] = loop_info
        return res

    # Pure UIA semantic actions (toggle / select / expand / collapse / set_range / scroll / read / scroll_into_view)
    if act in ("toggle", "select", "expand", "collapse", "set_range", "scroll", "read", "scroll_into_view"):
        if ctrl is not None:
            res = bg_driver.uia_act_control(ctrl, action=act, value=value)
            if res.get("ok"):
                return _finalize(res)
            if act == "scroll" and target_hwnd:
                clicks_n = -3 if str(value or "down").lower() in ("down", "page_down") else 3
                return _finalize(bg_driver.post_bg_scroll(target_hwnd, clicks_n, cx, cy))
            return _finalize(res)
        if act == "scroll" and target_hwnd:
            clicks_n = -3 if str(value or "down").lower() in ("down", "page_down") else 3
            return _finalize(bg_driver.post_bg_scroll(target_hwnd, clicks_n, cx, cy))
        return {"ok": False, "error": f"Action '{act}' requires a UIA control (token '{ref}' is {entry['source']})."}

    # Background silent text fill (`set_value` / `type` / `fill`)
    if act in ("set_value", "type", "fill"):
        txt = "" if value is None else str(value)
        if ctrl is not None:
            r_val = bg_driver.uia_act_control(ctrl, action="set_value", value=txt)
            if r_val.get("ok"):
                return _finalize(r_val)
        ctrl_hwnd = int(entry.get("hwnd") or 0)
        if ctrl_hwnd and win32gui.IsWindow(ctrl_hwnd):
            leaf, _, _ = bg_driver.resolve_child_hwnd(target_hwnd or ctrl_hwnd, cx, cy)
            r_ch = bg_driver.post_bg_text(leaf, txt, press_enter=False)
            if r_ch.get("ok"):
                return _finalize(r_ch)
        return {
            "ok": False,
            "ref": entry["ref"],
            "error": "Target control does not support UIA ValuePattern or background WM_CHAR; use focus_window + type_text(physical=True).",
        }

    # Click / Invoke -> Full 5-Tier Adaptive Background Delivery Ladder!
    res = bg_driver.deliver_click(
        cx,
        cy,
        hwnd=target_hwnd,
        button=button,
        clicks=clicks,
        delivery_mode=delivery_mode,
        ctrl=ctrl,
        foreground_fallback=foreground_fallback,
    )
    return _finalize(res)
