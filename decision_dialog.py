#!/usr/bin/env python3
"""v6.5 Minimalist Gemini Liquid-Glass Human-in-the-Loop Decision Dialog (decision_dialog.py).

Design philosophy (2026 HITL Payload-Transparency UX):
- Zero clutter, Win11 native rounded corners (DWMWA_WINDOW_CORNER_PREFERENCE = DWMWCP_ROUND)
- Top 3px Gemini Aurora gradient accent bar + 4-point star emblem
- Explains in 1-2 plain sentences WHICH window/element has an issue or uncertainty
- Shows a compact transparent preview of the actual content/state at risk (never blind "OK/Cancel")
- Presents 2-4 clear clickable choice cards (supports mouse click, keys 1-4, Enter=recommended, ESC=cancel)
- Optional "remember for this session" checkbox to prevent approval fatigue
- Runs as a clean isolated subprocess so it NEVER blocks COM/UIA threads in server.py.
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes
import json
import os
import subprocess
import sys
import tempfile
import time
from typing import Any, Optional
import winreg

DWMWA_WINDOW_CORNER_PREFERENCE = 33
DWMWCP_ROUND = 2
DWMWA_USE_IMMERSIVE_DARK_MODE = 20


def get_windows_system_theme() -> str:
    """Read real Windows OS app theme from Registry (`AppsUseLightTheme`: 1=light, 0=dark).
    Never guesses by clock/time-of-day!
    """
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
        ) as key:
            val, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
            return "light" if int(val) == 1 else "dark"
    except Exception:
        return "light"

PALETTES = {
    "light": {
        "bg": "#FFFFFF",
        "border": "#DCE3F0",
        "title": "#0F172A",
        "badge_bg": "#EEF2FF",
        "badge_fg": "#4338CA",
        "problem": "#334155",
        "preview_bg": "#F6F8FC",
        "preview_border": "#E2E8F0",
        "preview_fg": "#475569",
        "opt_bg": "#FAFBFE",
        "opt_hover": "#EFF6FF",
        "opt_border": "#E2E8F0",
        "opt_hover_border": "#6366F1",
        "opt_title": "#0F172A",
        "opt_desc": "#64748B",
        "num_bg": "#E2E8F0",
        "num_fg": "#334155",
        "rec_bg": "#DBEAFE",
        "rec_fg": "#1D4ED8",
        "footer": "#94A3B8",
        "close_fg": "#64748B",
    },
    "dark": {
        "bg": "#111625",
        "border": "#2A3550",
        "title": "#F8FAFC",
        "badge_bg": "#1E294B",
        "badge_fg": "#93C5FD",
        "problem": "#CBD5E1",
        "preview_bg": "#182034",
        "preview_border": "#2A3654",
        "preview_fg": "#94A3B8",
        "opt_bg": "#161D30",
        "opt_hover": "#1F2B47",
        "opt_border": "#26324E",
        "opt_hover_border": "#818CF8",
        "opt_title": "#F8FAFC",
        "opt_desc": "#94A3B8",
        "num_bg": "#253252",
        "num_fg": "#CBD5E1",
        "rec_bg": "#1E3A8A",
        "rec_fg": "#93C5FD",
        "footer": "#64748B",
        "close_fg": "#94A3B8",
    },
}


def _enable_dpi_awareness() -> None:
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def _apply_win11_round_corners(hwnd: int, dark: bool) -> None:
    dwmapi = getattr(ctypes.windll, "dwmapi", None)
    if dwmapi is None or not hwnd:
        return
    try:
        pref = wintypes.DWORD(DWMWCP_ROUND)
        dwmapi.DwmSetWindowAttribute(wintypes.HWND(hwnd), DWMWA_WINDOW_CORNER_PREFERENCE, ctypes.byref(pref), ctypes.sizeof(pref))
    except Exception:
        pass
    try:
        dm = wintypes.BOOL(1 if dark else 0)
        dwmapi.DwmSetWindowAttribute(wintypes.HWND(hwnd), DWMWA_USE_IMMERSIVE_DARK_MODE, ctypes.byref(dm), ctypes.sizeof(dm))
    except Exception:
        pass


def _draw_aurora_bar(canvas, width: int, height: int = 4) -> None:
    stops = [(66, 133, 244), (56, 189, 248), (139, 92, 246), (236, 72, 153)]
    steps = max(1, width // 4)
    for i in range(steps):
        t = i / max(1, steps - 1)
        pos = t * (len(stops) - 1)
        idx = min(len(stops) - 2, int(pos))
        frac = pos - idx
        c0, c1 = stops[idx], stops[idx + 1]
        r = int(c0[0] + (c1[0] - c0[0]) * frac)
        g = int(c0[1] + (c1[1] - c0[1]) * frac)
        b = int(c0[2] + (c1[2] - c0[2]) * frac)
        x1 = int(i * width / steps)
        x2 = int((i + 1) * width / steps) + 1
        canvas.create_rectangle(x1, 0, x2, height, fill=f"#{r:02x}{g:02x}{b:02x}", outline="")


def _run_dialog_process(req_path: str, resp_path: str) -> None:
    _enable_dpi_awareness()
    import tkinter as tk

    with open(req_path, "r", encoding="utf-8") as f:
        req = json.load(f)

    title = str(req.get("title") or "需要你确认一下")
    target_badge = str(req.get("target_badge") or "").strip()
    evidence_tags: list[str] = [str(x).strip() for x in (req.get("evidence_tags") or []) if str(x).strip()][:5]
    problem = str(req.get("problem") or "当前操作存在不确定点，请选择更符合你预期的方案：")
    preview = str(req.get("context_preview") or "").strip()
    options: list[dict[str, Any]] = req.get("options") or []
    theme = str(req.get("theme") or "system").lower()
    if theme in ("system", "auto", ""):
        theme = get_windows_system_theme()
    if theme not in PALETTES:
        theme = "light"
    pal = PALETTES[theme]
    timeout_sec = max(5, min(300, int(req.get("timeout_sec") or 60)))
    allow_remember = bool(req.get("allow_remember", True))
    demo_capture_path = str(req.get("demo_capture_path") or "").strip()

    result: dict[str, Any] = {
        "ok": True,
        "cancelled": True,
        "timed_out": False,
        "selected_index": -1,
        "selected_id": "",
        "selected_label": "",
        "remember_choice": False,
    }

    root = tk.Tk()
    root.overrideredirect(True)
    root.attributes("-topmost", True)
    root.attributes("-alpha", 0.0)
    root.configure(bg=pal["border"])

    card_w = 516
    remember_var = tk.BooleanVar(value=False)

    # Outer 1px hairline border container
    outer = tk.Frame(root, bg=pal["border"], padx=1, pady=1)
    outer.pack(fill="both", expand=True)

    card = tk.Frame(outer, bg=pal["bg"])
    card.pack(fill="both", expand=True)

    # Top 4px Gemini Aurora gradient accent bar
    bar = tk.Canvas(card, width=card_w - 2, height=4, highlightthickness=0, bd=0, bg=pal["bg"])
    bar.pack(fill="x")
    _draw_aurora_bar(bar, card_w - 2, 4)

    body = tk.Frame(card, bg=pal["bg"], padx=22, pady=18)
    body.pack(fill="both", expand=True)

    # 1. Header (draggable)
    hdr = tk.Frame(body, bg=pal["bg"])
    hdr.pack(fill="x", pady=(0, 10))

    def _cancel(_e=None):
        result["cancelled"] = True
        root.quit()

    # Pack close button on the right FIRST so long titles/badges can never squeeze ✕ off-screen
    close_btn = tk.Label(hdr, text="✕", font=("Segoe UI", 11), fg=pal["close_fg"], bg=pal["bg"], cursor="hand2", padx=4)
    close_btn.pack(side="right")
    close_btn.bind("<Button-1>", _cancel)

    star_lbl = tk.Label(hdr, text="✦", font=("Segoe UI Symbol", 14, "bold"), fg="#6366F1", bg=pal["bg"])
    star_lbl.pack(side="left", padx=(0, 7))

    title_lbl = tk.Label(hdr, text=title, font=("Microsoft YaHei UI", 12, "bold"), fg=pal["title"], bg=pal["bg"])
    title_lbl.pack(side="left")

    if target_badge:
        # Display-width-aware truncation (CJK=2, ASCII=1, max 22 units) so filenames like prod_secrets.txt stay intact
        tb_disp = target_badge
        w_acc, cut = 0, len(target_badge)
        for idx_c, ch in enumerate(target_badge):
            w_acc += 2 if ord(ch) > 127 else 1
            if w_acc > 22:
                cut = max(1, idx_c - 1)
                tb_disp = target_badge[:cut] + "…"
                break
        b_lbl = tk.Label(
            hdr,
            text=f" {tb_disp} ",
            font=("Microsoft YaHei UI", 8, "bold"),
            fg=pal["badge_fg"],
            bg=pal["badge_bg"],
            padx=6,
            pady=2,
        )
        b_lbl.pack(side="left", padx=(8, 0))

    # Allow dragging card by header
    drag_state = {"x": 0, "y": 0}

    def _drag_start(e):
        drag_state["x"] = e.x_root - root.winfo_x()
        drag_state["y"] = e.y_root - root.winfo_y()

    def _drag_move(e):
        root.geometry(f"+{e.x_root - drag_state['x']}+{e.y_root - drag_state['y']}")

    for w in (hdr, star_lbl, title_lbl):
        w.bind("<ButtonPress-1>", _drag_start)
        w.bind("<B1-Motion>", _drag_move)

    # 2. Concise Problem Explanation
    prob_lbl = tk.Label(
        body,
        text=problem,
        font=("Microsoft YaHei UI", 10),
        fg=pal["problem"],
        bg=pal["bg"],
        justify="left",
        anchor="w",
        wraplength=card_w - 58,
    )
    prob_lbl.pack(fill="x", pady=(0, 8 if evidence_tags else 10))

    # Optional Semantic Evidence Chips with automatic multi-row flow wrap (zero right-edge clipping!)
    if evidence_tags:
        chips_wrap = tk.Frame(body, bg=pal["bg"])
        chips_wrap.pack(fill="x", pady=(0, 10))
        max_row_px = card_w - 50
        cur_row = tk.Frame(chips_wrap, bg=pal["bg"])
        cur_row.pack(fill="x")
        used_px = 0
        for tag in evidence_tags:
            est_w = sum(12.5 if ord(ch) > 127 else 6.8 for ch in tag) + 26
            if used_px > 0 and (used_px + est_w) > max_row_px:
                cur_row = tk.Frame(chips_wrap, bg=pal["bg"])
                cur_row.pack(fill="x", pady=(5, 0))
                used_px = 0
            is_warn = any(w in tag for w in ("敏感", "密钥", "密码", "已保存", "正式", "高价值", "代码"))
            c_bg = ("#FEF3C7" if theme == "light" else "#3B2810") if is_warn else pal["badge_bg"]
            c_fg = ("#B45309" if theme == "light" else "#FCD34D") if is_warn else pal["badge_fg"]
            tk.Label(
                cur_row,
                text=f" {tag} ",
                font=("Microsoft YaHei UI", 8, "bold"),
                fg=c_fg,
                bg=c_bg,
                padx=5,
                pady=2,
            ).pack(side="left", padx=(0, 6))
            used_px += est_w + 6

    # Optional Transparent Payload Preview Box
    if preview:
        prev_trim = preview if len(preview) <= 180 else (preview[:177] + "…")
        pv_outer = tk.Frame(body, bg=pal["preview_border"], padx=1, pady=1)
        pv_outer.pack(fill="x", pady=(0, 12))
        pv_inner = tk.Frame(pv_outer, bg=pal["preview_bg"], padx=12, pady=8)
        pv_inner.pack(fill="both", expand=True)
        pv_lbl = tk.Label(
            pv_inner,
            text=prev_trim,
            font=("Consolas", 9),
            fg=pal["preview_fg"],
            bg=pal["preview_bg"],
            justify="left",
            anchor="w",
            wraplength=card_w - 84,
        )
        pv_lbl.pack(fill="x")

    # 3. Clean Option Cards
    def _pick(idx: int):
        if 0 <= idx < len(options):
            opt = options[idx]
            result["cancelled"] = False
            result["selected_index"] = idx
            result["selected_id"] = str(opt.get("id") or f"opt_{idx + 1}")
            result["selected_label"] = str(opt.get("label") or "")
            result["remember_choice"] = bool(remember_var.get())
            root.quit()

    opts_wrap = tk.Frame(body, bg=pal["bg"])
    opts_wrap.pack(fill="x", pady=(2, 8))

    for i, opt in enumerate(options[:5]):
        lbl_txt = str(opt.get("label") or f"选项 {i + 1}")
        desc_txt = str(opt.get("desc") or "").strip()
        is_rec = bool(opt.get("recommended", i == 0))

        row_border = tk.Frame(opts_wrap, bg=pal["opt_border"], padx=1, pady=1, cursor="hand2")
        row_border.pack(fill="x", pady=4)
        row_bg = tk.Frame(row_border, bg=pal["opt_bg"], padx=12, pady=9, cursor="hand2")
        row_bg.pack(fill="both", expand=True)

        top_line = tk.Frame(row_bg, bg=pal["opt_bg"], cursor="hand2")
        top_line.pack(fill="x")

        rec_lbl = None
        if is_rec:
            rec_lbl = tk.Label(
                top_line,
                text="推荐",
                font=("Microsoft YaHei UI", 8, "bold"),
                fg=pal["rec_fg"],
                bg=pal["rec_bg"],
                padx=6,
                pady=1,
                cursor="hand2",
            )
            rec_lbl.pack(side="right", padx=(6, 0))

        num_lbl = tk.Label(
            top_line,
            text=f" {i + 1} ",
            font=("Segoe UI", 9, "bold"),
            fg=pal["rec_fg"] if is_rec else pal["num_fg"],
            bg=pal["rec_bg"] if is_rec else pal["num_bg"],
            padx=3,
            pady=1,
            cursor="hand2",
        )
        num_lbl.pack(side="left", padx=(0, 9))

        name_lbl = tk.Label(
            top_line,
            text=lbl_txt,
            font=("Microsoft YaHei UI", 10, "bold"),
            fg=pal["opt_title"],
            bg=pal["opt_bg"],
            cursor="hand2",
        )
        name_lbl.pack(side="left")

        desc_lbl = None
        if desc_txt:
            desc_lbl = tk.Label(
                row_bg,
                text=desc_txt,
                font=("Microsoft YaHei UI", 8),
                fg=pal["opt_desc"],
                bg=pal["opt_bg"],
                justify="left",
                anchor="w",
                wraplength=card_w - 116,
                cursor="hand2",
            )
            desc_lbl.pack(fill="x", padx=(30, 0), pady=(3, 0))

        # Bind click & crisp hover feedback across the entire option card
        widgets = [w for w in (row_border, row_bg, top_line, num_lbl, name_lbl, rec_lbl, desc_lbl) if w is not None]
        bg_widgets = [w for w in (row_bg, top_line, name_lbl, desc_lbl) if w is not None]

        def _make_handlers(idx=i, rb=row_border, bws=bg_widgets):
            def on_enter(_e):
                rb.configure(bg=pal["opt_hover_border"])
                for bw in bws:
                    bw.configure(bg=pal["opt_hover"])

            def on_leave(_e):
                rb.configure(bg=pal["opt_border"])
                for bw in bws:
                    bw.configure(bg=pal["opt_bg"])

            def on_click(_e):
                _pick(idx)

            return on_enter, on_leave, on_click

        eh, lh, ch = _make_handlers()
        for w in widgets:
            w.bind("<Enter>", eh)
            w.bind("<Leave>", lh)
            w.bind("<Button-1>", ch)

    # 4. Subtle Footer
    ftr = tk.Frame(body, bg=pal["bg"])
    ftr.pack(fill="x", pady=(6, 0))

    if allow_remember:
        chk = tk.Checkbutton(
            ftr,
            text="本次会话同类情况记住我的选择",
            variable=remember_var,
            font=("Microsoft YaHei UI", 8),
            fg=pal["footer"],
            bg=pal["bg"],
            activebackground=pal["bg"],
            activeforeground=pal["title"],
            selectcolor=pal["opt_bg"],
            bd=0,
            highlightthickness=0,
            cursor="hand2",
        )
        chk.pack(side="left")

    hint_lbl = tk.Label(
        ftr,
        text=f"按 1-{min(5, len(options))} 快选 · Enter 选推荐 · ESC 取消",
        font=("Microsoft YaHei UI", 8),
        fg=pal["footer"],
        bg=pal["bg"],
    )
    hint_lbl.pack(side="right")

    # Keyboard shortcuts
    def _on_key(e):
        if e.keysym == "Escape":
            _cancel()
        elif e.keysym == "Return":
            rec_i = next((k for k, o in enumerate(options) if o.get("recommended")), 0)
            _pick(rec_i)
        elif e.char in ("1", "2", "3", "4", "5"):
            idx = int(e.char) - 1
            if idx < len(options):
                _pick(idx)

    root.bind("<Key>", _on_key)

    # Center card cleanly on primary screen
    root.update_idletasks()
    req_h = root.winfo_reqheight()
    sw = root.winfo_screenwidth()
    sh = root.winfo_screenheight()
    px = max(20, (sw - card_w) // 2)
    py = max(40, int((sh - req_h) * 0.38))
    root.geometry(f"{card_w}x{req_h}+{px}+{py}")

    # Apply true Win11 DWM rounded corners
    try:
        hwnd = ctypes.windll.user32.GetParent(root.winfo_id()) or root.winfo_id()
        _apply_win11_round_corners(int(hwnd), dark=(theme == "dark"))
    except Exception:
        pass

    # Smooth 90ms alpha fade-in to crisp 1.0 solid card (zero background text bleed-through)
    def _fade_in(step: int = 1):
        a = min(1.0, step * 0.20)
        root.attributes("-alpha", a)
        if a < 1.0:
            root.after(14, lambda: _fade_in(step + 1))

    root.after(10, _fade_in)
    root.focus_force()

    # Optional visual QA self-capture mode (for automated preview without waiting for click)
    if demo_capture_path:
        def _auto_cap():
            try:
                import mss
                from PIL import Image
                rx, ry, rw, rh = root.winfo_x(), root.winfo_y(), root.winfo_width(), root.winfo_height()
                with mss.MSS() as sct:
                    pad = 24
                    reg = {"left": max(0, rx - pad), "top": max(0, ry - pad), "width": rw + pad * 2, "height": rh + pad * 2}
                    raw = sct.grab(reg)
                    Image.frombytes("RGB", raw.size, raw.rgb).save(demo_capture_path)
            except Exception:
                pass
            result["cancelled"] = False
            result["selected_index"] = 0
            result["selected_id"] = str(options[0].get("id") or "opt_1") if options else "demo"
            result["selected_label"] = str(options[0].get("label") or "") if options else ""
            result["demo_captured"] = demo_capture_path
            root.quit()

        root.after(320, _auto_cap)
    else:
        # Countdown timer for safety timeout
        t_start = time.time()

        def _tick():
            rem = int(timeout_sec - (time.time() - t_start))
            if rem <= 0:
                result["timed_out"] = True
                result["cancelled"] = True
                root.quit()
                return
            if rem <= 15:
                hint_lbl.configure(text=f"{rem}s 后自动取消 · 按 1-{min(5, len(options))} 快选 · ESC 取消")
            root.after(1000, _tick)

        root.after(1000, _tick)

    root.mainloop()
    try:
        root.destroy()
    except Exception:
        pass

    with open(resp_path, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)


def ask_user_decision(
    title: str,
    problem: str,
    options: list[dict[str, Any]],
    context_preview: str = "",
    target_badge: str = "",
    evidence_tags: Optional[list[str]] = None,
    theme: str = "system",
    timeout_sec: int = 60,
    allow_remember: bool = True,
    demo_capture_path: str = "",
) -> dict[str, Any]:
    """Spawn the minimalist Gemini Liquid-Glass decision popup in an isolated subprocess and return user's choice."""
    if not options:
        options = [
            {"id": "continue", "label": "继续执行", "desc": "按当前默认方案继续操作", "recommended": True},
            {"id": "cancel", "label": "暂不执行", "desc": "中止当前动作并交由你处理"},
        ]
    fd1, req_p = tempfile.mkstemp(prefix="agy_dlg_req_", suffix=".json")
    os.close(fd1)
    fd2, resp_p = tempfile.mkstemp(prefix="agy_dlg_resp_", suffix=".json")
    os.close(fd2)
    # Signal overlay.py that a HITL decision dialog owns ESC so pressing ESC to cancel the popup
    # never triggers overlay.py's global emergency abort!
    shot_dir = os.path.join(tempfile.gettempdir(), "agy_desktop_shots")
    os.makedirs(shot_dir, exist_ok=True)
    dlg_lock = os.path.join(shot_dir, "dialog_active.lock")
    try:
        with open(dlg_lock, "w", encoding="utf-8") as lf:
            lf.write(str(os.getpid()))
    except Exception:
        pass
    try:
        payload = {
            "title": title,
            "problem": problem,
            "options": options,
            "context_preview": context_preview,
            "target_badge": target_badge,
            "evidence_tags": evidence_tags or [],
            "theme": theme,
            "timeout_sec": int(timeout_sec),
            "allow_remember": bool(allow_remember),
            "demo_capture_path": demo_capture_path,
        }
        with open(req_p, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False)

        creation = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        proc = subprocess.run(
            [sys.executable, os.path.abspath(__file__), "--dialog", req_p, resp_p],
            timeout=max(10, int(timeout_sec) + 12),
            creationflags=creation,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            close_fds=True,
        )
        if os.path.isfile(resp_p) and os.path.getsize(resp_p) > 0:
            with open(resp_p, "r", encoding="utf-8") as f:
                return json.load(f)
        return {"ok": False, "cancelled": True, "error": f"Dialog exited without response (rc={proc.returncode}): {proc.stderr[:200]}"}
    except subprocess.TimeoutExpired:
        return {"ok": True, "cancelled": True, "timed_out": True}
    except Exception as e:
        return {"ok": False, "cancelled": True, "error": str(e)}
    finally:
        # Hold dialog_active.lock briefly (0.20s) so an ESC keypress releasing after dialog close
        # cannot race with overlay.py's GetAsyncKeyState(VK_ESCAPE) poll.
        time.sleep(0.20)
        for p in (dlg_lock, req_p, resp_p):
            try:
                if os.path.exists(p):
                    os.remove(p)
            except Exception:
                pass


if __name__ == "__main__":
    if len(sys.argv) >= 4 and sys.argv[1] == "--dialog":
        _run_dialog_process(sys.argv[2], sys.argv[3])
