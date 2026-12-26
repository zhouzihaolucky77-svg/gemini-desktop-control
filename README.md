# Gemini Desktop Control (`gemini-desktop-control`)

> **Windows 微内核「玻璃盒 × 肌肉记忆 × 黄金通道」自主桌面操作系统 MCP Server & Agent Skill（v8.0）**  
> *Glass-Box Corner PiP Monitor · Touch-to-Pause / Release-to-Resume Co-Pilot Handoff · Cross-Window `task_scratchpad` · 0-Token Deterministic `skill_macro` Distillation & Replay · S0/S1/S2 Big-Small Model Synergy · Tier 0.5 CDP Bridge · Tier 0.25 Governed PowerShell Fast Lane · Win32 `SetWinEventHook` Bus · Optional Local Icon Detector · 75 Tools Consolidated into 16 Lean Resident Schemas (`-78.7%` MCP Schema Overhead).*

![Gemini Desktop Control v8.0 10s Showcase](assets/demo_v7_10s.gif)

---

## 🌟 v8.0「玻璃盒与肌肉记忆」三大核心突破

在 v7.0 微内核地基与 v7.5 四大黄金通道之上，v8.0 补齐了自主桌面智能体迈向**可信赖长期共驾**的最后三块拼图——同时让默认 MCP 暴露面**继续保持在 16 个精简工具（75 工具总览，Schema 体积直降 78.7%）**：

- **🪟 玻璃盒监控窗（Corner PiP）×「一碰即停、松手续跑」人机接力（`glass_box` 插件组）**：
  - **角落低帧率画中画（2–6 FPS）**：直接融入独立渲染守护进程（`overlay.py` + `overlay_daemon.py`），零抢焦点、自动避让鼠标悬停、自动遵守采集层隐私遮罩；即便 AI 正在操作被遮挡的后台窗口，你也能在屏幕角落实时看清每一步操作画面与进度条；
  - **「一碰即停、松手续跑」同窗接力状态机（`kernel/copilot_handoff.py`）**：仅在你把鼠标移入、点击或键入**同一个被绑定目标窗口**时瞬间暂停 AI（PiP 与灵动岛切为琥珀金 `✋ 主人接管中` 并隐藏 AI 虚拟光标，**不中断、不丢任务上下文**），松手或移开鼠标 `1.2s` 后自动倒计时平滑续跑；你在其他窗口正常办公/娱乐时 AI 后台全速运转不受影响。
- **🧠 跨窗口任务状态板（`task_scratchpad`）× 0-Token 肌肉记忆微脚本（`skill_macro`）（`memory` 插件组）**：
  - **跨窗口任务状态板（`memory/scratchpad.py`）**：持久化记录多窗口复杂任务目标、分步进度、窗口别名映射与脱敏跨窗 KV 数据，实时将当前步骤与进度条同步到角落 PiP 与灵动岛；
  - **技能轨迹自动沉淀与 0-Token 回放（`memory/skill_macros.py`）**：微内核注册表自动录制已跑通的可回放操作轨迹，通过 `skill_macro(action="distill", params_map=...)` 一键去重并参数化固化为带 `{{var}}` 变量的本地 JSON 微脚本；再次调用 `skill_macro(action="run", ...)` 时本地确定性串行执行全部步骤，**步骤间 0 LLM 规划 Token**，且每一步仍经过统一微内核路由（全量继承隐私硬拦截、快车道四级风控与一碰即停人机接力）。
- **⚖️ 大小模型协同侧车（`synergy` 插件组：`fast_verify` / `fast_extract` / `synergy_status`）**：
  - **三级级联省额度架构（`synergy/fast_verifier.py`）**：高阶规划留给旗舰模型，局部校验与高噪文本提炼按 **S0 本地确定性零 Token 断言（`0ms–40ms / $0`）→ S1 本地小模型（Ollama / LM Studio）→ S2 云端极速小模型（`google-genai` `gemini-3.5-flash-lite`）** 自动分流；
  - 全部外发图像与文本强制过采集层隐私脱敏与密码框像素打码，并支持 `local_only=True` 纯离线零外网模式；内置实时节省额度遥测统计。

---

## 🏛️ v8.0 架构全景图 / Architecture

```
                         ┌────────────────────────────────────────────────┐
                         │         MCP Host (Flagship Planner LLM)        │
                         └───────────────────────┬────────────────────────┘
                                                 │ stdio JSON-RPC (16 Lean Resident Schemas, -78.7%)
                         ┌───────────────────────▼────────────────────────┐
                         │          server.py (v8.0 Microkernel)          │
                         │    12 Core Tools + Meta-Router + Privacy API   │
                         └───┬───────────────────┬────────────────────┬───┘
                             │                   │                    │
       ┌─────────────────────▼────┐   ┌──────────▼───────────┐   ┌────▼──────────────────────────┐
       │   kernel/ Core Layer     │   │  13 Modular Plugins  │   │ renderer/ Standalone 140Hz    │
       │ • element_ir.py (e/o/c/i)│   │   (71 Domain Tools)  │   │ • overlay_client.py (UDP)     │
       │ • privacy_guard.py       │   │ • glass_box (PiP+HO) │   │ • overlay_daemon.py (PID)     │
       │ • event_bus.py (WinEvent)│   │ • memory (Board+0Tok)│   │   └─ overlay.py (140Hz Aurora │
       │ • copilot_handoff.py     │   │ • synergy (S0/S1/S2) │   │      + 3.5FPS PiP + Virt IME) │
       │ • context.py / registry  │   │ • cdp / fast_lane /  │   └───────────────────────────────┘
       └──────────────────────────┘   │   events / icon_vis /│
                                      │   office / vision /  │
                                      │   input / hitl / ... │
                                      └──────────────────────┘
```

