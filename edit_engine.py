#!/usr/bin/env python3
"""v6.6 Cognitive Content-Value Judgment, Multi-Tab Awareness & Self-Correcting Edit Engine (edit_engine.py).

Breaks past naive "always ask yes/no before deleting" bureaucracy:
  1. Deep Semantic Content-Value Classifier (`classify_content_value`):
     Distinguishes 3 real-world tiers BEFORE acting:
       - `disposable_draft` (value 0-29): AI's own session test/demo text, short untitled scratch notes,
         throwaway literary/test quotes -> when user explicitly asked to clear & rewrite, JUST DO IT
         silently (with automatic in-memory rollback snapshot!) — zero nagging!
       - `valuable_work` (value 30-74): saved named work files (e.g. `prompts.txt`, `plan.md`),
         structured multi-section outlines, source code, substantial prose (>240 chars / >=5 lines).
       - `critical_sensitive` (value 75-100): API keys/tokens, passwords, phone/bank/ID data,
         financial records, large production codebases.
  2. Multi-Tab Target Awareness (`scan_editor_tabs`):
     Inspects all open tabs in multi-tab editors (Win11 Notepad / VS Code / Notepad++).
     If user says "clear Notepad and rewrite", and the active tab happens to be a saved work file
     while an untitled scratch tab sits right next to it, AI asks *WHICH TARGET TO CLEAR*
     (switch to draft tab / open new tab / backup & clear current) instead of dumbly asking "clear or not?".
  3. Goal-Advancing Decision Options (HITL v2):
     When pausing on valuable/sensitive content despite explicit clear intent, options focus on
     **what to delete & how to safeguard** (backup-first clear / switch to draft tab / keep valuable
     prefix & clear tail / open new tab / confirm disposable & clear) rather than questioning the user.
  4. Automatic Pre-Delete Memory Snapshot + Persistent File Backup (`reliability.create_checkpoint`) +
     AI Write Ledger (`record_ai_write`) for surgical `delete_last_ai_write` self-correction.
"""
from __future__ import annotations

from collections import deque
import os
import re
import tempfile
import time
from typing import Any, Optional

import win32con
import win32gui

import bg_driver
import decision_dialog
import native_bridge
import pro_input

EM_SETSEL = 0x00B1
EM_REPLACESEL = 0x00C2
WM_GETTEXT = 0x000D
WM_GETTEXTLENGTH = 0x000E
WM_SETTEXT = 0x000C
WM_UNDO = 0x0304

BACKUP_DIR = os.path.join(tempfile.gettempdir(), "agy_text_backups")
os.makedirs(BACKUP_DIR, exist_ok=True)

_AI_WRITE_LEDGER: dict[int, deque[dict[str, Any]]] = {}
_EDIT_SNAPSHOTS: dict[int, deque[dict[str, Any]]] = {}
_SESSION_POLICIES: dict[str, str] = {}

# ─── Semantic Pattern Rules ───────────────────────────────────────────────────
_CRITICAL_PATTERNS = [
    ("密钥/Token", re.compile(r"(sk-[A-Za-z0-9]{16,}|ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|AKIA[0-9A-Z]{16}|Bearer\s+[A-Za-z0-9._-]{16,})", re.I)),
    ("账号/密码", re.compile(r"(密码|口令|password|passwd|secret|api[_-]?key|access[_-]?token|私钥|助记词)\s*[:：=]", re.I)),
    ("个人敏感号", re.compile(r"(\b1[3-9]\d{9}\b|\b\d{17}[\dXx]\b|\b\d{16,19}\b)")),
    ("财务/金额", re.compile(r"(合同编号|银行卡|转账|预算汇总|发票号|报销单|工资条|应收款)")),
]

_WORK_CODE_RE = re.compile(
    r"(^\s*(def |class |import |from .+ import |function |const |let |var |SELECT |CREATE TABLE|#!/|<\?xml|\{[\s\n]*\"))",
    re.M,
)
_WORK_STRUCT_RE = re.compile(r"(^\s*(#{1,4}\s+|[-*•]\s+|\d+[\.、)]\s+|【[^】]{2,14}】))", re.M)
_WORK_FILENAME_RE = re.compile(r"\.(txt|md|py|js|ts|json|yaml|yml|toml|ini|cfg|csv|sql|html|css|xml|bat|ps1|sh|log|docx?)\b", re.I)
_DISPOSABLE_TITLE_RE = re.compile(r"(无标题|untitled|test|demo|tmp|temp|scratch|草稿|废稿|测试|v\d+_.*test)", re.I)
_DISPOSABLE_TEXT_RE = re.compile(r"(现场演示|演示～|测试文本|伤感文案|虚拟输入法|hello world|lorem ipsum|测试一下|test ok)", re.I)


def record_ai_write(hwnd: int, text: str) -> None:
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


def _redact_preview(text: str, max_len: int = 150) -> str:
    """Mask sensitive secrets/passwords/IDs/phones in popup previews to prevent shoulder-surfing leaks."""
    s = (text or "").strip()
    if len(s) > max_len:
        s = s[:max_len] + "…"
    # Mask API keys / tokens
    s = re.sub(
        r"\b(sk-|ghp_|github_pat_|AKIA)([A-Za-z0-9_-]{4})[A-Za-z0-9_-]{6,}([A-Za-z0-9_-]{4})\b",
        r"\1\2••••\3",
        s,
    )
    # Mask password values after colon/= (preserving original spacing)
    s = re.sub(
        r"(密码|口令|password|passwd|secret|token)(\s*[:：=]\s*)(\S{2})\S+(\S{2})",
        r"\1\2\3••••\4",
        s,
        flags=re.I,
    )
    # Mask Chinese mobile numbers & 16-19 digit card/ID numbers
    s = re.sub(r"\b(1[3-9]\d)\d{4}(\d{4})\b", r"\1••••\2", s)
    s = re.sub(r"\b(\d{4})\d{8,12}(\d{3}[\dXx])\b", r"\1••••••••\2", s)
    return s


