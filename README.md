# Gemini Desktop Control (`gemini-desktop-control`)

> **Windows 微内核混合式自主桌面操作系统 MCP Server & Agent Skill（v7.0 Microkernel Foundation）**  
> *Microkernel + Modular Plugins · Standalone 140FPS Aurora Overlay Daemon · Unified `ElementIR` Tri-Modal Grounding · Capture-Layer Privacy Blacklist & Pixel Redaction · 53 Tools Consolidated into 16 Core Resident + Dynamic Groups / Meta-Router (`-71.9%` MCP Schema Overhead).*

![Gemini Desktop Control v7.0 10s Showcase](assets/demo_v7_10s.gif)

---

## 🏗️ v7.0 Microkernel Foundation 架构大升级 / What's New in v7.0

v7.0 彻底重构了原有的 3,115 行单体 `server.py`，把整套桌面控制引擎升级为**可扩展、低上下文膨胀、隐私沉底、渲染进程隔离**的现代微内核地基：

- **🧩 微内核 + 插件目录架构（`server.py` 3,115 行 → 160 行）**：
  - `server.py` 收敛为轻量微内核引导器，共享运行态通过可注入的 `kernel/context.py`（`RuntimeContext`）传递，彻底告别全局状态纠缠；
  - 全部 53 个领域能力拆分为 6 个正交插件模块（`plugins/core_session.py` · `perception.py` · `actions.py` · `hitl_edit.py` · `office_native.py` · `pro_creative.py`），高内聚、零循环依赖、即插即用。
- **🚀 独立 140FPS 视觉渲染守护进程（`renderer/overlay_daemon.py` + `overlay_client.py`）**：
  - 视觉渲染与 MCP 内核彻底解耦：独立守护进程通过 `0.05ms` 本机 UDP + 原子状态文件通信，内置父进程存活看门狗（内核异常退出 1.2 秒内自动淡出收尾，绝不残留僵尸浮层）与 `STDIN=DEVNULL` 防 Windows MCP 管道死锁加固；
  - 完整保留 140FPS Per-Pixel Alpha 液态极光 2.0 呼吸边框、窗口 Z-Order 实时防穿模遮挡裁剪、光标淡入→三次贝塞尔弧线滑行→四角锁定框→极光点击水波纹、以及行内真英文拼音 + 1px 精准跟随磨砂中文候选栏。
- **🧬 统一 `ElementIR` 中间表示（`kernel/element_ir.py`）**：
  - UIA 全 7 大语义模式树、离线 WinRT OCR、Set-of-Mark 与跨软件可写输入框统一输出强类型 `ElementIR` / `WindowSnapshotIR`（`ref` / `stable_id` / `source` / `role` / `patterns` / `state` / `rect` / `confidence` / `redacted`），打通感知 → 规划 → 执行 → 语义差分（`diff_only=True` 最高省 **91%** Token）全链路。
- **🛡️ 隐私黑名单与像素/文本脱敏沉底到采集层（`kernel/privacy_guard.py`）**：
  - **采集前硬阻断**：密码管理器（1Password / KeePass / Bitwarden 等）、UAC / Windows 安全中心、加密钱包与支付收银台在 `PrintWindow` / 截屏 / UIA 遍历之前直接拒捕，敏感像素**永不落盘、永不进 LLM 上下文**；
  - **采集层像素模糊打码**：对普通窗口中的 UIA 密码框（`IsPassword=True`）及 OTP/密钥输入区，在 OCR 与落盘前直接对原图像素进行高斯模糊并盖上 `PRIVACY MASKED` 盾牌；
  - **全链路单一真源脱敏**：API 密钥（`sk-` / `brz_` / `ghp_` / `AKIA` / `AIza`）、PEM 私钥、口令、手机号、身份证与银行卡号在 UIA、OCR、剪贴板与 HITL 预览层自动打码；支持通过 `privacy_guard(...)` 安全扩展自定义规则（系统安全硬护栏不可绕过）。
