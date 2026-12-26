# Gemini Desktop Control (`gemini-desktop-control`)

> **Windows 微内核黄金通道自主桌面操作系统 MCP Server & Agent Skill（v7.5 Golden Channels）**  
> *Microkernel + 10 Modular Plugin Groups · Tier 0.5 CDP Browser & Electron Direct Bridge · Tier 0.25 Governed PowerShell Fast Lane · Win32 `SetWinEventHook` Event-Driven Bus · Optional Local Textless Icon Detector · Standalone 140FPS Aurora Overlay Daemon · Unified `ElementIR` (`e*`/`o*`/`c*`/`i*`) · Capture-Layer Privacy Blacklist & Pixel Redaction · 68 Tools Consolidated into 16 Lean Resident Schemas (`-76.5%` MCP Schema Overhead).*

![Gemini Desktop Control v7.5 10s Showcase](assets/demo_v7_10s.gif)

---

## ⚡ v7.5 Golden Channels（黄金通道）新特性

在 v7.0 微内核地基之上，v7.5 补齐了桌面自主智能体最关键的四条原生“黄金通道”，在保持 **默认 MCP 常驻暴露仍只有 16 个工具（Schema 体积直降 76.5%）** 的前提下，让浏览器/Electron、文件系统、事件响应与无字图标定位全面提速提稳：

- **🌐 Tier 0.5 CDP 浏览器 & Electron 直通桥（`cdp_bridge.py` + `cdp` 插件组）**：
  - 直连本机 Chromium（Edge / Chrome）与 Electron 桌面应用（VS Code、QQ、Obsidian、Notion、Figma Desktop 等）的 DevTools 协议，**0.0px 光标移动、0 焦点抢占、后台遮挡照常执行**；
  - 单次原子穿透 **Light DOM + Open Shadow DOM + 同源 iframe**，统一输出 `ElementIR/v7`（`c1..cN`）与语义差分，原生兼容 React/Vue/Angular 输入事件；注册的 `c*` token 可直接被核心工具 `act_element(ref="c3", ...)` 操控；
  - 采集层增加 **URL + 标题双层隐私硬拦截**（自动屏蔽密码库、钱包、支付收银台与密码输入框明文/像素）。
- **⚡ Tier 0.25 受控 PowerShell 与文件/系统快车道（`fast_lane.py` + `fast_lane` 插件组）**：
  - 10–80ms 秒杀文件检索/列表/校验/读写/打包/解压、进程与端口排查，彻底替代 10 步点击资源管理器/任务管理器；
  - **四级风控硬护栏**：混淆命令（`-enc`）、`iex (irm ...)`、清盘、破坏引导、关闭 Defender/防火墙、删系统目录 **无条件硬拦截（`hard_deny`）**；写入需显式 `allow_write=True` 且覆写前自动创建 `task_checkpoint` 备份；删除默认走 Win32 `SHFileOperationW` 进 **Windows 回收站**；Zip 解压防 Zip-Slip 穿越；所有输出强制过采集层隐私脱敏。
- **📡 Win32 `SetWinEventHook` OS 级事件驱动总线（`kernel/event_bus.py` + `events` 插件组）**：
  - 独立 Win32 消息泵守护线程安装 OS 级 `SetWinEventHook`，通过 `threading.Condition` 实现 **0% 空闲 CPU + 毫秒级事件唤醒**（带单调序号 `seq` 杜绝竞态漏事件）；
  - 直接替换 `wait_for_state_change` 与 `wait_for_settled(expect_modal=True)` 的高频忙轮询，并用窗口移动/缩放事件实时推送绑定窗口几何给独立 140FPS 渲染守护进程。
