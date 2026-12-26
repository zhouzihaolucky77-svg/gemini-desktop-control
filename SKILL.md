---
name: desktop-control
description: >
  Windows 微内核黄金通道桌面操作系统引擎（desktop-control v7.5 Golden Channels）——微内核 + 10 大插件组 + 独立 140FPS 渲染守护进程 + 统一 ElementIR（UIA/OCR/CDP/图标四源同构）+ 采集层隐私黑名单与像素脱敏 + Win32 SetWinEventHook 事件驱动总线：
  默认仍仅常驻暴露 16 个精简 MCP 工具（12 核心常驻 + 4 元路由/工具组/隐私控制，Schema 体积直降 76.5%），其余 52 个专项工具按 10 大插件组（`vision` / `input` / `window` / `hitl_extra` / `office` / `cdp` / `fast_lane` / `events` / `icon_vision` / `creative`）收束，通过 `invoke_tool(tool, args)` 零膨胀直调或 `manage_tool_groups(action="activate", groups=[...])` 运行时按需挂载（`--all-tools` 保留全量兼容）。
  补齐四大桌面“黄金通道”：① Tier 0.5 CDP 浏览器 & Electron 直通桥（原生吃透 Light DOM + Open Shadow DOM + 同源 iframe，输出 `c*` ElementIR，零焦点窃取秒级点击/填表/求值，带 URL+标题双层隐私拦截）；② Tier 0.25 受控 PowerShell 与文件/系统快车道（四级风控硬红线、回收站安全删、写盘自动快照备份、Zip-Slip 防护、全输出脱敏）；③ OS 级 Win32 `SetWinEventHook` 事件驱动监听总线（替代 `wait_for_state_change` / 弹窗等待的高频轮询，0% 空闲 CPU + 毫秒级唤醒）；④ 可选轻量级本地无字图标检测插件（零下载 OpenCV 形态学+光环一致性 + 可选 ONNX 双后端与多尺度模板匹配，输出 `i*` ElementIR，消灭无字图标盲区）。
  同时完整保留 Tier 0 活体 Office/WPS/资源管理器 COM、五级零抢鼠投递金字塔、认知内容价值自纠 HITL 与跟随 Windows 系统主题决策卡、以及通用跨软件行内真拼音 1px 跟随虚拟输入法。
  不要用于：普通网页浏览（无本地调试诉求时优先内置 browser 子代理）、带内核级反作弊的联机竞技网游。
---

# Windows 微内核黄金通道操控指南（desktop-control v7.5 Golden Channels）

## 一、v7.5 分层架构与四大“黄金通道”

```
desktop-control/
├── server.py               # ~160 行微内核启动器（默认仅挂载 16 个核心+元路由工具，Schema 体积 -76.5%）
├── kernel/
│   ├── element_ir.py       # 统一 ElementIR / WindowSnapshotIR（e* UIA / o* OCR / c* CDP / i* 图标同构）
│   ├── privacy_guard.py    # 采集层隐私黑名单（硬阻断 UAC/密码库/收银台 + 精准紧凑框像素模糊 + 全链路脱敏）
│   ├── event_bus.py        # Win32 SetWinEventHook OS 事件总线（独立消息泵线程 + Condition 0% CPU 唤醒）
│   ├── context.py          # 可注入 RuntimeContext（窗口绑定、事件驱动几何同步、同窗礼让、独立渲染客户端）
│   └── registry.py         # 微内核插件注册表 + 10 大动态工具组热挂载/卸载 + 统一元路由
├── renderer/
│   ├── overlay_daemon.py   # 独立 140FPS Win32 渲染守护进程（含父进程心跳自愈，绝不残留僵尸层）
│   └── overlay_client.py   # 0.05ms 本机 UDP 零锁 IPC 视觉编排客户端
├── cdp_bridge.py           # Tier 0.5 CDP 浏览器 & Electron 直通桥引擎（DOM + Shadow DOM + Iframe）
├── fast_lane.py            # Tier 0.25 受控 PowerShell & 原生文件/系统快车道（四级风控 + 回收站 + 快照）
├── icon_detector.py        # 可选轻量级本地图标检测器（OpenCV 形态学+光环一致性 + 可选 ONNX + 模板匹配）
└── plugins/                # 10 大模块化插件（64 领域工具 + 4 内核路由工具 = 68 工具）
    ├── core_session.py     # 会话、窗口绑定、多屏与弹窗雷达
    ├── perception.py       # ElementIR 融合（含事件驱动 wait_for_state_change 与可选 include_icons）
    ├── actions.py          # 统一 act_element（无缝路由 e*/o*/c*/i*）、通用虚拟输入法与零光标后台键鼠
    ├── hitl_edit.py        # 认知内容价值删除/自纠重写、系统主题决策卡、无损快照撤销与事务检查点
    ├── office_native.py    # Tier-0 活体 Excel/WPS、Word/WPS、PPT/WPS 与资源管理器 COM 直通桥
    ├── cdp_bridge.py       # Tier-0.5 CDP 发现、观察、后台操控与受控 JS 求值 (`cdp` 组)
    ├── fast_lane.py        # Tier-0.25 受控 PowerShell、原生文件操作与系统遥测 (`fast_lane` 组)
    ├── event_watch.py      # Win32 SetWinEventHook 零轮询事件等待与事件流查询 (`events` 组)
    ├── icon_vision.py      # [可选插件] 离线无字图标检测与模板匹配 (`icon_vision` 组)
    └── pro_creative.py     # 100 键硬件扫描码、3D 相对视角、视口精调与 25 步低延迟序列
```

