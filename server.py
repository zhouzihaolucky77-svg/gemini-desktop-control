#!/usr/bin/env python3
"""Windows Desktop Control MCP Server v8.5 — Production Glass-Box, Muscle Memory & Golden Channels Microkernel.

Architecture Highlights (v8.5 Production Engineering on v8.0 + v7.5 + v7.0):
  1. Dual MCP Transports:
     - Default `stdio` for Antigravity / Claude Desktop / Cursor / uvx one-line launch
     - Native MCP `Streamable HTTP` (`--http --host 127.0.0.1 --port 8765 --path /mcp`) with
       Bearer-token authentication middleware (auto-generated token on non-loopback binds!) & `/health`
  2. Lightweight Native Win32 System Tray (`--tray`, `tray_icon.py`, 0 third-party tray deps):
     - One-click PiP toggle, Co-Pilot pause/resume, HTML Time-Travel Replay viewer, and Emergency Stop.
  3. Glass-Box & Muscle Memory (v8.0) + Golden Channels (v7.5) + Microkernel (v7.0):
     - Corner Low-FPS PiP Monitor + Touch-to-Pause / Release-to-Resume Co-Pilot Handoff
     - Cross-Window `task_scratchpad` + 0-Token Deterministic `skill_macro` Distillation & Replay
     - S0/S1/S2 Big-Small Model Synergy Sidecar (`fast_verify` / `fast_extract`)
     - Tier 0.5 CDP Bridge, Tier 0.25 Governed PowerShell Fast Lane, Win32 `SetWinEventHook` Bus,
       Optional Local Icon Detector, Unified `ElementIR`, Capture-Layer Privacy Guard, Optional Rust/PyO3 Accelerator.
  4. Lean Context Surface:
     - Default MCP exposure stays at ONLY 16 lean resident schemas out of 75 total tools (-78.7% schema tokens!)
       while all 71 domain tools across 13 plugin groups are callable via `invoke_tool` or hot-mountable!
"""
from __future__ import annotations

import argparse
import ctypes
import hmac
import json
import os
import secrets
import sys
from typing import Any, Optional

import pyautogui
from mcp.server.fastmcp import FastMCP

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

from kernel import privacy_guard as _pg
from kernel.context import RuntimeContext
from kernel.registry import MicrokernelRegistry
from plugins import load_all_plugins

try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass

pyautogui.FAILSAFE = True
pyautogui.PAUSE = 0.04

EXPOSE_ALL = (
    ("--all-tools" in sys.argv)
    or (str(os.environ.get("DESKTOP_CONTROL_EXPOSE_ALL", "")).strip().lower() in ("1", "true", "yes"))
)

mcp = FastMCP("desktop-control", log_level="WARNING")
CTX = RuntimeContext(base_dir=BASE_DIR)
REGISTRY = MicrokernelRegistry(mcp=mcp, expose_all=EXPOSE_ALL)
CTX.registry = REGISTRY

LOADED_PLUGINS = load_all_plugins(REGISTRY, CTX)


# ── Microkernel Meta-Router, Dynamic Tool Groups & Privacy Control (4 Resident Tools) ──

def list_tool_groups(group: str = "") -> dict[str, Any]:
    """[v8.5 Meta-Router] List all 13 plugin tool groups (`glass_box`, `memory`, `synergy`, `cdp`, `fast_lane`,
    `events`, `icon_vision`, `office`, `vision`, `input`, `window`, `hitl_extra`, `creative`), activation states & signatures.
    """
    return REGISTRY.list_groups(group=group)


def manage_tool_groups(action: str = "status", groups: Optional[list[str]] = None) -> dict[str, Any]:
    """[v8.5 Dynamic Tool Groups] Dynamically mount or unmount specialized plugin tool groups on MCP at runtime.

    - action='status': return active groups & schema reduction metrics
    - action='activate', groups=['office', 'vision']: mount those tools directly onto MCP
    - action='deactivate', groups=['office']: unmount non-core tools to keep context lean
    """
    act = (action or "status").strip().lower()
    g_list = [str(g) for g in (groups or [])]
    if act == "activate":
        return REGISTRY.activate_groups(g_list)
    if act == "deactivate":
        return REGISTRY.deactivate_groups(g_list)
    return {"ok": True, "action": "status", "stats": REGISTRY.stats(), "groups": REGISTRY.list_groups()["groups"]}


