#!/usr/bin/env python3
"""Skill Trajectory Distillation & 0-Token Deterministic Micro-Script Engine (desktop-control v8.0).

Turns proven multi-step desktop workflows into reusable, parameterized, 0-Token deterministic
micro-scripts ("Muscle Memory"):
  1. Automatic Trajectory Recording (`TRAJECTORY_RECORDER`):
     - Records successful replayable actions (privacy-redacted, skipping noisy read-only probes)
       into a session trajectory ring buffer.
  2. Distillation & Parameterization (`distill_trajectory` / `save_macro`):
     - Deduplicates consecutive redundant steps, strips ephemeral timestamps/handles, and replaces
       chosen literal values with `{{var_name}}` template placeholders.
     - Persists clean JSON recipes under `~/.gemini/desktop_control/macros/<name>.json`.
  3. Zero-Token Deterministic Replay (`run_macro`):
     - Replays ALL N steps locally in a single tool call with ZERO LLM planning tokens between steps!
     - Routes every step through `MicrokernelRegistry.invoke(...)` so capture-layer privacy guard,
       fast-lane 4-tier security redlines, and destructive blast-radius guards are NEVER bypassed!
     - Runs Glass-Box "Touch-to-Pause / Release-to-Resume" Co-Pilot Handoff & ESC abort checks
       between every step while streaming live step progress to the Corner PiP Monitor.
"""
from __future__ import annotations

from collections import deque
import json
import os
import re
import threading
import time
from typing import Any, Optional

from kernel import privacy_guard

MACROS_DIR = os.path.join(os.path.expanduser("~"), ".gemini", "desktop_control", "macros")
_VAR_PATTERN = re.compile(r"\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\}")
_SAFE_NAME_RE = re.compile(r"^[A-Za-z0-9_\-\u4e00-\u9fff]{1,64}$")

# Actionable deterministic tools eligible for automatic trajectory capture & macro distillation
REPLAYABLE_TOOLS = {
    "focus_window",
    "act_element",
    "type_text",
    "delete_text",
    "correct_and_rewrite",
    "wait_for_settled",
    "wait_for_state_change",
    "wait_desktop_event",
    "wait_seconds",
    "cdp_act",
    "cdp_eval",
    "office_excel",
    "office_word",
    "office_ppt",
    "file_fast_op",
    "system_fast_op",
    "ps_fast_run",
    "mouse_click",
    "bg_click",
    "bg_scroll",
    "bg_touch_drag",
    "hotkey",
    "press_key",
    "click_mark",
    "ocr_click",
    "ui_invoke",
    "window_manage",
    "clipboard_set",
    "action_sequence",
}


def _sanitize_args(obj: Any) -> Any:
    if isinstance(obj, str):
        safe, _ = privacy_guard.redact_text(obj, max_len=2000)
        return safe
    if isinstance(obj, list):
        return [_sanitize_args(x) for x in obj[:50]]
    if isinstance(obj, dict):
        return {str(k): _sanitize_args(v) for k, v in obj.items()}
    return obj


def _parameterize_value(obj: Any, params_map: dict[str, str]) -> Any:
    """Replace literal substrings specified in `params_map` ({literal: var_name}) with `{{var_name}}`."""
    if not params_map:
        return obj
    if isinstance(obj, str):
        out = obj
        for lit, var_name in sorted(params_map.items(), key=lambda kv: len(kv[0]), reverse=True):
            if lit and var_name:
                out = out.replace(str(lit), "{{" + str(var_name).strip() + "}}")
        return out
    if isinstance(obj, list):
        return [_parameterize_value(x, params_map) for x in obj]
    if isinstance(obj, dict):
        return {k: _parameterize_value(v, params_map) for k, v in obj.items()}
    return obj


def _render_templates(obj: Any, values: dict[str, Any]) -> tuple[Any, list[str]]:
    """Safely render `{{var}}` placeholders without eval(). Returns (rendered_obj, missing_vars)."""
    missing: list[str] = []

    def _walk(node: Any) -> Any:
        if isinstance(node, str):
            # Exact single-placeholder match preserves non-string types (int/bool/list)
            m_exact = re.fullmatch(r"\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\}", node)
            if m_exact:
                vname = m_exact.group(1)
                if vname in values:
                    return values[vname]
                if vname not in missing:
                    missing.append(vname)
                return node

            def _repl(m: re.Match[str]) -> str:
                vname = m.group(1)
                if vname in values:
                    return str(values[vname])
                if vname not in missing:
                    missing.append(vname)
                return m.group(0)

            return _VAR_PATTERN.sub(_repl, node)
        if isinstance(node, list):
            return [_walk(x) for x in node]
        if isinstance(node, dict):
            return {k: _walk(v) for k, v in node.items()}
        return node

    return _walk(obj), missing


