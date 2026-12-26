#!/usr/bin/env python3
"""v6.0 Singularity Tier-0 App-Native Protocol Bridge (native_bridge.py).

Breaks out of the "everything must be a GUI click" cognitive cocoon!
When a target desktop app exposes a deterministic OS-native COM / Shell / Win32 API,
Tier-0 executes instantaneously with 0px cursor movement, 0 focus steal, 0 vision tokens,
and 100% deterministic accuracy:
  1. Live Active Office / WPS COM Bridge:
     - Excel / WPS Spreadsheets (Excel.Application / KET.Application): read/write ranges, list sheets, active cell
     - Word / WPS Writer (Word.Application / KWPS.Application): read active doc, append/replace text
     - PowerPoint / WPS Presentation (PowerPoint.Application / KWPP.Application): read slide structure, add/edit slide text
  2. Live Windows Explorer Bridge (Shell.Application):
     - Enumerate all open Explorer windows, their exact filesystem paths, and currently selected files/folders!
  3. Modal Popup / Blocker Radar (Win32 GetLastActivePopup + IsWindowEnabled):
     - Instantly detects when a target window is frozen/blocked by an unexpected modal dialog
       (Save prompt, Error box, Confirmation popup) so the agent never blindly clicks a dead parent window!
  4. Deep Window Process Telemetry:
     - Query process name, PID, memory, window elevation/enabled state, and owned popup tree.
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes
import os
import urllib.parse
from typing import Any, Optional

import win32gui
import win32process

user32 = ctypes.WinDLL("user32", use_last_error=True)
user32.GetLastActivePopup.argtypes = [wintypes.HWND]
user32.GetLastActivePopup.restype = wintypes.HWND
user32.IsWindowEnabled.argtypes = [wintypes.HWND]
user32.IsWindowEnabled.restype = wintypes.BOOL
GW_OWNER = 4
user32.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
user32.GetWindow.restype = wintypes.HWND


# ─── 1. Modal Popup / Blocker Radar ───────────────────────────────────────────
def detect_modal_blocker(hwnd: int) -> dict[str, Any]:
    """Check if `hwnd` is currently blocked by an active modal dialog or owned popup window."""
    if not hwnd or not win32gui.IsWindow(hwnd):
        return {"blocked": False, "error": "invalid_hwnd"}

    enabled = bool(user32.IsWindowEnabled(wintypes.HWND(hwnd)))
    last_popup = int(user32.GetLastActivePopup(wintypes.HWND(hwnd)) or 0)

    # Also scan all visible top-level windows whose GW_OWNER == hwnd
    owned_popups: list[dict[str, Any]] = []
    def _enum_cb(h, _):
        if h == hwnd or not win32gui.IsWindowVisible(h):
            return
        try:
            owner = int(user32.GetWindow(wintypes.HWND(h), GW_OWNER) or 0)
            if owner == hwnd:
                l, t, r, b = win32gui.GetWindowRect(h)
                owned_popups.append({
                    "hwnd": int(h),
                    "title": win32gui.GetWindowText(h) or "",
                    "class": win32gui.GetClassName(h) or "",
                    "rect": [int(l), int(t), int(r), int(b)],
                })
        except Exception:
            pass
    try:
        win32gui.EnumWindows(_enum_cb, None)
    except Exception:
        pass

    has_popup = bool(last_popup and last_popup != hwnd and win32gui.IsWindowVisible(last_popup))
    blocked = (not enabled) or has_popup

    popup_info = None
    if has_popup:
        try:
            l, t, r, b = win32gui.GetWindowRect(last_popup)
            popup_info = {
                "hwnd": last_popup,
                "title": win32gui.GetWindowText(last_popup) or "",
                "class": win32gui.GetClassName(last_popup) or "",
                "rect": [int(l), int(t), int(r), int(b)],
            }
        except Exception:
            popup_info = {"hwnd": last_popup}

    return {
        "blocked": blocked,
        "parent_enabled": enabled,
        "active_popup": popup_info,
        "owned_popups": owned_popups,
    }


def get_window_process_info(hwnd: int) -> dict[str, Any]:
    """Return process metadata (PID, executable name, modal blocker status) for a window."""
    if not hwnd or not win32gui.IsWindow(hwnd):
        return {"ok": False, "error": "invalid_hwnd"}
    tid, pid = win32process.GetWindowThreadProcessId(hwnd)
    exe_name = ""
    try:
        import psutil
        p = psutil.Process(pid)
        exe_name = p.name()
    except Exception:
        try:
            hproc = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)
            if hproc:
                buf = ctypes.create_unicode_buffer(512)
                sz = wintypes.DWORD(512)
                if ctypes.windll.kernel32.QueryFullProcessImageNameW(hproc, 0, buf, ctypes.byref(sz)):
                    exe_name = os.path.basename(buf.value)
                ctypes.windll.kernel32.CloseHandle(hproc)
        except Exception:
            pass
    return {
        "ok": True,
        "hwnd": int(hwnd),
        "title": win32gui.GetWindowText(hwnd) or "",
        "class": win32gui.GetClassName(hwnd) or "",
        "pid": int(pid),
        "process": exe_name,
        "modal": detect_modal_blocker(hwnd),
    }


# ─── 2. Live Windows Explorer Bridge (Shell.Application) ──────────────────────
def explorer_get_state() -> dict[str, Any]:
    """Read all currently open Windows Explorer tabs/windows, their exact folder paths, and selected files (0 GUI clicks!)."""
    try:
        import pythoncom
        import win32com.client
        pythoncom.CoInitialize()
        shell = win32com.client.Dispatch("Shell.Application")
        windows = []
        for w in shell.Windows():
            try:
                url = str(w.LocationURL or "")
                folder_path = ""
                if url.lower().startswith("file:///"):
                    folder_path = urllib.parse.unquote(url[8:]).replace("/", "\\")
                selected = []
                try:
                    sel_items = w.Document.SelectedItems()
                    for idx in range(min(sel_items.Count, 50)):
                        selected.append(str(sel_items.Item(idx).Path))
                except Exception:
                    pass
                windows.append({
                    "hwnd": int(getattr(w, "HWND", 0) or 0),
                    "name": str(w.LocationName or ""),
                    "path": folder_path or url,
                    "selected_count": len(selected),
                    "selected_files": selected,
                })
            except Exception:
                continue
        return {"ok": True, "delivery_used": "tier0_com_shell_explorer", "window_count": len(windows), "windows": windows}
    except Exception as e:
        return {"ok": False, "error": str(e)}


# ─── 3. Live Office / WPS COM Bridge (Excel / Word / PowerPoint) ──────────────
def _try_active_com(prog_ids: list[str]) -> tuple[Any, str]:
    import pythoncom
    import win32com.client
    pythoncom.CoInitialize()
    for pid in prog_ids:
        try:
            app = win32com.client.GetActiveObject(pid)
            if app is not None:
                return app, pid
        except Exception:
            continue
    return None, ""


def office_excel_action(
    action: str = "info",
    cell_range: str = "A1:F10",
    values: Optional[list[list[Any]]] = None,
    sheet_name: str = "",
) -> dict[str, Any]:
    """Tier-0 Live Excel / WPS Spreadsheets COM bridge (0px cursor, 0 focus steal, instant deterministic cell I/O).

    Actions:
      - info: list open workbooks, active sheet, used range, active selection
      - read: read 2D values from `cell_range` (e.g. "A1:E20")
      - write: write 2D array `values` into `cell_range` (or starting at top-left cell)
    """
    app, prog = _try_active_com(["Excel.Application", "KET.Application", "ET.Application"])
    if app is None:
        return {"ok": False, "error": "No running Microsoft Excel or WPS Spreadsheets instance detected via COM."}
    try:
        wb = app.ActiveWorkbook
        if wb is None:
            return {"ok": False, "error": f"{prog} is open but has no active workbook."}
        ws = wb.Sheets(sheet_name) if sheet_name else app.ActiveSheet
        act = (action or "info").strip().lower()

        if act == "info":
            sheets = [wb.Sheets(i).Name for i in range(1, wb.Sheets.Count + 1)]
            sel_addr = ""
            try:
                sel_addr = str(app.Selection.Address)
            except Exception:
                pass
            return {
                "ok": True,
                "delivery_used": f"tier0_com_{prog}",
                "workbook": str(wb.Name),
                "active_sheet": str(ws.Name),
                "sheets": sheets,
                "used_range": str(ws.UsedRange.Address),
                "selection": sel_addr,
            }

        if act == "read":
            raw = ws.Range(cell_range).Value
            if raw is None:
                rows = [[]]
            elif isinstance(raw, tuple):
                rows = [list(r) if isinstance(r, tuple) else [r] for r in raw]
            else:
                rows = [[raw]]
            # Convert non-JSON-safe types (like datetime/pywintypes) to strings
            safe_rows = [[(str(c) if not isinstance(c, (int, float, str, bool, type(None))) else c) for c in r] for r in rows]
            return {
                "ok": True,
                "delivery_used": f"tier0_com_{prog}",
                "sheet": str(ws.Name),
                "range": cell_range,
                "rows": len(safe_rows),
                "data": safe_rows[:120],
            }

        if act == "write":
            if not values or not isinstance(values, list):
                return {"ok": False, "error": "values must be a non-empty 2D list (e.g. [['Name','Score'],['Alice',98]])"}
            norm = [r if isinstance(r, list) else [r] for r in values]
            n_rows = len(norm)
            n_cols = max(len(r) for r in norm)
            padded = [r + [""] * (n_cols - len(r)) for r in norm]
            if ":" in cell_range:
                ws.Range(cell_range).Value = padded
                written_range = cell_range
            else:
                tl = ws.Range(cell_range)
                br = ws.Cells(tl.Row + n_rows - 1, tl.Column + n_cols - 1)
                ws.Range(tl, br).Value = padded
                written_range = f"{tl.Address}:{br.Address}"
            return {
                "ok": True,
                "delivery_used": f"tier0_com_{prog}",
                "sheet": str(ws.Name),
                "written_range": written_range,
                "rows": n_rows,
                "cols": n_cols,
            }

        return {"ok": False, "error": f"Unknown excel action: {action}"}
    except Exception as e:
        return {"ok": False, "error": str(e), "prog_id": prog}


def office_word_action(action: str = "read", text: str = "", max_chars: int = 6000) -> dict[str, Any]:
    """Tier-0 Live Word / WPS Writer COM bridge: info | read | append | insert_at_cursor."""
    app, prog = _try_active_com(["Word.Application", "KWPS.Application", "WPS.Application"])
    if app is None:
        return {"ok": False, "error": "No running Microsoft Word or WPS Writer instance detected via COM."}
    try:
        doc = app.ActiveDocument
        if doc is None:
            return {"ok": False, "error": f"{prog} has no active document."}
        act = (action or "read").strip().lower()
        if act == "info":
            return {
                "ok": True,
                "delivery_used": f"tier0_com_{prog}",
                "document": str(doc.Name),
                "paragraphs": int(doc.Paragraphs.Count),
                "chars": int(doc.Characters.Count),
            }
        if act == "read":
            full = str(doc.Content.Text or "")
            return {
                "ok": True,
                "delivery_used": f"tier0_com_{prog}",
                "document": str(doc.Name),
                "total_chars": len(full),
                "text": full[:max_chars],
            }
        if act == "append":
            rng = doc.Content
            rng.Collapse(0)  # wdCollapseEnd = 0
            rng.InsertAfter(str(text))
            return {"ok": True, "delivery_used": f"tier0_com_{prog}", "document": str(doc.Name), "appended_chars": len(str(text))}
        if act == "insert_at_cursor":
            app.Selection.TypeText(str(text))
            return {"ok": True, "delivery_used": f"tier0_com_{prog}", "document": str(doc.Name), "inserted_chars": len(str(text))}
        return {"ok": False, "error": f"Unknown word action: {action}"}
    except Exception as e:
        return {"ok": False, "error": str(e), "prog_id": prog}


def office_ppt_action(action: str = "info", slide_index: int = 1, title: str = "", body: str = "") -> dict[str, Any]:
    """Tier-0 Live PowerPoint / WPS Presentation COM bridge: info | read_slide | add_slide."""
    app, prog = _try_active_com(["PowerPoint.Application", "KWPP.Application", "WPP.Application"])
    if app is None:
        return {"ok": False, "error": "No running PowerPoint or WPS Presentation instance detected via COM."}
    try:
        pres = app.ActivePresentation
        if pres is None:
            return {"ok": False, "error": f"{prog} has no active presentation."}
        act = (action or "info").strip().lower()
        if act == "info":
            return {
                "ok": True,
                "delivery_used": f"tier0_com_{prog}",
                "presentation": str(pres.Name),
                "slide_count": int(pres.Slides.Count),
            }
        if act == "read_slide":
            idx = max(1, min(int(slide_index), int(pres.Slides.Count)))
            sl = pres.Slides(idx)
            texts = []
            for sh in sl.Shapes:
                try:
                    if sh.HasTextFrame and sh.TextFrame.HasText:
                        texts.append(str(sh.TextFrame.TextRange.Text).strip())
                except Exception:
                    pass
            return {"ok": True, "delivery_used": f"tier0_com_{prog}", "slide_index": idx, "texts": texts}
        if act == "add_slide":
            idx = int(pres.Slides.Count) + 1
            sl = pres.Slides.Add(idx, 2)  # ppLayoutText = 2
            if title and sl.Shapes.Title:
                sl.Shapes.Title.TextFrame.TextRange.Text = str(title)
            if body and sl.Placeholders.Count >= 2:
                sl.Placeholders(2).TextFrame.TextRange.Text = str(body)
            return {"ok": True, "delivery_used": f"tier0_com_{prog}", "added_slide_index": idx}
        return {"ok": False, "error": f"Unknown ppt action: {action}"}
    except Exception as e:
        return {"ok": False, "error": str(e), "prog_id": prog}
