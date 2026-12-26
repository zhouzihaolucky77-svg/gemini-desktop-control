#!/usr/bin/env python3
"""Windows Desktop Control MCP Server v8.0 — Glass-Box, Muscle Memory & Golden Channels Microkernel.

Architecture Highlights (v8.0 on v7.5 Golden Channels + v7.0 Microkernel):
  1. Glass-Box & Co-Pilot Handoff (`glass_box` group + standalone `overlay_daemon.py` PiP):
     - Corner Low-FPS frosted-glass PiP monitor showing live background window frames (privacy-shielded,
       mouse-hover auto-dodge, zero focus steal) + real-time "Touch-to-Pause / Release-to-Resume" handoff.
  2. Muscle Memory (`memory` group: `task_scratchpad` + `skill_macro`):
     - Persistent cross-window Mission Control Scratchpad synced to PiP progress + automatic trajectory
       distillation into parameterized 0-Token deterministic micro-scripts replayed locally with full safety.
  3. Big-Small Model Synergy (`synergy` group: `fast_verify`, `fast_extract`, `synergy_status`):
     - 3-tier cascade: S0 Local Deterministic (0 tokens, $0) -> S1 Local Ollama/LM Studio -> S2 Gemini Flash-Lite.
  4. Golden Channels (v7.5) & Microkernel Foundation (v7.0):
     - Tier 0.5 CDP Browser/Electron Bridge, Tier 0.25 Governed PowerShell Fast Lane, OS-level Win32
       `SetWinEventHook` Event Bus, Optional Local Icon Detector, Unified `ElementIR`, Capture-Layer Privacy.
  5. Lean Context Surface (`kernel/registry.py`):
     - Default MCP exposure stays at ONLY 16 lean resident schemas out of 75 total tools (-78.7% schema tokens!)
       while all 71 domain tools across 13 plugin groups are callable via `invoke_tool` or hot-mountable!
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
    """[v8.0 Meta-Router] List all 13 plugin tool groups (`glass_box`, `memory`, `synergy`, `cdp`, `fast_lane`,
    `events`, `icon_vision`, `office`, `vision`, `input`, `window`, `hitl_extra`, `creative`), activation states & signatures.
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
    """[v8.0 Unified Meta-Router] Directly invoke ANY of the 71 domain tools across all 13 plugin groups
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