def _detect_mixed_tail_draft(text: str) -> Optional[dict[str, Any]]:
    """Detect when a document has valuable top paragraphs + a short disposable tail paragraph separated by blank lines."""
    blocks = [b.strip() for b in re.split(r"\r?\n\s*\r?\n", (text or "").strip()) if b.strip()]
    if len(blocks) < 2:
        return None
    head = "\n\n".join(blocks[:-1])
    tail = blocks[-1]
    if len(tail) > 150 or len(tail.splitlines()) > 2:
        return None
    if any(p.search(tail) for _, p in _CRITICAL_PATTERNS) or _WORK_CODE_RE.search(tail):
        return None
    head_valuable = (
        any(p.search(head) for _, p in _CRITICAL_PATTERNS)
        or len(_WORK_CODE_RE.findall(head)) >= 2
        or len(_WORK_STRUCT_RE.findall(head)) >= 2
        or len(head) >= 160
    )
    if head_valuable:
        return {"head_text": head, "tail_text": tail, "tail_preview": tail[:14] + ("…" if len(tail) > 14 else "")}
    return None


def _save_disk_backup(title: str, text: str) -> str:
    safe_name = re.sub(r'[\\/:*?"<>|\s]+', "_", (title or "editor")[:28]).strip("_") or "editor"
    fn = f"{safe_name}_{time.strftime('%Y%m%d_%H%M%S')}.txt"
    path = os.path.join(BACKUP_DIR, fn)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    return path


def get_last_snapshot(hwnd: int) -> Optional[dict[str, Any]]:
    dq = _EDIT_SNAPSHOTS.get(int(hwnd))
    return dq[-1] if dq else None


def _ctrl_rect(ctrl: Any) -> Optional[list[int]]:
    try:
        br = ctrl.BoundingRectangle
        if br and (br.right - br.left) >= 16 and (br.bottom - br.top) >= 12:
            return [int(br.left), int(br.top), int(br.right), int(br.bottom)]
    except Exception:
        pass
    return None


def _is_ctrl_writable_editable(ctrl: Any) -> tuple[bool, bool]:
    """Return (is_editable_type, is_writable) without accidentally picking read-only webpages or chat logs."""
    import uiautomation as auto

    try:
        ct = getattr(ctrl, "ControlTypeName", "") or ""
        if ct not in ("EditControl", "DocumentControl", "ComboBoxControl"):
            return False, False
        if not getattr(ctrl, "IsEnabled", True):
            return False, False
        # Check ValuePattern.IsReadOnly when present
        has_vp = False
        is_ro = None
        try:
            vp = ctrl.GetPattern(auto.PatternId.ValuePattern)
            if vp is not None:
                has_vp = True
                is_ro = bool(getattr(vp, "IsReadOnly", False))
        except Exception:
            pass
        if is_ro is True:
            return True, False
        # In browsers / Electron, a top-level DocumentControl without writable ValuePattern or focusability
        # is usually the read-only webpage container — require focusability or EditControl!
        focusable = bool(getattr(ctrl, "IsKeyboardFocusable", False))
        if ct == "EditControl":
            return True, True
        if ct == "ComboBoxControl":
            return True, bool(has_vp or focusable)
        # DocumentControl (Notepad, Word/WPS, VS Code, rich editors): must be focusable or writable
        return True, bool(has_vp or focusable)
    except Exception:
        return False, False


def _is_word_like_window(hwnd: int) -> bool:
    try:
        cls = (win32gui.GetClassName(hwnd) or "").lower()
        title = (win32gui.GetWindowText(hwnd) or "").lower()
        return ("opusapp" in cls) or any(k in title for k in ("- word", "microsoft word", "wps 文字", "wps writer", ".docx", ".doc "))
    except Exception:
        return False


