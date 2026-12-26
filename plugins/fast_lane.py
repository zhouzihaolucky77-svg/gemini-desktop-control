#!/usr/bin/env python3
"""Tier 0.25 Governed PowerShell & Native File/System Fast Lane Plugin (desktop-control v7.5)."""
from __future__ import annotations

from typing import Any

import fast_lane


def register(registry: Any, ctx: Any) -> None:
    def ps_fast_run(
        command: str,
        cwd: str = "",
        timeout: float = 12.0,
        allow_write: bool = False,
        confirm_destructive: bool = False,
        dry_run: bool = False,
        as_json: bool = False,
    ) -> dict[str, Any]:
        """[Tier 0.25 Fast Lane] Governed Windows PowerShell execution with 4-tier risk gating & privacy redaction.

        - Read-only queries run immediately (`allow_write=False`).
        - State-mutating commands require `allow_write=True`.
        - Destructive commands require BOTH `allow_write=True` and `confirm_destructive=True`.
        - Hard security redlines (encoded commands, `iex (irm ...)`, disk wipe, Defender/firewall/system-dir tampering)
          are unconditionally blocked. Use `dry_run=True` to preview risk classification safely.
        """
        return fast_lane.run_governed_powershell(
            command=command,
            cwd=cwd,
            timeout=float(timeout),
            allow_write=bool(allow_write),
            confirm_destructive=bool(confirm_destructive),
            dry_run=bool(dry_run),
            as_json=bool(as_json),
        )

    def file_fast_op(
        action: str = "list",
        path: str = ".",
        dst: str = "",
        pattern: str = "*",
        content: str = "",
        recursive: bool = False,
        max_items: int = 100,
        confirm_destructive: bool = False,
    ) -> dict[str, Any]:
        """[Tier 0.25 Fast Lane] Instant native file ops (0 GUI clicks!): `list` | `search` | `stat` | `hash` | `read`
        (privacy-redacted) | `mkdir` | `write_text` (auto-checkpoint backup!) | `copy` | `move` | `rename` | `zip` |
        `unzip` (Zip-Slip guarded) | `recycle_delete` (Windows Recycle Bin, requires `confirm_destructive=True`).
        """
        return fast_lane.file_fast_op(
            action=action,
            path=path,
            dst=dst,
            pattern=pattern,
            content=content,
            recursive=bool(recursive),
            max_items=int(max_items),
            confirm_destructive=bool(confirm_destructive),
        )

    def system_fast_op(
        action: str = "processes",
        query: str = "",
        limit: int = 30,
        confirm_destructive: bool = False,
    ) -> dict[str, Any]:
        """[Tier 0.25 Fast Lane] Instant OS ops: `processes` | `ports` | `disk_usage` | `env_info` | `open_path` |
        `launch_app` | `audit_log` (all outputs sanitized via capture-layer privacy redaction).
        """
        return fast_lane.system_fast_op(
            action=action,
            query=query,
            limit=int(limit),
            confirm_destructive=bool(confirm_destructive),
        )

    registry.register(ps_fast_run, group="fast_lane", resident=False)
    registry.register(file_fast_op, group="fast_lane", resident=False)
    registry.register(system_fast_op, group="fast_lane", resident=False)