- **🎛️ 53 工具收束为「16 核心常驻 + 6 大动态工具组 / 统一元路由」（`-71.9%` Schema 体积）**：
  - 默认 MCP 仅常驻暴露 **12 个高频核心工具 + 4 个路由/隐私控制工具（共 16 个）**，大幅降低每轮对话工具定义开销；
  - 其余 **41 个专项工具** 随时通过 `invoke_tool(tool="...", args={...})` 零膨胀直调，或通过 `manage_tool_groups(action="activate", groups=["office", "vision"])` 运行时热挂载到 FastMCP（保留 `--all-tools` / `DESKTOP_CONTROL_EXPOSE_ALL=1` 兼容全量平铺模式）。

---

## 🏛️ 微内核架构图 / Architecture

```
                         ┌───────────────────────────────────────────┐
                         │       MCP Host (Antigravity / Cursor)     │
                         └─────────────────────┬─────────────────────┘
                                               │ stdio JSON-RPC (16 Lean Resident Schemas)
                         ┌─────────────────────▼─────────────────────┐
                         │         server.py (v7.0 Microkernel)      │
                         │  12 Core Tools + Meta-Router + Privacy    │
                         └──────┬──────────────┬──────────────┬──────┘
                                │              │              │
          ┌─────────────────────▼──┐  ┌────────▼────────┐  ┌──▼─────────────────────────┐
          │   kernel/ Core Layer   │  │ plugins/ (6x)   │  │ renderer/ Standalone 140Hz │
          │ • element_ir.py        │  │ • core_session  │  │ • overlay_client.py (UDP)  │
          │ • privacy_guard.py     │  │ • perception    │  │ • overlay_daemon.py (PID)  │
          │ • context.py           │  │ • actions       │  │   └─ overlay.py (Per-Pixel │
          │ • registry.py          │  │ • hitl_edit     │  │      Alpha + Virtual IME)  │
          └────────────────────────┘  │ • office_native │  └────────────────────────────┘
                                      │ • pro_creative  │
                                      └─────────────────┘
```

---

## ✨ 完整保留的核心能力（v4.0 → v6.7 全量演进）

- **六级零抢鼠混合执行金字塔**：Tier 0 活体 Excel/WPS/Word/PPT/资源管理器 COM 直通桥 → Tier 1 全 7 大 UIA+MSAA 语义总线 → Tier 2 `ElementFromPoint` 坐标升维 → Tier 3 递归子句柄 `PostMessage` → Tier 4 Win32 合成触控 `InjectTouchInput`（`0.0px` 物理光标移动）→ Tier 5 25ms 闪点归位兜底。
- **认知级内容价值研判 & 跟随 Windows 系统主题 HITL（v6.6/v6.7）**：
  - `delete_text` / `correct_and_rewrite` 自动识别「临时废稿 / 正式工作文档 / 高危敏感内容」并穿透扫描多标签页——用户明确要求清空且当前是废稿时零弹窗自动留底秒清；误停已保存文件且隔壁开着草稿，或含密钥/长正文时，弹出严格读取 Windows `AppsUseLightTheme` 的极简圆角目标决策卡（带语义证据徽章与脱敏预览），随时 `restore_snapshot` 无损回滚。
- **通用跨软件输入框编排 + 单轮极速直达**：
  - `edit_engine.find_editable_control()` 自动适配记事本 / Word / WPS / VS Code / Chrome / Edge / QQ / 微信 / 表单搜索框；`type_text` / `correct_and_rewrite` 支持 `title_keyword` + `bring_to_front=True` + `auto_end=True` 单轮直达，往返延迟骤降 60%。
- **离线原生 WinRT OCR + Set-of-Mark + 2.4× 精微放大 + 模态弹窗雷达 + 同窗主人礼让**：
  - 零第三方重依赖直连 `Windows.Media.Ocr`；仅当检测到主人正在操作**同一个被绑定窗口**时温和礼让，主人在别的窗口办公/刷网页时 AI 后台全速运转绝不中断。
- **单机游戏 / 3D 建模 / 摄影调色专业扩展**：
  - 100 键硬件扫描码长按（`hold_keys`）、S 曲线 3D 相对视角（`mouse_move_relative`）、Blender/LR 修饰键零过冲视口拖拽（`viewport_drag`）、像素直方图色彩探针（`color_probe`）与 25 步复合动作序列（`action_sequence`）。