def find_editable_control(hwnd: int, target_hint: str = "") -> dict[str, Any]:
    """Universal cross-app input-box & editor resolver (Notepad, Word/WPS, QQ, WeChat, Chrome/Edge,
    VS Code, Explorer, Settings, Forms, Search bars, Electron apps).

    Returns: {uia_ctrl, edit_hwnd, rect, click_point, control_type, is_word_com}
    """
    import uiautomation as auto

    out: dict[str, Any] = {
        "uia_ctrl": None,
        "edit_hwnd": 0,
        "rect": None,
        "click_point": None,
        "control_type": "",
        "is_word_com": False,
    }
    if not hwnd or not win32gui.IsWindow(hwnd):
        return out

    win_rc = win32gui.GetWindowRect(hwnd)
    wl, wt, wr, wb = win_rc
    win_h = max(1, wb - wt)
    win_mid_y = wt + win_h * 0.48
    win_title = (win32gui.GetWindowText(hwnd) or "").lower()
    is_chat_app = any(k in win_title for k in ("qq", "微信", "wechat", "tim", "钉钉", "飞书", "telegram", "discord", "slack"))
    hint_l = (target_hint or "").strip().lower()
    want_search = any(k in hint_l for k in ("搜索", "search", "地址", "url", "查找"))
    out["is_word_com"] = _is_word_like_window(hwnd)

    # Priority 0 (Ultra-fast <15ms): If keyboard focus is ALREADY on a writable editable control inside hwnd, use it!
    try:
        foc = auto.GetFocusedControl()
        if foc is not None:
            fh = int(getattr(foc, "NativeWindowHandle", 0) or 0)
            foc_rc = _ctrl_rect(foc)
            same_win = False
            if fh and win32gui.IsWindow(fh):
                same_win = (win32gui.GetAncestor(fh, win32con.GA_ROOT) == win32gui.GetAncestor(hwnd, win32con.GA_ROOT))
            elif foc_rc is not None:
                cx_f = (foc_rc[0] + foc_rc[2]) / 2
                cy_f = (foc_rc[1] + foc_rc[3]) / 2
                same_win = (wl <= cx_f <= wr and wt <= cy_f <= wb)
            if same_win:
                ed, wr_ok = _is_ctrl_writable_editable(foc)
                if ed and wr_ok and foc_rc is not None:
                    nm = (getattr(foc, "Name", "") or "").lower()
                    if not hint_l or hint_l in nm:
                        out["uia_ctrl"] = foc
                        out["edit_hwnd"] = fh
                        out["rect"] = foc_rc
                        out["control_type"] = getattr(foc, "ControlTypeName", "") or ""
    except Exception:
        pass

    # Priority 1 (Ranked fast shallow BFS across ANY app — avoids picking read-only webpages / chat logs!)
    if out["uia_ctrl"] is None:
        try:
            root = auto.ControlFromHandle(hwnd)
            if root is not None:
                cands: list[tuple[float, Any, list[int], str]] = []
                q = deque([(root, 0)])
                visited = 0
                while q and visited < 95:
                    c, d = q.popleft()
                    visited += 1
                    if d > 8:
                        continue
                    try:
                        ct = c.ControlTypeName
                        if ct in ("EditControl", "DocumentControl", "ComboBoxControl"):
                            ed, wr_ok = _is_ctrl_writable_editable(c)
                            rc = _ctrl_rect(c)
                            if ed and wr_ok and rc is not None:
                                cw = rc[2] - rc[0]
                                ch = rc[3] - rc[1]
                                nm = (getattr(c, "Name", "") or "").lower()
                                score = 0.0
                                if ct == "EditControl":
                                    score += 55.0
                                elif ct == "DocumentControl":
                                    score += 46.0
                                else:
                                    score += 30.0
                                # Bonus for matching caller hint (e.g. "搜索" / "标题")
                                if hint_l and hint_l in nm:
                                    score += 45.0
                                # In chat apps (QQ/WeChat/etc.), strongly prefer the bottom composer over top search bar!
                                if is_chat_app and not want_search:
                                    cy_c = (rc[1] + rc[3]) / 2.0
                                    if cy_c > win_mid_y and ch >= 36:
                                        score += 28.0
                                    if any(sk in nm for sk in ("搜索", "search", "查找")):
                                        score -= 35.0
                                elif want_search and any(sk in nm for sk in ("搜索", "search", "地址", "address")):
                                    score += 35.0
                                # Prefer real editor areas over 20px tiny spinboxes
                                if cw >= 160 and ch >= 24:
                                    score += 12.0
                                if cw >= 300 and ch >= 80:
                                    score += 8.0
                                cands.append((score, c, rc, ct))
                                # Don't descend inside a leaf EditControl
                                if ct == "EditControl":
                                    continue
                        for ch_c in c.GetChildren():
                            q.append((ch_c, d + 1))
                    except Exception:
                        continue
                if cands:
                    cands.sort(key=lambda x: x[0], reverse=True)
                    _, best_c, best_rc, best_ct = cands[0]
                    out["uia_ctrl"] = best_c
                    out["edit_hwnd"] = int(getattr(best_c, "NativeWindowHandle", 0) or 0)
                    out["rect"] = best_rc
                    out["control_type"] = best_ct
        except Exception:
            pass

    # Priority 2: Win32 child HWND scan (RichEdit / Edit / Scintilla / Word _WwG)
    if not out["edit_hwnd"]:
        found = []

        def _cb(h, _):
            cls = (win32gui.GetClassName(h) or "").lower()
            if any(k in cls for k in ("richedit", "edit", "scintilla", "_wwg")):
                if win32gui.IsWindowVisible(h):
                    found.append(h)

        try:
            win32gui.EnumChildWindows(hwnd, _cb, None)
        except Exception:
            pass
        if found:
            out["edit_hwnd"] = int(found[0])
            if out["rect"] is None:
                try:
                    out["rect"] = list(win32gui.GetWindowRect(found[0]))
                except Exception:
                    pass

    # Compute natural human click target inside the resolved input box!
    rc = out["rect"] or list(win_rc)
    rl, rt, rr, rb = rc
    rw, rh = max(1, rr - rl), max(1, rb - rt)
    if rh >= 120:
        # Multi-line editor / chat composer: click cleanly inside upper-left reading zone
        cx = int(rl + min(96, max(28, rw * 0.16)))
        cy = int(rt + min(56, max(24, rh * 0.18)))
    else:
        # Single-line search / address / form input: click comfortably left-of-center
        cx = int(rl + min(110, max(24, rw * 0.30)))
        cy = int(rt + rh * 0.5)
    out["rect"] = [int(rl), int(rt), int(rr), int(rb)]
    out["click_point"] = [cx, cy]
    return out


def _find_editor_control(hwnd: int, target_hint: str = "") -> tuple[Any, int]:
    info = find_editable_control(hwnd, target_hint=target_hint)
    return info["uia_ctrl"], int(info["edit_hwnd"] or 0)