def _extract_template_vars(steps: list[dict[str, Any]]) -> list[str]:
    found: list[str] = []

    def _scan(node: Any) -> None:
        if isinstance(node, str):
            for m in _VAR_PATTERN.finditer(node):
                if m.group(1) not in found:
                    found.append(m.group(1))
        elif isinstance(node, list):
            for x in node:
                _scan(x)
        elif isinstance(node, dict):
            for v in node.values():
                _scan(v)

    _scan(steps)
    return found


class TrajectoryRecorder:
    """Thread-safe session trajectory recorder capturing verified replayable desktop actions."""

    def __init__(self, maxlen: int = 120):
        self._lock = threading.Lock()
        self._tls = threading.local()
        self._events: deque[dict[str, Any]] = deque(maxlen=maxlen)
        self._recording_anchor_seq: int = 0
        self._seq: int = 0
        self._replaying_depth: int = 0  # suppress nested recording while a macro is replaying!

    def enter_call(self) -> int:
        d = int(getattr(self._tls, "depth", 0)) + 1
        self._tls.depth = d
        return d

    def exit_call(self) -> None:
        d = max(0, int(getattr(self._tls, "depth", 0)) - 1)
        self._tls.depth = d

    def is_top_level_call(self) -> bool:
        return int(getattr(self._tls, "depth", 0)) <= 1

    def enter_replay(self) -> None:
        with self._lock:
            self._replaying_depth += 1

    def exit_replay(self) -> None:
        with self._lock:
            self._replaying_depth = max(0, self._replaying_depth - 1)

    def mark_start(self) -> int:
        with self._lock:
            self._recording_anchor_seq = self._seq
            return self._recording_anchor_seq

    def record(self, tool_name: str, args: dict[str, Any], result: Any, elapsed_ms: float) -> None:
        if tool_name not in REPLAYABLE_TOOLS:
            return
        ok = True
        if isinstance(result, dict):
            if result.get("privacy_blocked") or result.get("blocked") or result.get("aborted"):
                return
            ok = bool(result.get("ok", True))
        if not ok:
            return
        with self._lock:
            if self._replaying_depth > 0:
                return
            self._seq += 1
            self._events.append({
                "seq": self._seq,
                "ts": round(time.time(), 2),
                "tool": tool_name,
                "args": _sanitize_args(args),
                "elapsed_ms": round(float(elapsed_ms), 1),
            })

    def recent(self, last_n: int = 0, since_anchor: bool = False) -> list[dict[str, Any]]:
        with self._lock:
            items = list(self._events)
            anchor = self._recording_anchor_seq
        if since_anchor and anchor > 0:
            items = [e for e in items if e["seq"] > anchor]
        if last_n > 0:
            items = items[-int(last_n):]
        return items