- **🎯 可选轻量级本地无字图标检测插件（`icon_detector.py` + `icon_vision` 插件组）**：
  - 消灭「无字按钮」（设置齿轮、关闭 `✕`、放大镜、汉堡菜单 `☰`、播放/暂停、加减号、侧栏图标等）在 UIA 稀疏且 OCR 全盲时的定位盲区；
  - **双后端离线架构**：内置零下载 **OpenCV 形态学 + Lab 显著性 + 外围光环一致性过滤** 检测器（CPU `~30–60ms`，通吃浅色/深色主题且自动滤除照片壁纸噪点），放入 `models/icon_detect.onnx` 还可无缝升级为 **ONNX Runtime** 神经检测；另附多尺度自定义图标模板匹配（`find_icon_template`）；
  - 自动剔除已被 UIA/OCR 覆盖的区域，仅输出真正盲区图标为 `i1..iK` `ElementIR/v7`（琥珀金编号徽章），`act_element(ref="i2")` 直接零光标点击；支持 `observe_window(..., include_icons="auto"|"always")` 按需融合，或通过环境变量 `DESKTOP_CONTROL_DISABLE_ICON_VISION=1` 卸载。

---

## 🏛️ 微内核黄金通道架构图 / Architecture

```
                         ┌───────────────────────────────────────────────┐
                         │        MCP Host (Antigravity / Cursor)        │
                         └───────────────────────┬───────────────────────┘
                                                 │ stdio JSON-RPC (16 Lean Resident Schemas, -76.5%)
                         ┌───────────────────────▼───────────────────────┐
                         │         server.py (v7.5 Microkernel)          │
                         │   12 Core Tools + Meta-Router + Privacy API   │
                         └───┬───────────────────┬───────────────────┬───┘
                             │                   │                   │
       ┌─────────────────────▼────┐   ┌──────────▼──────────┐   ┌────▼────────────────────────┐
       │   kernel/ Core Layer     │   │  plugins/ (10 Groups│   │ renderer/ Standalone 140Hz  │
       │ • element_ir.py (e/o/c/i)│   │   64 Domain Tools)  │   │ • overlay_client.py (UDP)   │
       │ • privacy_guard.py       │   │ • core_session      │   │ • overlay_daemon.py (PID)   │
       │ • event_bus.py (WinEvent)│   │ • perception        │   │   └─ overlay.py (Per-Pixel  │
       │ • context.py             │   │ • actions           │   │      Alpha + Virtual IME)   │
       │ • registry.py            │   │ • hitl_edit         │   └─────────────────────────────┘
       └──────────────────────────┘   │ • office_native (T0)│
                                      │ • cdp_bridge  (T0.5)│
                                      │ • fast_lane  (T0.25)│
                                      │ • event_watch (Hook)│
                                      │ • icon_vision (Opt) │
                                      │ • pro_creative      │
                                      └─────────────────────┘
```

---

## ✨ 完整演进能力一览（v4.0 → v7.5）

- **七层零抢鼠混合执行金字塔**：Tier 0 活体 Office/WPS/资源管理器 COM → Tier 0.25 受控 PowerShell/原生文件快车道 → Tier 0.5 CDP 浏览器/Electron 直通桥 → Tier 1 全 7 大 UIA+MSAA 语义总线 → Tier 2 `ElementFromPoint` 升维 → Tier 3 子句柄 `PostMessage` → Tier 4 Win32 合成触控 `InjectTouchInput`（`0.0px` 物理光标移动）→ Tier 5 25ms 闪点兜底。
- **采集层隐私黑名单与精准像素打码**：硬阻断 UAC / Windows 安全中心 / 密码管理器 / 支付收银台 / 钱包 URL；紧凑密码框像素模糊打码（不误伤大尺寸多行编辑器）；API 密钥 / 口令 / PII 全链路单一真源脱敏。
- **独立 140FPS 视觉渲染守护进程 + 通用跨软件虚拟输入法**：光标淡入 → 三次贝塞尔弧线滑行 → 锁定框与点击水波纹 → 行内真英文拼音 + 1px 精准跟随磨砂候选栏；支持 `bring_to_front=True` + `auto_end=True` 单轮直达。
- **认知级内容价值研判 & 跟随 Windows 系统主题 HITL**：自动区分废稿/正式文档/敏感内容并穿透多标签页，决策卡严格读取 `AppsUseLightTheme`，随时 `restore_snapshot` 无损回滚。