def scan_editor_tabs(hwnd: int) -> list[dict[str, Any]]:
    """Fast cross-app multi-tab inspector (Win11 Notepad, VS Code, Notepad++, Edge/Chrome, WPS, Obsidian)."""
    import uiautomation as auto

    tabs: list[dict[str, Any]] = []
    if not hwnd or not win32gui.IsWindow(hwnd):
        return tabs
    try:
        root = auto.ControlFromHandle(hwnd)
        if root is None:
            return tabs
        # Fast-path: jump straight to TabControl first (~12ms instead of 180-node full-tree walk!)
        tab_roots = [root]
        try:
            tc = root.TabControl(searchDepth=5)
            if tc.Exists(0.06):
                tab_roots = [tc]
        except Exception:
            pass

        q = deque([(tab_roots[0], 0)])
        visited = 0
        max_visit = 48 if tab_roots[0] is not root else 90
        while q and visited < max_visit and len(tabs) < 16:
            c, d = q.popleft()
            visited += 1
            if d > 5:
                continue
            try:
                ct = c.ControlTypeName
                if ct == "TabItemControl":
                    nm = (c.Name or "").strip()
                    sel = False
                    try:
                        sp = c.GetPattern(auto.PatternId.SelectionItemPattern)
                        if sp is not None:
                            sel = bool(sp.IsSelected)
                    except Exception:
                        pass
                    is_saved_file = bool(_WORK_FILENAME_RE.search(nm)) and not bool(_DISPOSABLE_TITLE_RE.search(nm))
                    is_draft = (not is_saved_file) or ("已修改" in nm and not _WORK_FILENAME_RE.search(nm))
                    tabs.append({
                        "name": nm,
                        "short_name": nm.replace(". 已修改。", "").replace(". 未修改。", "").strip()[:28],
                        "selected": sel,
                        "is_saved_file": is_saved_file,
                        "is_draft": is_draft,
                        "_ctrl": c,
                    })
                    continue
                for ch in c.GetChildren():
                    q.append((ch, d + 1))
            except Exception:
                continue
    except Exception:
        pass
    return tabs


def _click_new_tab(hwnd: int) -> bool:
    """Open a new blank tab across multi-tab editors/browsers silently via UIA InvokePattern."""
    import uiautomation as auto

    try:
        root = auto.ControlFromHandle(hwnd)
        if root is None:
            return False
        q = deque([(root, 0)])
        visited = 0
        while q and visited < 110:
            c, d = q.popleft()
            visited += 1
            if d > 6:
                continue
            try:
                if c.ControlTypeName == "ButtonControl":
                    nm = (c.Name or "").strip().lower()
                    if any(k in nm for k in ("添加新标签页", "新建标签页", "新建文件", "add new tab", "new tab", "new file")):
                        r = bg_driver.uia_act_control(c, action="click")
                        if r.get("ok"):
                            time.sleep(0.24)
                            return True
                for ch in c.GetChildren():
                    q.append((ch, d + 1))
            except Exception:
                continue
    except Exception:
        pass
    return False


def read_editor_text(hwnd: int) -> dict[str, Any]:
    import uiautomation as auto

    info = find_editable_control(hwnd)
    uia_ctrl = info["uia_ctrl"]
    edit_hwnd = int(info["edit_hwnd"] or 0)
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

    # Tier-0 fallback for live Word / WPS Writer via COM!
    if method == "none" and info.get("is_word_com"):
        try:
            wr = native_bridge.office_word_action(action="read", max_chars=8000)
            if wr.get("ok"):
                text = str(wr.get("text") or "")
                method = "tier0_word_com"
        except Exception:
            pass

    return {
        "ok": method != "none",
        "method": method,
        "text": text,
        "chars": len(text),
        "uia_ctrl": uia_ctrl,
        "edit_hwnd": edit_hwnd,
        "input_rect": info.get("rect"),
        "click_point": info.get("click_point"),
    }


def _move_caret_to_end(hwnd: int, uia_ctrl: Any = None, edit_hwnd: int = 0) -> None:
    """Silently position the editor caret at the very end of the document so subsequent typing appends cleanly."""
    import uiautomation as auto

    if uia_ctrl is None and not edit_hwnd:
        uia_ctrl, edit_hwnd = _find_editor_control(hwnd)
    moved = False
    if uia_ctrl is not None:
        try:
            tp = uia_ctrl.GetPattern(auto.PatternId.TextPattern)
            if tp is not None:
                doc_rng = tp.DocumentRange
                end_rng = doc_rng.Clone()
                # Collapse range to document end (TextPatternRangeEndpoint_Start=0, End=1)
                end_rng.MoveEndpointByRange(0, doc_rng, 1)
                end_rng.Select()
                moved = True
        except Exception:
            pass
    if not moved and edit_hwnd and win32gui.IsWindow(edit_hwnd):
        try:
            n = win32gui.SendMessage(edit_hwnd, WM_GETTEXTLENGTH, 0, 0)
            win32gui.SendMessage(edit_hwnd, EM_SETSEL, n, n)
        except Exception:
            pass


def write_editor_text_bg(hwnd: int, new_text: str, uia_ctrl: Any = None, edit_hwnd: int = 0) -> dict[str, Any]:
    if uia_ctrl is None and not edit_hwnd:
        uia_ctrl, edit_hwnd = _find_editor_control(hwnd)

    if uia_ctrl is not None:
        r1 = bg_driver.uia_act_control(uia_ctrl, action="set_value", value=new_text)
        if r1.get("ok"):
            return r1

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