class SkillMacroStore:
    """Persistent store & deterministic 0-Token replay engine for distilled micro-scripts."""

    def __init__(self, macros_dir: str = MACROS_DIR):
        self.macros_dir = macros_dir
        self._lock = threading.Lock()

    def _macro_path(self, name: str) -> str:
        clean = (name or "").strip()
        if not _SAFE_NAME_RE.match(clean):
            raise ValueError(f"Invalid macro name '{name}'. Use letters, digits, _, -, or CJK (max 64 chars).")
        return os.path.join(self.macros_dir, f"{clean}.json")

    def save_macro(
        self,
        name: str,
        steps: list[dict[str, Any]],
        description: str = "",
        defaults: Optional[dict[str, Any]] = None,
        tags: Optional[list[str]] = None,
    ) -> dict[str, Any]:
        if not isinstance(steps, list) or not steps:
            return {"ok": False, "error": "Macro `steps` must be a non-empty list of {tool, args} dicts."}
        clean_steps = []
        for idx, s in enumerate(steps, 1):
            if not isinstance(s, dict) or not s.get("tool"):
                return {"ok": False, "error": f"Step #{idx} missing required `tool` field."}
            tname = str(s["tool"]).strip()
            if tname == "skill_macro":
                return {"ok": False, "error": "Recursive skill_macro calls are forbidden for safety."}
            clean_steps.append({
                "tool": tname,
                "args": _sanitize_args(s.get("args") or {}),
                **({"note": str(s["note"])[:100]} if s.get("note") else {}),
            })

        try:
            path = self._macro_path(name)
        except ValueError as e:
            return {"ok": False, "error": str(e)}

        now = round(time.time(), 2)
        template_vars = _extract_template_vars(clean_steps)
        safe_desc, _ = privacy_guard.redact_text(description, max_len=240)
        doc = {
            "schema": "SkillMacro/v8",
            "name": name.strip(),
            "description": safe_desc,
            "tags": [str(t)[:24] for t in (tags or [])[:10]],
            "variables": template_vars,
            "defaults": _sanitize_args(defaults or {}),
            "steps": clean_steps,
            "created_at": now,
            "updated_at": now,
            "stats": {
                "run_count": 0,
                "success_count": 0,
                "avg_elapsed_ms": 0.0,
                "tokens_saved_est": 0,
                "last_run_at": 0.0,
            },
        }
        with self._lock:
            os.makedirs(self.macros_dir, exist_ok=True)
            tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(doc, f, ensure_ascii=False, indent=2)
            os.replace(tmp, path)
        return {
            "ok": True,
            "name": doc["name"],
            "path": path,
            "step_count": len(clean_steps),
            "variables": template_vars,
            "macro": doc,
        }

    def distill_from_trajectory(
        self,
        recorder: TrajectoryRecorder,
        name: str,
        description: str = "",
        last_n: int = 0,
        since_anchor: bool = False,
        params_map: Optional[dict[str, str]] = None,
        tags: Optional[list[str]] = None,
    ) -> dict[str, Any]:
        raw = recorder.recent(last_n=last_n, since_anchor=since_anchor)
        if not raw:
            return {"ok": False, "error": "No replayable trajectory recorded yet in this session."}

        # Deduplicate consecutive identical focus_window/wait calls & parameterize literals
        distilled: list[dict[str, Any]] = []
        pmap = dict(params_map or {})
        defaults = {var_name: lit for lit, var_name in pmap.items() if lit and var_name}

        for ev in raw:
            step = {
                "tool": ev["tool"],
                "args": _parameterize_value(ev.get("args") or {}, pmap),
            }
            if distilled and distilled[-1] == step and step["tool"] in ("focus_window", "wait_seconds"):
                continue
            distilled.append(step)

        out = self.save_macro(
            name=name,
            steps=distilled,
            description=description or f"Distilled {len(distilled)}-step 0-token micro-script",
            defaults=defaults,
            tags=tags or ["distilled"],
        )
        if out.get("ok"):
            # Warn if ephemeral token refs (e1/o1/c1/i1) appear without a preceding observe step
            warnings: list[str] = []
            saw_obs = False
            for idx, st in enumerate(distilled, 1):
                tn = st["tool"]
                if tn in ("observe_window", "cdp_observe", "detect_icons"):
                    saw_obs = True
                ref_v = str((st.get("args") or {}).get("ref") or "")
                if tn in ("act_element", "cdp_act") and re.fullmatch(r"[eoci]\d+", ref_v) and not saw_obs:
                    warnings.append(
                        f"Step #{idx} ({tn}) uses ephemeral ref '{ref_v}' without a prior observe step; "
                        "prefer stable_id/selector/text or prepend observe_window/cdp_observe for cross-session reliability."
                    )
            if warnings:
                out["warnings"] = warnings
        return out

    def load_macro(self, name: str) -> Optional[dict[str, Any]]:
        try:
            path = self._macro_path(name)
        except ValueError:
            return None
        if not os.path.isfile(path):
            return None
        try:
            with open(path, "r", encoding="utf-8-sig") as f:
                return json.load(f)
        except Exception:
            return None

    def list_macros(self) -> list[dict[str, Any]]:
        if not os.path.isdir(self.macros_dir):
            return []
        out = []
        for fn in sorted(os.listdir(self.macros_dir)):
            if not fn.endswith(".json"):
                continue
            p = os.path.join(self.macros_dir, fn)
            try:
                with open(p, "r", encoding="utf-8-sig") as f:
                    d = json.load(f)
                out.append({
                    "name": d.get("name", os.path.splitext(fn)[0]),
                    "description": d.get("description", ""),
                    "step_count": len(d.get("steps") or []),
                    "variables": d.get("variables") or [],
                    "tags": d.get("tags") or [],
                    "stats": d.get("stats") or {},
                })
            except Exception:
                continue
        return out

    def delete_macro(self, name: str) -> dict[str, Any]:
        try:
            path = self._macro_path(name)
        except ValueError as e:
            return {"ok": False, "error": str(e)}
        if not os.path.isfile(path):
            return {"ok": False, "error": f"Macro '{name}' not found."}
        os.remove(path)
        return {"ok": True, "deleted": name}

    def run_macro(
        self,
        name: str,
        registry: Any,
        ctx: Any,
        recorder: TrajectoryRecorder,
        params: Optional[dict[str, Any]] = None,
        dry_run: bool = False,
        stop_on_error: bool = True,
        enable_pip: bool = False,
    ) -> dict[str, Any]:
        """Execute a saved micro-script locally with 0 LLM tokens between steps + full safety & Co-Pilot handoff."""
        doc = self.load_macro(name)
        if not doc:
            return {"ok": False, "error": f"Skill macro '{name}' not found."}

        merged_params = dict(doc.get("defaults") or {})
        if isinstance(params, dict):
            merged_params.update(params)

        steps = doc.get("steps") or []
        rendered_steps = []
        all_missing: list[str] = []
        for s in steps:
            r_args, miss = _render_templates(s.get("args") or {}, merged_params)
            for m in miss:
                if m not in all_missing:
                    all_missing.append(m)
            rendered_steps.append({"tool": s["tool"], "args": r_args, "note": s.get("note", "")})

        if all_missing:
            return {
                "ok": False,
                "error": f"Missing required macro variables: {all_missing}",
                "required_variables": doc.get("variables") or [],
                "defaults": doc.get("defaults") or {},
            }

        if dry_run:
            return {
                "ok": True,
                "dry_run": True,
                "name": doc["name"],
                "step_count": len(rendered_steps),
                "rendered_steps": rendered_steps,
                "estimated_tokens_saved": max(0, (len(rendered_steps) - 1) * 650),
            }

        if enable_pip:
            ctx.ensure_overlay(f"肌肉记忆回放 · {doc['name']}")
            ctx.overlay.set_pip(enabled=True, always_show=True)

        t0 = time.perf_counter()
        results: list[dict[str, Any]] = []
        handoffs = 0
        succeeded_all = True
        total = len(rendered_steps)

        recorder.enter_replay()
        try:
            for idx, st in enumerate(rendered_steps, 1):
                if ctx.overlay.is_aborted():
                    succeeded_all = False
                    results.append({"step": idx, "tool": st["tool"], "ok": False, "aborted": True})
                    break

                # Glass-Box "Touch-to-Pause / Release-to-Resume" Co-Pilot check between EVERY macro step!
                ho = ctx.check_copilot_handoff()
                if ho.get("yielded"):
                    handoffs += 1
                    if ho.get("aborted"):
                        succeeded_all = False
                        results.append({"step": idx, "tool": st["tool"], "ok": False, "aborted": True})
                        break

                ctx.overlay.set_step_badge(f"微脚本 {idx}/{total} · {st['tool']}", progress=(idx - 1) / float(max(1, total)))
                res = registry.invoke(st["tool"], st["args"])
                step_ok = bool(res.get("ok", True)) if isinstance(res, dict) else True
                results.append({
                    "step": idx,
                    "tool": st["tool"],
                    "ok": step_ok,
                    "elapsed_ms": (res.get("_routed") or {}).get("elapsed_ms") if isinstance(res, dict) else None,
                    **({"error": res.get("error")} if isinstance(res, dict) and not step_ok else {}),
                    **({"privacy_blocked": True} if isinstance(res, dict) and res.get("privacy_blocked") else {}),
                })
                if not step_ok:
                    succeeded_all = False
                    if stop_on_error:
                        break
        finally:
            recorder.exit_replay()

        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 1)
        tokens_saved = max(0, (len(results) - 1) * 650) if succeeded_all else 0
        ctx.overlay.set_step_badge(f"微脚本完成 · {doc['name']}" if succeeded_all else f"微脚本中断 · {doc['name']}", progress=1.0 if succeeded_all else -1.0)

        # Persist updated stats
        try:
            st_obj = doc.setdefault("stats", {})
            rc = int(st_obj.get("run_count", 0)) + 1
            sc = int(st_obj.get("success_count", 0)) + (1 if succeeded_all else 0)
            prev_avg = float(st_obj.get("avg_elapsed_ms", 0.0))
            st_obj["run_count"] = rc
            st_obj["success_count"] = sc
            st_obj["avg_elapsed_ms"] = round(((prev_avg * (rc - 1)) + elapsed_ms) / rc, 1)
            st_obj["tokens_saved_est"] = int(st_obj.get("tokens_saved_est", 0)) + tokens_saved
            st_obj["last_run_at"] = round(time.time(), 2)
            path = self._macro_path(doc["name"])
            with self._lock:
                tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump(doc, f, ensure_ascii=False, indent=2)
                os.replace(tmp, path)
        except Exception:
            pass

        return {
            "ok": succeeded_all,
            "mode": "0_token_deterministic_replay",
            "name": doc["name"],
            "steps_executed": len(results),
            "steps_total": total,
            "handoffs": handoffs,
            "elapsed_ms": elapsed_ms,
            "tokens_saved_est": tokens_saved,
            "results": results,
        }


TRAJECTORY_RECORDER = TrajectoryRecorder()
SKILL_MACROS = SkillMacroStore()
