#!/usr/bin/env python3
"""v6.5 Self-Correcting Deletion, Cognitive Risk Assessment, Snapshot Undo & Rewrite Engine (edit_engine.py).

Implements 2026 HITL Confidence-Calibrated Self-Correction for Windows text editors & inputs:
  1. AI Write Ledger (`record_ai_write`): remembers exact text AI itself wrote to each HWND so
     AI can tell the difference between "my own recent typo/mistake" (low-risk self-correction!)
     and "existing precious user content" (medium/high risk -> ask user via sleek decision modal!).
  2. Automatic Pre-Delete Snapshot Stack (`_EDIT_SNAPSHOTS`): snapshots full pre-delete editor text
     in memory before every clear/replace/delete so `undo_redo("restore_snapshot")` guarantees 100%
     lossless recovery even in apps without multi-step Ctrl+Z.
  3. Multi-Tier Background-First Deletion:
     - Tier 1: UIA ValuePattern.SetValue (zero cursor move, zero clipboard, works even occluded!)
     - Tier 2: Win32 EM_SETSEL + EM_REPLACESEL / WM_SETTEXT / WM_KEYDOWN(VK_BACK/VK_DELETE)
     - Tier 3: Safe foreground Ctrl+A + Backspace / ScanCode fallback (only if allowed).
  4. Surgical Correction Modes:
     - `clear_all`: wipe all content (with automatic risk judgment & HITL popup when uncertain)
     - `delete_last_ai_write`: surgically erase ONLY what AI just wrote wrong, keeping user's text intact!
     - `replace`: find-and-replace a mistaken phrase/sentence without touching the rest
     - `backspace` / `delete_forward`: delete N exact characters
     - `delete_line`: remove current line cleanly.
"""
from __future__ import annotations

from collections import deque
import time
from typing import Any, Callable, Optional

import win32api
import win32con
import win32gui

import bg_driver
import decision_dialog
import pro_input

EM_SETSEL = 0x00B1
EM_REPLACESEL = 0x00C2
WM_GETTEXT = 0x000D
WM_GETTEXTLENGTH = 0x000E
WM_SETTEXT = 0x000C
WM_UNDO = 0x0304

# Per-HWND AI write ledger: hwnd -> deque of {"text": str, "ts": float}
_AI_WRITE_LEDGER: dict[int, deque[dict[str, Any]]] = {}
# Per-HWND pre-delete full-content snapshots: hwnd -> deque of {"text": str, "ts": float, "reason": str}
_EDIT_SNAPSHOTS: dict[int, deque[dict[str, Any]]] = {}
# Session remembered HITL decision policies (prevents approval fatigue!)
_SESSION_POLICIES: dict[str, str] = {}


def record_ai_write(hwnd: int, text: str) -> None:
    """Record text written by AI to `hwnd` so future self-correction knows it owns this span."""
    if not hwnd or not text:
        return
    dq = _AI_WRITE_LEDGER.setdefault(int(hwnd), deque(maxlen=12))
    dq.append({"text": str(text), "ts": time.time()})


def _save_snapshot(hwnd: int, text: str, reason: str = "before_delete") -> None:
    if not hwnd:
        return
    dq = _EDIT_SNAPSHOTS.setdefault(int(hwnd), deque(maxlen=15))
    if dq and dq[-1]["text"] == text:
        return
    dq.append({"text": str(text), "ts": time.time(), "reason": reason})


def get_last_snapshot(hwnd: int) -> Optional[dict[str, Any]]:
    dq = _EDIT_SNAPSHOTS.get(int(hwnd))
    return dq[-1] if dq else None


def _find_editor_control(hwnd: int) -> tuple[Any, int]:
    """Locate the primary UIA DocumentControl / EditControl & classic Win32 edit HWND inside `hwnd`."""
    import uiautomation as auto

    uia_ctrl = None
    edit_hwnd = 0
    if not hwnd or not win32gui.IsWindow(hwnd):
        return None, 0

    try:
        root = auto.ControlFromHandle(hwnd)
        if root is not None:
            for cls_fn in ("DocumentControl", "EditControl"):
                try:
                    c = getattr(root, cls_fn)(searchDepth=8)
                    if c.Exists(0.35):
                        uia_ctrl = c
                        edit_hwnd = int(getattr(c, "NativeWindowHandle", 0) or 0)
                        break
                except Exception:
                    continue
    except Exception:
        pass

    # Fallback classic Win32 child edit scan (RichEditD2DPT, Edit, Scintilla)
    if not edit_hwnd:
        found = []
        def _cb(h, _):
            cls = (win32gui.GetClassName(h) or "").lower()
            if any(k in cls for k in ("richedit", "edit", "scintilla")):
                found.append(h)
        try:
            win32gui.EnumChildWindows(hwnd, _cb, None)
        except Exception:
            pass
        if found:
            edit_hwnd = int(found[0])

    return uia_ctrl, edit_hwnd


