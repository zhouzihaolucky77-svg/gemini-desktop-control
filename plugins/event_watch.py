#!/usr/bin/env python3
"""Win32 SetWinEventHook Event-Driven Watch Plugin (desktop-control v7.5 Golden Channels)."""
from __future__ import annotations

from typing import Any, Optional

from kernel.event_bus import EVENT_BUS


def register(registry: Any, ctx: Any) -> None:
    def wait_desktop_event(
        event_types: Optional[list[str]] = None,
        title_keyword: str = "",
        timeout: float = 10.0,
        since_seq: int = 0,
    ) -> dict[str, Any]:
        """[v7.5 Event-Driven] Zero-polling OS Win32 SetWinEventHook waiter (0% idle CPU, <2ms wake-up!).

        `event_types` accepts semantic groups (`"ui_mutation"`, `"modal"`, `"window"`, `"title_change"`, `"window_create"`, `"any"`)
        or exact WinEvent names (`"foreground"`, `"dialog_start"`, `"dialog_end"`, `"menu_open"`, `"focus"`,
        `"selection"`, `"state_change"`, `"name_change"`, `"value_change"`, `"movesize_end"`, `"location_change"`).
        Pass `since_seq` from the prior call's `next_seq` to guarantee zero missed events between turns.
        """
        ab = ctx.overlay.is_aborted()
        if ab:
            return ab

        hwnd = ctx.resolve_target_hwnd(title_keyword) if title_keyword else 0
        if hwnd:
            blocked = ctx.enforce_privacy(hwnd=hwnd)
            if blocked:
                return blocked

        return EVENT_BUS.wait_event(
            hwnd=hwnd,
            event_types=event_types or ["ui_mutation"],
            title_keyword="" if hwnd else title_keyword,
            timeout=float(timeout),
            since_seq=int(since_seq),
            abort_fn=ctx.overlay.is_aborted,
        )

    def event_stream_status(
        action: str = "status",
        limit: int = 25,
        title_keyword: str = "",
        event_types: Optional[list[str]] = None,
    ) -> dict[str, Any]:
        """[v7.5 Event-Driven] Inspect or control the Win32 SetWinEventHook event bus (`status` | `recent` | `start` | `stop`)."""
        act = (action or "status").strip().lower()
        if act == "start":
            ok = EVENT_BUS.start()
            return {"ok": ok, "action": "start", "event_bus": EVENT_BUS.status()}
        if act == "stop":
            EVENT_BUS.stop()
            return {"ok": True, "action": "stop", "event_bus": EVENT_BUS.status()}
        if act == "recent":
            if not EVENT_BUS.is_running():
                EVENT_BUS.start()
            hwnd = ctx.resolve_target_hwnd(title_keyword) if title_keyword else 0
            evs = EVENT_BUS.recent_events(
                limit=int(limit),
                hwnd=hwnd,
                event_types=event_types,
                title_keyword="" if hwnd else title_keyword,
            )
            return {
                "ok": True,
                "action": "recent",
                "count": len(evs),
                "current_seq": EVENT_BUS.current_seq(),
                "events": evs,
            }
        return {"ok": True, "action": "status", "event_bus": EVENT_BUS.status()}

    registry.register(wait_desktop_event, group="events", resident=False)
    registry.register(event_stream_status, group="events", resident=False)