---

## 视觉预览 / Previews

| 珍珠白磨砂虚拟输入法 | 深色编辑器（代码模式） |
| :---: | :---: |
| ![Light Mode Preview](assets/ime_light.png) | ![Dark Mode Preview](assets/ime_dark.png) |

| Set-of-Mark 视觉编号定位 | 实心极光圆角三角光标 |
| :---: | :---: |
| ![Set-of-Mark Preview](assets/som_v4_preview.png) | ![Cursor Preview](assets/cursor_solid.png) |

---

## 工具面收束一览 / Tool Surface (16 Resident + 6 Dynamic Groups)

### 1. 默认常驻暴露（16 个工具，Schema 体积 `-71.9%`）

| 分类 | 工具名 | 说明 |
| :--- | :--- | :--- |
| **核心会话 (5)** | `start_session` / `end_session` / `desktop_info` / `list_windows` / `focus_window` | 独立渲染守护启停、微内核遥测、带隐私标记窗口列表与无打扰绑定 |
| **ElementIR 感知 (2)** | `observe_window` / `wait_for_settled` | 三模态统一 `ElementIR` 原子观测（含采集层脱敏+语义差分）与视觉稳态等待 |
| **统一操控与打字 (2)** | `act_element` / `type_text` | 五级零光标元素操控与跨软件光标编排 + 行内真拼音虚拟输入法 |
| **认知自纠 HITL (3)** | `delete_text` / `correct_and_rewrite` / `ask_user_decision` | 内容价值研判、多标签防误清、单轮自纠重写与跟随系统主题决策卡 |
| **元路由与隐私 (4)** | `list_tool_groups` / `manage_tool_groups` / `invoke_tool` / `privacy_guard` | 工具组发现、动态挂载/卸载、全量 53 工具统一元路由与采集层黑名单管理 |

### 2. 六大动态工具组（共 41 个专项工具，支持 `invoke_tool` 零膨胀直调或动态挂载）

| 工具组 | 工具数 | 包含工具 |
| :--- | :---: | :--- |
| `vision` | 12 | `screenshot`, `capture_window`, `annotated_screenshot`, `click_mark`, `ocr_find`, `ocr_click`, `inspect_micro_region`, `wait_for_state_change`, `wait_for_change`, `wait_for_text`, `screenshot_region`, `color_probe` |
| `input` | 16 | `mouse_click`, `mouse_move`, `mouse_drag`, `mouse_scroll`, `bg_click`, `bg_touch_drag`, `bg_scroll`, `hotkey`, `press_key`, `wait_seconds`, `inspect_ui`, `ui_invoke`, `read_ui_text`, `select_text`, `clipboard_get`, `clipboard_set` |
| `window` | 3 | `list_monitors`, `window_manage`, `window_radar` |
| `hitl_extra` | 2 | `undo_redo`, `task_checkpoint` |
| `office` | 4 | `explorer_live_state`, `office_excel`, `office_word`, `office_ppt` |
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
输出 `version: "v7.0-microkernel"`、`mounted_mcp_tools: 16`、`total_registered_tools: 57`、`schema_reduction_pct: 71.9` 即表示环境与微内核就绪。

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
> 若旧工作流需要一次性平铺暴露全部 57 个工具 Schema，可在 `args` 中追加 `"--all-tools"` 或设置环境变量 `DESKTOP_CONTROL_EXPOSE_ALL=1`。

---

## 🛡️ 安全、隐私与反作弊红线

- **采集层隐私硬护栏**：默认阻断 UAC、Windows 安全中心、主流密码管理器、加密钱包与支付收银台的截屏/读取，并对密码框像素模糊打码及文本脱敏；用户可通过 `privacy_guard` 添加自定义规则。
- **全局 `ESC` 一键急停**：~25–35ms 极速响应，自动安全释放全部长按硬件键与鼠标键。
- **反作弊红线**：仅限日常办公、专业创作软件与单机/沙盒游戏，**严禁用于带内核级反作弊的联机竞技网游**。

---

## License

[MIT License](LICENSE)