def read_editor_text(hwnd: int) -> dict[str, Any]:
    """Silently read current editor text (0 cursor move, 0 focus steal, works even occluded!)."""
    import uiautomation as auto

    uia_ctrl, edit_hwnd = _find_editor_control(hwnd)
    text = ""
    method = "none"

    if uia_ctrl is not None:
        try:
            tp = uia_ctrl.GetPattern(auto.PatternId.TextPattern)
            if tp is not None:
                text = str(tp.DocumentRange.GetText(-1) or "")
                method = "uia_text_pattern"
        except Exception:
            pass
        if method == "none":
            try:
                vp = uia_ctrl.GetPattern(auto.PatternId.ValuePattern)
                if vp is not None:
                    text = str(vp.Value or "")
                    method = "uia_value_pattern"
            except Exception:
                pass

    if method == "none" and edit_hwnd and win32gui.IsWindow(edit_hwnd):
        try:
            length = win32gui.SendMessage(edit_hwnd, WM_GETTEXTLENGTH, 0, 0)
            if length >= 0:
                buf = win32gui.PyMakeBuffer(max(2, (length + 1) * 2))
                win32gui.SendMessage(edit_hwnd, WM_GETTEXT, length + 1, buf)
                raw = bytes(buf[: length * 2])
                text = raw.decode("utf-16-le", errors="ignore").rstrip("\x00")
                method = "win32_wm_gettext"
        except Exception:
            pass

    return {
        "ok": method != "none",
        "method": method,
        "text": text,
        "chars": len(text),
        "uia_ctrl": uia_ctrl,
        "edit_hwnd": edit_hwnd,
    }


def write_editor_text_bg(hwnd: int, new_text: str, uia_ctrl: Any = None, edit_hwnd: int = 0) -> dict[str, Any]:
    """Replace full editor content silently in background via UIA ValuePattern -> Win32 EM_SETSEL+EM_REPLACESEL."""
    if uia_ctrl is None and not edit_hwnd:
        uia_ctrl, edit_hwnd = _find_editor_control(hwnd)

    # Tier 1: UIA ValuePattern.SetValue (works even occluded on Win11 Notepad / UWP / WPF / Edge inputs!)
    if uia_ctrl is not None:
        r1 = bg_driver.uia_act_control(uia_ctrl, action="set_value", value=new_text)
        if r1.get("ok"):
            return r1

    # Tier 2: Classic Win32 Edit control EM_SETSEL(0, -1) + EM_REPLACESEL (preserves native Undo stack!)
    if edit_hwnd and win32gui.IsWindow(edit_hwnd):
        try:
            win32gui.SendMessage(edit_hwnd, EM_SETSEL, 0, -1)
            win32gui.SendMessage(edit_hwnd, EM_REPLACESEL, 1, str(new_text))
            return {"ok": True, "delivery_used": "win32_em_replacesel", "physical_cursor_hijacked": False}
        except Exception:
            try:
                win32gui.SendMessage(edit_hwnd, WM_SETTEXT, 0, str(new_text))
                return {"ok": True, "delivery_used": "win32_wm_settext", "physical_cursor_hijacked": False}
            except Exception as e:
                return {"ok": False, "error": str(e)}

    return {"ok": False, "error": "No background ValuePattern or Win32 Edit handle available"}