# ─── Deep Semantic Content-Value Classifier (v6.6 Core Brain!) ────────────────
def classify_content_value(
    text: str,
    win_title: str = "",
    ai_ledger: Optional[list[dict[str, Any]]] = None,
    tabs: Optional[list[dict[str, Any]]] = None,
) -> dict[str, Any]:
    """Semantically evaluate whether editor text is a disposable draft vs valuable work vs critical sensitive data!"""
    stripped = (text or "").strip()
    if not stripped:
        return {
            "category": "empty",
            "value_score": 0,
            "evidence_tags": [],
            "summary": "当前编辑区为空",
            "written_by_ai": False,
            "ai_suffix": "",
            "is_saved_file": False,
            "alternative_draft_tab": None,
        }

    ledger = ai_ledger or []
    ai_owned = any(stripped == item["text"].strip() for item in ledger)
    ai_suffix = ""
    for item in reversed(ledger):
        t = item["text"].strip()
        if t and stripped.endswith(t):
            ai_suffix = item["text"]
            break

    lines = [ln for ln in stripped.splitlines() if ln.strip()]
    char_count = len(stripped)
    line_count = len(lines)

    # Active tab vs alternative tabs
    tabs_list = tabs or []
    active_tab = next((tb for tb in tabs_list if tb.get("selected")), None)
    eff_title = (active_tab["short_name"] if active_tab else "") or win_title
    is_saved_file = bool(_WORK_FILENAME_RE.search(eff_title)) and not bool(_DISPOSABLE_TITLE_RE.search(eff_title))
    alt_draft_tab = next((tb for tb in tabs_list if not tb.get("selected") and tb.get("is_draft")), None)

    score = 0
    tags: list[str] = []

    # 1. Critical sensitive asset detection (API keys, passwords, IDs, financial data)
    crit_hits = []
    for lbl, pat in _CRITICAL_PATTERNS:
        if pat.search(stripped):
            crit_hits.append(lbl)
    if crit_hits:
        score += 75
        tags.append(f"含敏感信息：{'/'.join(crit_hits[:2])}")

    # 2. Named saved file on disk (not a temp/test filename)
    if is_saved_file:
        score += 48
        tags.append("已保存正式文件")

    # 3. Code / structured document / substantial work
    code_lines = len(_WORK_CODE_RE.findall(stripped))
    struct_lines = len(_WORK_STRUCT_RE.findall(stripped))
    if code_lines >= 3:
        score += 42
        tags.append("含程序代码/配置")
    if struct_lines >= 3:
        score += 34
        tags.append("含结构化清单/方案")
    if char_count >= 300:
        score += 35
        tags.append(f"长篇正文 ({char_count}字/{line_count}行)")
    elif line_count >= 6:
        score += 30
        tags.append(f"多行记录 ({char_count}字/{line_count}行)")
    elif char_count >= 160 and line_count >= 3 and not _DISPOSABLE_TEXT_RE.search(stripped):
        score += 22
        tags.append(f"多段内容 ({char_count}字)")

    # 4. Disposable draft / AI demo / scratch signals (reduce false-alarm score!)
    if ai_owned:
        score = min(score, 10)
        tags = ["本会话 AI 写入"]
    elif _DISPOSABLE_TEXT_RE.search(stripped) and not is_saved_file and not crit_hits:
        score = max(0, score - 35)
        tags.append("疑似测试/演示废稿")
    elif not is_saved_file and not crit_hits and char_count < 160 and line_count <= 2 and code_lines == 0 and struct_lines == 0:
        score = min(score, 18)
        tags.append(f"未保存短草稿 ({char_count}字)")

    if alt_draft_tab and is_saved_file:
        tags.append("隔壁有未保存草稿")

    mixed_tail = _detect_mixed_tail_draft(stripped)
    if mixed_tail:
        tags.append("末尾像临时草稿段")

    score = max(0, min(100, score))
    if score >= 75:
        cat = "critical_sensitive"
        summary = f"含「{'/'.join(crit_hits[:2]) if crit_hits else '高敏感信息'}」这类重要内容"
    elif score >= 35:
        cat = "valuable_work"
        summary = "看起来像正式文档或工作资料，不像随手废稿"
    else:
        cat = "disposable_draft"
        summary = "判定为临时废稿/演示短句，可安全清理"

    return {
        "category": cat,
        "value_score": score,
        "evidence_tags": tags[:4],
        "summary": summary,
        "written_by_ai": ai_owned,
        "ai_suffix": ai_suffix,
        "is_saved_file": is_saved_file,
        "eff_title": eff_title,
        "char_count": char_count,
        "line_count": line_count,
        "alternative_draft_tab": alt_draft_tab,
        "has_multi_tabs": len(tabs_list) > 1,
        "mixed_tail": mixed_tail,
    }


