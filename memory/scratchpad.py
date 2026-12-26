#!/usr/bin/env python3
"""Cross-Window Task Scratchpad (desktop-control v8.0 Muscle Memory).

Persistent, privacy-sanitized cross-window mission control board (`~/.gemini/desktop_control/scratchpad.json`):
  - Tracks multi-step workflows spanning multiple desktop windows & CDP browser tabs
  - Stores named window handles/aliases (`excel`, `browser`, `notepad`, `qq`) so cross-window switches never drift
  - Carries extracted key-value data between windows (every string passes through `privacy_guard.redact_text`)
  - Computes real-time progress & active step badges synced directly to the Glass-Box PiP & Dynamic Island pill
"""
from __future__ import annotations

import json
import os
import threading
import time
import uuid
from typing import Any, Optional

from kernel import privacy_guard

STORE_DIR = os.path.join(os.path.expanduser("~"), ".gemini", "desktop_control")
SCRATCHPAD_FILE = os.path.join(STORE_DIR, "scratchpad.json")


def _sanitize_any(obj: Any) -> Any:
    if isinstance(obj, str):
        safe, _ = privacy_guard.redact_text(obj, max_len=4000)
        return safe
    if isinstance(obj, list):
        return [_sanitize_any(x) for x in obj[:80]]
    if isinstance(obj, dict):
        return {str(k)[:64]: _sanitize_any(v) for k, v in list(obj.items())[:80]}
    return obj


