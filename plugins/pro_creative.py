#!/usr/bin/env python3
"""Pro Creative, 3D Viewport, Single-Player Hardware Scan-Code & Action Sequence Plugin (desktop-control v7.0)."""
from __future__ import annotations

from typing import Any, Optional

import pro_input


def register(registry: Any, ctx: Any) -> None:
    def hold_keys(keys: list[str], duration: float = 0.5, force: bool = False) -> dict:
        """Hold one or more keys via Win32 100-key hardware scan codes (single-player games / Blender / CAD)."""
        ab = ctx.overlay.is_aborted()
        if ab:
            return ab
        guard = ctx.check_foreground_guard(force, "hold_keys")
        if guard:
            return guard
        if not keys:
            return {"ok": False, "error": "keys list is empty"}
        dur = max(0.03, min(float(duration), 12.0))
        ctx.ensure_overlay(f"硬件长按：{'+'.join(keys)}（{dur:.2f}s）")
        ctx.handoff.mark_ai_input()
        try:
            return pro_input.hold_keys_scancode(keys, dur, ctx.overlay.is_aborted)
        finally:
            ctx.handoff.mark_ai_input()

    def mouse_move_relative(
        dx: int,
        dy: int,
        duration: float = 0.25,
        steps: int = 0,
        hold_button: str = "",
        modifiers: Optional[list[str]] = None,
        force: bool = False,
    ) -> dict:
        """Send smooth S-curve relative mouse deltas via Win32 SendInput(MOUSEEVENTF_MOVE) for 3D cameras."""
        ab = ctx.overlay.is_aborted()
        if ab:
            return ab
        guard = ctx.check_foreground_guard(force, "mouse_move_relative")
        if guard:
            return guard
        tag = f"{'+'.join(modifiers)}+" if modifiers else ""
        if hold_button:
            tag += f"{hold_button}键+"
        ctx.ensure_overlay(f"3D 相对视角：{tag}({int(dx):+d}, {int(dy):+d})")
        ctx.handoff.mark_ai_input()
        try:
            return pro_input.mouse_move_relative_smooth(
                int(dx), int(dy),
                duration=duration, steps=steps,
                is_aborted_fn=ctx.overlay.is_aborted,
                hold_button=hold_button, modifiers=modifiers,
            )
        finally:
            ctx.handoff.mark_ai_input()

    def viewport_drag(
        x1: int,
        y1: int,
        x2: int,
        y2: int,
        button: str = "middle",
        modifiers: Optional[list[str]] = None,
        duration: float = 0.45,
        label: str = "",
        force: bool = False,
    ) -> dict:
        """Precision S-curve physical drag with hardware modifiers (Blender Orbit/Pan/Zoom, Lightroom zero-overshoot sliders)."""
        ab = ctx.overlay.is_aborted()
        if ab:
            return ab
        guard = ctx.check_foreground_guard(force, "viewport_drag")
        if guard:
            return guard
        mods = modifiers or []
        desc = label.strip() or f"视口/滑块拖拽（{'+'.join(mods) + '+' if mods else ''}{button}）"
        ctx.ensure_overlay(desc)
        ctx.overlay.glide_cursor(int(x1), int(y1), click_ripple=False, duration=0.22, dwell=0.05)

        def _on_progress(cx: int, cy: int):
            ctx.overlay.state["cursor_visible"] = True
            ctx.overlay.state["cursor_mode"] = "track"
            ctx.overlay.state["cursor"] = [int(cx), int(cy)]
            ctx.overlay.write_state()

        try:
            ctx.handoff.mark_ai_input()
            return pro_input.smooth_viewport_drag(
                int(x1), int(y1), int(x2), int(y2),
                button=button, modifiers=mods, duration=duration,
                is_aborted_fn=ctx.overlay.is_aborted,
                on_progress=_on_progress,
            )
        finally:
            ctx.handoff.mark_ai_input()
            ctx.overlay.state["cursor_mode"] = "glide"

    def action_sequence(steps: list[dict], force: bool = False) -> dict:
        """Execute up to 25 chained actions in one low-latency call with Window-Scoped Human-Yield Guard."""
        ab = ctx.overlay.is_aborted()
        if ab:
            return ab
        if not steps:
            return {"ok": False, "error": "steps list is empty"}

        capped = steps[:25]
        results = []
        yielded_count = 0
        _, last_mouse = ctx.check_human_yield(None)

        mouse_click_fn = registry.get_fn("mouse_click")
        mouse_move_fn = registry.get_fn("mouse_move")
        mouse_scroll_fn = registry.get_fn("mouse_scroll")
        hotkey_fn = registry.get_fn("hotkey")
        press_key_fn = registry.get_fn("press_key")
        type_text_fn = registry.get_fn("type_text")
        wait_seconds_fn = registry.get_fn("wait_seconds")

        try:
            for idx, step in enumerate(capped):
                ab = ctx.overlay.is_aborted()
                if ab:
                    return {"ok": False, "aborted": True, "completed": idx, "results": results, "reason": ab.get("reason")}
                if idx > 0:
                    if ctx.handoff.enabled and ctx.bound_hwnd:
                        ho = ctx.check_copilot_handoff(bound_hwnd=ctx.bound_hwnd)
                        if ho.get("aborted"):
                            return {"ok": False, "aborted": True, "completed": idx, "results": results, "reason": ho.get("reason")}
                        if ho.get("yielded"):
                            yielded_count += 1
                    else:
                        did_yield, last_mouse = ctx.check_human_yield(last_mouse)
                        if did_yield:
                            yielded_count += 1
                ctx.overlay.set_progress(round((idx + 1) / float(len(capped)), 3))
                act = str((step or {}).get("action", "")).strip().lower()
                res: dict
                try:
                    if act == "hold_keys":
                        res = hold_keys(
                            keys=step.get("keys", []),
                            duration=float(step.get("duration", 0.4)),
                            force=bool(step.get("force", force)),
                        )
                    elif act in ("mouse_move_relative", "look"):
                        res = mouse_move_relative(
                            dx=int(step.get("dx", 0)),
                            dy=int(step.get("dy", 0)),
                            duration=float(step.get("duration", 0.22)),
                            steps=int(step.get("steps", 20)),
                            hold_button=str(step.get("hold_button", "")),
                            modifiers=step.get("modifiers"),
                            force=bool(step.get("force", force)),
                        )
                    elif act in ("viewport_drag", "drag"):
                        res = viewport_drag(
                            x1=int(step["x1"]), y1=int(step["y1"]),
                            x2=int(step["x2"]), y2=int(step["y2"]),
                            button=str(step.get("button", "left")),
                            modifiers=step.get("modifiers"),
                            duration=float(step.get("duration", 0.4)),
                            label=str(step.get("label", "")),
                            force=bool(step.get("force", force)),
                        )
                    elif act == "click":
                        use_phys = bool(step.get("physical", True))
                        if use_phys:
                            guard = ctx.check_foreground_guard(bool(step.get("force", force)), "action_sequence.click")
                            if guard:
                                results.append({"step": idx, "action": act, "result": guard})
                                return {"ok": False, "failed_step": idx, "aborted": False, "completed": idx, "total": len(capped), "results": results}
                        res = mouse_click_fn(
                            x=int(step["x"]), y=int(step["y"]),
                            button=str(step.get("button", "left")),
                            clicks=int(step.get("clicks", 1)),
                            physical=use_phys,
                        )
                    elif act == "move":
                        res = mouse_move_fn(x=int(step["x"]), y=int(step["y"]), duration=float(step.get("duration", 0.2)))
                    elif act == "scroll":
                        res = mouse_scroll_fn(clicks=int(step.get("clicks", 0)), x=step.get("x"), y=step.get("y"))
                    elif act == "hotkey":
                        res = hotkey_fn(keys=step.get("keys", []), force=bool(step.get("force", force)))
                    elif act in ("press_key", "key"):
                        res = press_key_fn(key=str(step.get("key", "")), presses=int(step.get("presses", 1)), force=bool(step.get("force", force)))
                    elif act in ("type_text", "type"):
                        res = type_text_fn(
                            text=str(step.get("text", "")),
                            press_enter=bool(step.get("press_enter", False)),
                            physical=bool(step.get("physical", True)),
                            human_like=bool(step.get("human_like", False)),
                            task_type=str(step.get("task_type", "fast")),
                        )
                    elif act == "wait":
                        res = wait_seconds_fn(float(step.get("seconds", 0.2)))
                    else:
                        res = {"ok": False, "error": f"Unsupported action '{act}' at step {idx}"}
                except Exception as e:
                    res = {"ok": False, "error": f"Step {idx} ({act}) raised {type(e).__name__}: {e}"}

                results.append({"step": idx, "action": act, "result": res})
                if not res.get("ok"):
                    return {
                        "ok": False, "failed_step": idx, "aborted": bool(res.get("aborted")),
                        "completed": idx, "total": len(capped), "yielded_to_user": yielded_count, "results": results,
                    }

            return {"ok": True, "completed": len(capped), "total": len(capped), "yielded_to_user": yielded_count, "results": results}
        finally:
            ctx.overlay.set_progress(-1.0)

    registry.register(hold_keys, group="creative", resident=False)
    registry.register(mouse_move_relative, group="creative", resident=False)
    registry.register(viewport_drag, group="creative", resident=False)
    registry.register(action_sequence, group="creative", resident=False)
