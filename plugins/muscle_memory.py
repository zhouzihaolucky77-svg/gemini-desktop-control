#!/usr/bin/env python3
"""Cross-Window Task Scratchpad & 0-Token Skill Macro Muscle Memory Plugin (desktop-control v8.0)."""
from __future__ import annotations

import json
from typing import Any, Optional

import win32gui

from kernel import privacy_guard
from memory.scratchpad import SCRATCHPAD
from memory.skill_macros import SKILL_MACROS, TRAJECTORY_RECORDER


def register(registry: Any, ctx: Any) -> None:
    def task_scratchpad(
        action: str = "read",
        goal: str = "",
        steps: Optional[list[str]] = None,
        step_index: int = 1,
        status: str = "done",
        note: str = "",
        alias: str = "",
        title_keyword: str = "",
        cdp_target_id: str = "",
        key: str = "",
        value: Any = None,
    ) -> dict[str, Any]:
        """[v8.0 Muscle Memory] Cross-window persistent Task Scratchpad & Mission Control Board.

        Actions:
          - `init`: start a multi-window workflow (`goal`, `steps=[...]`) and sync live progress to Glass-Box PiP
          - `step`: advance/mark a step (`step_index`, `status='in_progress'|'done'|'failed'|'skipped'`, `note`)
          - `bind_window`: associate a friendly `alias` (`excel`/`browser`/`qq`) with a live window HWND or CDP tab
          - `set_kv` / `get_kv`: pass privacy-redacted structured data cleanly across windows
          - `note`: append a milestone note
          - `read` / `clear`: inspect or reset the cross-window state board
        """
        act = (action or "read").strip().lower()
        if act == "init":
            res = SCRATCHPAD.init_task(goal=goal, steps=steps or [])
            s = res["summary"]
            ctx.overlay.set_step_badge(s["step_badge"], progress=s["progress"])
            return res

        if act == "step":
            res = SCRATCHPAD.update_step(step_index=int(step_index), status=status, note=note, window_alias=alias)
            if res.get("ok"):
                s = res["summary"]
                ctx.overlay.set_step_badge(s["step_badge"], progress=s["progress"])
            return res

        if act == "bind_window":
            hwnd = 0
            title = ""
            proc = ""
            if title_keyword:
                m = ctx.find_window(title_keyword)
                if m:
                    hwnd = int(m["hwnd"])
                    title = m["title"]
                    proc = m.get("process_name", "")
            elif ctx.bound_hwnd and win32gui.IsWindow(ctx.bound_hwnd):
                hwnd = int(ctx.bound_hwnd)
                title = win32gui.GetWindowText(hwnd) or ""
                proc = privacy_guard.get_process_name(hwnd)
            return SCRATCHPAD.bind_window(
                alias=alias or title_keyword or "default",
                hwnd=hwnd,
                title=title,
                process_name=proc,
                cdp_target_id=cdp_target_id,
            )

        if act == "set_kv":
            return SCRATCHPAD.set_kv(key=key, value=value)
        if act == "get_kv":
            return SCRATCHPAD.get_kv(key=key)
        if act == "note":
            return SCRATCHPAD.add_note(note or goal)
        if act == "clear":
            ctx.overlay.set_step_badge("", progress=-1.0)
            return SCRATCHPAD.clear()
        return SCRATCHPAD.read()

    def skill_macro(
        action: str = "list",
        name: str = "",
        description: str = "",
        steps: Optional[list[dict[str, Any]]] = None,
        steps_json: str = "",
        params: Optional[dict[str, Any]] = None,
        params_map: Optional[dict[str, str]] = None,
        defaults: Optional[dict[str, Any]] = None,
        tags: Optional[list[str]] = None,
        last_n: int = 0,
        since_anchor: bool = False,
        dry_run: bool = False,
        stop_on_error: bool = True,
        enable_pip: bool = False,
    ) -> dict[str, Any]:
        """[v8.0 Muscle Memory] Distill proven multi-step trajectories into reusable 0-Token deterministic micro-scripts!

        Actions:
          - `record_start` / `recent`: mark trajectory start or inspect recently recorded replayable actions
          - `distill`: freeze recent session trajectory into a parameterized macro (`name`, `params_map={'literal':'var'}`)
          - `save`: explicitly save a deterministic micro-script (`name`, `steps=[{"tool":..., "args":...}]`)
          - `run`: execute ALL steps locally in 1 call with 0 LLM tokens between steps (`params={...}`, Co-Pilot Handoff safe!)
          - `list` / `inspect` / `delete`: manage saved muscle-memory micro-scripts
        """
        act = (action or "list").strip().lower()
        if act == "record_start":
            seq = TRAJECTORY_RECORDER.mark_start()
            return {"ok": True, "action": "record_start", "anchor_seq": seq}
        if act == "recent":
            evs = TRAJECTORY_RECORDER.recent(last_n=int(last_n), since_anchor=bool(since_anchor))
            return {"ok": True, "action": "recent", "count": len(evs), "trajectory": evs}
        if act == "distill":
            return SKILL_MACROS.distill_from_trajectory(
                recorder=TRAJECTORY_RECORDER,
                name=name,
                description=description,
                last_n=int(last_n),
                since_anchor=bool(since_anchor),
                params_map=params_map,
                tags=tags,
            )
        if act == "save":
            st_list = steps
            if not st_list and steps_json:
                try:
                    st_list = json.loads(steps_json)
                except Exception as e:
                    return {"ok": False, "error": f"Invalid steps_json: {e}"}
            return SKILL_MACROS.save_macro(
                name=name,
                steps=st_list or [],
                description=description,
                defaults=defaults,
                tags=tags,
            )
        if act == "run":
            return SKILL_MACROS.run_macro(
                name=name,
                registry=registry,
                ctx=ctx,
                recorder=TRAJECTORY_RECORDER,
                params=params,
                dry_run=bool(dry_run),
                stop_on_error=bool(stop_on_error),
                enable_pip=bool(enable_pip),
            )
        if act == "inspect":
            d = SKILL_MACROS.load_macro(name)
            return {"ok": d is not None, "macro": d} if d else {"ok": False, "error": f"Macro '{name}' not found."}
        if act == "delete":
            return SKILL_MACROS.delete_macro(name)
        macros = SKILL_MACROS.list_macros()
        return {"ok": True, "action": "list", "count": len(macros), "macros": macros}

    registry.register(task_scratchpad, group="memory", resident=False)
    registry.register(skill_macro, group="memory", resident=False)
