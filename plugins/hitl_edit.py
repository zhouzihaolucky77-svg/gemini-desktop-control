#!/usr/bin/env python3
"""Cognitive Content-Value HITL Editing, Self-Correction & Checkpoints Plugin (desktop-control v7.0)."""
from __future__ import annotations

import json
import time
from typing import Any, Optional

import win32con
import win32gui

import decision_dialog
import edit_engine
import reliability


def register(registry: Any, ctx: Any) -> None:
    def delete_text(
        mode: str = "clear_all",
        count: int = 1,
        target_text: str = "",
        replacement: str = "",
        title_keyword: str = "",
        ask_if_uncertain: bool = True,
        user_explicit_delete: bool = False,
        physical: bool = False,
    ) -> dict:
        """Cognitive content-value & multi-tab-aware smart deletion with auto pre-delete snapshot & Windows-system-theme HITL modal."""
        ab = ctx.overlay.is_aborted(auto_clear_stale=True)
        if ab:
            return ab
        hwnd = ctx.resolve_target_hwnd(title_keyword)
        if not hwnd:
            return {"ok": False, "error": "Target window not found"}
        blocked = ctx.enforce_privacy(hwnd=hwnd)
        if blocked:
            return blocked

        ctx.bind_overlay_hwnd(hwnd, f"智能删除检查 · {mode}")
        return edit_engine.delete_editor_content(
            hwnd=hwnd,
            mode=mode,
            count=int(count),
            target_text=target_text,
            replacement=replacement,
            ask_if_uncertain=bool(ask_if_uncertain),
            user_explicit_delete=bool(user_explicit_delete),
            theme="system",
            foreground_fallback_ok=bool(physical),
        )

    def correct_and_rewrite(
        new_text: str,
        scope: str = "last_ai_write",
        old_text: str = "",
        title_keyword: str = "",
        target_hint: str = "",
        human_like: bool = True,
        ask_if_uncertain: bool = True,
        user_explicit_delete: bool = False,
        press_enter: bool = False,
        task_type: str = "auto",
        speed: float = 1.0,
        bring_to_front: bool = False,
        auto_end: bool = False,
    ) -> dict:
        """One-shot cross-app cognitive rewrite loop (Notepad, Word/WPS, QQ, WeChat, VS Code, Chrome/Edge, Forms):
        focus/bind -> value & multi-tab evaluation -> snapshot backup -> cursor fade-in + Bezier glide + click-select
        -> inline-pinyin Virtual IME rewrite! Pass `bring_to_front=True` and `auto_end=True` for 1-call speed.
        """
        ab = ctx.overlay.is_aborted(auto_clear_stale=True)
        if ab:
            return ab
        hwnd = ctx.resolve_target_hwnd(title_keyword)
        if not hwnd:
            return {"ok": False, "error": "Target window not found"}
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
        ctx.bind_overlay_hwnd(hwnd, f"自纠重写 · {scope}")

        sc = (scope or "last_ai_write").strip().lower()
        if sc == "replace" and old_text:
            d_res = edit_engine.delete_editor_content(
                hwnd=hwnd,
                mode="replace",
                target_text=old_text,
                replacement=new_text,
                ask_if_uncertain=False,
                user_explicit_delete=True,
                theme="system",
            )
            if d_res.get("ok"):
                edit_engine.record_ai_write(hwnd, new_text)
            if auto_end:
                ctx.stop_overlay()
            return {"ok": bool(d_res.get("ok")), "phase": "surgical_replace", "delete_result": d_res}

        del_mode = "clear_all" if sc in ("all", "clear_all") else "delete_last_ai_write"
        d_res = edit_engine.delete_editor_content(
            hwnd=hwnd,
            mode=del_mode,
            ask_if_uncertain=bool(ask_if_uncertain),
            user_explicit_delete=bool(user_explicit_delete),
            theme="system",
        )
        if d_res.get("cancelled_by_user") or not d_res.get("ok"):
            if auto_end:
                ctx.stop_overlay()
            return d_res

        text_to_write = ("\n\n" + new_text) if d_res.get("user_preferred_append") else new_text
        write_kw = "" if d_res.get("action") in ("switch_to_draft_and_clear", "open_new_tab") else title_keyword
        type_fn = registry.get_fn("type_text")
        t_res = type_fn(
            text=text_to_write,
            press_enter=press_enter,
            title_keyword=write_kw,
            target_hint=target_hint,
            physical=False,
            human_like=human_like,
            task_type=task_type,
            speed=speed,
            bring_to_front=False,
            auto_end=auto_end,
        )
        return {
            "ok": bool(t_res.get("ok")),
            "delete_result": d_res,
            "write_result": t_res,
        }

    def ask_user_decision(
        title: str,
        problem: str,
        options_json: str,
        context_preview: str = "",
        target_badge: str = "",
        evidence_tags: Optional[list[str]] = None,
        theme: str = "system",
        timeout_sec: int = 60,
    ) -> dict:
        """Pop up a minimalist Gemini Liquid-Glass decision card matching the Windows OS system theme (AppsUseLightTheme)."""
        try:
            opts = json.loads(options_json)
            if not isinstance(opts, list):
                return {"ok": False, "error": "options_json must be a JSON list of option dicts"}
        except Exception as e:
            return {"ok": False, "error": f"Invalid options_json: {e}"}

        eff_theme = str(theme or "system").lower()
        if eff_theme in ("system", "auto", ""):
            eff_theme = decision_dialog.get_windows_system_theme()
        ctx.ensure_overlay(f"等待主人拍板 · {title[:16]}")
        return decision_dialog.ask_user_decision(
            title=title,
            problem=problem,
            options=opts,
            context_preview=context_preview,
            target_badge=target_badge,
            evidence_tags=evidence_tags or [],
            theme=eff_theme,
            timeout_sec=int(timeout_sec),
        )

    def undo_redo(
        action: str = "undo",
        steps: int = 1,
        title_keyword: str = "",
        physical: bool = False,
    ) -> dict:
        """Undo/redo edits or restore the exact pre-delete lossless memory snapshot (`action='restore_snapshot'`)."""
        ab = ctx.overlay.is_aborted()
        if ab:
            return ab
        hwnd = ctx.resolve_target_hwnd(title_keyword)
        if not hwnd:
            return {"ok": False, "error": "Target window not found"}
        blocked = ctx.enforce_privacy(hwnd=hwnd)
        if blocked:
            return blocked
        ctx.bind_overlay_hwnd(hwnd, f"编辑撤销/恢复 · {action}")
        return edit_engine.undo_or_restore(
            hwnd=hwnd,
            action=action,
            steps=int(steps),
            foreground_fallback_ok=bool(physical),
        )

    def task_checkpoint(
        action: str = "create",
        label: str = "desktop_task",
        file_paths: Optional[list[str]] = None,
        checkpoint_id: str = "",
        save_clipboard: bool = True,
    ) -> dict:
        """Transactional file + clipboard checkpoint & 1-click rollback before risky GUI workflows (create | rollback | list)."""
        act = (action or "create").strip().lower()
        if act == "create":
            return reliability.create_checkpoint(label=label, file_paths=file_paths or [], save_clipboard=save_clipboard)
        if act == "rollback":
            return reliability.rollback_checkpoint(checkpoint_id)
        if act == "list":
            return reliability.list_checkpoints()
        return {"ok": False, "error": f"Unknown checkpoint action: {action}"}

    # Core resident HITL tools (3)
    registry.register(delete_text, group="core", resident=True)
    registry.register(correct_and_rewrite, group="core", resident=True)
    registry.register(ask_user_decision, group="core", resident=True)

    # Dynamic hitl_extra group tools (2)
    registry.register(undo_redo, group="hitl_extra", resident=False)
    registry.register(task_checkpoint, group="hitl_extra", resident=False)
