#!/usr/bin/env python3
"""Glass-Box Corner Low-FPS PiP Monitor & Touch-to-Pause / Release-to-Resume Co-Pilot Plugin (desktop-control v8.0)."""
from __future__ import annotations

from typing import Any, Optional

import win32gui


def register(registry: Any, ctx: Any) -> None:
    def pip_monitor(
        action: str = "start",
        title_keyword: str = "",
        corner: str = "bottom_right",
        fps: float = 3.5,
        width: int = 316,
        height: int = 218,
    ) -> dict[str, Any]:
        """[v8.0 Glass-Box] Corner Low-FPS Picture-in-Picture live monitor (`start` | `stop` | `status` | `move`).

        Renders a translucent frosted-glass PiP card inside the standalone overlay daemon (zero focus steal,
        auto-dodges your mouse hover, enforces capture-layer privacy shields, and shows real-time Co-Pilot Handoff
        + task_scratchpad progress even when the bound window is completely occluded behind other apps!).
        """
        act = (action or "status").strip().lower()
        if act == "stop":
            cfg = ctx.overlay.set_pip(enabled=False)
            return {"ok": True, "action": "stop", "pip": cfg}

        if act in ("start", "move"):
            hwnd = ctx.resolve_target_hwnd(title_keyword) if title_keyword else ctx.bound_hwnd
            if hwnd and win32gui.IsWindow(hwnd):
                blocked = ctx.enforce_privacy(hwnd=hwnd)
                if blocked:
                    return blocked
                ctx.bind_overlay_hwnd(hwnd, f"玻璃盒监控 · {(win32gui.GetWindowText(hwnd) or '')[:18]}")
            else:
                ctx.ensure_overlay("玻璃盒监控已开启")
            cfg = ctx.overlay.set_pip(
                enabled=True,
                corner=corner,
                fps=float(fps),
                width=int(width),
                height=int(height),
                always_show=True,
            )
            return {
                "ok": True,
                "action": act,
                "bound_hwnd": ctx.bound_hwnd,
                "bound_title": win32gui.GetWindowText(ctx.bound_hwnd) if (ctx.bound_hwnd and win32gui.IsWindow(ctx.bound_hwnd)) else "",
                "pip": cfg,
                "renderer": ctx.overlay.status_dict(),
            }

        return {
            "ok": True,
            "action": "status",
            "bound_hwnd": ctx.bound_hwnd,
            "pip": dict(ctx.overlay.state.get("pip") or {}),
            "renderer": ctx.overlay.status_dict(),
        }

    def copilot_handoff(
        action: str = "status",
        enabled: Optional[bool] = None,
        resume_idle_sec: Optional[float] = None,
        max_wait_sec: Optional[float] = None,
        move_threshold_px: Optional[float] = None,
        simulate_touch_sec: float = 0.0,
    ) -> dict[str, Any]:
        """[v8.0 Glass-Box] 'Touch-to-Pause / Release-to-Resume' Co-Pilot Handoff control
        (`status` | `configure` | `pause` | `resume` | `check`).

        When enabled, moving the mouse/clicking/typing on the bound window immediately pauses AI ('一碰即停')
        without aborting the workflow, and automatically resumes ('松手续跑') after `resume_idle_sec` of release!
        """
        act = (action or "status").strip().lower()
        if act == "configure":
            st = ctx.handoff.configure(
                enabled=enabled,
                resume_idle_sec=resume_idle_sec,
                max_wait_sec=max_wait_sec,
                move_threshold_px=move_threshold_px,
            )
            return {"ok": True, "action": "configure", "handoff": st}
        if act == "pause":
            st = ctx.handoff.set_manual_pause(True)
            ctx.overlay.state["handoff"] = {"mode": "manual_paused", "countdown": -1.0}
            ctx.overlay.state["status"] = "|| 手动暂停中 · 等待主人指令续跑"
            ctx.overlay.write_state()
            return {"ok": True, "action": "pause", "handoff": st}
        if act == "resume":
            st = ctx.handoff.set_manual_pause(False)
            ctx.overlay.state["handoff"] = {"mode": "running", "countdown": -1.0}
            ctx.overlay.state["status"] = "▶ 已恢复执行"
            ctx.overlay.write_state()
            return {"ok": True, "action": "resume", "handoff": st}
        if act == "check":
            res = ctx.check_copilot_handoff(simulate_touch_sec=float(simulate_touch_sec))
            return {"ok": not res.get("aborted"), "action": "check", **res, "handoff": ctx.handoff.status()}
        return {"ok": True, "action": "status", "handoff": ctx.handoff.status()}

    registry.register(pip_monitor, group="glass_box", resident=False)
    registry.register(copilot_handoff, group="glass_box", resident=False)
