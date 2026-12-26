#!/usr/bin/env python3
"""Microkernel Plugin Registry, Dynamic Tool Groups & Unified Meta-Router (desktop-control v7.0).

Consolidates 53 flat MCP tool schemas into:
  - 12 Core Resident Tools (mounted at boot, covering ~95% of daily desktop tasks)
  - 4 Meta-Router / Group / Privacy Control Tools (`list_tool_groups`, `manage_tool_groups`,
    `invoke_tool`, `privacy_guard`)
  - 6 Dynamic Plugin Tool Groups (`vision`, `input`, `window`, `hitl_extra`, `office`, `creative`)
    holding all 41 specialized tools:
      * 100% callable instantaneously via `invoke_tool(tool="...", args={...})` with zero schema bloat
      * Dynamically mountable/unmountable on FastMCP at runtime via `manage_tool_groups(...)`
      * Flat legacy exposure still available via `--all-tools` or `DESKTOP_CONTROL_EXPOSE_ALL=1`
"""
from __future__ import annotations

from dataclasses import dataclass, field
import inspect
import time
from typing import Any, Callable, Optional


@dataclass
class ToolEntry:
    name: str
    fn: Callable[..., Any]
    group: str
    resident: bool
    summary: str
    signature: str
    mounted: bool = False
    call_count: int = 0


@dataclass
class GroupMeta:
    name: str
    title: str
    description: str
    active: bool = False
    tools: list[str] = field(default_factory=list)


GROUP_DEFINITIONS: dict[str, tuple[str, str]] = {
    "core": ("核心常驻工具", "会话生命周期、窗口绑定、ElementIR 三模态感知、统一元素操控、通用虚拟输入法与认知自纠 HITL"),
    "meta": ("微内核路由与隐私控制", "工具组发现、动态挂载/卸载、全量 53 工具统一元路由与采集层隐私黑名单管理"),
    "vision": ("视觉定位、SoM、WinRT OCR 与调色探针", "Set-of-Mark 标注点击、离线 WinRT OCR、后台穿透截图、局部精微放大、色彩直方图与视觉等待"),
    "input": ("底层键鼠、后台投递、UIA 读文与剪贴板", "零光标后台点击/触控拖拽/滚轮、坐标键鼠、UIA 遍历与触发、多屏读文划选及隐私脱敏剪贴板"),
    "window": ("多屏与窗口编排雷达", "多显示器枚举、无打扰贴边分屏/缩放与进程模态弹窗雷达"),
    "hitl_extra": ("撤销快照与事务回滚检查点", "内存无损快照撤销恢复（undo_redo）与文件/剪贴板事务级检查点（task_checkpoint）"),
    "office": ("Tier-0 活体 Office / WPS & 资源管理器 COM 直通桥", "零点击读写活体 Excel/WPS 表格、Word/WPS 文字、PPT/WPS 演示与资源管理器实时标签页"),
    "cdp": ("Tier-0.5 CDP 浏览器与 Electron 直通桥", "零抢焦点直连 Edge/Chrome/Electron DOM、Shadow DOM 与 iframe，支持 c* ElementIR 观测、后台点击/填表与 JS 求值"),
    "fast_lane": ("Tier-0.25 受控 PowerShell 与文件/系统快车道", "四级风控受控 PowerShell、回收站安全删、自动备份写盘、Zip-Slip 防护与脱敏进程/端口/文件直查"),
    "events": ("Win32 SetWinEventHook 事件驱动监听", "0% 轮询占用的 OS 级窗口/弹窗/标题/焦点/值变化事件流监听与毫秒级唤醒等待"),
    "icon_vision": ("可选轻量级本地无字图标检测插件", "离线 OpenCV 形态学+光环一致性 / 可选 ONNX 图标检测与多尺度模板匹配，消灭无字图标盲区（输出 i* ElementIR）"),
    "creative": ("单机游戏硬件扫描码、3D 视口与复合宏序列", "100 键硬件扫描码长按、S 曲线 3D 相对视角、Blender/LR 修饰键视口拖拽与 25 步低延迟动作序列"),
}


