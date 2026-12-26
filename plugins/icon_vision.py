#!/usr/bin/env python3
"""Optional Lightweight Local Icon Detector Plugin (desktop-control v7.5 Golden Channels)."""
from __future__ import annotations

import os
import time
from typing import Any, Optional

import win32gui

import icon_detector
from kernel import privacy_guard
import state_engine
import vision_tools


def register(registry: Any, ctx: Any) -> None:
    def detect_icons(
        title_keyword: str = "",
        blind_spots_only: bool = True,
        backend: str = "auto",
        model_path: str = "",
        min_confidence: float = 0.38,
        max_icons: int = 45,
        include_screenshot: bool = True,
        max_width: int = 1440,
    ) -> dict[str, Any]:
        """[Optional Plugin: Icon Vision] Offline local icon detector eliminating textless-icon blind spots!

        - Works out-of-the-box via built-in OpenCV Lab+Morphological+Halo detector (`~30-55ms` on CPU),
          or upgrades automatically if `models/icon_detect.onnx` (OmniParser/YOLO) is present.
        - When `blind_spots_only=True`, filters out icons already covered by UIA/OCR and emits ONLY
          true blind-spot icons as clickable ElementIR/v7 tokens (`i1..iK`) ready for `act_element(ref="i3")`!
        """
        ab = ctx.overlay.is_aborted()
        if ab:
            return ab
        hwnd = ctx.resolve_target_hwnd(title_keyword)
        if not hwnd or not win32gui.IsWindow(hwnd):
            return {"ok": False, "error": f"Target window not found: {title_keyword!r}"}

        blocked = ctx.enforce_privacy(hwnd=hwnd)
        if blocked:
            return blocked

        img, win_rect, cap_mode = vision_tools.capture_window_image(hwnd)
        if img is None:
            return {"ok": False, "error": f"Window capture failed ({cap_mode})"}

        wl, wt, wr, wb = win_rect
        exclude_boxes: list[list[int]] = []
        if blind_spots_only:
            # Reuse cached snapshot boxes if fresh (<6s), else do quick screenshot-free UIA scan
            exclude_boxes = state_engine.get_known_element_boxes(hwnd)
            if not exclude_boxes:
                obs = state_engine.observe_window_state(hwnd=hwnd, include_ocr="never", include_screenshot=False)
                if obs.get("ok"):
                    exclude_boxes = [e["rect"] for e in (obs.get("elements") or []) if e.get("source") in ("uia", "winrt_ocr")]

        ctx.prune_shot_dir()
        save_p = os.path.join(ctx.shot_dir, f"icons_{int(time.time() * 1000)}.png") if include_screenshot else ""
        res = icon_detector.detect_window_icons(
            img=img,
            offset_x=wl,
            offset_y=wt,
            hwnd=hwnd,
            exclude_boxes=exclude_boxes,
            blind_spots_only=bool(blind_spots_only),
            backend=backend,
            model_path=model_path,
            min_confidence=float(min_confidence),
            max_icons=int(max_icons),
            save_path=save_p,
            max_width=int(max_width),
        )
        if res.get("ok"):
            # Register fresh i1..iK tokens and purge any stale i* tokens from prior scans!
            state_engine.register_external_tokens(
                source_key=hwnd,
                entries=res.get("icons") or [],
                title=win32gui.GetWindowText(hwnd) or "",
                win_rect=list(win_rect),
                merge_into_hwnd=True,
                replace_prefix="i",
            )
            res["hwnd"] = hwnd
            res["title"] = win32gui.GetWindowText(hwnd) or ""
            res["capture_mode"] = cap_mode
        return res

    def find_icon_template(
        template_path: str,
        title_keyword: str = "",
        threshold: float = 0.80,
        max_matches: int = 10,
    ) -> dict[str, Any]:
        """[Optional Plugin: Icon Vision] Multi-scale local template match for any custom icon PNG (`i1..iN`)."""
        ab = ctx.overlay.is_aborted()
        if ab:
            return ab
        hwnd = ctx.resolve_target_hwnd(title_keyword)
        if not hwnd or not win32gui.IsWindow(hwnd):
            return {"ok": False, "error": f"Target window not found: {title_keyword!r}"}
        blocked = ctx.enforce_privacy(hwnd=hwnd)
        if blocked:
            return blocked

        img, win_rect, cap_mode = vision_tools.capture_window_image(hwnd)
        if img is None:
            return {"ok": False, "error": f"Window capture failed ({cap_mode})"}

        res = icon_detector.match_icon_template(
            img=img,
            offset_x=win_rect[0],
            offset_y=win_rect[1],
            hwnd=hwnd,
            template_path=template_path,
            threshold=float(threshold),
            max_matches=int(max_matches),
        )
        if res.get("ok"):
            # Always update & purge stale i* tokens even when 0 matches are found on a rescan
            state_engine.register_external_tokens(
                source_key=hwnd,
                entries=res.get("matches") or [],
                title=win32gui.GetWindowText(hwnd) or "",
                win_rect=list(win_rect),
                merge_into_hwnd=True,
                replace_prefix="i",
            )
            res["hwnd"] = hwnd
            res["capture_mode"] = cap_mode
        return res

    registry.register(detect_icons, group="icon_vision", resident=False)
    registry.register(find_icon_template, group="icon_vision", resident=False)