---

## 工具面收束一览 / Tool Surface (16 Resident + 13 Dynamic Groups = 75 Tools)

### 1. 默认常驻暴露（16 个工具，Schema 体积 `-78.7%`）

| 分类 | 工具名 | 说明 |
| :--- | :--- | :--- |
| **核心会话 (5)** | `start_session` / `end_session` / `desktop_info` / `list_windows` / `focus_window` | 独立渲染/PiP 与 WinEvent 启停、v8.0 全景遥测、隐私标记窗口列表与无打扰绑定 |
| **ElementIR 感知 (2)** | `observe_window` / `wait_for_settled` | 四源统一 `ElementIR` 原子观测（可选 `include_icons`）与事件增强稳态等待 |
| **统一操控与打字 (2)** | `act_element` / `type_text` | 无缝操控 `e*`/`o*`/`c*`/`i*` 元素与带一碰即停接力的跨软件行内真拼音输入法 |
| **认知自纠 HITL (3)** | `delete_text` / `correct_and_rewrite` / `ask_user_decision` | 内容价值研判、多标签防误清、单轮自纠重写与跟随 Windows 系统主题决策卡 |
| **元路由与隐私 (4)** | `list_tool_groups` / `manage_tool_groups` / `invoke_tool` / `privacy_guard` | 13 大插件组发现、动态热挂载/卸载、全量 71 领域工具元路由与采集层黑名单管理 |

### 2. 十三大动态工具组（共 59 个专项工具，支持 `invoke_tool` 零膨胀直调或动态挂载）

| 工具组 | 工具数 | 包含工具 |
| :--- | :---: | :--- |
| `glass_box` *(v8.0)* | 2 | `pip_monitor`, `copilot_handoff` |
| `memory` *(v8.0)* | 2 | `task_scratchpad`, `skill_macro` |
| `synergy` *(v8.0)* | 3 | `fast_verify`, `fast_extract`, `synergy_status` |
| `cdp` *(v7.5)* | 4 | `cdp_discover`, `cdp_observe`, `cdp_act`, `cdp_eval` |
| `fast_lane` *(v7.5)* | 3 | `ps_fast_run`, `file_fast_op`, `system_fast_op` |
| `events` *(v7.5)* | 2 | `wait_desktop_event`, `event_stream_status` |
| `icon_vision` *(v7.5 可选)* | 2 | `detect_icons`, `find_icon_template` |
| `office` | 4 | `explorer_live_state`, `office_excel`, `office_word`, `office_ppt` |
| `vision` | 12 | `screenshot`, `capture_window`, `annotated_screenshot`, `click_mark`, `ocr_find`, `ocr_click`, `inspect_micro_region`, `wait_for_state_change`, `wait_for_change`, `wait_for_text`, `screenshot_region`, `color_probe` |
| `input` | 16 | `mouse_click`, `mouse_move`, `mouse_drag`, `mouse_scroll`, `bg_click`, `bg_touch_drag`, `bg_scroll`, `hotkey`, `press_key`, `wait_seconds`, `inspect_ui`, `ui_invoke`, `read_ui_text`, `select_text`, `clipboard_get`, `clipboard_set` |
| `window` | 3 | `list_monitors`, `window_manage`, `window_radar` |
| `hitl_extra` | 2 | `undo_redo`, `task_checkpoint` |
| `creative` | 4 | `hold_keys`, `mouse_move_relative`, `viewport_drag`, `action_sequence` |

---

## 快速安装 / Quick Start (Windows 10 / 11)

```bash
git clone https://github.com/zhouzihaolucky77-svg/gemini-desktop-control.git
cd gemini-desktop-control
pip install -r requirements.txt
python server.py --selftest
```
输出 `version: "v8.0-glass-box-muscle-memory"`、`mounted_mcp_tools: 16`、`total_registered_tools: 75`、`schema_reduction_pct: 78.7` 即表示全部模块就绪。

> 兼容开关：追加 `--all-tools`（或 `DESKTOP_CONTROL_EXPOSE_ALL=1`）可平铺挂载全部 75 工具；`DESKTOP_CONTROL_DISABLE_ICON_VISION=1` 可卸载可选图标检测插件；配置 `GEMINI_API_KEY`（或本机 Ollama/LM Studio）即可启用大小模型协同 S1/S2 校验侧车。

---

## License

[MIT License](LICENSE)