def assess_delete_safety(
    hwnd: int,
    mode: str = "clear_all",
    user_explicit_delete: bool = False,
) -> dict[str, Any]:
    """Cognitive self-evaluation: SHOULD AI delete existing content, or ask the user first?"""
    rd = read_editor_text(hwnd)
    cur_text = rd["text"]
    stripped = cur_text.strip()
    win_title = (win32gui.GetWindowText(hwnd) or "") if (hwnd and win32gui.IsWindow(hwnd)) else ""

    if not stripped:
        return {
            "risk": "none",
            "should_ask": False,
            "reason": "目标编辑区当前为空，无需删除。",
            "current_text": cur_text,
            "current_chars": 0,
            "written_by_ai": False,
            "preview": "",
            "uia_ctrl": rd["uia_ctrl"],
            "edit_hwnd": rd["edit_hwnd"],
        }

    # Check if ALL current content was written by AI itself in this session
    ledger = list(_AI_WRITE_LEDGER.get(int(hwnd)) or [])
    ai_owned = any(stripped == item["text"].strip() for item in ledger)
    ai_suffix = ""
    for item in reversed(ledger):
        t = item["text"].strip()
        if t and stripped.endswith(t):
            ai_suffix = item["text"]
            break

    unsaved = win_title.startswith("*") or "未保存" in win_title
    line_count = len([ln for ln in stripped.splitlines() if ln.strip()])
    char_count = len(stripped)
    preview = stripped[:140] + ("…" if len(stripped) > 140 else "")

    if ai_owned:
        return {
            "risk": "low",
            "should_ask": False,
            "reason": "检测到内容完全由本会话 AI 刚才写入，属于低风险自我纠错，可直接安全清理。",
            "current_text": cur_text,
            "current_chars": char_count,
            "written_by_ai": True,
            "ai_suffix": ai_suffix,
            "preview": preview,
            "uia_ctrl": rd["uia_ctrl"],
            "edit_hwnd": rd["edit_hwnd"],
        }

    # Non-AI pre-existing user content!
    if mode == "delete_last_ai_write" and ai_suffix:
        return {
            "risk": "low",
            "should_ask": False,
            "reason": "仅精准撤销 AI 末尾刚写入的片段，完整保留主人原有的前置正文。",
            "current_text": cur_text,
            "current_chars": char_count,
            "written_by_ai": False,
            "ai_suffix": ai_suffix,
            "preview": preview,
            "uia_ctrl": rd["uia_ctrl"],
            "edit_hwnd": rd["edit_hwnd"],
        }

    is_high = (char_count >= 120) or (line_count >= 4) or unsaved
    risk_lvl = "high" if is_high else "medium"
    should_ask = not user_explicit_delete

    return {
        "risk": risk_lvl,
        "should_ask": should_ask,
        "reason": (
            f"检测到「{win_title[:24] or '当前窗口'}」中已存在非本会话写入的旧内容"
            f"（共 {char_count} 字 / {line_count} 行{' · 含未保存改动' if unsaved else ''}），"
            "不确定是否应直接全部清空。"
        ),
        "current_text": cur_text,
        "current_chars": char_count,
        "line_count": line_count,
        "unsaved": unsaved,
        "written_by_ai": False,
        "ai_suffix": ai_suffix,
        "preview": preview,
        "win_title": win_title,
        "uia_ctrl": rd["uia_ctrl"],
        "edit_hwnd": rd["edit_hwnd"],
    }