def assess_delete_safety(
    hwnd: int,
    mode: str = "clear_all",
    user_explicit_delete: bool = False,
) -> dict[str, Any]:
    """Cognitive decision brain: evaluates BOTH content value AND user intent to decide whether to:
       (a) execute cleanly right away (0 popup!), OR
       (b) ask the user a sharp, goal-focused question (WHICH target / HOW to safeguard — NEVER dumb "yes/no"!).
    """
    rd = read_editor_text(hwnd)
    cur_text = rd["text"]
    win_title = (win32gui.GetWindowText(hwnd) or "") if (hwnd and win32gui.IsWindow(hwnd)) else ""
    tabs = scan_editor_tabs(hwnd)
    ledger = list(_AI_WRITE_LEDGER.get(int(hwnd)) or [])

    cls = classify_content_value(cur_text, win_title=win_title, ai_ledger=ledger, tabs=tabs)
    cat = cls["category"]
    preview = _redact_preview(cur_text, max_len=150)

    if cat == "empty":
        return {
            "risk": "none",
            "category": "empty",
            "should_ask": False,
            "decision_scenario": "none",
            "reason": "当前编辑区为空，无需删除。",
            "current_text": cur_text,
            "current_chars": 0,
            "preview": "",
            "evidence_tags": [],
            "tabs": tabs,
            "cls": cls,
            "uia_ctrl": rd["uia_ctrl"],
            "edit_hwnd": rd["edit_hwnd"],
        }

    # Surgical self-correction on AI's own tail -> never nag!
    if mode == "delete_last_ai_write" and cls.get("ai_suffix"):
        return {
            "risk": "low",
            "category": cat,
            "should_ask": False,
            "decision_scenario": "none",
            "reason": "精准撤回 AI 末尾刚写入的片段，保留主人原有正文。",
            "current_text": cur_text,
            "current_chars": cls["char_count"],
            "preview": preview,
            "evidence_tags": cls["evidence_tags"],
            "tabs": tabs,
            "cls": cls,
            "uia_ctrl": rd["uia_ctrl"],
            "edit_hwnd": rd["edit_hwnd"],
        }

    # KEY DECISION LOGIC (Intent × Content Value):
    # 1. Disposable draft + user explicitly said clear -> EXECUTE SILENTLY! Zero popup!
    if cat == "disposable_draft" and user_explicit_delete:
        return {
            "risk": "low",
            "category": cat,
            "should_ask": False,
            "decision_scenario": "auto_clear_draft",
            "reason": f"你已明确要求清空重写，且研判当前内容属于「{cls['summary']}」，自动留底内存快照后直接清理。",
            "current_text": cur_text,
            "current_chars": cls["char_count"],
            "preview": preview,
            "evidence_tags": cls["evidence_tags"],
            "tabs": tabs,
            "cls": cls,
            "uia_ctrl": rd["uia_ctrl"],
            "edit_hwnd": rd["edit_hwnd"],
        }

    # 2. User explicitly said clear, BUT current tab is a SAVED WORK FILE and a draft tab exists next door!
    if user_explicit_delete and cls["is_saved_file"] and cls["alternative_draft_tab"] is not None:
        alt_nm = cls["alternative_draft_tab"]["short_name"]
        return {
            "risk": "high",
            "category": cat,
            "should_ask": True,
            "decision_scenario": "wrong_tab_guard",
            "reason": (
                f"你让我清空重写，但当前停在已保存文件「{cls['eff_title'][:22]}」，"
                f"而旁边正开着一份草稿「{alt_nm[:20]}」。请确认到底要清哪一份："
            ),
            "current_text": cur_text,
            "current_chars": cls["char_count"],
            "preview": preview,
            "evidence_tags": cls["evidence_tags"],
            "tabs": tabs,
            "cls": cls,
            "uia_ctrl": rd["uia_ctrl"],
            "edit_hwnd": rd["edit_hwnd"],
        }

    # 3. User explicitly said clear, BUT content is VALUABLE WORK or CRITICAL SENSITIVE!
    #    Natural, crisp human-assistant phrasing — focus on WHAT to clear & HOW to protect!
    if user_explicit_delete and cat in ("valuable_work", "critical_sensitive"):
        return {
            "risk": "high" if cat == "critical_sensitive" else "medium",
            "category": cat,
            "should_ask": True,
            "decision_scenario": "valuable_content_scope",
            "reason": (
                f"你让我清空重写，但我先看了一眼，里面{cls['summary']}，不想冒失直接删掉。你想怎么处理？"
            ),
            "current_text": cur_text,
            "current_chars": cls["char_count"],
            "preview": preview,
            "evidence_tags": cls["evidence_tags"],
            "tabs": tabs,
            "cls": cls,
            "uia_ctrl": rd["uia_ctrl"],
            "edit_hwnd": rd["edit_hwnd"],
        }

    # 4. User did NOT explicitly ask to delete (e.g., just said "write something"), and non-AI text is already there
    if not user_explicit_delete:
        if cls["written_by_ai"]:
            return {
                "risk": "low",
                "category": "disposable_draft",
                "should_ask": False,
                "decision_scenario": "auto_self_correct",
                "reason": "当前内容为本会话 AI 刚写入，自动留底并直接自纠重写。",
                "current_text": cur_text,
                "current_chars": cls["char_count"],
                "preview": preview,
                "evidence_tags": cls["evidence_tags"],
                "tabs": tabs,
                "cls": cls,
                "uia_ctrl": rd["uia_ctrl"],
                "edit_hwnd": rd["edit_hwnd"],
            }
        return {
            "risk": "high" if cat == "critical_sensitive" else "medium",
            "category": cat,
            "should_ask": True,
            "decision_scenario": "implicit_existing_text",
            "reason": f"打开窗口后发现里面已有内容（{cls['summary']}），你刚才未指明是否覆盖旧内容，请决定怎么写：",
            "current_text": cur_text,
            "current_chars": cls["char_count"],
            "preview": preview,
            "evidence_tags": cls["evidence_tags"],
            "tabs": tabs,
            "cls": cls,
            "uia_ctrl": rd["uia_ctrl"],
            "edit_hwnd": rd["edit_hwnd"],
        }

    return {
        "risk": "low",
        "category": cat,
        "should_ask": False,
        "decision_scenario": "auto_clear",
        "reason": "评估安全，直接执行。",
        "current_text": cur_text,
        "current_chars": cls["char_count"],
        "preview": preview,
        "evidence_tags": cls["evidence_tags"],
        "tabs": tabs,
        "cls": cls,
        "uia_ctrl": rd["uia_ctrl"],
        "edit_hwnd": rd["edit_hwnd"],
    }


