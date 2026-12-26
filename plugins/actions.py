#!/usr/bin/env python3
"""Core Action, Cross-App Virtual IME Typing, Background Bus, UIA & Clipboard Plugin (desktop-control v7.0)."""
from __future__ import annotations

from collections import deque
import ctypes
import os
import random
import time
from typing import Any, Optional

import mss
from PIL import Image, ImageDraw
import pyautogui
import pyperclip
import win32api
import win32con
import win32gui

import bg_driver
import edit_engine
from kernel import privacy_guard
import pro_input
import state_engine
import typing_engine

_CLICKABLE_TYPES = {
    "HyperlinkControl", "ButtonControl", "TabItemControl", "MenuItemControl",
    "ListItemControl", "TreeItemControl", "CheckBoxControl", "RadioButtonControl",
    "SplitButtonControl", "ComboBoxControl",
}


def register(registry: Any, ctx: Any) -> None:
    def act_element(
        ref: str,
        action: str = "click",
        value: str = "",
        delivery_mode: str = "background",
        title_keyword: str = "",
        button: str = "left",
        clicks: int = 1,
        verify: bool = True,
        confirm_destructive: bool = False,
    ) -> dict:
        """Act on any unified ElementIR token (`e1..eN`, `o1..oM`, or `stable_id`) with TVAE verification,
        Blast-Radius Destructive Guard, Modal Blocker Radar & Loop Detector!
        """
        ab = ctx.overlay.is_aborted()
        if ab:
            return ab

        hwnd = ctx.resolve_target_hwnd(title_keyword) if title_keyword else ctx.bound_hwnd
        entry, snap_hwnd = state_engine.resolve_token(ref, hwnd=hwnd)
        eff_hwnd = hwnd or snap_hwnd or (int(entry.get("hwnd") or 0) if entry else 0)
        if eff_hwnd:
            blocked = ctx.enforce_privacy(hwnd=eff_hwnd)
            if blocked:
                return blocked
        if entry is not None and entry.get("source") != "cdp":
            cx, cy = entry["center"]
            ctx.bind_overlay_hwnd(eff_hwnd, f"后台操控 [{entry['ref']}] {action} · {entry['name'][:16]}")
            ctx.overlay.glide_cursor(cx, cy, click_ripple=(action in ("click", "invoke", "toggle", "select")), duration=0.22)

        val_arg: object = value
        if action == "set_range":
            try:
                val_arg = float(value)
            except Exception:
                pass

        res_act = state_engine.execute_token_action(
            ref=ref,
            action=action,
            value=val_arg,
            delivery_mode=delivery_mode,
            hwnd=hwnd,
            button=button,
            clicks=clicks,
            verify=verify,
            confirm_destructive=confirm_destructive,
            foreground_fallback=ctx.warp_click_restore,
            target_lock_cb=ctx.overlay.flash_target_lock,
        )
        if res_act.get("ok") and action in ("set_value", "type", "fill") and value and eff_hwnd:
            try:
                edit_engine.record_ai_write(eff_hwnd, str(value))
            except Exception:
                pass
        return res_act

    def type_text(
        text: str,
        press_enter: bool = False,
        title_keyword: str = "",
        target_hint: str = "",
        physical: bool = False,
        human_like: bool = True,
        task_type: str = "auto",
        speed: float = 1.0,
        bring_to_front: bool = False,
        auto_end: bool = False,
    ) -> dict:
        """Universal cross-app Virtual IME typing (Notepad, QQ, WeChat, Chrome/Edge, VS Code, Word/WPS, Forms, Search).

        Full signature choreography: cursor fade-in -> Cubic Bezier glide to input box -> Aurora click ripple +
        real non-intrusive input-box activation -> inline English pinyin + 1px caret-locked Chinese candidate bar!
        Pass `bring_to_front=True` and/or `auto_end=True` to finish an entire workflow in 1 single tool call.
        """
        import uiautomation as auto

        ab = ctx.overlay.is_aborted(auto_clear_stale=True)
        if ab:
            return ab

        hwnd = ctx.bound_hwnd
        if title_keyword:
            m = ctx.find_window(title_keyword)
            if m:
                hwnd = int(m["hwnd"])

        if hwnd and win32gui.IsWindow(hwnd):
            blocked = ctx.enforce_privacy(hwnd=hwnd)
            if blocked:
                return blocked
            if bring_to_front:
                if win32gui.IsIconic(hwnd):
                    win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
                    time.sleep(0.12)
                try:
                    win32gui.BringWindowToTop(hwnd)
                    win32gui.SetForegroundWindow(hwnd)
                except Exception:
                    pass
            ctx.bind_overlay_hwnd(hwnd, "定位输入框中…")

        win_title = ""
        try:
            win_title = (win32gui.GetWindowText(hwnd) or "") if (hwnd and win32gui.IsWindow(hwnd)) else ctx.get_foreground_title()
        except Exception:
            pass

        resolved_task = typing_engine.detect_task_type(text, win_title, task_type)
        profile = typing_engine.build_profile(text, resolved_task, speed=speed)
        ctx.ensure_overlay(f"{profile.badge}（{len(text)} 字）" if human_like else f"输入文字（{len(text)} 字）")

        ed_info = edit_engine.find_editable_control(hwnd, target_hint=target_hint) if (hwnd and win32gui.IsWindow(hwnd)) else {}
        uia_ctrl = ed_info.get("uia_ctrl")
        edit_hwnd = int(ed_info.get("edit_hwnd") or 0)
        uia_vp = None
        uia_tp = None
        uia_base_val = ""
        delivery_mode = "physical_ime"
        target_rect = tuple(ed_info.get("rect") or (320, 220, 1280, 760))
        input_click_pt = ed_info.get("click_point")

        if uia_ctrl is not None:
            try:
                tp = uia_ctrl.GetPattern(auto.PatternId.TextPattern)
                if tp is not None:
                    uia_tp = tp
            except Exception:
                pass
            if not physical:
                try:
                    vp = uia_ctrl.GetValuePattern()
                    if vp and not getattr(vp, "IsReadOnly", False):
                        uia_vp = vp
                        uia_base_val = vp.Value or ""
                except Exception:
                    pass

        if not physical and hwnd and win32gui.IsWindow(hwnd):
            if edit_hwnd and win32gui.IsWindow(edit_hwnd):
                cls_e = (win32gui.GetClassName(edit_hwnd) or "").lower()
                if any(k in cls_e for k in ("richedit", "edit", "scintilla")):
                    delivery_mode = "background_wm_char"
            if delivery_mode == "physical_ime" and uia_vp is not None:
                delivery_mode = "uia_value_pattern"

        ctx.overlay.state["theme"] = ctx.detect_window_theme(target_rect, hwnd=hwnd, win_title=win_title)

        fl, ft, fr, fb = target_rect
        anchor_x = int(input_click_pt[0]) if input_click_pt else int(fl + 32)
        anchor_y = int(input_click_pt[1]) if input_click_pt else int(ft + 36)
        live_caret = ctx.get_caret_screen_pos(edit_hwnd or hwnd, target_rect, uia_tp=uia_tp)
        click_target = live_caret or [anchor_x, anchor_y]
        select_method = {"used": "none"}

        def _do_select_click():
            select_method["used"] = ctx.activate_input_box(
                hwnd=hwnd,
                uia_ctrl=uia_ctrl,
                edit_hwnd=edit_hwnd,
                click_x=click_target[0],
                click_y=click_target[1],
                physical=physical,
            )

        ctx.overlay.glide_cursor(
            click_target[0],
            click_target[1],
            click_ripple=True,
            duration=0.0,
            dwell=0.08,
            lock_rect=[int(fl), int(ft), int(fr), int(fb)],
            on_click=_do_select_click,
        )
        post_click_caret = ctx.get_caret_screen_pos(edit_hwnd or hwnd, target_rect, uia_tp=uia_tp)
        if post_click_caret:
            live_caret = post_click_caret

        if delivery_mode == "physical_ime" and hwnd and win32gui.IsWindow(hwnd) and not ctx.is_bound_foreground(hwnd):
            if not physical:
                return {
                    "ok": False,
                    "error": "Target app (e.g. WeChat/QQ/WPS/Electron) does not support background WM_CHAR/UIA typing and is not currently in foreground. Pass bring_to_front=True or physical=True to avoid typing into the wrong window.",
                    "target_title": win_title,
                    "foreground_window": ctx.get_foreground_title(),
                    "needs_physical": True,
                }

        if not human_like:
            if delivery_mode == "background_wm_char":
                for ch in text:
                    if ch == "\n":
                        win32gui.PostMessage(edit_hwnd, win32con.WM_KEYDOWN, win32con.VK_RETURN, 0)
                        win32gui.PostMessage(edit_hwnd, win32con.WM_KEYUP, win32con.VK_RETURN, 0)
                    else:
                        ctx.post_wm_char(edit_hwnd, ch)
                    time.sleep(0.005)
                if press_enter:
                    win32gui.PostMessage(edit_hwnd, win32con.WM_KEYDOWN, win32con.VK_RETURN, 0)
                    win32gui.PostMessage(edit_hwnd, win32con.WM_KEYUP, win32con.VK_RETURN, 0)
                if auto_end:
                    ctx.stop_overlay()
                return {"ok": True, "mode": delivery_mode, "human_like": False, "length": len(text), "real_mouse_untouched": True}
            if delivery_mode == "uia_value_pattern" and uia_vp is not None:
                uia_vp.SetValue(uia_base_val + text)
                if auto_end:
                    ctx.stop_overlay()
                return {"ok": True, "mode": delivery_mode, "human_like": False, "length": len(text), "real_mouse_untouched": True}
            old_clip = None
            try:
                old_clip = pyperclip.paste()
            except Exception:
                pass
            try:
                ctx.handoff.mark_ai_input()
                pyperclip.copy(text)
                time.sleep(0.05)
                pyautogui.hotkey("ctrl", "v")
                time.sleep(0.08)
                if press_enter:
                    pyautogui.press("enter")
                ctx.handoff.mark_ai_input()
            finally:
                if old_clip is not None:
                    try:
                        time.sleep(0.05)
                        pyperclip.copy(old_clip)
                    except Exception:
                        pass
            if auto_end:
                ctx.stop_overlay()
            return {"ok": True, "mode": "physical_paste", "human_like": False, "length": len(text)}

        # Human-like Virtual IME Typing Loop
        t_start = time.time()
        _winmm = getattr(ctypes.windll, "winmm", None)
        _hi_res_timer = False
        if _winmm is not None:
            try:
                if _winmm.timeBeginPeriod(1) == 0:
                    _hi_res_timer = True
            except Exception:
                pass
        old_clip = None
        if delivery_mode == "physical_ime":
            try:
                old_clip = pyperclip.paste()
            except Exception:
                pass

        uia_acc = uia_base_val
        last_real_caret: Optional[list[int]] = live_caret
        had_live_caret_recently = live_caret is not None
        syn_col = 0
        syn_row = 0
        max_cols = max(18, int((fr - fl - 80) / 15))

        def current_ime_pos(settle: bool = False, back_chars: int = 0) -> list[int]:
            nonlocal last_real_caret, had_live_caret_recently
            if settle:
                time.sleep(0.014)
            real_pos = ctx.get_caret_screen_pos(edit_hwnd or hwnd, target_rect, uia_tp=uia_tp, back_chars=back_chars)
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

        use_inline_pinyin = (delivery_mode in ("background_wm_char", "uia_value_pattern"))
        active_inline_py_len = 0

        def erase_inline_pinyin(n_chars: int):
            nonlocal active_inline_py_len
            if n_chars <= 0:
                return
            if delivery_mode == "background_wm_char" and edit_hwnd:
                for _ in range(n_chars):
                    win32gui.PostMessage(edit_hwnd, win32con.WM_KEYDOWN, win32con.VK_BACK, 0)
                    win32gui.PostMessage(edit_hwnd, win32con.WM_KEYUP, win32con.VK_BACK, 0)
                time.sleep(0.015)
            elif delivery_mode == "uia_value_pattern" and uia_vp is not None:
                uia_vp.SetValue(uia_acc)
            active_inline_py_len = 0

        def emit_chunk(chunk: str):
            nonlocal uia_acc, syn_col, syn_row, last_real_caret
            if not chunk:
                return
            if delivery_mode == "background_wm_char":
                for ch in chunk:
                    if ch == "\n":
                        win32gui.PostMessage(edit_hwnd, win32con.WM_KEYDOWN, win32con.VK_RETURN, 0)
                        time.sleep(0.006)
                        win32gui.PostMessage(edit_hwnd, win32con.WM_KEYUP, win32con.VK_RETURN, 0)
                    else:
                        ctx.post_wm_char(edit_hwnd, ch)
                    time.sleep(0.0015)
            elif delivery_mode == "uia_value_pattern" and uia_vp is not None:
                uia_acc += chunk
                uia_vp.SetValue(uia_acc)
            else:
                ctx.handoff.mark_ai_input()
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
                ctx.handoff.mark_ai_input()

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

        ctx.overlay.state["cursor_visible"] = False
        ctx.overlay.write_state()

        try:
            for kind, val in tokens:
                if ctx.overlay.is_aborted():
                    return {
                        "ok": False, "aborted": True, "reason": "User pressed ESC",
                        "typed_chars": done_chars, "total_chars": total_chars,
                    }

                # v8.0 Glass-Box "Touch-to-Pause / Release-to-Resume" Co-Pilot check between phrases!
                if hwnd and ctx.handoff.enabled:
                    ho = ctx.check_copilot_handoff(bound_hwnd=hwnd)
                    if ho.get("aborted"):
                        return {
                            "ok": False, "aborted": True, "reason": "User pressed ESC during handoff",
                            "typed_chars": done_chars, "total_chars": total_chars,
                        }

                if kind == "zh":
                    en_preview_buf = ""
                    syls = typing_engine.phrase_syllables(val)
                    raw_py_full = "".join(syls)
                    total_py = max(1, len(raw_py_full))
                    step = profile.py_step

                    syl_bounds = set()
                    acc = 0
                    for s in syls[:-1]:
                        acc += len(s)
                        syl_bounds.add(acc)

                    phrase_pos = current_ime_pos(settle=False)
                    typed_k = 0
                    prev_k = 0
                    ime_disp_mode = "zh_inline" if use_inline_pinyin else "zh"

                    while typed_k < total_py:
                        typed_k = min(total_py, typed_k + step)
                        delta_py = raw_py_full[prev_k:typed_k]
                        prev_k = typed_k

                        if use_inline_pinyin and delta_py:
                            if delivery_mode == "background_wm_char":
                                for ch_py in delta_py:
                                    ctx.post_wm_char(edit_hwnd, ch_py)
                                active_inline_py_len += len(delta_py)
                            elif delivery_mode == "uia_value_pattern" and uia_vp is not None:
                                uia_vp.SetValue(uia_acc + raw_py_full[:typed_k])
                                active_inline_py_len = typed_k
                            if active_inline_py_len == len(delta_py):
                                phrase_pos = current_ime_pos(settle=True, back_chars=active_inline_py_len)

                        disp_py, cands = typing_engine.build_candidates(val, syls, typed_k)
                        prog = (done_chars + len(val) * (typed_k / total_py) * 0.85) / total_chars
                        ctx.overlay.set_ime(ime_disp_mode, disp_py, cands, phrase_pos, profile.badge, prog, selected=0, committed=False)
                        dt_k = typing_engine.jitter(profile.key_dt)
                        if typed_k in syl_bounds:
                            dt_k += random.uniform(0.012, 0.026)
                        if ctx.overlay.sleep_abortable(dt_k):
                            return {"ok": False, "aborted": True, "reason": "User pressed ESC", "typed_chars": done_chars}

                    if ctx.overlay.sleep_abortable(typing_engine.jitter(profile.commit_pause, 0.22)):
                        return {"ok": False, "aborted": True, "reason": "User pressed ESC", "typed_chars": done_chars}

                    disp_py, cands = typing_engine.build_candidates(val, syls, total_py)
                    done_chars += len(val)
                    ctx.overlay.set_ime(ime_disp_mode, disp_py, cands, phrase_pos, profile.badge, done_chars / total_chars, selected=0, committed=True)
                    if use_inline_pinyin and active_inline_py_len > 0:
                        if delivery_mode == "uia_value_pattern" and uia_vp is not None:
                            active_inline_py_len = 0
                            emit_chunk(val)
                        else:
                            erase_inline_pinyin(active_inline_py_len)
                            emit_chunk(val)
                    else:
                        emit_chunk(val)

                    if ctx.overlay.sleep_abortable(typing_engine.jitter(profile.post_commit_pause, 0.20)):
                        return {"ok": False, "aborted": True, "reason": "User pressed ESC", "typed_chars": done_chars}

                    if profile.think_prob > 0 and random.random() < profile.think_prob:
                        if ctx.overlay.sleep_abortable(random.uniform(0.14, 0.28)):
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
                        ctx.overlay.set_ime(ime_mode, en_preview_buf, [], pos, profile.badge, done_chars / total_chars)
                        if ctx.overlay.sleep_abortable(typing_engine.jitter(profile.key_dt * 0.92)):
                            return {"ok": False, "aborted": True, "reason": "User pressed ESC", "typed_chars": done_chars}

                elif kind == "nl":
                    en_preview_buf = ""
                    emit_chunk("\n")
                    done_chars += 1
                    new_pos = current_ime_pos(settle=True)
                    if ctx.overlay.state.get("ime"):
                        ctx.overlay.state["ime"]["pos"] = new_pos
                        ctx.overlay.write_state()
                    if ctx.overlay.sleep_abortable(typing_engine.jitter(profile.newline_pause, 0.22)):
                        return {"ok": False, "aborted": True, "reason": "User pressed ESC", "typed_chars": done_chars}

                else:
                    emit_chunk(val)
                    done_chars += len(val)
                    en_preview_buf = (en_preview_buf + val)[-26:]
                    new_pos = current_ime_pos(settle=True)
                    if ctx.overlay.state.get("ime"):
                        ctx.overlay.state["ime"]["pos"] = new_pos
                        ctx.overlay.write_state()
                    if ctx.overlay.sleep_abortable(typing_engine.pause_for_punct(val[-1], profile)):
                        return {"ok": False, "aborted": True, "reason": "User pressed ESC", "typed_chars": done_chars}

            if press_enter:
                if ctx.overlay.sleep_abortable(0.08):
                    return {"ok": False, "aborted": True, "reason": "User pressed ESC", "typed_chars": done_chars}
                if delivery_mode == "background_wm_char":
                    win32gui.PostMessage(edit_hwnd, win32con.WM_KEYDOWN, win32con.VK_RETURN, 0)
                    time.sleep(0.01)
                    win32gui.PostMessage(edit_hwnd, win32con.WM_KEYUP, win32con.VK_RETURN, 0)
                elif delivery_mode == "physical_ime":
                    ctx.handoff.mark_ai_input()
                    pyautogui.press("enter")
                    ctx.handoff.mark_ai_input()

        finally:
            if active_inline_py_len > 0:
                try:
                    erase_inline_pinyin(active_inline_py_len)
                except Exception:
                    pass
            ctx.overlay.clear_ime()
            if _hi_res_timer and _winmm is not None:
                try:
                    _winmm.timeEndPeriod(1)
                except Exception:
                    pass
            if delivery_mode == "physical_ime" and old_clip is not None:
                try:
                    time.sleep(0.05)
                    pyperclip.copy(old_clip)
                except Exception:
                    pass

        if hwnd and text:
            try:
                edit_engine.record_ai_write(hwnd, text)
            except Exception:
                pass

        if auto_end:
            ctx.stop_overlay()

        elapsed = round(max(0.01, time.time() - t_start), 2)
        return {
            "ok": True,
            "mode": delivery_mode,
            "input_select_method": select_method["used"],
            "human_like": True,
            "task_type": resolved_task,
            "task_badge": profile.badge,
            "length": len(text),
            "elapsed_sec": elapsed,
            "effective_cps": round(len(text) / elapsed, 2),
            "real_mouse_untouched": delivery_mode != "physical_ime",
            "focus_untouched": (delivery_mode != "physical_ime") and (not bring_to_front),
        }

    def mouse_click(
        x: int,
        y: int,
        button: str = "left",
        clicks: int = 1,
        label: str = "",
        physical: bool = False,
        delivery_mode: str = "auto",
    ) -> dict:
        """Click at (x, y) via 5-Tier Zero-Cursor Background Delivery Ladder + Gemini virtual cursor."""
        ab = ctx.overlay.is_aborted()
        if ab:
            return ab
        hwnd = ctx.bound_hwnd if (ctx.bound_hwnd and win32gui.IsWindow(ctx.bound_hwnd)) else int(win32gui.WindowFromPoint((x, y)) or 0)
        blocked = ctx.enforce_privacy(hwnd=hwnd)
        if blocked:
            return blocked

        ctx.ensure_overlay(f"点击：{label or f'({x}, {y})'}")
        ctx.overlay.glide_cursor(x, y, click_ripple=True, duration=0.26)
        eff_mode = "foreground" if physical else (delivery_mode or "auto")
        res = bg_driver.deliver_click(
            x, y, hwnd=hwnd, button=button, clicks=clicks,
            delivery_mode=eff_mode, foreground_fallback=ctx.warp_click_restore,
        )
        res["real_mouse_untouched"] = (res.get("cursor_moved_px", 0.0) == 0.0)
        return res

    def mouse_move(x: int, y: int, duration: float = 0.0) -> dict:
        """Glide the Gemini virtual cursor along a curved minimum-jerk path to (x, y) without moving the user's real OS mouse."""
        ab = ctx.overlay.is_aborted()
        if ab:
            return ab
        ctx.ensure_overlay(f"指向 ({x}, {y})")
        ctx.overlay.glide_cursor(x, y, click_ripple=False, duration=duration, dwell=0.18)
        return {"ok": True, "x": x, "y": y, "real_mouse_untouched": True}

    def mouse_drag(x1: int, y1: int, x2: int, y2: int, duration: float = 0.40, button: str = "left", force: bool = False) -> dict:
        """120-140Hz S-curve physical drag from (x1, y1) to (x2, y2) with zero-lag virtual cursor tracking."""
        ab = ctx.overlay.is_aborted()
        if ab:
            return ab
        guard = ctx.check_foreground_guard(force, "mouse_drag")
        if guard:
            return guard
        ctx.ensure_overlay(f"拖拽 ({x1},{y1}) → ({x2},{y2})")
        ctx.overlay.glide_cursor(int(x1), int(y1), duration=0.22, dwell=0.04)

        def _on_progress(cx: int, cy: int):
            ctx.overlay.state["cursor_visible"] = True
            ctx.overlay.state["cursor_mode"] = "track"
            ctx.overlay.state["cursor"] = [int(cx), int(cy)]
            ctx.overlay.write_state()

        try:
            ctx.handoff.mark_ai_input()
            return pro_input.smooth_viewport_drag(
                int(x1), int(y1), int(x2), int(y2),
                button=button, modifiers=[],
                duration=max(0.08, min(float(duration), 5.0)),
                is_aborted_fn=ctx.overlay.is_aborted,
                on_progress=_on_progress,
            )
        finally:
            ctx.handoff.mark_ai_input()
            ctx.overlay.state["cursor_mode"] = "glide"

    def mouse_scroll(clicks: int, x: Optional[int] = None, y: Optional[int] = None) -> dict:
        """Send background scroll wheel message to the target window without moving your real mouse."""
        ab = ctx.overlay.is_aborted()
        if ab:
            return ab
        ctx.ensure_overlay("滚动页面")
        tx, ty = (x, y) if (x is not None and y is not None) else (ctx.overlay.state.get("cursor") or [960, 540])
        ctx.overlay.glide_cursor(int(tx), int(ty), duration=0.18)
        hwnd = win32gui.WindowFromPoint((int(tx), int(ty))) or ctx.bound_hwnd
        if hwnd:
            delta = int(clicks) * 120
            wp = win32api.MAKELONG(0, delta & 0xFFFF)
            lp = win32api.MAKELONG(int(tx), int(ty))
            win32gui.PostMessage(hwnd, win32con.WM_MOUSEWHEEL, wp, lp)
            return {"ok": True, "mode": "background_wheel", "clicks": clicks, "real_mouse_untouched": True}
        ctx.handoff.mark_ai_input()
        pyautogui.scroll(clicks)
        ctx.handoff.mark_ai_input()
        return {"ok": True, "mode": "physical", "clicks": clicks}

    def bg_click(
        x: int,
        y: int,
        button: str = "left",
        clicks: int = 1,
        delivery_mode: str = "background",
        title_keyword: str = "",
        label: str = "",
    ) -> dict:
        """True zero-cursor background click at (x, y): UIA ElementFromPoint -> PostMessage -> Touch Injection (0.0px cursor move)."""
        ab = ctx.overlay.is_aborted(auto_clear_stale=True)
        if ab:
            return ab
        hwnd = ctx.resolve_target_hwnd(title_keyword) if title_keyword else (ctx.bound_hwnd or int(win32gui.WindowFromPoint((x, y)) or 0))
        blocked = ctx.enforce_privacy(hwnd=hwnd)
        if blocked:
            return blocked
        ctx.bind_overlay_hwnd(hwnd, f"零光标点击：{label or f'({x}, {y})'}")
        ctx.overlay.flash_target_lock([x - 16, y - 16, x + 16, y + 16])
        ctx.overlay.glide_cursor(x, y, click_ripple=True, duration=0.22)
        return bg_driver.deliver_click(
            x=int(x), y=int(y), hwnd=hwnd, button=button, clicks=clicks,
            delivery_mode=delivery_mode, foreground_fallback=ctx.warp_click_restore,
        )

    def bg_touch_drag(x1: int, y1: int, x2: int, y2: int, duration: float = 0.30, title_keyword: str = "") -> dict:
        """Smooth Minimum-Jerk swipe/drag via Win32 InjectTouchInput — 0.0px physical mouse movement!"""
        ab = ctx.overlay.is_aborted()
        if ab:
            return ab
        hwnd = ctx.resolve_target_hwnd(title_keyword) if title_keyword else ctx.bound_hwnd
        if hwnd:
            blocked = ctx.enforce_privacy(hwnd=hwnd)
            if blocked:
                return blocked
            if not bg_driver.is_point_visible_for_hwnd(hwnd, x1, y1):
                return {"ok": False, "error": "Start point is occluded by another window; refusing touch injection for safety."}
        ctx.bind_overlay_hwnd(hwnd, f"零光标触控拖拽 ({x1},{y1})→({x2},{y2})")
        ctx.overlay.glide_cursor(x1, y1, click_ripple=False, duration=0.14)
        res = bg_driver.touch_drag(x1, y1, x2, y2, duration=max(0.08, min(2.0, float(duration))))
        ctx.overlay.glide_cursor(x2, y2, click_ripple=False, duration=0.14)
        return res

    def bg_scroll(clicks: int = -3, x: Optional[int] = None, y: Optional[int] = None, title_keyword: str = "") -> dict:
        """Occlusion-proof zero-cursor background scroll via Win32 WM_MOUSEWHEEL to leaf child HWND."""
        ab = ctx.overlay.is_aborted()
        if ab:
            return ab
        hwnd = ctx.resolve_target_hwnd(title_keyword)
        if not hwnd:
            return {"ok": False, "error": "Target window not found"}
        ctx.bind_overlay_hwnd(hwnd, f"后台滚动 ({clicks:+d})")
        return bg_driver.post_bg_scroll(hwnd=hwnd, clicks=int(clicks), screen_x=x, screen_y=y)

    def hotkey(keys: list[str], force: bool = False) -> dict:
        """Press a keyboard shortcut combination, e.g. ['ctrl', 's'] with foreground guard."""
        ab = ctx.overlay.is_aborted()
        if ab:
            return ab
        if not keys:
            return {"ok": False, "error": "keys list is empty"}
        guard = ctx.check_foreground_guard(force, "hotkey")
        if guard:
            return guard
        ctx.ensure_overlay(f"快捷键：{'+'.join(keys)}")
        ctx.handoff.mark_ai_input()
        pyautogui.hotkey(*keys)
        ctx.handoff.mark_ai_input()
        time.sleep(0.1)
        return {"ok": True, "keys": keys}

    def press_key(key: str, presses: int = 1, force: bool = False) -> dict:
        """Press a single key (e.g. 'enter', 'esc', 'tab', 'backspace') with foreground guard."""
        ab = ctx.overlay.is_aborted()
        if ab:
            return ab
        guard = ctx.check_foreground_guard(force, "press_key")
        if guard:
            return guard
        ctx.ensure_overlay(f"按键：{key}")
        ctx.handoff.mark_ai_input()
        pyautogui.press(key, presses=max(1, min(presses, 20)))
        ctx.handoff.mark_ai_input()
        return {"ok": True, "key": key, "presses": presses}

    def wait_seconds(seconds: float = 1.0) -> dict:
        """Pause briefly (capped at 10s)."""
        s = max(0.05, min(float(seconds), 10.0))
        time.sleep(s)
        return {"ok": True, "waited": s}

    def inspect_ui(
        title_keyword: str = "",
        max_depth: int = 6,
        max_items: int = 80,
        annotate_screenshot: bool = False,
    ) -> dict:
        """Inspect interactive UIA controls in the bound/matched window without stealing focus (privacy-redacted)."""
        import uiautomation as auto

        hwnd = ctx.resolve_target_hwnd(title_keyword)
        if hwnd:
            blocked = ctx.enforce_privacy(hwnd=hwnd)
            if blocked:
                return blocked
        target = auto.ControlFromHandle(hwnd) if hwnd else auto.GetForegroundControl()
        if target is None:
            return {"ok": False, "error": "Target window not found"}

        INTERACTIVE = {
            "ButtonControl", "EditControl", "DocumentControl", "MenuItemControl", "TabItemControl",
            "CheckBoxControl", "RadioButtonControl", "ComboBoxControl",
            "ListItemControl", "HyperlinkControl", "TreeItemControl", "SliderControl",
        }
        items = []
        deadline = time.time() + 2.8

        def walk(ctrl, depth: int):
            if depth > max_depth or len(items) >= max_items or time.time() > deadline:
                return
            try:
                ctype = ctrl.ControlTypeName
                name_raw = (ctrl.Name or "").strip()
                name, tags = privacy_guard.redact_text(name_raw[:80])
                rect = ctrl.BoundingRectangle
                if ctype in INTERACTIVE and rect.width() > 2 and rect.height() > 2:
                    cx = int((rect.left + rect.right) / 2)
                    cy = int((rect.top + rect.bottom) / 2)
                    if cx >= 0 and cy >= 0:
                        items.append({
                            "id": len(items) + 1,
                            "type": ctype.replace("Control", ""),
                            "name": name,
                            "cx": cx,
                            "cy": cy,
                            "rect": [rect.left, rect.top, rect.right, rect.bottom],
                            **({"redacted": True} if tags else {}),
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
            shot_path = os.path.join(ctx.shot_dir, f"som_{int(time.time() * 1000)}.png")
            with mss.MSS() as sct:
                m1 = sct.monitors[1]
                raw = sct.grab(m1)
                img = Image.frombytes("RGB", raw.size, raw.rgb)
            blocked_rects = [
                w["rect"] for w in ctx.list_windows_raw(60)
                if w.get("privacy_blocked") and not w.get("minimized")
            ]
            if blocked_rects:
                img, _ = privacy_guard.mask_sensitive_regions(
                    img,
                    (int(m1["left"]), int(m1["top"]), int(m1["left"] + m1["width"]), int(m1["top"] + m1["height"])),
                    blocked_rects,
                )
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

    def ui_invoke(name_keyword: str, title_keyword: str = "", fallback_click: bool = True) -> dict:
        """Precisely find and click/invoke a UI control via UI Automation COM search + depth-28 BFS."""
        import uiautomation as auto

        ab = ctx.overlay.is_aborted()
        if ab:
            return ab

        hwnd = ctx.resolve_target_hwnd(title_keyword)
        if hwnd:
            blocked = ctx.enforce_privacy(hwnd=hwnd)
            if blocked:
                return blocked
        target = auto.ControlFromHandle(hwnd) if hwnd else auto.GetForegroundControl()
        if target is None:
            return {"ok": False, "error": "Target window not found"}

        kw = (name_keyword or "").strip().lower()
        if not kw:
            return {"ok": False, "error": "Empty name_keyword"}

        best = None
        best_score = -1
        deadline = time.time() + 3.5

        try:
            fast_hit = target.Control(SubName=name_keyword, searchDepth=28)
            if fast_hit.Exists(0.6, 0.05):
                r = fast_hit.BoundingRectangle
                if r.width() > 2 and r.height() > 2:
                    best = fast_hit
                    best_score = 50 + (30 if fast_hit.ControlTypeName in _CLICKABLE_TYPES else 0)
        except Exception:
            pass

        if best is None or best_score < 70:
            q = deque([(target, 0)])
            visited = 0
            while q and time.time() < deadline and visited < 650:
                ctrl, depth = q.popleft()
                visited += 1
                if depth > 22:
                    continue
                try:
                    nm = (ctrl.Name or "").strip()
                    if nm and kw in nm.lower():
                        r = ctrl.BoundingRectangle
                        if 2 < r.width() < 1600 and 2 < r.height() < 400:
                            score = 40
                            if nm.lower() == kw:
                                score += 40
                            elif len(nm) <= len(kw) + 8:
                                score += 20
                            if ctrl.ControlTypeName in _CLICKABLE_TYPES:
                                score += 35
                            if score > best_score:
                                best = ctrl
                                best_score = score
                                if best_score >= 105:
                                    break
                    for ch in ctrl.GetChildren():
                        q.append((ch, depth + 1))
                except Exception:
                    continue

        if best is None:
            return {"ok": False, "error": f"Control matching '{name_keyword}' not found"}

        rect = best.BoundingRectangle
        cx, cy = int((rect.left + rect.right) / 2), int((rect.top + rect.bottom) / 2)
        ctx.ensure_overlay(f"精准点击：{best.Name[:24]}")
        ctx.overlay.flash_target_lock([rect.left, rect.top, rect.right, rect.bottom])
        ctx.overlay.glide_cursor(cx, cy, click_ripple=True, duration=0.26)

        invoked_by = None
        for pat_name, method in [
            ("GetInvokePattern", "Invoke"),
            ("GetSelectionItemPattern", "Select"),
            ("GetTogglePattern", "Toggle"),
            ("GetLegacyIAccessiblePattern", "DoDefaultAction"),
        ]:
            try:
                pat = getattr(best, pat_name)()
                if pat is not None:
                    getattr(pat, method)()
                    invoked_by = pat_name
                    break
            except Exception:
                continue

        if not invoked_by:
            r_uia = bg_driver.uia_act_control(best, action="click")
            if r_uia.get("ok"):
                invoked_by = r_uia.get("delivery_used", "uia_pattern")

        if not invoked_by and fallback_click:
            r_del = bg_driver.deliver_click(
                cx, cy, hwnd=int(getattr(best, "NativeWindowHandle", 0) or ctx.bound_hwnd or 0),
                button="left", clicks=1, delivery_mode="auto", ctrl=best,
                foreground_fallback=ctx.warp_click_restore,
            )
            if r_del.get("ok"):
                invoked_by = r_del.get("delivery_used", "auto_bg_click")

        return {
            "ok": bool(invoked_by),
            "method": invoked_by,
            "name": best.Name,
            "control_type": best.ControlTypeName,
            "pos": [cx, cy],
            "real_mouse_untouched": True,
        }

    def read_ui_text(title_keyword: str = "", max_chars: int = 4000, scroll_pages: int = 0) -> dict:
        """Read visible text content from the target window in the background via UIA with capture-layer privacy redaction."""
        import uiautomation as auto

        ab = ctx.overlay.is_aborted()
        if ab:
            return ab

        hwnd = ctx.resolve_target_hwnd(title_keyword)
        if hwnd:
            blocked = ctx.enforce_privacy(hwnd=hwnd)
            if blocked:
                return blocked
        target = auto.ControlFromHandle(hwnd) if hwnd else auto.GetForegroundControl()
        if target is None:
            return {"ok": False, "error": "Target window not found"}
        if not hwnd:
            hwnd = int(target.NativeWindowHandle or 0)

        def _collect_once(root_ctrl) -> list[str]:
            chunks: list[str] = []
            seen: set[str] = set()
            deadline = time.time() + 2.5
            q = deque([(root_ctrl, 0)])
            visited = 0
            while q and time.time() < deadline and visited < 700:
                c, d = q.popleft()
                visited += 1
                if d > 22:
                    continue
                try:
                    if c.ControlTypeName in ("TextControl", "HyperlinkControl", "EditControl", "DocumentControl", "ListItemControl"):
                        sens, _ = privacy_guard.is_sensitive_control(c, (c.Name or ""), (getattr(c, "AutomationId", "") or ""), c.ControlTypeName)
                        if sens:
                            txt = "[REDACTED]"
                        else:
                            txt = ""
                            try:
                                tp = c.GetTextPattern()
                                if tp:
                                    txt = (tp.DocumentRange.GetText(1500) or "").strip()
                            except Exception:
                                pass
                            if not txt:
                                txt = (c.Name or "").strip()
                            txt, _ = privacy_guard.redact_text(txt)
                        if txt and len(txt) >= 2 and txt not in seen:
                            seen.add(txt)
                            chunks.append(txt)
                    for ch in c.GetChildren():
                        q.append((ch, d + 1))
                except Exception:
                    continue
            return chunks

        all_lines: list[str] = []
        seen_all: set[str] = set()
        pages = max(0, min(int(scroll_pages or 0), 5))
        rect = win32gui.GetWindowRect(hwnd) if hwnd else (0, 0, 1920, 1080)
        cx, cy = int((rect[0] + rect[2]) / 2), int((rect[1] + rect[3]) / 2)

        for p in range(pages + 1):
            if p > 0:
                if ctx.overlay.is_aborted():
                    break
                ctx.ensure_overlay(f"后台滚动读取第 {p + 1} 屏")
                mouse_scroll(-6, x=cx, y=cy)
                time.sleep(0.45)
            for ln in _collect_once(target):
                if ln not in seen_all:
                    seen_all.add(ln)
                    all_lines.append(ln)
            if sum(len(x) for x in all_lines) >= max_chars:
                break

        joined, red_tags = privacy_guard.redact_text("\n".join(all_lines)[:max_chars])
        return {
            "ok": True,
            "chars": len(joined),
            "pages_read": pages + 1,
            "redacted": bool(red_tags),
            "text": joined,
            "real_mouse_untouched": True,
        }

    def select_text(x1: int, y1: int, x2: int, y2: int, copy: bool = True, duration: float = 0.28) -> dict:
        """Select text from (x1, y1) to (x2, y2), optionally copy it (privacy-redacted), and restore your real cursor."""
        ab = ctx.overlay.is_aborted()
        if ab:
            return ab
        try:
            orig_x, orig_y = win32api.GetCursorPos()
        except Exception:
            orig_x, orig_y = None, None

        ctx.ensure_overlay("选中文本内容")
        ctx.overlay.glide_cursor(int(x1), int(y1), duration=0.20, dwell=0.03)

        def _on_progress(cx: int, cy: int):
            ctx.overlay.state["cursor_visible"] = True
            ctx.overlay.state["cursor_mode"] = "track"
            ctx.overlay.state["cursor"] = [int(cx), int(cy)]
            ctx.overlay.write_state()

        copied_text = ""
        try:
            ctx.handoff.mark_ai_input()
            pro_input.smooth_viewport_drag(
                int(x1), int(y1), int(x2), int(y2),
                button="left", modifiers=[],
                duration=max(0.10, min(float(duration), 2.5)),
                is_aborted_fn=ctx.overlay.is_aborted,
                on_progress=_on_progress,
            )
            if copy:
                time.sleep(0.06)
                ctx.handoff.mark_ai_input()
                pyautogui.hotkey("ctrl", "c")
                ctx.handoff.mark_ai_input()
                time.sleep(0.08)
                try:
                    import win32clipboard
                    win32clipboard.OpenClipboard()
                    try:
                        if win32clipboard.IsClipboardFormatAvailable(win32clipboard.CF_UNICODETEXT):
                            copied_text = str(win32clipboard.GetClipboardData(win32clipboard.CF_UNICODETEXT) or "")
                    finally:
                        win32clipboard.CloseClipboard()
                except Exception:
                    copied_text = ""
        finally:
            ctx.overlay.state["cursor_mode"] = "glide"
            if orig_x is not None and orig_y is not None:
                try:
                    win32api.SetCursorPos((int(orig_x), int(orig_y)))
                except Exception:
                    pass
            ctx.handoff.mark_ai_input()

        safe_txt, red_tags = privacy_guard.redact_text(copied_text[:4000])
        return {
            "ok": True,
            "copied": copy,
            "redacted": bool(red_tags),
            "text": safe_txt,
            "chars": len(safe_txt),
            "real_mouse_restored": True,
        }

    def clipboard_get(max_chars: int = 8000, redact: bool = True) -> dict:
        """Read current text content from the Windows clipboard (auto-redacts secrets by default at capture layer)."""
        try:
            txt = str(pyperclip.paste() or "")
            if redact:
                safe_txt, tags = privacy_guard.redact_text(txt[:max_chars])
                return {"ok": True, "chars": len(safe_txt), "redacted": bool(tags), "privacy_tags": tags, "text": safe_txt}
            return {"ok": True, "chars": len(txt), "redacted": False, "text": txt[:max_chars]}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def clipboard_set(text: str) -> dict:
        """Write text safely to the Windows clipboard."""
        try:
            pyperclip.copy(str(text))
            return {"ok": True, "chars": len(str(text))}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    # Core resident action tools (2)
    registry.register(act_element, group="core", resident=True)
    registry.register(type_text, group="core", resident=True)

    # Dynamic input group tools (16)
    registry.register(mouse_click, group="input", resident=False)
    registry.register(mouse_move, group="input", resident=False)
    registry.register(mouse_drag, group="input", resident=False)
    registry.register(mouse_scroll, group="input", resident=False)
    registry.register(bg_click, group="input", resident=False)
    registry.register(bg_touch_drag, group="input", resident=False)
    registry.register(bg_scroll, group="input", resident=False)
    registry.register(hotkey, group="input", resident=False)
    registry.register(press_key, group="input", resident=False)
    registry.register(wait_seconds, group="input", resident=False)
    registry.register(inspect_ui, group="input", resident=False)
    registry.register(ui_invoke, group="input", resident=False)
    registry.register(read_ui_text, group="input", resident=False)
    registry.register(select_text, group="input", resident=False)
    registry.register(clipboard_get, group="input", resident=False)
    registry.register(clipboard_set, group="input", resident=False)