---

## 视觉预览 / Previews

| 珍珠白磨砂虚拟输入法 | 深色编辑器（代码模式） |
| :---: | :---: |
| ![Light Mode Preview](assets/ime_light.png) | ![Dark Mode Preview](assets/ime_dark.png) |

| Set-of-Mark 视觉编号定位 | 实心极光圆角三角光标 |
| :---: | :---: |
| ![Set-of-Mark Preview](assets/som_v4_preview.png) | ![Cursor Preview](assets/cursor_solid.png) |

---

## 工具面收束一览 / Tool Surface (16 Resident + 10 Dynamic Groups = 68 Tools)

### 1. 默认常驻暴露（16 个工具，Schema 体积 `-76.5%`）

| 分类 | 工具名 | 说明 |
| :--- | :--- | :--- |
| **核心会话 (5)** | `start_session` / `end_session` / `desktop_info` / `list_windows` / `focus_window` | 独立渲染守护 & WinEvent 总线启停、微内核遥测、隐私标记窗口列表与无打扰绑定 |
| **ElementIR 感知 (2)** | `observe_window` / `wait_for_settled` | 四源统一 `ElementIR` 原子观测（支持可选 `include_icons`）与事件增强稳态等待 |
| **统一操控与打字 (2)** | `act_element` / `type_text` | 无缝操控 `e*`/`o*`/`c*`/`i*` 元素与跨软件行内真拼音虚拟输入法 |
| **认知自纠 HITL (3)** | `delete_text` / `correct_and_rewrite` / `ask_user_decision` | 内容价值研判、多标签防误清、单轮自纠重写与系统主题决策卡 |
| **元路由与隐私 (4)** | `list_tool_groups` / `manage_tool_groups` / `invoke_tool` / `privacy_guard` | 10 大插件组发现、动态热挂载/卸载、全量 64 领域工具元路由与采集层黑名单管理 |

### 2. 十大动态工具组（共 52 个专项工具，支持 `invoke_tool` 零膨胀直调或动态挂载）

| 工具组 | 工具数 | 包含工具 |
| :--- | :---: | :--- |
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

### 1. 克隆仓库并安装依赖
```bash
git clone https://github.com/zhouzihaolucky77-svg/gemini-desktop-control.git
cd gemini-desktop-control
pip install -r requirements.txt
```

### 2. 微内核自检
```bash
python server.py --selftest
```
输出 `version: "v7.5-golden-channels"`、`mounted_mcp_tools: 16`、`total_registered_tools: 68`、`schema_reduction_pct: 76.5` 即表示全部微内核与四大黄金通道就绪。

### 3. 接入 MCP 客户端（Antigravity / Claude Desktop / Cursor 等）
```json
{
  "mcpServers": {
    "desktop-control": {
      "command": "python",
      "args": [
        "C:\\path\\to\\gemini-desktop-control\\server.py"
      ]
    }
  }
}
```
> 若旧工作流需要一次性平铺暴露全部 68 个工具 Schema，可追加 `"--all-tools"` 或设置 `DESKTOP_CONTROL_EXPOSE_ALL=1`；若希望关闭可选图标检测插件，可设置 `DESKTOP_CONTROL_DISABLE_ICON_VISION=1`。

---

## 🛡️ 安全、隐私与反作弊红线

- **采集层隐私硬护栏**：默认阻断 UAC、Windows 安全中心、密码管理器、加密钱包与支付收银台窗口及敏感 URL，并对紧凑密码框像素模糊打码及文本脱敏。
- **受控快车道硬红线**：无条件拒绝编码混淆命令、`iex (irm ...)`、磁盘/引导销毁、安全软件篡改与系统目录删除；删除默认走 Windows 回收站。
- **全局 `ESC` 一键急停**：~25–35ms 极速响应，自动释放长按键鼠；**严禁用于带内核级反作弊的联机竞技网游**。

---

## License

[MIT License](LICENSE)
