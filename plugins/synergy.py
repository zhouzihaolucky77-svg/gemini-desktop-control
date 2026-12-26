#!/usr/bin/env python3
"""Big-Small Model Synergy Sidecar Plugin (desktop-control v8.0)."""
from __future__ import annotations

from typing import Any

from synergy import fast_verifier


def register(registry: Any, ctx: Any) -> None:
    def fast_verify(
        goal: str,
        title_keyword: str = "",
        expect_text: str = "",
        forbid_text: str = "",
        expect_file: str = "",
        expect_window_title: str = "",
        include_screenshot: bool = True,
        local_only: bool = False,
        model: str = "",
    ) -> dict[str, Any]:
        """[v8.0 Synergy] Cascaded S0 Deterministic (0 tokens) -> S1 Local Small Model -> S2 Gemini Flash-Lite verifier.

        Offloads local post-action visual/text checks from your Flagship planner to ultra-fast cheap verification,
        strictly gated by capture-layer privacy guard & password-box pixel masking!
        """
        hwnd = ctx.resolve_target_hwnd(title_keyword) if (title_keyword or not expect_file) else 0
        return fast_verifier.run_fast_verify(
            goal=goal,
            hwnd=hwnd,
            expect_text=expect_text,
            forbid_text=forbid_text,
            expect_file=expect_file,
            expect_window_title=expect_window_title,
            include_screenshot=bool(include_screenshot),
            local_only=bool(local_only),
            model=model,
        )

    def fast_extract(
        instruction: str,
        title_keyword: str = "",
        text: str = "",
        schema_hint: str = "",
        local_only: bool = False,
        model: str = "",
    ) -> dict[str, Any]:
        """[v8.0 Synergy] Distill noisy UIA/OCR/document content into tiny structured JSON via small model
        (after capture-layer secret redaction), slashing Flagship context tokens by 80-95%!
        """
        hwnd = ctx.resolve_target_hwnd(title_keyword) if (not text and (title_keyword or ctx.bound_hwnd)) else 0
        return fast_verifier.run_fast_extract(
            instruction=instruction,
            text=text,
            hwnd=hwnd,
            schema_hint=schema_hint,
            local_only=bool(local_only),
            model=model,
        )

    def synergy_status(action: str = "status") -> dict[str, Any]:
        """[v8.0 Synergy] Inspect available S0/S1/S2 small-model tiers and cumulative Flagship quota savings (`status` | `reset_stats`)."""
        if (action or "").strip().lower() == "reset_stats":
            fast_verifier.SYNERGY_STATS.reset()
        return {
            "ok": True,
            "backends": fast_verifier.discover_synergy_backends(),
            "telemetry": fast_verifier.SYNERGY_STATS.snapshot(),
        }

    registry.register(fast_verify, group="synergy", resident=False)
    registry.register(fast_extract, group="synergy", resident=False)
    registry.register(synergy_status, group="synergy", resident=False)
