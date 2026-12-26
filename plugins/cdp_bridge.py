#!/usr/bin/env python3
"""Tier 0.5 Chrome DevTools Protocol (CDP) Browser & Electron Bridge Plugin (desktop-control v7.5)."""
from __future__ import annotations

import os
import time
from typing import Any, Optional

import cdp_bridge


def register(registry: Any, ctx: Any) -> None:
    def cdp_discover(
        ports: Optional[list[int]] = None,
        scan_process_cmdlines: bool = False,
        launch_if_none: bool = False,
        launch_port: int = 9222,
        launch_url: str = "about:blank",
        browser: str = "auto",
    ) -> dict[str, Any]:
        """[Tier 0.5 CDP] Discover live Chromium (Edge/Chrome) & Electron debug targets (pages/webviews) on localhost.

        Set `launch_if_none=True` to spin up an isolated debug browser instance (temp profile, never touches your main cookies).
        """
        res = cdp_bridge.discover_cdp_endpoints(ports=ports, scan_process_cmdlines=bool(scan_process_cmdlines))
        if res.get("endpoint_count", 0) == 0 and launch_if_none:
            return cdp_bridge.launch_debug_browser(port=int(launch_port), url=launch_url, browser=browser)
        return res

    def cdp_observe(
        target: str = "",
        port: int = 0,
        url_keyword: str = "",
        title_keyword: str = "",
        max_elements: int = 80,
        diff_only: bool = False,
        include_screenshot: bool = False,
        max_width: int = 1440,
    ) -> dict[str, Any]:
        """[Tier 0.5 CDP] Zero-focus-steal DOM + Open Shadow DOM + Iframe observation emitting unified ElementIR/v7 (`c1..cN`).

        Returned `c*` tokens work with both `cdp_act(ref="c3", ...)` and core `act_element(ref="c3", ...)`.
        Enforces capture-layer URL/title privacy blacklist and masks password fields automatically.
        """
        ctx.prune_shot_dir()
        save_p = os.path.join(ctx.shot_dir, f"cdp_{int(time.time() * 1000)}.png") if include_screenshot else ""
        return cdp_bridge.observe_cdp_target(
            target=target,
            port=int(port),
            url_keyword=url_keyword,
            title_keyword=title_keyword,
            max_elements=int(max_elements),
            diff_only=bool(diff_only),
            include_screenshot=bool(include_screenshot),
            save_path=save_p,
            max_width=int(max_width),
        )

    def cdp_act(
        action: str = "click",
        ref: str = "",
        selector: str = "",
        text: str = "",
        value: str = "",
        target: str = "",
        port: int = 0,
        url_keyword: str = "",
        title_keyword: str = "",
        confirm_destructive: bool = False,
    ) -> dict[str, Any]:
        """[Tier 0.5 CDP] Execute zero-cursor background browser/Electron actions (`click`, `dblclick`, `hover`,
        `fill`, `type`, `clear`, `select_option`, `check`, `uncheck`, `toggle`, `press_key`, `scroll`,
        `focus`, `read_text`, `navigate`, `back`, `forward`, `reload`) with React/Vue native events & destructive guard.
        """
        return cdp_bridge.act_cdp_target(
            action=action,
            ref=ref,
            selector=selector,
            text=text,
            value=value,
            target=target,
            port=int(port),
            url_keyword=url_keyword,
            title_keyword=title_keyword,
            confirm_destructive=bool(confirm_destructive),
        )

    def cdp_eval(
        expression: str,
        target: str = "",
        port: int = 0,
        url_keyword: str = "",
        title_keyword: str = "",
        await_promise: bool = True,
    ) -> dict[str, Any]:
        """[Tier 0.5 CDP] Evaluate JavaScript in a browser/Electron target with privacy guard & output secret redaction."""
        return cdp_bridge.eval_cdp_js(
            expression=expression,
            target=target,
            port=int(port),
            url_keyword=url_keyword,
            title_keyword=title_keyword,
            await_promise=bool(await_promise),
        )

    registry.register(cdp_discover, group="cdp", resident=False)
    registry.register(cdp_observe, group="cdp", resident=False)
    registry.register(cdp_act, group="cdp", resident=False)
    registry.register(cdp_eval, group="cdp", resident=False)