def _compact_signature(fn: Callable[..., Any]) -> str:
    try:
        sig = inspect.signature(fn)
        parts = []
        for pname, p in sig.parameters.items():
            if p.default is inspect.Parameter.empty:
                parts.append(pname)
            else:
                parts.append(f"{pname}={p.default!r}")
        return f"({', '.join(parts)})"
    except Exception:
        return "()"


def _first_doc_line(fn: Callable[..., Any]) -> str:
    doc = (inspect.getdoc(fn) or "").strip()
    if not doc:
        return ""
    return doc.splitlines()[0].strip()[:140]


class MicrokernelRegistry:
    """Central plugin registry, dynamic FastMCP tool-group manager, and meta-router."""

    def __init__(self, mcp: Any, expose_all: bool = False):
        self.mcp = mcp
        self.expose_all = bool(expose_all)
        self.tools: dict[str, ToolEntry] = {}
        self.groups: dict[str, GroupMeta] = {
            name: GroupMeta(name=name, title=title, description=desc, active=(name in ("core", "meta") or expose_all))
            for name, (title, desc) in GROUP_DEFINITIONS.items()
        }

    def register(
        self,
        fn: Callable[..., Any],
        group: str,
        resident: bool = False,
        name: Optional[str] = None,
    ) -> Callable[..., Any]:
        tool_name = name or fn.__name__
        if group not in self.groups:
            self.groups[group] = GroupMeta(name=group, title=group, description="", active=(resident or self.expose_all))

        entry = ToolEntry(
            name=tool_name,
            fn=fn,
            group=group,
            resident=bool(resident),
            summary=_first_doc_line(fn),
            signature=_compact_signature(fn),
            mounted=False,
        )
        self.tools[tool_name] = entry
        if tool_name not in self.groups[group].tools:
            self.groups[group].tools.append(tool_name)

        if resident or self.expose_all:
            self._mount_entry(entry)
        return fn

    def _mount_entry(self, entry: ToolEntry) -> bool:
        if entry.mounted:
            return False
        try:
            self.mcp.add_tool(entry.fn, name=entry.name, description=inspect.getdoc(entry.fn) or entry.summary)
            entry.mounted = True
            return True
        except Exception:
            return False

    def _unmount_entry(self, entry: ToolEntry) -> bool:
        if not entry.mounted or entry.resident:
            return False
        try:
            self.mcp.remove_tool(entry.name)
            entry.mounted = False
            return True
        except Exception:
            return False

    def activate_groups(self, group_names: list[str]) -> dict[str, Any]:
        mounted_now: list[str] = []
        unknown: list[str] = []
        for gname in group_names:
            key = (gname or "").strip().lower()
            if key == "all":
                for gk, gm in self.groups.items():
                    gm.active = True
                    for tn in gm.tools:
                        if self._mount_entry(self.tools[tn]):
                            mounted_now.append(tn)
                continue
            gm = self.groups.get(key)
            if not gm:
                unknown.append(gname)
                continue
            gm.active = True
            for tn in gm.tools:
                if self._mount_entry(self.tools[tn]):
                    mounted_now.append(tn)
        return {
            "ok": len(unknown) == 0,
            "action": "activate",
            "mounted_tools": mounted_now,
            "unknown_groups": unknown,
            "stats": self.stats(),
        }

    def deactivate_groups(self, group_names: list[str]) -> dict[str, Any]:
        unmounted_now: list[str] = []
        protected: list[str] = []
        unknown: list[str] = []
        for gname in group_names:
            key = (gname or "").strip().lower()
            if key in ("core", "meta"):
                protected.append(key)
                continue
            if key == "all":
                for gk, gm in self.groups.items():
                    if gk in ("core", "meta"):
                        continue
                    gm.active = False
                    for tn in gm.tools:
                        if self._unmount_entry(self.tools[tn]):
                            unmounted_now.append(tn)
                continue
            gm = self.groups.get(key)
            if not gm:
                unknown.append(gname)
                continue
            gm.active = False
            for tn in gm.tools:
                if self._unmount_entry(self.tools[tn]):
                    unmounted_now.append(tn)
        return {
            "ok": len(unknown) == 0,
            "action": "deactivate",
            "unmounted_tools": unmounted_now,
            "protected_groups": protected,
            "unknown_groups": unknown,
            "stats": self.stats(),
        }

    def list_groups(self, group: str = "") -> dict[str, Any]:
        key = (group or "").strip().lower()
        if key:
            gm = self.groups.get(key)
            if not gm:
                return {"ok": False, "error": f"Unknown tool group '{group}'", "available_groups": list(self.groups.keys())}
            return {
                "ok": True,
                "group": gm.name,
                "title": gm.title,
                "description": gm.description,
                "active": gm.active,
                "tools": [
                    {
                        "name": tn,
                        "signature": self.tools[tn].signature,
                        "mounted": self.tools[tn].mounted,
                        "summary": self.tools[tn].summary,
                    }
                    for tn in gm.tools
                ],
            }

        summary = []
        for gm in self.groups.values():
            summary.append({
                "group": gm.name,
                "title": gm.title,
                "description": gm.description,
                "active": gm.active,
                "tool_count": len(gm.tools),
                "mounted_count": sum(1 for tn in gm.tools if self.tools[tn].mounted),
                "tools": list(gm.tools),
            })
        return {"ok": True, "stats": self.stats(), "groups": summary}

    def invoke(self, tool_name: str, args: Optional[dict[str, Any]] = None) -> Any:
        """Unified Meta-Router: invoke ANY registered tool across all 6 plugin groups without schema bloat."""
        key = (tool_name or "").strip()
        entry = self.tools.get(key)
        if entry is None:
            # Soft suggestion for near-matches
            low = key.lower()
            near = [n for n in self.tools if low in n.lower()][:6]
            return {
                "ok": False,
                "error": f"Tool '{tool_name}' not found in microkernel registry.",
                "suggestions": near,
                "hint": "Call list_tool_groups() to inspect all registered plugins & tool names.",
            }

        kwargs = dict(args or {})
        sig = inspect.signature(entry.fn)
        valid_params = set(sig.parameters.keys())
        has_varkw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values())
        if not has_varkw:
            unknown_args = [k for k in kwargs if k not in valid_params]
            if unknown_args:
                return {
                    "ok": False,
                    "error": f"Unknown arguments for '{key}': {unknown_args}",
                    "expected_signature": f"{key}{entry.signature}",
                }

        t0 = time.perf_counter()
        entry.call_count += 1
        try:
            res = entry.fn(**kwargs)
        except TypeError as e:
            return {
                "ok": False,
                "error": f"Argument mismatch invoking '{key}': {e}",
                "expected_signature": f"{key}{entry.signature}",
            }
        except Exception as e:
            return {"ok": False, "error": f"Tool '{key}' raised {type(e).__name__}: {e}"}

        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 1)
        if isinstance(res, dict):
            return {**res, "_routed": {"tool": key, "group": entry.group, "elapsed_ms": elapsed_ms}}
        return {"ok": True, "result": res, "_routed": {"tool": key, "group": entry.group, "elapsed_ms": elapsed_ms}}

    def get_fn(self, tool_name: str) -> Callable[..., Any]:
        return self.tools[tool_name].fn

    def stats(self) -> dict[str, Any]:
        total = len(self.tools)
        mounted = sum(1 for e in self.tools.values() if e.mounted)
        resident = sum(1 for e in self.tools.values() if e.resident)
        active_groups = [g.name for g in self.groups.values() if g.active]
        savings = round((1.0 - (mounted / max(1, total))) * 100.0, 1)
        return {
            "total_registered_tools": total,
            "mounted_mcp_tools": mounted,
            "resident_core_tools": resident,
            "dynamic_routable_tools": total - resident,
            "schema_reduction_pct": savings,
            "active_groups": active_groups,
            "expose_all_mode": self.expose_all,
        }
