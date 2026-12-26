#!/usr/bin/env python3
"""Lightweight Pure-Win32 System Tray Icon for Gemini Desktop Control (v8.5).

Zero external tray library (`pystray` not required!): uses native Win32 `Shell_NotifyIcon`
+ procedural Gemini 4-point Aurora Star multi-size `.ico` generated via PIL:
  - Right-click native Windows menu:
      * Live status header
      * Toggle Corner Glass-Box PiP Monitor
      * Pause / Resume Co-Pilot Handoff ('一碰即停')
      * Open Latest HTML Time-Travel Replay Report
      * Emergency Stop (writes `overlay_abort.json`, identical to ESC)
      * Exit Tray
  - Runs either embedded in `server.py --tray` (bound to `CTX`) or standalone (`python tray_icon.py`).
  - Guaranteed `NIM_DELETE` cleanup on shutdown (zero ghost tray icons).
"""
from __future__ import annotations

import atexit
import json
import os
import tempfile
import threading
import time
from typing import Any, Optional

from PIL import Image, ImageDraw
import win32api
import win32con
import win32gui

WM_TRAYICON = win32con.WM_USER + 20
ID_STATUS = 1001
ID_TOGGLE_PIP = 1002
ID_TOGGLE_PAUSE = 1003
ID_OPEN_REPLAY = 1004
ID_EMERGENCY_STOP = 1005
ID_EXIT = 1006


def generate_gemini_tray_ico(ico_path: str) -> str:
    """Procedurally generate a crisp multi-size (16x16 & 32x32) Gemini Aurora 4-Point Star .ico."""
    os.makedirs(os.path.dirname(os.path.abspath(ico_path)), exist_ok=True)
    sz = 64
    im = Image.new("RGBA", (sz, sz), (0, 0, 0, 0))
    draw = ImageDraw.Draw(im)

    # Dark frosted circular badge with Gemini Blue-Cyan-Violet gradient ring
    draw.ellipse([2, 2, sz - 3, sz - 3], fill=(15, 23, 42, 248), outline=(56, 189, 248, 255), width=4)
    draw.ellipse([7, 7, sz - 8, sz - 8], outline=(155, 114, 203, 210), width=2)

    # Crisp 4-point Gemini star in center
    cx, cy = sz / 2.0, sz / 2.0
    r_out, r_in = 20.0, 6.2
    pts = [
        (cx, cy - r_out),
        (cx + r_in, cy - r_in),
        (cx + r_out, cy),
        (cx + r_in, cy + r_in),
        (cx, cy + r_out),
        (cx - r_in, cy + r_in),
        (cx - r_out, cy),
        (cx - r_in, cy - r_in),
    ]
    draw.polygon(pts, fill=(125, 211, 252, 255))
    inner = [
        (cx, cy - 11.5),
        (cx + 3.4, cy - 3.4),
        (cx + 11.5, cy),
        (cx + 3.4, cy + 3.4),
        (cx, cy + 11.5),
        (cx - 3.4, cy + 3.4),
        (cx - 11.5, cy),
        (cx - 3.4, cy - 3.4),
    ]
    draw.polygon(inner, fill=(255, 255, 255, 255))

    im.save(ico_path, format="ICO", sizes=[(16, 16), (32, 32), (48, 48)])
    return os.path.abspath(ico_path)