## 二、黄金通道实战选路优先级（快、准、稳、零打扰）

| 场景 | 优先通道 | 推荐调用方式 |
| :--- | :--- | :--- |
| **文件列表/检索/读写/压缩/回收站删除、进程与端口查询** | **Tier 0.25 受控快车道** | `invoke_tool("file_fast_op", ...)` / `invoke_tool("system_fast_op", ...)` / `invoke_tool("ps_fast_run", ...)`（10–80ms 秒杀 10 步资源管理器点击） |
| **活体 Office / WPS / 资源管理器标签页** | **Tier 0 原生 COM 桥** | `invoke_tool("office_excel"|"office_word"|"office_ppt"|"explorer_live_state", ...)` |
| **开启调试端口的 Edge/Chrome 网页与 Electron 软件** | **Tier 0.5 CDP 直通桥** | `invoke_tool("cdp_discover")` → `invoke_tool("cdp_observe")` → `act_element(ref="c3", ...)` 或 `invoke_tool("cdp_act", ...)` |
| **等待窗口/弹窗/标题/控件值变化** | **Win32 SetWinEventHook** | `invoke_tool("wait_desktop_event", {"event_types": ["modal", "ui_mutation"]})` 或 `invoke_tool("wait_for_state_change")`（已切换为事件驱动） |
| **无字图标工具栏（Blender/LR/QQ/微信/Electron 盲区）** | **可选本地图标检测插件** | `invoke_tool("detect_icons", {"title_keyword": "..."})` 或 `observe_window(..., include_icons="auto")` → `act_element(ref="i2")` |
| **记事本/通用输入框写字或清空重写** | **单轮极速核心工具** | `correct_and_rewrite(..., title_keyword=..., bring_to_front=True, auto_end=True)` 或 `type_text(...)` |

## 三、安全、隐私与反作弊红线
1. **采集层隐私硬护栏**：UAC / Windows 安全中心 / 密码管理器 / 支付收银台 / 银行钱包 URL 采集前硬拦截；紧凑密码框像素模糊打码；所有 UIA / OCR / CDP / Fast-Lane / 剪贴板 / WinEvent 输出经统一脱敏引擎过滤。
2. **受控快车道四级风控**：`hard_deny`（混淆编码命令、`iex (irm ...)`、清盘、关 Defender/防火墙、删系统目录）无条件封杀；`mutating` 需 `allow_write=True`；`destructive` 需双确认，文件写覆盖自动生成 `task_checkpoint` 备份，删除默认进 Windows 回收站。
3. **可选图标插件开关**：默认自动启用 OpenCV 零下载引擎；放入 `models/icon_detect.onnx` 可自动切换 ONNX Runtime 神经检测；设置 `DESKTOP_CONTROL_DISABLE_ICON_VISION=1` 可完全卸载该可选插件。
4. **严禁用于带内核级反作弊的联机竞技网游**；遇到 CAPTCHA 验证码立即停手交由用户处理；`ESC` 随时全局急停。
