#!/usr/bin/env python3
"""Perception, ElementIR Tri-Modal Fusion, Vision, SoM, OCR & Color Probe Plugin (desktop-control v7.0)."""
from __future__ import annotations

import os
import time
from typing import Any, Optional

import mss
from PIL import Image, ImageDraw
import win32gui

import bg_driver
from kernel import privacy_guard
from kernel.event_bus import EVENT_BUS
import native_bridge
import pro_input
import state_engine
import vision_tools


def register(registry: Any, ctx: Any) -> None:
    def observe_window(
        title_keyword: str = "",
        include_ocr: str = "auto",
        include_icons: str = "off",
        include_screenshot: bool = True,
        diff_only: bool = False,
        max_elements: int = 75,
        max_width: int = 1440,
        ocr_lang: str = "zh-Hans-CN",
    ) -> dict:
        """[v7.5 ElementIR] Single-call atomic observation: PrintWindow (occlusion-free) + UIA 7-Pattern Tree +
        Auto Offline WinRT OCR + Optional Local Icon Detector (`include_icons='off'|'auto'|'always'`) +
        Capture-Layer Privacy Guard + Unified ElementIR Tokens (`e*`/`o*`/`i*`) + Semantic Delta Diff!

        Use returned `ref` tokens (`e4`, `o2`, `i1`, or 8-char `stable_id`) directly with `act_element(...)`.
        Set `diff_only=True` after an action to get ONLY changed/added elements and save 60-91% tokens!
        """
        ab = ctx.overlay.is_aborted(auto_clear_stale=True)
        if ab:
            return ab
        hwnd = ctx.resolve_target_hwnd(title_keyword)
        if not hwnd or not win32gui.IsWindow(hwnd):
            return {"ok": False, "error": f"Target window not found: {title_keyword!r}"}

        blocked = ctx.enforce_privacy(hwnd=hwnd)
        if blocked:
            return blocked

        ctx.bind_overlay_hwnd(hwnd, f"后台观测 · {(win32gui.GetWindowText(hwnd) or '')[:18]}")
        ctx.prune_shot_dir()
        save_path = os.path.join(ctx.shot_dir, f"apex_{int(time.time() * 1000)}.png") if include_screenshot else ""
        res = state_engine.observe_window_state(
            hwnd=hwnd,
            save_path=save_path,
            include_ocr=include_ocr,
            include_icons=include_icons,
            include_screenshot=include_screenshot,
            diff_only=diff_only,
            max_elements=max(10, min(120, int(max_elements))),
            max_width=max(640, min(1920, int(max_width))),
            ocr_lang=ocr_lang,
        )
        if res.get("ok"):
            ctx.bind_overlay_hwnd(hwnd, f"已就绪 ({res['total_tokens']} 控件) · {(res.get('title') or '')[:16]}")
        return res

    def wait_for_settled(
        title_keyword: str = "",
        timeout: float = 10.0,
        settle_sec: float = 0.55,
        expect_text: str = "",
        expect_modal: bool = False,
    ) -> dict:
        """Hybrid visual-settle & condition waiter: waits until loading animations stop changing
        (frame diff < 0.85 for `settle_sec`) AND optional `expect_text` / `expect_modal` is satisfied!
        """
        ab = ctx.overlay.is_aborted()
        if ab:
            return ab
        hwnd = ctx.resolve_target_hwnd(title_keyword)
        if not hwnd:
            return {"ok": False, "error": "Target window not found"}
        blocked = ctx.enforce_privacy(hwnd=hwnd)
        if blocked:
            return blocked

        t0 = time.time()
        deadline = t0 + max(1.0, min(30.0, float(timeout)))
        prev_img, (wl, wt, _, _), _ = vision_tools.capture_window_image(hwnd)
        stable_since: Optional[float] = None
        if not EVENT_BUS.is_running():
            EVENT_BUS.start()
        ev_cursor = EVENT_BUS.current_seq()

        while time.time() < deadline:
            if expect_modal:
                m = native_bridge.detect_modal_blocker(hwnd)
                if m.get("blocked"):
                    return {"ok": True, "reason": "modal_appeared", "elapsed_sec": round(time.time() - t0, 2), "modal": m}
                # Event-driven wait for modal/dialog creation (0% CPU instead of blind 250ms polling)
                ev_w = EVENT_BUS.wait_event(
                    hwnd=0,
                    event_types=["modal"],
                    timeout=min(0.65, max(0.08, deadline - time.time())),
                    since_seq=ev_cursor,
                    abort_fn=ctx.overlay.is_aborted,
                )
                if ev_w.get("aborted"):
                    return {"ok": False, "aborted": True}
                ev_cursor = int(ev_w.get("next_seq") or ev_cursor)
                if ev_w.get("triggered"):
                    m2 = native_bridge.detect_modal_blocker(hwnd)
                    if m2.get("blocked"):
                        return {
                            "ok": True,
                            "reason": "modal_appeared_via_winevent",
                            "elapsed_sec": round(time.time() - t0, 2),
                            "modal": m2,
                            "trigger_event": ev_w.get("event"),
                        }
            else:
                if ctx.overlay.sleep_abortable(0.25):
                    return {"ok": False, "aborted": True}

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

    def screenshot(
        save_path: str = "",
        grid: bool = False,
        grid_step: int = 200,
        max_width: int = 1280,
        monitor: int = 1,
    ) -> dict:
        """Capture a monitor screenshot (with capture-layer privacy guard on visible blacklisted windows)."""
        fg_hwnd = win32gui.GetForegroundWindow()
        if fg_hwnd:
            blocked = ctx.enforce_privacy(hwnd=fg_hwnd)
            if blocked:
                return blocked

        if not save_path:
            save_path = os.path.join(ctx.shot_dir, f"screen_{int(time.time() * 1000)}.png")
        os.makedirs(os.path.dirname(os.path.abspath(save_path)), exist_ok=True)

        with mss.MSS() as sct:
            mon_idx = max(0, min(int(monitor), len(sct.monitors) - 1))
            mon_rect = sct.monitors[mon_idx]
            raw = sct.grab(mon_rect)
            img = Image.frombytes("RGB", raw.size, raw.rgb)

        # Mask any visible blacklisted window rectangles directly on full-screen captures!
        blocked_rects = []
        for w in ctx.list_windows_raw(60):
            if w.get("privacy_blocked") and not w.get("minimized"):
                blocked_rects.append(w["rect"])
        masked_cnt = 0
        if blocked_rects:
            img, masked_cnt = privacy_guard.mask_sensitive_regions(
                img,
                (int(mon_rect["left"]), int(mon_rect["top"]), int(mon_rect["left"] + mon_rect["width"]), int(mon_rect["top"] + mon_rect["height"])),
                blocked_rects,
            )

        orig_w, orig_h = img.size
        if grid and grid_step >= 50:
            ov = img.convert("RGBA")
            draw = ImageDraw.Draw(ov)
            for x in range(grid_step, orig_w, grid_step):
                draw.line([(x, 0), (x, orig_h)], fill=(120, 160, 255, 85), width=1)
                draw.rectangle([x + 2, 2, x + 46, 18], fill=(14, 16, 30, 175))
                draw.text((x + 4, 4), str(x + int(mon_rect["left"])), fill=(180, 215, 255, 255))
            for y in range(grid_step, orig_h, grid_step):
                draw.line([(0, y), (orig_w, y)], fill=(120, 160, 255, 85), width=1)
                draw.rectangle([2, y + 2, 46, y + 18], fill=(14, 16, 30, 175))
                draw.text((4, y + 4), str(y + int(mon_rect["top"])), fill=(180, 215, 255, 255))
            img = ov.convert("RGB")

        if max_width > 0 and orig_w > max_width:
            img = img.resize((max_width, int(orig_h * max_width / orig_w)), Image.LANCZOS)

        img.save(save_path, optimize=True)
        ctx.prune_shot_dir()
        return {
            "ok": True,
            "path": os.path.abspath(save_path),
            "monitor": mon_idx,
            "offset": [int(mon_rect["left"]), int(mon_rect["top"])],
            "screen_width": orig_w,
            "screen_height": orig_h,
            "masked_privacy_windows": masked_cnt,
            "foreground_window": ctx.get_foreground_title(),
        }

    def capture_window(
        title_keyword: str = "",
        save_path: str = "",
        max_width: int = 1440,
    ) -> dict:
        """Capture a window EVEN WHEN OCCLUDED via PrintWindow(PW_RENDERFULLCONTENT) with privacy blacklist enforcement."""
        ab = ctx.overlay.is_aborted()
        if ab:
            return ab
        hwnd = ctx.resolve_target_hwnd(title_keyword)
        if not hwnd:
            return {"ok": False, "error": "Target window not found"}
        blocked = ctx.enforce_privacy(hwnd=hwnd)
        if blocked:
            return blocked

        img, rect, mode = vision_tools.capture_window_image(hwnd)
        if img is None:
            return {"ok": False, "error": f"Failed to capture window (mode={mode})"}
        if not save_path:
            save_path = os.path.join(ctx.shot_dir, f"window_{int(time.time() * 1000)}.png")
        os.makedirs(os.path.dirname(os.path.abspath(save_path)), exist_ok=True)
        orig_w, orig_h = img.size
        if max_width > 0 and orig_w > max_width:
            img = img.resize((max_width, int(orig_h * max_width / orig_w)), Image.LANCZOS)
        img.save(save_path, optimize=True)
        ctx.prune_shot_dir()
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

    def annotated_screenshot(
        title_keyword: str = "",
        max_items: int = 55,
        max_depth: int = 18,
        max_width: int = 1440,
        save_path: str = "",
    ) -> dict:
        """Set-of-Mark (SoM) Grounding outputting unified ElementIR badges [1..N] with capture-layer pixel masking."""
        ab = ctx.overlay.is_aborted()
        if ab:
            return ab
        hwnd = ctx.resolve_target_hwnd(title_keyword)
        if not hwnd:
            return {"ok": False, "error": "Target window not found"}
        blocked = ctx.enforce_privacy(hwnd=hwnd)
        if blocked:
            return blocked

        img, rect, cap_mode = vision_tools.capture_window_image(hwnd)
        if img is None:
            return {"ok": False, "error": f"Window capture failed ({cap_mode})"}
        if not save_path:
            save_path = os.path.join(ctx.shot_dir, f"som_{int(time.time() * 1000)}.png")
        res = vision_tools.build_som_annotated(
            hwnd=hwnd,
            img=img,
            win_rect=rect,
            max_items=max_items,
            max_depth=max_depth,
            save_path=save_path,
            max_width=max_width,
        )
        ctx.prune_shot_dir()
        res["capture_mode"] = cap_mode
        res["title"] = win32gui.GetWindowText(hwnd)
        return res

    def click_mark(mark_id: int, button: str = "left", clicks: int = 1, physical: bool = False, delivery_mode: str = "auto") -> dict:
        """Click a numbered Set-of-Mark control via 5-Tier Zero-Cursor Ladder + Target Lock Reticle."""
        ab = ctx.overlay.is_aborted()
        if ab:
            return ab
        mark = vision_tools.get_som_mark(int(mark_id))
        if not mark:
            return {"ok": False, "error": f"Mark #{mark_id} not found — call annotated_screenshot() first."}

        cx, cy = int(mark["center"][0]), int(mark["center"][1])
        ctx.ensure_overlay(f"锁定点击 [#{mark_id}] {mark.get('name', '')[:18]}")
        ctx.overlay.flash_target_lock(mark["rect"])
        ctx.overlay.glide_cursor(cx, cy, click_ripple=True, duration=0.25)

        eff_mode = "foreground" if physical else (delivery_mode or "auto")
        hwnd = int(mark.get("hwnd") or ctx.bound_hwnd or win32gui.WindowFromPoint((cx, cy)) or 0)
        blocked = ctx.enforce_privacy(hwnd=hwnd)
        if blocked:
            return blocked
        res = bg_driver.deliver_click(
            cx, cy, hwnd=hwnd, button=button, clicks=clicks,
            delivery_mode=eff_mode, foreground_fallback=ctx.warp_click_restore,
        )
        res["mark"] = mark
        res["real_mouse_untouched"] = (res.get("cursor_moved_px", 0.0) == 0.0)
        return res

    def ocr_find(text: str, title_keyword: str = "", lang: str = "zh-Hans-CN") -> dict:
        """Offline Windows native WinRT OCR with capture-layer privacy redaction."""
        ab = ctx.overlay.is_aborted()
        if ab:
            return ab
        hwnd = ctx.resolve_target_hwnd(title_keyword)
        if hwnd and win32gui.IsWindow(hwnd) and not win32gui.IsIconic(hwnd):
            blocked = ctx.enforce_privacy(hwnd=hwnd)
            if blocked:
                return blocked
            img, rect, cap_mode = vision_tools.capture_window_image(hwnd)
            ox, oy = rect[0], rect[1]
        else:
            fg_hwnd = win32gui.GetForegroundWindow()
            if fg_hwnd:
                blocked = ctx.enforce_privacy(hwnd=fg_hwnd)
                if blocked:
                    return blocked
            with mss.MSS() as sct:
                m1 = sct.monitors[1]
                raw = sct.grab(m1)
                img = Image.frombytes("RGB", raw.size, raw.rgb)
                ox, oy = int(m1["left"]), int(m1["top"])
                cap_mode = "primary_screen"
                blocked_rects = [
                    w["rect"] for w in ctx.list_windows_raw(60)
                    if w.get("privacy_blocked") and not w.get("minimized")
                ]
                if blocked_rects:
                    img, _ = privacy_guard.mask_sensitive_regions(
                        img, (ox, oy, ox + int(m1["width"]), oy + int(m1["height"])), blocked_rects
                    )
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
            "redacted_lines": ocr_res.get("redacted_lines", 0),
            "total_lines_scanned": len(ocr_res.get("lines") or []),
        }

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
        """Find text on screen via native WinRT OCR, flash Target Lock Reticle, and click via 5-Tier Zero-Cursor Ladder."""
        res = ocr_find(text=text, title_keyword=title_keyword, lang=lang)
        if not res.get("ok"):
            return res
        matches = res.get("matches") or []
        if not matches:
            return {"ok": False, "error": f"Text '{text}' not found via WinRT OCR"}
        pick = matches[max(0, min(int(match_index), len(matches) - 1))]
        cx, cy = int(pick["center"][0]), int(pick["center"][1])
        ctx.ensure_overlay(f"OCR 精准点击：{pick['text'][:18]}")
        ctx.overlay.flash_target_lock(pick["rect"])
        ctx.overlay.glide_cursor(cx, cy, click_ripple=True, duration=0.25)

        eff_mode = "foreground" if physical else (delivery_mode or "auto")
        hwnd = ctx.resolve_target_hwnd(title_keyword) or int(win32gui.WindowFromPoint((cx, cy)) or 0)
        out = bg_driver.deliver_click(
            cx, cy, hwnd=hwnd, button=button, clicks=clicks,
            delivery_mode=eff_mode, foreground_fallback=ctx.warp_click_restore,
        )
        out["match"] = pick
        out["real_mouse_untouched"] = (out.get("cursor_moved_px", 0.0) == 0.0)
        return out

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
        """Multi-scale lossless PrintWindow zoom crop (2.4x) + screen-coord ruler + local WinRT OCR around any ElementIR token or (x, y)."""
        ab = ctx.overlay.is_aborted()
        if ab:
            return ab
        hwnd = ctx.resolve_target_hwnd(title_keyword)
        if hwnd:
            blocked = ctx.enforce_privacy(hwnd=hwnd)
            if blocked:
                return blocked
            ctx.bind_overlay_hwnd(hwnd, f"精微放大观测 · {ref or f'({x},{y})'}")
        ctx.prune_shot_dir()
        save_p = os.path.join(ctx.shot_dir, f"micro_{int(time.time() * 1000)}.png")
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

    def wait_for_state_change(
        title_keyword: str = "",
        timeout: float = 8.0,
        poll_interval: float = 0.45,
        include_ocr: str = "never",
    ) -> dict:
        """[v7.5 Event-Driven] Wait for semantic ElementIR UI mutation via Win32 SetWinEventHook
        (0% busy-wait polling; wakes in <5ms on native/Electron UI changes, with 2.2s gentle fallback for self-drawn DX/Canvas).
        """
        ab = ctx.overlay.is_aborted()
        if ab:
            return ab
        hwnd = ctx.resolve_target_hwnd(title_keyword)
        if not hwnd:
            return {"ok": False, "error": "Target window not found"}
        blocked = ctx.enforce_privacy(hwnd=hwnd)
        if blocked:
            return blocked

        if not EVENT_BUS.is_running():
            EVENT_BUS.start()
        ev_cursor = EVENT_BUS.current_seq()

        base = state_engine.observe_window_state(hwnd=hwnd, include_ocr=include_ocr, include_screenshot=False)
        if not base.get("ok"):
            return base
        base_hash = base["state_hash"]

        t0 = time.time()
        deadline = t0 + max(0.8, min(25.0, float(timeout)))
        # Gentle fallback ceiling for self-drawn DirectX/Canvas apps that emit zero WinEvents
        fallback_slice = max(0.8, min(2.4, float(poll_interval) * 3.0))
        uia_scans = 0
        event_wakes = 0

        while time.time() < deadline:
            rem = deadline - time.time()
            if rem <= 0:
                break
            ev_res = EVENT_BUS.wait_event(
                hwnd=hwnd,
                event_types=["ui_mutation"],
                timeout=min(rem, fallback_slice),
                since_seq=ev_cursor,
                abort_fn=ctx.overlay.is_aborted,
            )
            if ev_res.get("aborted"):
                return {"ok": False, "aborted": True}
            ev_cursor = int(ev_res.get("next_seq") or ev_cursor)
            if ev_res.get("triggered"):
                event_wakes += 1
                # Tiny coalesce window so rapid bursts (e.g. multiple controls updating) batch into 1 UIA scan
                if ctx.overlay.sleep_abortable(0.05):
                    return {"ok": False, "aborted": True}

            uia_scans += 1
            cur = state_engine.observe_window_state(hwnd=hwnd, include_ocr=include_ocr, include_screenshot=False, diff_only=True)
            if cur.get("ok") and cur.get("state_hash") != base_hash:
                return {
                    "ok": True,
                    "changed": True,
                    "delivery": "winevent_driven" if ev_res.get("triggered") else "fallback_heartbeat",
                    "trigger_event": ev_res.get("event") if ev_res.get("triggered") else None,
                    "event_wakes": event_wakes,
                    "uia_scans": uia_scans,
                    "elapsed_sec": round(time.time() - t0, 2),
                    "state_hash": cur["state_hash"],
                    "delta": cur["delta"],
                    "markdown_diff": cur["markdown_tree"],
                }
        return {
            "ok": True,
            "changed": False,
            "delivery": "winevent_driven",
            "event_wakes": event_wakes,
            "uia_scans": uia_scans,
            "elapsed_sec": round(time.time() - t0, 2),
            "state_hash": base_hash,
        }

    def wait_for_change(
        title_keyword: str = "",
        timeout: float = 8.0,
        threshold: float = 2.2,
        settle_sec: float = 0.35,
    ) -> dict:
        """Smart wait until target window visually changes and settles via PrintWindow diff."""
        ab = ctx.overlay.is_aborted()
        if ab:
            return ab
        hwnd = ctx.resolve_target_hwnd(title_keyword)
        if not hwnd:
            return {"ok": False, "error": "Target window not found"}
        blocked = ctx.enforce_privacy(hwnd=hwnd)
        if blocked:
            return blocked
        base_img, _, _ = vision_tools.capture_window_image(hwnd)
        if base_img is None:
            return {"ok": False, "error": "Unable to capture baseline window image"}

        t0 = time.time()
        cap_to = max(0.5, min(float(timeout), 30.0))
        changed_ts = 0.0
        prev_img = base_img
        max_diff = 0.0

        while (time.time() - t0) < cap_to:
            if ctx.overlay.sleep_abortable(0.22):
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

    def wait_for_text(
        text: str,
        title_keyword: str = "",
        timeout: float = 10.0,
        lang: str = "zh-Hans-CN",
    ) -> dict:
        """Smart wait until specific text appears in target window via WinRT OCR."""
        ab = ctx.overlay.is_aborted()
        if ab:
            return ab
        t0 = time.time()
        cap_to = max(1.0, min(float(timeout), 30.0))
        while (time.time() - t0) < cap_to:
            res = ocr_find(text=text, title_keyword=title_keyword, lang=lang)
            if res.get("privacy_blocked"):
                return res
            if res.get("ok") and res.get("match_count", 0) > 0:
                return {"ok": True, "found": True, "elapsed_sec": round(time.time() - t0, 2), "match": res["matches"][0]}
            if ctx.overlay.sleep_abortable(0.55):
                return {"ok": False, "aborted": True}
        return {"ok": True, "found": False, "timed_out": True, "elapsed_sec": round(time.time() - t0, 2)}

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
        """Capture a zoomed high-detail crop of a screen region (Lightroom histogram/sliders, Blender panel, HUD)."""
        ab = ctx.overlay.is_aborted()
        if ab:
            return ab
        fg = win32gui.GetForegroundWindow()
        if fg:
            blocked = ctx.enforce_privacy(hwnd=fg)
            if blocked:
                return blocked
        out_path = save_path.strip() if save_path else os.path.join(ctx.shot_dir, f"region_{int(time.time() * 1000)}.png")
        parent = os.path.dirname(out_path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        res = pro_input.capture_region_zoom(
            int(x), int(y), int(width), int(height),
            save_path=out_path, scale=scale, grid=grid, grid_step=grid_step,
        )
        ctx.prune_shot_dir()
        return res

    def color_probe(x: int, y: int, width: int = 16, height: int = 16) -> dict:
        """Measure exact RGB, HEX, HSL, luminance, warm/cool cast, tint, and highlight/shadow clipping %."""
        ab = ctx.overlay.is_aborted()
        if ab:
            return ab
        return pro_input.analyze_color_region(int(x), int(y), width=int(width), height=int(height))

    # Core resident perception tools (2)
    registry.register(observe_window, group="core", resident=True)
    registry.register(wait_for_settled, group="core", resident=True)

    # Dynamic vision group tools (12)
    registry.register(screenshot, group="vision", resident=False)
    registry.register(capture_window, group="vision", resident=False)
    registry.register(annotated_screenshot, group="vision", resident=False)
    registry.register(click_mark, group="vision", resident=False)
    registry.register(ocr_find, group="vision", resident=False)
    registry.register(ocr_click, group="vision", resident=False)
    registry.register(inspect_micro_region, group="vision", resident=False)
    registry.register(wait_for_state_change, group="vision", resident=False)
    registry.register(wait_for_change, group="vision", resident=False)
    registry.register(wait_for_text, group="vision", resident=False)
    registry.register(screenshot_region, group="vision", resident=False)
    registry.register(color_probe, group="vision", resident=False)