class DesktopControlTray:
    """Zero-dependency native Windows Notification Area controller thread."""

    def __init__(
        self,
        ctx: Any = None,
        shot_dir: str = "",
        replay_html_path: str = "",
        http_endpoint: str = "",
    ) -> None:
        self.ctx = ctx
        self.shot_dir = shot_dir or (ctx.shot_dir if ctx is not None else os.path.join(tempfile.gettempdir(), "agy_desktop_shots"))
        self.abort_file = os.path.join(self.shot_dir, "overlay_abort.json")
        self.ico_path = os.path.join(self.shot_dir, f"gemini_tray_{os.getpid()}_{id(self) & 0xFFFF:04x}.ico")
        base_dir = ctx.base_dir if ctx is not None else os.path.dirname(os.path.abspath(__file__))
        self._explicit_replay_path = replay_html_path or ""
        self._local_replay_path = os.path.join(base_dir, "benchmarks", "reports", "latest_replay.html")
        self._user_replay_path = os.path.join(os.path.expanduser("~"), ".gemini", "desktop_control", "reports", "latest_replay.html")
        self.replay_html_path = self._resolve_replay_html_path()
        self.http_endpoint = http_endpoint

        self._hwnd: int = 0
        self._hicon: int = 0
        self._thread: Optional[threading.Thread] = None
        self._ready = threading.Event()
        self._running = False
        self._class_atom = None
        atexit.register(self.stop)

    def start(self) -> bool:
        if self._running and self._thread and self._thread.is_alive():
            return True
        self._ready.clear()
        self._running = True
        self._thread = threading.Thread(target=self._run_loop, name="GeminiDesktopTray", daemon=True)
        self._thread.start()
        self._ready.wait(timeout=2.5)
        return bool(self._hwnd)

    def stop(self) -> None:
        self._running = False
        h = self._hwnd
        if h and win32gui.IsWindow(h):
            try:
                win32gui.PostMessage(h, win32con.WM_CLOSE, 0, 0)
            except Exception:
                pass
        t = self._thread
        if t is not None and t.is_alive() and t is not threading.current_thread():
            t.join(timeout=1.2)

    def status(self) -> dict[str, Any]:
        return {
            "running": bool(self._running and self._hwnd),
            "hwnd": int(self._hwnd),
            "ico_path": self.ico_path if os.path.exists(self.ico_path) else "",
            "http_endpoint": self.http_endpoint,
        }

    def _tooltip_text(self) -> str:
        if self.ctx is not None:
            ho = self.ctx.handoff.status()
            pip_en = bool((self.ctx.overlay.state.get("pip") or {}).get("enabled"))
            st = "接管暂停" if ho.get("manual_paused") or ho.get("state") == "human_paused" else "待命/运行中"
            pip_s = "PiP开" if pip_en else "PiP关"
            ep = f" | {self.http_endpoint}" if self.http_endpoint else ""
            return f"Gemini Desktop Control v8.5 ({st} · {pip_s}){ep}"[:126]
        return "Gemini Desktop Control v8.5 (独立托盘模式)"

    def _update_tooltip(self) -> None:
        if not self._hwnd or not self._hicon:
            return
        try:
            nid = (self._hwnd, 0, win32gui.NIF_TIP, WM_TRAYICON, self._hicon, self._tooltip_text())
            win32gui.Shell_NotifyIcon(win32gui.NIM_MODIFY, nid)
        except Exception:
            pass

    def _resolve_replay_html_path(self) -> str:
        if self._explicit_replay_path:
            return self._explicit_replay_path
        cands = [p for p in (self._local_replay_path, self._user_replay_path) if os.path.isfile(p)]
        if cands:
            cands.sort(key=lambda p: os.path.getmtime(p), reverse=True)
            return cands[0]
        return self._local_replay_path

    def _show_menu(self) -> None:
        menu = win32gui.CreatePopupMenu()
        has_ctx = self.ctx is not None
        pip_on = bool(has_ctx and (self.ctx.overlay.state.get("pip") or {}).get("enabled"))
        paused = bool(has_ctx and self.ctx.handoff.manual_paused)
        self.replay_html_path = self._resolve_replay_html_path()
        has_replay = os.path.isfile(self.replay_html_path)

        hdr = f"Gemini Desktop Control v8.5 ({'已暂停' if paused else ('运行中' if has_ctx else '独立托盘')})"
        win32gui.AppendMenu(menu, win32con.MF_STRING | win32con.MF_GRAYED, ID_STATUS, hdr)
        win32gui.AppendMenu(menu, win32con.MF_SEPARATOR, 0, "")
        win32gui.AppendMenu(
            menu,
            win32con.MF_STRING | (win32con.MF_CHECKED if pip_on else 0) | (0 if has_ctx else win32con.MF_GRAYED),
            ID_TOGGLE_PIP,
            ("关闭 玻璃盒 PiP 监控窗" if pip_on else "开启 玻璃盒 PiP 监控窗") if has_ctx else "玻璃盒 PiP（需随 --tray 同进程启用）",
        )
        win32gui.AppendMenu(
            menu,
            win32con.MF_STRING | (win32con.MF_CHECKED if paused else 0) | (0 if has_ctx else win32con.MF_GRAYED),
            ID_TOGGLE_PAUSE,
            ("恢复 AI 接力执行" if paused else "手动暂停 AI 接力") if has_ctx else "手动暂停接力（需随 --tray 同进程启用）",
        )
        win32gui.AppendMenu(
            menu,
            win32con.MF_STRING | (0 if has_replay else win32con.MF_GRAYED),
            ID_OPEN_REPLAY,
            "打开最近时间旅行回放页 (HTML)" if has_replay else "时间旅行回放页（尚未运行跑分）",
        )
        win32gui.AppendMenu(menu, win32con.MF_SEPARATOR, 0, "")
        win32gui.AppendMenu(menu, win32con.MF_STRING, ID_EMERGENCY_STOP, "紧急停止当前任务 (ESC)")
        win32gui.AppendMenu(menu, win32con.MF_STRING, ID_EXIT, "退出托盘图标")

        pos = win32gui.GetCursorPos()
        try:
            win32gui.SetForegroundWindow(self._hwnd)
        except Exception:
            pass
        win32gui.TrackPopupMenu(
            menu,
            win32con.TPM_LEFTALIGN | win32con.TPM_BOTTOMALIGN,
            pos[0],
            pos[1],
            0,
            self._hwnd,
            None,
        )
        win32gui.PostMessage(self._hwnd, win32con.WM_NULL, 0, 0)
        win32gui.DestroyMenu(menu)

    def _handle_command(self, cmd_id: int) -> None:
        if cmd_id == ID_TOGGLE_PIP and self.ctx is not None:
            cur_on = bool((self.ctx.overlay.state.get("pip") or {}).get("enabled"))
            if cur_on:
                self.ctx.overlay.set_pip(enabled=False)
            else:
                self.ctx.ensure_overlay("玻璃盒监控已从托盘开启")
                self.ctx.overlay.set_pip(enabled=True, always_show=True)
            self._update_tooltip()
        elif cmd_id == ID_TOGGLE_PAUSE and self.ctx is not None:
            want_pause = not self.ctx.handoff.manual_paused
            self.ctx.handoff.set_manual_pause(want_pause)
            self.ctx.overlay.state["handoff"] = {"mode": "manual_paused" if want_pause else "running", "countdown": -1.0}
            self.ctx.overlay.state["status"] = "|| 托盘已暂停 · 点击恢复续跑" if want_pause else "▶ 托盘已恢复执行"
            self.ctx.overlay.write_state()
            self._update_tooltip()
        elif cmd_id == ID_OPEN_REPLAY:
            self.replay_html_path = self._resolve_replay_html_path()
            if os.path.isfile(self.replay_html_path):
                try:
                    os.startfile(self.replay_html_path)
                except Exception:
                    pass
        elif cmd_id == ID_EMERGENCY_STOP:
            try:
                os.makedirs(os.path.dirname(self.abort_file), exist_ok=True)
                with open(self.abort_file, "w", encoding="utf-8") as f:
                    json.dump({"aborted": True, "ts": time.time(), "reason": "User clicked Tray Emergency Stop"}, f)
            except Exception:
                pass
            if self.ctx is not None:
                try:
                    self.ctx.stop_overlay()
                except Exception:
                    pass
            self._update_tooltip()
        elif cmd_id == ID_EXIT:
            win32gui.PostMessage(self._hwnd, win32con.WM_CLOSE, 0, 0)

    def _wnd_proc(self, hwnd: int, msg: int, wparam: int, lparam: int) -> int:
        if msg == WM_TRAYICON:
            if lparam in (win32con.WM_RBUTTONUP, win32con.WM_CONTEXTMENU):
                self._show_menu()
            elif lparam == win32con.WM_LBUTTONDBLCLK:
                self._handle_command(ID_OPEN_REPLAY)
            return 0
        if msg == win32con.WM_COMMAND:
            cmd_id = win32api.LOWORD(wparam)
            self._handle_command(cmd_id)
            return 0
        if msg == win32con.WM_CLOSE:
            win32gui.DestroyWindow(hwnd)
            return 0
        if msg == win32con.WM_DESTROY:
            try:
                win32gui.Shell_NotifyIcon(win32gui.NIM_DELETE, (hwnd, 0))
            except Exception:
                pass
            win32gui.PostQuitMessage(0)
            return 0
        return win32gui.DefWindowProc(hwnd, msg, wparam, lparam)

    def _run_loop(self) -> None:
        try:
            generate_gemini_tray_ico(self.ico_path)
            hinst = win32api.GetModuleHandle(None)
            cls_name = f"GeminiDesktopControlTray_{os.getpid()}_{int(time.time()*1000) % 100000}"
            wc = win32gui.WNDCLASS()
            wc.hInstance = hinst
            wc.lpszClassName = cls_name
            wc.lpfnWndProc = self._wnd_proc
            self._class_atom = win32gui.RegisterClass(wc)

            hwnd = win32gui.CreateWindow(
                self._class_atom, cls_name, 0, 0, 0, 0, 0, 0, 0, hinst, None
            )
            self._hwnd = int(hwnd)
            self._hicon = win32gui.LoadImage(
                hinst, self.ico_path, win32con.IMAGE_ICON, 0, 0, win32con.LR_LOADFROMFILE | win32con.LR_DEFAULTSIZE
            )
            nid = (
                self._hwnd,
                0,
                win32gui.NIF_ICON | win32gui.NIF_MESSAGE | win32gui.NIF_TIP,
                WM_TRAYICON,
                self._hicon,
                self._tooltip_text(),
            )
            win32gui.Shell_NotifyIcon(win32gui.NIM_ADD, nid)
            self._ready.set()
            win32gui.PumpMessages()
        except Exception:
            self._ready.set()
        finally:
            try:
                if self._hwnd:
                    win32gui.Shell_NotifyIcon(win32gui.NIM_DELETE, (self._hwnd, 0))
            except Exception:
                pass
            if self._hicon:
                try:
                    win32gui.DestroyIcon(self._hicon)
                except Exception:
                    pass
            try:
                if os.path.exists(self.ico_path):
                    os.remove(self.ico_path)
            except Exception:
                pass
            self._hwnd = 0
            self._hicon = 0
            self._running = False


if __name__ == "__main__":
    tray = DesktopControlTray()
    ok = tray.start()
    print(json.dumps({"ok": ok, "tray": tray.status()}, ensure_ascii=False))
    if ok:
        try:
            while tray.status()["running"]:
                time.sleep(0.5)
        except KeyboardInterrupt:
            tray.stop()