def _build_scenario_dialog(risk: dict[str, Any]) -> tuple[str, list[dict[str, Any]]]:
    """Construct tailored, high-EQ, goal-focused options for each decision scenario (zero robotic yes/no!)."""
    scen = risk.get("decision_scenario", "valuable_content_scope")
    cls = risk["cls"]

    if scen == "wrong_tab_guard":
        alt = cls["alternative_draft_tab"]
        alt_nm = alt["short_name"][:18] if alt else "草稿页"
        opts = [
            {
                "id": "switch_to_draft_and_clear",
                "label": f"切到草稿页「{alt_nm}」清空重写",
                "desc": f"保护当前正式文件「{cls['eff_title'][:18]}」不受任何改动，只清隔壁草稿",
                "recommended": True,
            },
            {
                "id": "open_new_tab",
                "label": "新建一个空白标签页来写",
                "desc": "两份旧标签页全部原样保留，在新页面写新内容",
            },
            {
                "id": "backup_and_clear",
                "label": "先备份当前文件，再清空重写",
                "desc": "自动把当前文件完整备份到磁盘 + 内存快照后再清空",
            },
            {
                "id": "cancel",
                "label": "先不动，我自己切好页面再喊你",
                "desc": "暂停本次操作，保持所有标签页原样",
            },
        ]
        return "确认要清空的目标 · 当前停在正式文件", opts

    if scen == "valuable_content_scope":
        is_crit = (risk.get("category") == "critical_sensitive")
        mixed = cls.get("mixed_tail")
        opts = [
            {
                "id": "backup_and_clear",
                "label": "先自动备份原文到文件，再清空重写",
                "desc": f"把这 {cls['char_count']} 字完整存成备份文件（随时可找回），然后按你要求清空重写",
                "recommended": True,
            },
        ]
        if mixed:
            opts.append(
                {
                    "id": "delete_tail_draft",
                    "label": "留住上方重要内容，只清掉末尾草稿段",
                    "desc": f"精准删掉末尾「{mixed['tail_preview']}」，新内容写在这儿",
                }
            )
        elif cls.get("ai_suffix"):
            opts.append(
                {
                    "id": "delete_last_ai_write",
                    "label": "留住前面正文，只清掉末尾 AI 写的那段",
                    "desc": "精准抹除末尾 AI 片段，保留前面的重要记录",
                }
            )
        opts.append(
            {
                "id": "open_new_tab" if cls.get("has_multi_tabs") else "keep_and_append",
                "label": "保留这份内容不动，另开新页来写" if cls.get("has_multi_tabs") else "保留原内容不动，另起两行往下写",
                "desc": "不改动当前重要内容，在干净位置写新的" if cls.get("has_multi_tabs") else "原内容原封不动，空两行追加新文案",
            }
        )
        opts.append(
            {
                "id": "clear_all",
                "label": "确认已无用，直接清空重写",
                "desc": "无需另存文件，直接清空（仍保留当次内存快照可撤销）",
            }
        )
        return ("检测到重要/敏感内容 · 确认清理范围" if is_crit else "内容不像废稿 · 确认清理范围"), opts[:4]

    # Default: implicit_existing_text (user didn't explicitly ask to clear)
    opts = [
        {
            "id": "keep_and_append",
            "label": "保留旧内容，另起两行接着写",
            "desc": "不删原有文字，在文末安全追加新内容",
            "recommended": (risk.get("category") != "disposable_draft"),
        },
        {
            "id": "backup_and_clear",
            "label": "先备份旧内容，再清空重写",
            "desc": f"留存这 {cls['char_count']} 字的备份文件，然后清空并重写",
            "recommended": (risk.get("category") == "disposable_draft"),
        },
        {
            "id": "open_new_tab",
            "label": "另开新标签页写，互不干扰",
            "desc": "保留当前标签页不动，在新页面写入",
        },
        {
            "id": "cancel",
            "label": "暂不写入，先给我看看",
            "desc": "中止写入，保持现状",
        },
    ]
    return "窗口内已有内容 · 选择写入方式", opts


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
    demo_capture_path: str = "",
) -> dict[str, Any]:
    """Cognitive, value-aware, multi-tab-safe deletion & surgical replacement engine."""
    m = (mode or "clear_all").strip().lower()
    risk = assess_delete_safety(hwnd, mode=m, user_explicit_delete=user_explicit_delete)
    cur_text = risk["current_text"]
    uia_ctrl = risk["uia_ctrl"]
    edit_hwnd = risk["edit_hwnd"]

    if risk["risk"] == "none" and m in ("clear_all", "delete_last_ai_write", "replace"):
        return {"ok": True, "action": m, "already_empty": True, "deleted_chars": 0, "risk": "none", "category": "empty"}

    if cur_text:
        _save_snapshot(hwnd, cur_text, reason=f"before_{m}")

    policy_key = f"{risk.get('decision_scenario', m)}_{risk.get('category', '')}"
    chosen_policy = _SESSION_POLICIES.get(policy_key)
    user_decision = None
    backup_path = ""

    if m == "clear_all" and ask_if_uncertain and risk["should_ask"] and not chosen_policy:
        dlg_title, opts = _build_scenario_dialog(risk)
        dlg = decision_dialog.ask_user_decision(
            title=dlg_title,
            target_badge=(risk["cls"].get("eff_title") or "编辑器")[:18],
            evidence_tags=risk.get("evidence_tags") or [],
            problem=risk["reason"],
            context_preview=risk["preview"],
            options=opts,
            theme=theme,
            timeout_sec=60,
            demo_capture_path=demo_capture_path,
        )
        user_decision = dlg
        if dlg.get("cancelled") or dlg.get("selected_id") == "cancel":
            return {
                "ok": False,
                "cancelled_by_user": True,
                "reason": "用户通过决策弹窗中止了本次操作。",
                "decision": dlg,
                "category": risk["category"],
                "value_score": risk["cls"]["value_score"],
            }
        sel = dlg.get("selected_id", "clear_all")
        if dlg.get("remember_choice") and sel != "cancel":
            _SESSION_POLICIES[policy_key] = sel
    elif chosen_policy:
        sel = chosen_policy
    else:
        sel = m

    # Handle High-EQ goal-advancing choices from the decision dialog!
    if sel == "keep_and_append":
        _move_caret_to_end(hwnd, uia_ctrl=uia_ctrl, edit_hwnd=edit_hwnd)
        return {
            "ok": True,
            "action": "keep_and_append",
            "deleted_chars": 0,
            "user_preferred_append": True,
            "category": risk["category"],
            "decision": user_decision,
            "note": "用户选择保留原内容，光标已定位到文末，改为另起两行追加新内容。",
        }

    if sel == "open_new_tab":
        opened = _click_new_tab(hwnd)
        return {
            "ok": opened,
            "action": "open_new_tab",
            "deleted_chars": 0,
            "opened_new_tab": opened,
            "category": risk["category"],
            "decision": user_decision,
            "note": "已新建空白标签页，原文档完整保留。" if opened else "当前软件不支持新建标签页，请改为追加或另存。",
        }

    if sel == "switch_to_draft_and_clear":
        alt = risk["cls"].get("alternative_draft_tab")
        if alt and alt.get("_ctrl") is not None:
            bg_driver.uia_act_control(alt["_ctrl"], action="select")
            time.sleep(0.28)
            rd_alt = read_editor_text(hwnd)
            if rd_alt["text"]:
                _save_snapshot(hwnd, rd_alt["text"], reason="before_clear_switched_draft")
            res_sw = write_editor_text_bg(hwnd, "", uia_ctrl=rd_alt["uia_ctrl"], edit_hwnd=rd_alt["edit_hwnd"])
            return {
                "ok": bool(res_sw.get("ok")),
                "action": "switch_to_draft_and_clear",
                "switched_to_tab": alt["short_name"],
                "delivery_used": res_sw.get("delivery_used"),
                "deleted_chars": len(rd_alt["text"]),
                "snapshot_saved": bool(rd_alt["text"]),
                "decision": user_decision,
            }
        return {"ok": False, "error": "未能切换到隔壁草稿标签页"}

    if sel == "delete_tail_draft":
        mixed = risk["cls"].get("mixed_tail")
        if mixed:
            new_txt = mixed["head_text"] + "\n\n"
            res_tl = write_editor_text_bg(hwnd, new_txt, uia_ctrl=uia_ctrl, edit_hwnd=edit_hwnd)
            if res_tl.get("ok"):
                _move_caret_to_end(hwnd, uia_ctrl=uia_ctrl, edit_hwnd=edit_hwnd)
            return {
                "ok": bool(res_tl.get("ok")),
                "action": "delete_tail_draft",
                "delivery_used": res_tl.get("delivery_used"),
                "deleted_chars": len(mixed["tail_text"]),
                "kept_chars": len(mixed["head_text"]),
                "snapshot_saved": True,
                "decision": user_decision,
            }
        return {"ok": False, "error": "未找到可单独清除的末尾草稿段"}

    if sel == "backup_and_clear":
        if cur_text:
            backup_path = _save_disk_backup(risk["cls"].get("eff_title") or "editor", cur_text)
        m = "clear_all"
    elif sel in ("clear_all", "delete_last_ai_write", "replace", "backspace", "delete_forward", "delete_line"):
        m = sel

    # Execute actual deletion mode
    if m == "clear_all":
        res = write_editor_text_bg(hwnd, "", uia_ctrl=uia_ctrl, edit_hwnd=edit_hwnd)
        if res.get("ok"):
            return {
                "ok": True,
                "action": "backup_and_clear" if backup_path else "clear_all",
                "delivery_used": res.get("delivery_used"),
                "deleted_chars": len(cur_text),
                "snapshot_saved": bool(cur_text),
                "backup_file": backup_path,
                "risk": risk["risk"],
                "category": risk["category"],
                "value_score": risk["cls"]["value_score"],
                "decision_scenario": risk.get("decision_scenario"),
                "decision": user_decision,
            }
        if foreground_fallback_ok:
            pro_input.tap_hotkey(["ctrl", "a"])
            time.sleep(0.04)
            pro_input.tap_hotkey(["backspace"])
            return {
                "ok": True,
                "action": "backup_and_clear" if backup_path else "clear_all",
                "delivery_used": "foreground_ctrl_a_backspace",
                "deleted_chars": len(cur_text),
                "snapshot_saved": bool(cur_text),
                "backup_file": backup_path,
                "risk": risk["risk"],
                "category": risk["category"],
                "decision": user_decision,
            }
        return {"ok": False, "error": res.get("error", "Failed to clear content in background"), "risk": risk["risk"]}

    if m == "delete_last_ai_write":
        suffix = risk["cls"].get("ai_suffix") or ""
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
