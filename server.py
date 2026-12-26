#!/usr/bin/env python3
"""Windows Desktop Control MCP Server v7.5 — Microkernel + Golden Channels + Standalone 140FPS Renderer.

Architecture Highlights (v7.5 Golden Channels on v7.0 Microkernel):
  1. Microkernel + Plugin Directory (`kernel/` + `plugins/`):
     - `server.py` stays a thin ~160-line microkernel bootstrapper; 64 domain tools live in 10 modular plugins.
  2. Standalone 140FPS Renderer Process (`renderer/overlay_daemon.py` + `renderer/overlay_client.py`):
     - Zero rendering code in the MCP server; isolated daemon with parent-PID watchdog & zero-latency UDP IPC.
  3. Golden Channels (v7.5):
     - Tier 0.25 Governed PowerShell & Native File/System Fast Lane (`fast_lane` group)
     - Tier 0.5 CDP Browser & Electron Direct Bridge (`cdp` group, DOM + Shadow DOM `c*` ElementIR)
     - OS-Level Win32 `SetWinEventHook` Event-Driven Bus (`kernel/event_bus.py` + `events` group, 0% idle polling)
     - Optional Lightweight Local Icon Detector (`icon_vision` group, offline OpenCV + optional ONNX `i*` ElementIR)
  4. Unified ElementIR Intermediate Representation (`kernel/element_ir.py`) & Capture-Layer Privacy Guard (`kernel/privacy_guard.py`)
  5. Core Resident Tools + Dynamic Tool Groups / Meta-Router (`kernel/registry.py`):
     - Default MCP surface stays at 16 lean schemas (12 core + 4 meta/group/privacy, cutting schema tokens ~76.5%)
       while keeping all 64 domain tools instantaneously callable via `invoke_tool` or dynamically mountable via
       `manage_tool_groups` (pass `--all-tools` or `DESKTOP_CONTROL_EXPOSE_ALL=1` for flat legacy mode).
"""
from __future__ import annotations

import ctypes
import json
import os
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
    """[v7.5 Meta-Router] List all plugin tool groups (`vision`, `input`, `window`, `hitl_extra`, `office`, `cdp`,
    `fast_lane`, `events`, `icon_vision`, `creative`), their activation state, and compact tool signatures.
    """
    return REGISTRY.list_groups(group=group)


def manage_tool_groups(action: str = "status", groups: Optional[list[str]] = None) -> dict[str, Any]:
    """[v7.0 Dynamic Tool Groups] Dynamically mount or unmount specialized plugin tool groups on MCP at runtime.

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
    """[v7.5 Unified Meta-Router] Directly invoke ANY of the 64 domain tools across all 10 plugin groups
    without loading all schemas into context! Examples:
      invoke_tool(tool="cdp_observe", args={"title_keyword": "GitHub"})
      invoke_tool(tool="file_fast_op", args={"action": "search", "path": "D:\\work", "pattern": "*.pdf"})
      invoke_tool(tool="detect_icons", args={"title_keyword": "Blender"})
      invoke_tool(tool="wait_desktop_event", args={"event_types": ["modal", "title_change"], "timeout": 8})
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
    """[v7.0 Capture-Layer Privacy Guard] Inspect/customize capture-layer window blacklist & test secret redaction.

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
    return info


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        print(json.dumps(_selftest(), ensure_ascii=False, indent=2))
    else:
        mcp.run()
