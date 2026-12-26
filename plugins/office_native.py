#!/usr/bin/env python3
"""Tier-0 Native Office / WPS & Windows Explorer COM Bridge Plugin (desktop-control v7.0)."""
from __future__ import annotations

import json
from typing import Any

import native_bridge


def register(registry: Any, ctx: Any) -> None:
    def explorer_live_state() -> dict:
        """Tier-0 Live Windows Explorer COM bridge: lists all open Explorer tabs, paths, and selected files (0 clicks!)."""
        ctx.ensure_overlay("Tier-0 后台直读 · 资源管理器")
        return native_bridge.explorer_get_state()

    def office_excel(
        action: str = "info",
        cell_range: str = "A1:F10",
        values_json: str = "",
        sheet_name: str = "",
    ) -> dict:
        """Tier-0 Live Excel / WPS Spreadsheets COM bridge: info | read | write (0 clicks, 0 focus steal!)."""
        ctx.ensure_overlay(f"Tier-0 活体表格 · {action} {cell_range}")
        vals = None
        if values_json:
            try:
                vals = json.loads(values_json)
            except Exception as e:
                return {"ok": False, "error": f"Invalid values_json: {e}"}
        return native_bridge.office_excel_action(action=action, cell_range=cell_range, values=vals, sheet_name=sheet_name)

    def office_word(action: str = "read", text: str = "", max_chars: int = 6000) -> dict:
        """Tier-0 Live Word / WPS Writer COM bridge: info | read | append | insert_at_cursor (0 clicks!)."""
        ctx.ensure_overlay(f"Tier-0 活体文档 · {action}")
        return native_bridge.office_word_action(action=action, text=text, max_chars=int(max_chars))

    def office_ppt(action: str = "info", slide_index: int = 1, title: str = "", body: str = "") -> dict:
        """Tier-0 Live PowerPoint / WPS Presentation COM bridge: info | read_slide | add_slide (0 clicks!)."""
        ctx.ensure_overlay(f"Tier-0 活体演示 · {action}")
        return native_bridge.office_ppt_action(action=action, slide_index=int(slide_index), title=title, body=body)

    registry.register(explorer_live_state, group="office", resident=False)
    registry.register(office_excel, group="office", resident=False)
    registry.register(office_word, group="office", resident=False)
    registry.register(office_ppt, group="office", resident=False)