class TaskScratchpad:
    """Thread-safe persistent cross-window task state board."""

    def __init__(self, path: str = SCRATCHPAD_FILE):
        self.path = path
        self._lock = threading.Lock()
        self._data: dict[str, Any] = self._load()

    def _empty(self) -> dict[str, Any]:
        return {
            "task_id": "",
            "goal": "",
            "status": "idle",
            "created_at": 0.0,
            "updated_at": 0.0,
            "steps": [],
            "windows": {},
            "kv_data": {},
            "notes": [],
            "handoff_log": [],
        }

    def _load(self) -> dict[str, Any]:
        try:
            if os.path.exists(self.path):
                with open(self.path, "r", encoding="utf-8-sig") as f:
                    raw = json.load(f)
                if isinstance(raw, dict):
                    base = self._empty()
                    base.update(raw)
                    return base
        except Exception:
            pass
        return self._empty()

    def _save_locked(self) -> None:
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            self._data["updated_at"] = round(time.time(), 2)
            tmp = f"{self.path}.{os.getpid()}.{threading.get_ident()}.tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self._data, f, ensure_ascii=False, indent=2)
            os.replace(tmp, self.path)
        except Exception:
            pass

    def _progress_summary_locked(self) -> dict[str, Any]:
        steps = self._data.get("steps") or []
        total = len(steps)
        done = sum(1 for s in steps if s.get("status") in ("done", "skipped"))
        active = next((s for s in steps if s.get("status") == "in_progress"), None)
        if active is None:
            active = next((s for s in steps if s.get("status") == "pending"), None)
        prog = round(done / float(total), 3) if total > 0 else -1.0
        if active:
            idx = active.get("index", 1)
            badge = f"步骤 {idx}/{total} · {str(active.get('title') or '')[:22]}"
        elif total > 0 and done == total:
            badge = f"已完成全部 {total} 步 · {str(self._data.get('goal') or '')[:16]}"
        else:
            badge = str(self._data.get("goal") or "")[:28]
        return {"done": done, "total": total, "progress": prog, "step_badge": badge}

    def init_task(self, goal: str, steps: Optional[list[str]] = None, task_id: str = "") -> dict[str, Any]:
        safe_goal, _ = privacy_guard.redact_text(goal, max_len=240)
        now = round(time.time(), 2)
        step_objs = []
        for i, st in enumerate(steps or [], 1):
            st_clean, _ = privacy_guard.redact_text(str(st), max_len=140)
            step_objs.append({
                "index": i,
                "title": st_clean,
                "status": "in_progress" if i == 1 else "pending",
                "window_alias": "",
                "note": "",
                "started_at": now if i == 1 else 0.0,
                "finished_at": 0.0,
            })
        with self._lock:
            self._data = self._empty()
            self._data["task_id"] = (task_id or f"task_{uuid.uuid4().hex[:8]}").strip()
            self._data["goal"] = safe_goal
            self._data["status"] = "running"
            self._data["created_at"] = now
            self._data["steps"] = step_objs
            self._save_locked()
            summary = self._progress_summary_locked()
            return {"ok": True, "summary": summary, "scratchpad": dict(self._data)}

    def update_step(
        self,
        step_index: int,
        status: str = "done",
        note: str = "",
        window_alias: str = "",
        auto_advance: bool = True,
    ) -> dict[str, Any]:
        valid = {"pending", "in_progress", "done", "skipped", "failed"}
        st_norm = (status or "done").strip().lower()
        if st_norm not in valid:
            return {"ok": False, "error": f"Invalid step status '{status}'. Expected one of {sorted(valid)}."}
        safe_note, _ = privacy_guard.redact_text(note, max_len=240)
        now = round(time.time(), 2)

        with self._lock:
            steps = self._data.get("steps") or []
            target = next((s for s in steps if int(s.get("index", 0)) == int(step_index)), None)
            if target is None:
                return {"ok": False, "error": f"Step index {step_index} not found (total={len(steps)})."}
            target["status"] = st_norm
            if safe_note:
                target["note"] = safe_note
            if window_alias:
                target["window_alias"] = str(window_alias)[:32]
            if st_norm == "in_progress" and not target.get("started_at"):
                target["started_at"] = now
            if st_norm in ("done", "skipped", "failed"):
                target["finished_at"] = now
                if auto_advance and st_norm in ("done", "skipped"):
                    nxt = next((s for s in steps if s.get("status") == "pending"), None)
                    if nxt is not None:
                        nxt["status"] = "in_progress"
                        nxt["started_at"] = now

            if steps and all(s.get("status") in ("done", "skipped") for s in steps):
                self._data["status"] = "completed"
            elif any(s.get("status") == "failed" for s in steps):
                self._data["status"] = "failed"
            else:
                self._data["status"] = "running"

            self._save_locked()
            summary = self._progress_summary_locked()
            return {"ok": True, "summary": summary, "step": dict(target), "task_status": self._data["status"]}

    def bind_window(
        self,
        alias: str,
        hwnd: int = 0,
        title: str = "",
        process_name: str = "",
        cdp_target_id: str = "",
        role: str = "",
    ) -> dict[str, Any]:
        key = (alias or "").strip()
        if not key:
            return {"ok": False, "error": "Window alias cannot be empty."}
        safe_title, _ = privacy_guard.redact_text(title, max_len=140)
        with self._lock:
            rec = {
                "alias": key,
                "hwnd": int(hwnd or 0),
                "title": safe_title,
                "process_name": str(process_name or "")[:48],
                "cdp_target_id": str(cdp_target_id or "")[:64],
                "role": str(role or "")[:48],
                "bound_at": round(time.time(), 2),
            }
            self._data.setdefault("windows", {})[key] = rec
            self._save_locked()
            return {"ok": True, "window": rec, "total_windows": len(self._data["windows"])}

    def set_kv(self, key: str, value: Any) -> dict[str, Any]:
        k = (key or "").strip()[:64]
        if not k:
            return {"ok": False, "error": "KV key cannot be empty."}
        safe_val = _sanitize_any(value)
        with self._lock:
            self._data.setdefault("kv_data", {})[k] = safe_val
            self._save_locked()
            return {"ok": True, "key": k, "value": safe_val}

    def get_kv(self, key: str = "") -> dict[str, Any]:
        with self._lock:
            kv = dict(self._data.get("kv_data") or {})
        if key:
            return {"ok": key in kv, "key": key, "value": kv.get(key)}
        return {"ok": True, "count": len(kv), "kv_data": kv}

    def add_note(self, text: str) -> dict[str, Any]:
        safe_txt, _ = privacy_guard.redact_text(text, max_len=300)
        with self._lock:
            notes = self._data.setdefault("notes", [])
            notes.append({"ts": round(time.time(), 2), "text": safe_txt})
            if len(notes) > 40:
                self._data["notes"] = notes[-40:]
            self._save_locked()
            return {"ok": True, "note_count": len(self._data["notes"])}

    def record_handoff(self, rec: dict[str, Any]) -> None:
        with self._lock:
            log = self._data.setdefault("handoff_log", [])
            log.append(dict(rec))
            if len(log) > 30:
                self._data["handoff_log"] = log[-30:]
            self._save_locked()

    def read(self) -> dict[str, Any]:
        with self._lock:
            return {"ok": True, "summary": self._progress_summary_locked(), "scratchpad": dict(self._data)}

    def clear(self) -> dict[str, Any]:
        with self._lock:
            self._data = self._empty()
            self._save_locked()
            return {"ok": True, "cleared": True}


SCRATCHPAD = TaskScratchpad()