def invoke_tool(
    tool: str,
    args: Optional[dict[str, Any]] = None,
    args_json: str = "",
) -> Any:
    """[v8.5 Unified Meta-Router] Directly invoke ANY of the 71 domain tools across all 13 plugin groups
    without loading all schemas into context! Examples:
      invoke_tool(tool="pip_monitor", args={"action": "start", "title_keyword": "记事本"})
      invoke_tool(tool="task_scratchpad", args={"action": "init", "goal": "日报同步", "steps": ["读表", "写文"]})
      invoke_tool(tool="skill_macro", args={"action": "run", "name": "daily_report", "params": {"title": "周报"}})
      invoke_tool(tool="fast_verify", args={"goal": "确认已保存成功", "expect_text": "已保存"})
    """
    merged: dict[str, Any] = {}
    if args_json:
        try:
            parsed = json.loads(args_json)
            if isinstance(parsed, dict):
                merged.update(parsed)
            else:
                return {"ok": False, "error": "args_json must decode to a JSON object"}
        except Exception as e:
            return {"ok": False, "error": f"Invalid args_json: {e}"}
    if isinstance(args, dict):
        merged.update(args)
    return REGISTRY.invoke(tool_name=tool, args=merged)


def privacy_guard(
    action: str = "status",
    rule_kind: str = "title",
    value: str = "",
    test_text: str = "",
    block_incognito: Optional[bool] = None,
) -> dict[str, Any]:
    """[v8.5 Capture-Layer Privacy Guard] Inspect/customize capture-layer window blacklist & test secret redaction.

    - action='status': view hard-protected OS/vault rules + custom rules
    - action='add_rule' / 'remove_rule': customize `rule_kind='title'|'process'` blacklist (`value='...'`)
    - action='test_text': preview how capture-layer redaction sanitizes `test_text`
    (Hard OS UAC / Credential / Password Manager protections can never be disabled.)
    """
    act = (action or "status").strip().lower()
    if act == "test_text":
        red, tags = _pg.redact_text(test_text)
        return {"ok": True, "redacted": bool(tags), "tags": tags, "output": red}
    if act in ("add_rule", "remove_rule") or block_incognito is not None:
        return _pg.update_privacy_policy(action=act, rule_kind=rule_kind, value=value, block_incognito=block_incognito)
    return {"ok": True, "policy": _pg.get_privacy_policy()}


REGISTRY.register(list_tool_groups, group="meta", resident=True)
REGISTRY.register(manage_tool_groups, group="meta", resident=True)
REGISTRY.register(invoke_tool, group="meta", resident=True)
REGISTRY.register(privacy_guard, group="meta", resident=True)

# Backward-compatible module-level exports for direct Python callers & test suites
for _tname, _tentry in REGISTRY.tools.items():
    globals()[_tname] = _tentry.fn


def _selftest() -> dict[str, Any]:
    info = REGISTRY.get_fn("desktop_info")()
    info["loaded_plugins"] = LOADED_PLUGINS
    info["mounted_tool_names"] = [n for n, e in REGISTRY.tools.items() if e.mounted]
    info["transports_supported"] = ["stdio", "streamable-http"]
    try:
        from kernel import native_accel
        info["native_accel"] = native_accel.accel_status()
    except Exception:
        pass
    return info