def delete_editor_content(
    hwnd: int,
    mode: str = "clear_all",
    count: int = 1,
    target_text: str = "",
    replacement: str = "",
    ask_if_uncertain: bool = True,
    user_explicit_delete: bool = False,
    theme: str = "system",
    foreground_fallback_ok: bool = False,
) -> dict[str, Any]:
    """Smart, snapshot-backed, self-evaluating content deletion & surgical replacement."""
    m = (mode or "clear_all").strip().lower()
    risk = assess_delete_safety(hwnd, mode=m, user_explicit_delete=user_explicit_delete)
    cur_text = risk["current_text"]
    uia_ctrl = risk["uia_ctrl"]
    edit_hwnd = risk["edit_hwnd"]

    if risk["risk"] == "none" and m in ("clear_all", "delete_last_ai_write", "replace"):
        return {"ok": True, "action": m, "already_empty": True, "deleted_chars": 0, "risk": "none"}

    # Always snapshot before modifying so 1-click undo_redo("restore_snapshot") ALWAYS works!
    if cur_text:
        _save_snapshot(hwnd, cur_text, reason=f"before_{m}")

    # HITL Uncertainty Gate: popup minimalist Gemini decision card if uncertain!
    chosen_policy = _SESSION_POLICIES.get(f"delete_{m}")
    user_decision = None
    if m == "clear_all" and ask_if_uncertain and risk["should_ask"] and not chosen_policy:
        opts = [
            {
                "id": "clear_all",
                "label": "清空全部旧内容再继续",
                "desc": f"自动保留内存快照以便随时撤回，并清空当前全部 {risk['current_chars']} 字",
                "recommended": True,
            },
            {
                "id": "keep_and_append",
                "label": "保留旧内容，改为另起一行追加",
                "desc": "不删除任何原有文字，保留原文安全无损",
            },
        ]
        if risk.get("ai_suffix"):
            opts.insert(
                1,
                {
                    "id": "delete_last_ai_write",
                    "label": "只删除 AI 上次刚写的那一段",
                    "desc": "精准撤回 AI 的错误写入，完整保留主人原有的旧内容",
                },
            )
        opts.append(
            {
                "id": "cancel",
                "label": "先别删，交给我自己处理",
                "desc": "立即暂停本次删除操作，原封不动保留文档",
            }
        )
        dlg = decision_dialog.ask_user_decision(
            title="删除前确认 · 检测到已有内容",
            target_badge=(risk.get("win_title") or "编辑器")[:16],
            problem=risk["reason"] + " 请选择更符合你实际想法的处理方式：",
            context_preview=risk["preview"],
            options=opts,
            theme=theme,
            timeout_sec=60,
        )
        user_decision = dlg
        if dlg.get("cancelled") or dlg.get("selected_id") == "cancel":
            return {
                "ok": False,
                "cancelled_by_user": True,
                "reason": "用户通过决策弹窗取消了删除操作。",
                "decision": dlg,
                "risk": risk["risk"],
            }
        sel = dlg.get("selected_id", "clear_all")
        if dlg.get("remember_choice") and sel != "cancel":
            _SESSION_POLICIES[f"delete_{m}"] = sel
        if sel == "keep_and_append":
            return {
                "ok": True,
                "action": "keep_and_append",
                "deleted_chars": 0,
                "user_preferred_append": True,
                "decision": dlg,
                "note": "用户选择保留旧内容改为追加，请直接换行写入新内容，勿清空原文。",
            }
        m = sel

    elif chosen_policy == "keep_and_append":
        return {"ok": True, "action": "keep_and_append", "deleted_chars": 0, "user_preferred_append": True, "remembered_policy": True}
    elif chosen_policy in ("clear_all", "delete_last_ai_write"):
        m = chosen_policy

    # Execute chosen deletion mode
    if m == "clear_all":
        res = write_editor_text_bg(hwnd, "", uia_ctrl=uia_ctrl, edit_hwnd=edit_hwnd)
        if res.get("ok"):
            return {
                "ok": True,
                "action": "clear_all",
                "delivery_used": res.get("delivery_used"),
                "deleted_chars": len(cur_text),
                "snapshot_saved": bool(cur_text),
                "risk": risk["risk"],
                "decision": user_decision,
            }
        if foreground_fallback_ok:
            pro_input.tap_hotkey(["ctrl", "a"])
            time.sleep(0.04)
            pro_input.tap_hotkey(["backspace"])
            return {
                "ok": True,
                "action": "clear_all",
                "delivery_used": "foreground_ctrl_a_backspace",
                "deleted_chars": len(cur_text),
                "snapshot_saved": bool(cur_text),
                "risk": risk["risk"],
                "decision": user_decision,
            }
        return {"ok": False, "error": res.get("error", "Failed to clear content in background"), "risk": risk["risk"]}

    if m == "delete_last_ai_write":
        suffix = risk.get("ai_suffix") or ""
        if not suffix:
            return {"ok": False, "error": "未找到本会话 AI 在该窗口末尾写入的片段；请改用 replace 或 clear_all。"}
        idx = cur_text.rfind(suffix.strip())
        new_txt = cur_text[:idx].rstrip("\r\n") if idx >= 0 else cur_text
        res = write_editor_text_bg(hwnd, new_txt, uia_ctrl=uia_ctrl, edit_hwnd=edit_hwnd)
        if res.get("ok"):
            return {
                "ok": True,
                "action": "delete_last_ai_write",
                "delivery_used": res.get("delivery_used"),
                "deleted_chars": len(cur_text) - len(new_txt),
                "remaining_chars": len(new_txt),
                "snapshot_saved": True,
            }
        return {"ok": False, "error": res.get("error", "Failed to surgically remove last AI write")}

    if m == "replace":
        if not target_text:
            return {"ok": False, "error": "mode='replace' requires non-empty target_text"}
        if target_text not in cur_text:
            return {"ok": False, "error": f"未在当前内容中找到目标片段：{target_text[:40]!r}"}
        new_txt = cur_text.replace(target_text, replacement, 1)
        res = write_editor_text_bg(hwnd, new_txt, uia_ctrl=uia_ctrl, edit_hwnd=edit_hwnd)
        if res.get("ok"):
            return {
                "ok": True,
                "action": "replace",
                "delivery_used": res.get("delivery_used"),
                "replaced_len": len(target_text),
                "new_len": len(replacement),
                "snapshot_saved": True,
            }
        return {"ok": False, "error": res.get("error", "Background replace failed")}

    if m in ("backspace", "delete_forward"):
        n = max(1, min(500, int(count)))
        vk = win32con.VK_BACK if m == "backspace" else win32con.VK_DELETE
        key_nm = "backspace" if m == "backspace" else "delete"
        # Try background ValuePattern slice if backspace and text readable
        if m == "backspace" and cur_text and uia_ctrl is not None and not foreground_fallback_ok:
            new_txt = cur_text[:-n] if n < len(cur_text) else ""
            r_v = write_editor_text_bg(hwnd, new_txt, uia_ctrl=uia_ctrl, edit_hwnd=edit_hwnd)
            if r_v.get("ok"):
                return {"ok": True, "action": m, "count": n, "delivery_used": r_v.get("delivery_used"), "snapshot_saved": True}
        if edit_hwnd and win32gui.IsWindow(edit_hwnd) and not foreground_fallback_ok:
            for _ in range(n):
                win32gui.PostMessage(edit_hwnd, win32con.WM_KEYDOWN, vk, 0)
                win32gui.PostMessage(edit_hwnd, win32con.WM_KEYUP, vk, 0)
                time.sleep(0.012)
            return {"ok": True, "action": m, "count": n, "delivery_used": "win32_postmessage_key", "snapshot_saved": bool(cur_text)}
        if foreground_fallback_ok:
            for _ in range(n):
                pro_input.tap_hotkey([key_nm])
                time.sleep(0.018)
            return {"ok": True, "action": m, "count": n, "delivery_used": "foreground_scancode_key", "snapshot_saved": bool(cur_text)}
        return {"ok": False, "error": "Unable to delete chars in background; enable foreground or use clear_all."}

    if m == "delete_line":
        lines = cur_text.splitlines()
        if lines:
            new_txt = "\n".join(lines[:-1])
            res = write_editor_text_bg(hwnd, new_txt, uia_ctrl=uia_ctrl, edit_hwnd=edit_hwnd)
            if res.get("ok"):
                return {"ok": True, "action": "delete_line", "delivery_used": res.get("delivery_used"), "deleted_line": lines[-1][:60], "snapshot_saved": True}
        return {"ok": False, "error": "Could not delete last line"}

    return {"ok": False, "error": f"Unknown delete mode: {mode}"}


