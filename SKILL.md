---
name: desktop-control
description: >
  Windows 微内核「玻璃盒 × 肌肉记忆 × 黄金通道」自主桌面操作系统引擎（desktop-control v8.0）——
  微内核 + 13 大插件组（75 工具收束为 16 个精简常驻 MCP Schema，体积直降 78.7%）+ 独立 140FPS 渲染与低帧率画中画（PiP）守护进程 + 四源同构 `ElementIR`（UIA/OCR/CDP/图标）+ 采集层隐私黑名单与像素脱敏：
  ① 玻璃盒与人机接力（`glass_box` 组）：角落低帧率（2–6 FPS）磨砂画中画实时监控后台被遮挡窗口（自动避让鼠标 + 隐私自动遮罩 + 进度条同步），配合「一碰即停、松手续跑」同窗状态机（动目标窗口瞬间暂停并隐藏虚拟光标，松手或移开鼠标后倒计时丝滑续跑，绝不误停也不中断任务）；
  ② 肌肉记忆与任务板（`memory` 组）：持久化跨窗口状态板 `task_scratchpad`（同步进度到 PiP 与灵动岛、跨窗传递脱敏 KV 数据与窗口别名）+ 技能轨迹自动沉淀引擎 `skill_macro`（把跑通的多步复杂流程参数化固化为 **0-Token 确定性微脚本**，本地一键零规划回放且全链路继承隐私/风控/人机接力）；
  ③ 大小模型协同侧车（`synergy` 组）：`fast_verify` / `fast_extract` 按 **S0 本地零 Token 确定性断言 → S1 本地小模型（Ollama/LM Studio）→ S2 云端极速 Flash-Lite** 三级级联，把局部校验与高噪文本提炼甩给极速小模型，大幅节省旗舰模型额度；
  ④ 四大黄金通道（v7.5）：Tier 0.5 CDP 浏览器/Electron 直通桥、Tier 0.25 四级风控受控 PowerShell 快车道、Win32 `SetWinEventHook` 0% 轮询事件总线、可选离线本地无字图标检测器，并完整保留 Tier 0 活体 Office/WPS COM、五级零抢鼠投递、认知内容价值自纠 HITL 与通用跨软件行内真拼音 1px 跟随虚拟输入法。
  不要用于：普通网页浏览（无本地调试诉求时优先内置 browser 子代理）、带内核级反作弊的联机竞技网游。
---

# Windows 自主桌面操作系统引擎指南（desktop-control v8.0）

## 一、v8.0 架构全景（Glass-Box × Muscle Memory × Golden Channels）

```
desktop-control/
├── server.py               # ~160 行微内核启动器（默认仅挂载 16 核心+元路由工具，75 工具体积 -78.7%）
├── kernel/
│   ├── element_ir.py       # 统一 ElementIR（e* UIA / o* OCR / c* CDP / i* 图标四源同构）
│   ├── privacy_guard.py    # 采集层隐私硬拦截（UAC/密码库/收银台/URL）+ 紧凑框像素打码 + TTL 进程缓存
│   ├── event_bus.py        # Win32 SetWinEventHook OS 事件驱动总线（0% 空闲 CPU，毫秒级唤醒）
│   ├── copilot_handoff.py  # 「一碰即停、松手续跑」同窗人机接力状态机
│   ├── context.py          # 可注入 RuntimeContext
│   └── registry.py         # 13 大插件组热挂载/卸载 + 统一元路由 + 自动轨迹录制包装器
├── renderer/
│   ├── overlay_daemon.py   # 独立 140FPS 极光 + 角落低帧率 PiP 画中画渲染守护进程
│   └── overlay_client.py   # 0.05ms 本机 UDP 零锁 IPC 客户端
├── memory/
│   ├── scratchpad.py       # 跨窗口持久化任务状态板（task_scratchpad）
│   └── skill_macros.py     # 自动轨迹录制、参数化蒸馏与 0-Token 确定性微脚本回放（skill_macro）
├── synergy/
│   └── fast_verifier.py    # S0 确定性零 Token -> S1 本地小模型 -> S2 Gemini Flash-Lite 协同侧车
├── cdp_bridge.py           # Tier 0.5 CDP 浏览器 & Electron 直通桥（含原生 isTrusted 鼠标事件）
├── fast_lane.py            # Tier 0.25 受控 PowerShell 与文件/系统快车道（四级风控 + 反混淆 + 回收站）
├── icon_detector.py        # [可选] 离线中值背景减除 + 光环一致性无字图标检测器（1080p ~84ms）
└── plugins/                # 13 大模块化插件组（71 领域工具 + 4 内核路由工具 = 75 工具）
```

## 二、v8.0 新增核心工作流

1. **开启玻璃盒监控与人机接力**：
   - `invoke_tool("pip_monitor", {"action": "start", "title_keyword": "记事本", "corner": "bottom_right", "fps": 3.5})`（或在 `start_session(enable_pip=True)` 一键开启）
   - `invoke_tool("copilot_handoff", {"action": "configure", "resume_idle_sec": 1.2})`：你在绑定窗口里一动鼠标/点击/打字立刻「一碰即停」，松手或移开鼠标后自动倒计时「松手续跑」；你在其他窗口干活则绝不打断 AI。
2. **跨窗口状态板 + 0-Token 技能微脚本沉淀**：
   - 跨多窗口协作前调用 `invoke_tool("task_scratchpad", {"action": "init", "goal": "...", "steps": [...]})`，每步进度会自动同步到角落 PiP 进度条，跨窗数据用 `set_kv` / `get_kv` 安全传递。
   - 复杂流程跑通后，调用 `invoke_tool("skill_macro", {"action": "distill", "name": "daily_sync", "params_map": {"示例标题": "title"}})` 固化为 0-Token 确定性微脚本；下次只需 `invoke_tool("skill_macro", {"action": "run", "name": "daily_sync", "params": {"title": "周报"}})`，全部步骤本地零规划直跑！
3. **大小模型协同省额度**：
   - 做完动作后优先调用 `invoke_tool("fast_verify", {"goal": "...", "expect_text": "..."})`（优先走 S0 本地 0 Token 断言；无确定性断言时自动走 S1 本地小模型或 S2 `gemini-3.5-flash-lite`）；
   - 遇到冗长 UIA/OCR/日志正文时，先用 `invoke_tool("fast_extract", {"instruction": "...", "title_keyword": "..."})` 让极速小模型提炼出紧凑 JSON 再交回旗舰模型决策。

## 三、红线与安全底线
- 采集层隐私护栏、快车道四级风控与反混淆拦截对所有通道、微脚本回放和小模型侧车**全量生效且不可绕过**；
- `fast_verify` / `fast_extract` 支持 `local_only=True` 彻底零外网模式；
- 严禁用于带内核级反作弊的联机竞技网游；`ESC` 随时全局急停。