def build_streamable_http_asgi(
    mcp_path: str = "/mcp",
    auth_token: str = "",
    host: str = "127.0.0.1",
    allowed_hosts: Optional[list[str]] = None,
) -> Any:
    """Wrap FastMCP's native Streamable HTTP ASGI app with Bearer-token auth + `/health` telemetry endpoint."""
    from mcp.server.transport_security import TransportSecuritySettings
    from starlette.responses import JSONResponse

    mcp.settings.streamable_http_path = mcp_path if mcp_path.startswith("/") else f"/{mcp_path}"
    is_loopback = host.strip().lower() in ("127.0.0.1", "localhost", "::1")
    clean_hosts = [h.strip() for h in (allowed_hosts or []) if h.strip()]
    if clean_hosts:
        mcp.settings.transport_security = TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=list(dict.fromkeys(["127.0.0.1:*", "localhost:*", *clean_hosts])),
        )
    elif not is_loopback:
        # Non-loopback binds always enforce mandatory Bearer token auth; disable localhost-only Host lock
        # so authenticated remote LAN/VPN clients don't hit 421 Invalid Host header!
        mcp.settings.transport_security = TransportSecuritySettings(enable_dns_rebinding_protection=False)
    else:
        mcp.settings.transport_security = TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=["127.0.0.1:*", "localhost:*", "[::1]:*"],
        )

    base_app = mcp.streamable_http_app()

    async def asgi_wrapper(scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") == "http":
            path = str(scope.get("path") or "")
            if path == "/health":
                st = REGISTRY.stats()
                resp = JSONResponse({
                    "ok": True,
                    "service": "gemini-desktop-control",
                    "version": "v8.5-production",
                    "transport": "streamable-http",
                    "mcp_path": mcp.settings.streamable_http_path,
                    "auth_required": bool(auth_token),
                    "tools_total": st["total_registered_tools"],
                    "tools_mounted": st["mounted_mcp_tools"],
                    "schema_reduction_pct": st["schema_reduction_pct"],
                })
                await resp(scope, receive, send)
                return

            if auth_token:
                hdrs = {k.decode("latin1").lower(): v.decode("latin1") for k, v in (scope.get("headers") or [])}
                auth_v = hdrs.get("authorization", "")
                expected = f"Bearer {auth_token}"
                if not hmac.compare_digest(auth_v, expected):
                    resp = JSONResponse(
                        {"ok": False, "error": "Unauthorized: valid 'Authorization: Bearer <token>' header required."},
                        status_code=401,
                    )
                    await resp(scope, receive, send)
                    return

        await base_app(scope, receive, send)

    return asgi_wrapper


def run_streamable_http(
    host: str = "127.0.0.1",
    port: int = 8765,
    mcp_path: str = "/mcp",
    token: str = "",
    allowed_hosts: Optional[list[str]] = None,
) -> None:
    """Start MCP Streamable HTTP server via uvicorn with automatic non-loopback Bearer token protection."""
    import uvicorn

    eff_token = (token or os.environ.get("DESKTOP_CONTROL_HTTP_TOKEN") or "").strip()
    is_loopback = host.strip().lower() in ("127.0.0.1", "localhost", "::1")
    if not is_loopback and not eff_token:
        eff_token = secrets.token_urlsafe(24)
        sys.stderr.write(
            f"[desktop-control] Non-loopback bind ({host}) detected without --http-token; "
            f"auto-generated session Bearer token: {eff_token}\n"
        )
        sys.stderr.flush()

    app = build_streamable_http_asgi(mcp_path=mcp_path, auth_token=eff_token, host=host, allowed_hosts=allowed_hosts)
    sys.stderr.write(
        f"[desktop-control v8.5] MCP Streamable HTTP listening on http://{host}:{port}{mcp_path} "
        f"(health: /health, auth={'Bearer' if eff_token else 'loopback-open'})\n"
    )
    sys.stderr.flush()
    uvicorn.run(app, host=host, port=int(port), log_level="warning")


def main(argv: Optional[list[str]] = None) -> None:
    parser = argparse.ArgumentParser(
        prog="gemini-desktop-control",
        description="Windows Glass-Box, Muscle Memory & Golden Channels Desktop Control MCP Server (v8.5)",
    )
    parser.add_argument("--selftest", action="store_true", help="Print microkernel JSON telemetry and exit")
    parser.add_argument("--all-tools", action="store_true", help="Expose all 75 tools flat instead of 16 resident schemas")
    parser.add_argument("--http", action="store_true", help="Run over MCP Streamable HTTP transport instead of stdio")
    parser.add_argument("--transport", choices=["stdio", "streamable-http"], default="stdio", help="MCP transport mode")
    parser.add_argument("--host", default="127.0.0.1", help="HTTP bind host (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8765, help="HTTP bind port (default: 8765)")
    parser.add_argument("--path", default="/mcp", help="Streamable HTTP endpoint path (default: /mcp)")
    parser.add_argument("--http-token", default="", help="Bearer token for Streamable HTTP auth (or DESKTOP_CONTROL_HTTP_TOKEN)")
    parser.add_argument("--allowed-hosts", default="", help="Comma-separated allowed Host headers for DNS rebinding protection")
    parser.add_argument("--tray", action="store_true", help="Launch lightweight native Win32 system tray icon")
    args = parser.parse_args(argv)

    if args.all_tools and not REGISTRY.expose_all:
        REGISTRY.expose_all = True
        REGISTRY.activate_groups(["all"])

    if args.selftest:
        print(json.dumps(_selftest(), ensure_ascii=False, indent=2))
        return

    tray = None
    if args.tray:
        try:
            from tray_icon import DesktopControlTray
            ep = f"http://{args.host}:{args.port}{args.path}" if (args.http or args.transport == "streamable-http") else "stdio"
            tray = DesktopControlTray(ctx=CTX, http_endpoint=ep)
            tray.start()
        except Exception as e:
            sys.stderr.write(f"[desktop-control] System tray skipped: {e}\n")

    try:
        if args.http or args.transport == "streamable-http":
            ah = [x.strip() for x in (args.allowed_hosts or "").split(",") if x.strip()]
            run_streamable_http(host=args.host, port=args.port, mcp_path=args.path, token=args.http_token, allowed_hosts=ah)
        else:
            mcp.run()
    finally:
        if tray is not None:
            try:
                tray.stop()
            except Exception:
                pass
        try:
            CTX.stop_overlay()
        except Exception:
            pass
        try:
            from kernel.event_bus import EVENT_BUS
            EVENT_BUS.stop()
        except Exception:
            pass


if __name__ == "__main__":
    main()