def undo_or_restore(hwnd: int, action: str = "undo", steps: int = 1, foreground_fallback_ok: bool = False) -> dict[str, Any]:
    """Undo/Redo edits or atomically restore the exact pre-delete memory snapshot."""
    act = (action or "undo").strip().lower()
    if act == "restore_snapshot":
        snap = get_last_snapshot(hwnd)
        if not snap:
            return {"ok": False, "error": "当前窗口没有可用的删除前快照。"}
        res = write_editor_text_bg(hwnd, snap["text"])
        if res.get("ok"):
            return {
                "ok": True,
                "action": "restore_snapshot",
                "delivery_used": res.get("delivery_used"),
                "restored_chars": len(snap["text"]),
                "snapshot_reason": snap["reason"],
            }
        return {"ok": False, "error": res.get("error", "Failed to restore snapshot")}

    _, edit_hwnd = _find_editor_control(hwnd)
    n = max(1, min(20, int(steps)))
    if act == "undo" and edit_hwnd and win32gui.IsWindow(edit_hwnd) and not foreground_fallback_ok:
        for _ in range(n):
            win32gui.SendMessage(edit_hwnd, WM_UNDO, 0, 0)
            time.sleep(0.03)
        return {"ok": True, "action": "undo", "steps": n, "delivery_used": "win32_wm_undo"}

    if foreground_fallback_ok:
        hk = ["ctrl", "z"] if act == "undo" else ["ctrl", "y"]
        for _ in range(n):
            pro_input.tap_hotkey(hk)
            time.sleep(0.04)
        return {"ok": True, "action": act, "steps": n, "delivery_used": f"foreground_{'_'.join(hk)}"}

    return {"ok": False, "error": "Background undo unavailable for this window; use restore_snapshot or foreground."}
