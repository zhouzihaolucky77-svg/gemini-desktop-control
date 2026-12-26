# Gemini Desktop Control (`gemini-desktop-control`)

> **Windows 混合式自主桌面操作系统引擎 & 140 FPS 液态极光 MCP Server（v6.5 Singularity HITL）**  
> *Hybrid Autonomous Windows OS Automation Engine & MCP Server (53 Orthogonal Tools): Tier-0 Live Office/WPS/Explorer COM Bridges · 5-Tier Zero-Cursor Background Ladder (Full UIA/MSAA + Win32 InjectTouchInput 0.0px Cursor Move) · Tri-Modal Atomic Observation + 91% Token-Saving Semantic Delta Diff · Self-Correcting Smart Delete/Undo + Windows-System-Theme Minimalist HITL Decision Modal · OSWorld 2.0 TVAE Runtime Governance & Rollback · 140 FPS Liquid-Glass Aurora Overlay.*

![Light Mode Preview](assets/ime_light.png)

---

## 🌌 v6.5 Singularity HITL 史诗级架构跃迁 / What's New in v6.5

在 **v6.0 六级混合执行金字塔 + TVAE 自愈内核** 之上，v6.5 补齐了 2026 前沿 **人机协同（Human-in-the-Loop）自纠错与置信度决策交互闭环**：

- **🧠 智能删除、AI 写入账本与自纠重写（`edit_engine.py` · `delete_text` / `correct_and_rewrite` / `undo_redo`）**：
  - 支持 `clear_all`（后台 `UIA ValuePattern` / `EM_REPLACESEL` 零抢焦点清空）、`delete_last_ai_write`（**精准抹除 AI 刚写错的片段，不伤及主人前面写的正文**）、`replace`（局部精准替换）、`backspace` / `delete_forward` / `delete_line`；
  - **删前自我思考**：自动读取现有内容并比对本会话 **AI 写入账本**——自己写错的属于低风险静默自纠，检测到主人原有的多行/未保存内容时自动评估风险，拒绝盲删！
  - **100% 无损留底快照**：每次删除或替换前自动拍内存快照，随时一键 `undo_redo(action="restore_snapshot")` 无损还原，突破软件原生撤销步数限制。
- **💎 跟随系统主题的极简决策弹窗（`decision_dialog.py` · `ask_user_decision`）**：
  - 严格读取 Windows 注册表真实系统主题 **`AppsUseLightTheme`**（系统浅色就浅色、系统深色就深色，绝不按昼夜时间莫名其妙换色！）；
  - Win11 原生圆角无边框极简卡片 + 顶部 4px Gemini 极光微光条，简洁说明哪一处出了问题/存在歧义、透明预览受影响内容摘要，并给出 2–4 个带「推荐」徽章的清晰选项卡片（支持鼠标点击、数字键 `1–4` 快选、`Enter` 选推荐、`ESC` 取消与“本次会话同类情况记住选择”防止审批疲劳）。

- **⌨️ 真机级输入框内实时英文拼音 + 1px 精准跟随中文候选栏（`zh_inline`）**：
  - 升级 UIA `TextPattern.GetSelection().GetBoundingRectangles()` 像素级真实光标定位（即使 Win11 新版 Direct2D 记事本在后台运行也能精确到 1 像素！）；
  - 打字时先在输入框内真实敲出英文拼音（如 `wanfeng`），正下方 `4px` 处紧贴浮现极简液态玻璃中文候选条（`✦ 1 晚风  2 万分 ...`），选词上屏瞬间无缝替换成中文，100% 还原真实电脑中文打字体验且零污染系统真实输入法！

---

### 核心六级混合执行金字塔（v6.0–v6.5）

```mermaid
flowchart TD
    A["AI Agent 指令 / Observe → Act → Verify 闭环"] --> T0
    T0["Tier 0 · 应用原生协议直通桥 (native_bridge.py)<br/>活体 Excel/WPS表格 · Word/WPS文字 · PPT/WPS演示 COM + 资源管理器 Shell.Application<br/>⚡ 0 点击 · 0 抢焦点 · 0 视觉 Token · 100% 确定性"]
    T0 -->|"非 Office / 通用桌面软件"| T1
    T1["Tier 1 · 全 7 大 UIA + MSAA 语义总线 (bg_driver.py)<br/>Invoke / Value / Toggle / Select / Expand / Scroll / Range + LegacyIAccessible<br/>🪟 窗口被遮挡/最小化照样后台生效 · 0.0px 光标移动"]
    T1 -->|"仅给像素坐标时自动升维"| T2
    T2["Tier 2 · UIA ElementFromPoint 坐标升维<br/>自动向上回溯 3 层解决“点中按钮内文字”痛点"]
    T2 -->|"经典 Win32 子控件"| T3
    T3["Tier 3 · 递归子句柄 Win32 PostMessage 路由<br/>ChildWindowFromPointEx + WM_LBUTTONDOWN/UP / WM_MOUSEWHEEL / UTF-16 WM_CHAR"]
    T3 -->|"拒绝 UIA/PostMessage 的可见 Electron/自绘界面"| T4
    T4["Tier 4 · Win32 独立合成触控注入 (InjectTouchInput)<br/>TOUCH_FEEDBACK_NONE 无涟漪独立指针信道 · 0.0px 物理鼠标移动 + 防误触遮挡守卫"]
    T4 -->|"仅 auto 模式且受限时兜底"| T5
    T5["Tier 5 · 25ms 闪点归位 / 100 键硬件扫描码<br/>搭配同窗感知「主人优先礼让守卫」"]
```

### 1. Tier 0 · 应用原生协议直通桥（`native_bridge.py`）
能走原生协议绝不盲点界面：
- **活体 Office / WPS COM 附着（`office_excel` / `office_word` / `office_ppt`）**：通过 `win32com.client.GetActiveObject` 直接接入用户**已打开的活体 Excel/WPS 表格、Word/WPS 文字、PowerPoint/WPS 演示**，毫秒级批量读写二维单元格区域、正文段落和幻灯片，**零点击、零焦点抢占**！
- **资源管理器实时直读（`explorer_live_state`）**：通过 `Shell.Application` 一键读出所有打开的资源管理器标签页、精确本地路径及当前选中的文件清单。
- **进程与模态弹窗阻塞雷达（`window_radar`）**：调用 Win32 `GetLastActivePopup` + `IsWindowEnabled` + `GW_OWNER` 瞬间识别冻结主窗口的报错框/保存框/确认框，彻底告别在死锁父窗口上盲点。

### 2. Tier 1–5 · 零光标真后台投递阶梯（`bg_driver.py`）
全面移植并超越 `cua-driver` 的 Windows 后台驱动能力：
- **全 7 大 UIA Pattern + MSAA 总线**：不仅能 `Invoke`，还支持 `ValuePattern`（**不碰剪贴板、不切焦点后台静默填表**）、`TogglePattern`、`SelectionItemPattern`、`ExpandCollapsePattern`、`ScrollPattern`、`RangeValuePattern` 与 `LegacyIAccessiblePattern`。
- **Win32 合成触控独立指针通道（`InjectTouchInput` / `bg_click` / `bg_touch_drag`）**：x64 144 字节 `POINTER_TOUCH_INFO` ABI 精确对齐，开启 `TOUCH_FEEDBACK_NONE` 静默点击与 Minimum-Jerk S 曲线拖拽——**物理鼠标指针 0.0 像素移动**！内置 `WindowFromPoint` 遮挡安全校验，绝不误戳上层前景窗口。

### 3. 三模态原子融合观测 + 91% 省流语义差分 + 2.4× 精微放大（`state_engine.py`）
- **单次原子观测（`observe_window`）**：一次调用融合 **`PrintWindow(PW_RENDERFULLCONTENT)` 穿透遮挡截图 + UIA 能力树 + 自动离线 WinRT OCR（自绘/微信/剪映/游戏无死角）**，统一颁发 `e1..eN`（UIA）与 `o1..oM`（OCR）短 Token 及跨帧抗漂移指纹 **`stable_id`**！
- **语义差分引擎（Semantic Delta Diff）**：自动追踪每个窗口的 `state_hash` 与具名状态读数，`diff_only=True` 只输出发生变化的控件与状态变更（如 `显示为 0 -> 显示为 42`），**实测节省 91.4% 冗余 Token**！
- **多尺度无损精微放大（`inspect_micro_region`）**：围绕任意 Token 或 `(x, y)` 从无损 `PrintWindow` 原图裁出 **2.4× 高清特写 + 高对比深底原始屏幕坐标标尺 + 局部 WinRT OCR**，密集表格、4K 小字与调色微滑块纤毫毕现。
- **视觉稳态与语义条件等待（`wait_for_settled` / `wait_for_state_change`）**：等加载动画彻底静止（帧差 `< 0.85`）且可选校验 `expect_text` / `expect_modal` 后再放行。

![v6.0 Token Grounding Preview](assets/v6_tokens_calc_preview.png)

### 4. OSWorld 2.0 级 TVAE 运行时自愈与防呆内核（`reliability.py`）
直击真实长程桌面任务四大头号翻车点：
- **Blast-Radius 高危防误点熔断器**：自动拦截命中 `永久删除 / 格式化 / 确认支付 / 转账 / 卸载 / 关机` 等不可逆语义控件的自动点击，除非获得主人确认后显式传入 `confirm_destructive=True`；
- **动作后双模态自动验真（`act_element(..., verify=True)`）**：自动采集目标周围 `±56px` 局部像素差 + UIA 语义状态变更 + 新弹窗监测，返回 `verified_effect` 与 `local_pixel_diff`，彻底消灭“假完成幻觉”；
- **多级死循环熔断器（`LoopTracker`）**：自动识别连续同状态无果重复（`stuck_repeat`）与 `A↔B` 乒乓震荡（`ping_pong_oscillation`），即时给出切换通道/处理弹窗的脱困建议；
- **事务级检查点与一键回滚（`task_checkpoint`）**：高危操作前秒级备份目标文件字节快照与剪贴板，出错一键 `rollback` 逐字节无损还原。

### 5. 140 FPS 液态极光 2.0 视觉引擎修复与增强（`overlay.py`）
- **理论 340+ FPS 满帧性能**（四边条预烘焙极光 + 脏矩形 `UpdateLayeredWindowIndirect` + DWM 硬件 VSync）；
- **后台全遮挡/最小化时灵动岛常驻**：修复旧版 Z-Order 遮挡裁剪会误擦顶部灵动岛的问题——窗口边框/光标依然严格按层级裁剪绝不穿模，而顶部毛玻璃灵动岛在目标窗口被遮挡或最小化时自动优雅滑驻屏幕顶中，实时汇报后台进度并随时支持 **`ESC` 一键急停**；
- 全部 v5/v6 新工具自动同步绑定目标窗口与主题色，极光边框、目标锁定四角框与星辉虚拟光标全程丝滑伴随。

---

## 🎮 完整保留：专业创作、游戏、3D 建模与中文虚拟输入法引擎

- **明暗自适应液态玻璃中文虚拟输入法（`typing_engine.py`）**：根据窗口底色自动切换 Win11 珍珠白/深邃烟熏毛玻璃候选窗，真实 `jieba`/`pypinyin` 中文词库动态收窄，按任务性质（聊天/文档/搜索/表单/代码/极速）自适应拟人节奏，**零污染系统真实输入法**。
- **单机/沙盒游戏操控（`pro_input.py`）**：100 键 Win32 硬件扫描码长按（`hold_keys`，`ESC` 急停必逆序释放防卡键）、S 曲线 3D 相对视角（`mouse_move_relative`）、25 步低延迟连招序列（`action_sequence`）。
- **3D 建模软件（Blender / CAD / Fusion 360 / Unity）**：修饰键视口导航（`viewport_drag`：中键 Orbit / Shift+中键 Pan / Ctrl+中键 Zoom）+ 小键盘三视图快捷键。
- **摄影调色量化闭环（Lightroom / PS / DaVinci）**：`inspect_micro_region` / `screenshot_region` + 像素直方图色彩探针（`color_probe`：RGB/HEX/HSL、亮度、反差、冷暖/洋红绿偏色、死黑溢白占比）+ 45ms 稳态零过冲滑块精调。
- **反作弊与安全红线**：仅使用标准用户态 Win32/COM/UIA API，仅限单机游戏、创意沙盒、办公与专业创作软件，**严禁用于带内核级反作弊的联机竞技网游**；遇密码/支付/验证码/UAC 弹窗自动退出交由用户操作。

---

## 视觉预览 / Previews

| 暗色编辑器（代码模式） | 实心极光圆角三角光标（明/暗背景） | Set-of-Mark 多控件标注 |
| :---: | :---: | :---: |
| ![Dark Mode Preview](assets/ime_dark.png) | ![Cursor Preview](assets/cursor_solid.png) | ![SoM Preview](assets/som_v4_preview.png) |

---

## 快速安装 / Quick Start (Windows 10 / 11)

### 1. 克隆仓库并安装依赖
```bash
git clone https://github.com/zhouzihaolucky77-svg/gemini-desktop-control.git
cd gemini-desktop-control
pip install -r requirements.txt
```

### 2. 自检测试
```bash
python server.py --selftest
```

### 3. 接入 MCP 客户端（Antigravity / Claude Desktop / Cursor 等）
在你的 `mcp_config.json` 中添加：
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
*(若使用 Antigravity，将本仓库中的 `SKILL.md` 一并放入 `~/.gemini/config/skills/desktop-control/` 即可获得完整智能路由引导。)*

---

## 53 个正交 MCP 工具全景一览

| 分类 | 工具名 | 核心能力 |
| :--- | :--- | :--- |
| **v6.5 智能删除与 HITL 决策** | `delete_text` / `undo_redo` / `correct_and_rewrite` / `ask_user_decision` | 删前自主风控 + AI 写入账本精准删错 + 无损快照恢复 + 严格跟随 Windows 系统主题的极简决策弹窗 |
| **Tier-0 原生直通** | `explorer_live_state` / `office_excel` / `office_word` / `office_ppt` / `window_radar` | 活体资源管理器/Excel/WPS/Word/PPT COM 零点击读写 + 进程与模态弹窗阻塞雷达 |
| **v5/v6 原子融合感知** | `observe_window` / `inspect_micro_region` / `wait_for_settled` / `wait_for_state_change` | `PrintWindow` + UIA + 离线 WinRT OCR 融合统一 Token (`e*/o*`)、91% 省流差分、2.4× 精微放大与稳态等待 |
| **v5/v6 零光标后台执行** | `act_element` / `bg_click` / `bg_touch_drag` / `bg_scroll` | 五级零光标投递（含 `InjectTouchInput` 0.0px 移动）、TVAE 验真、防误点熔断与死循环检测 |
| **事务回滚保护** | `task_checkpoint` | 动手前一键快照本地文件与剪贴板，支持秒级原子 `rollback` |
| **视觉与 OCR 传统工具** | `capture_window` / `annotated_screenshot` / `click_mark` / `ocr_find` / `ocr_click` / `wait_for_change` / `wait_for_text` | Set-of-Mark 标牌、离线中英 OCR、穿透遮挡抓图与文本/变化等待 |
| **常规与虚拟输入法** | `start_session` / `end_session` / `list_windows` / `list_monitors` / `desktop_info` / `focus_window` / `window_manage` / `clipboard_get` / `clipboard_set` / `screenshot` / `inspect_ui` / `ui_invoke` / `read_ui_text` / `select_text` / `mouse_move` / `mouse_click` / `mouse_drag` / `mouse_scroll` / `type_text` / `hotkey` / `press_key` / `wait_seconds` | 140FPS 极光悬浮层会话、液态玻璃中文虚拟输入法、多屏与无打扰窗口管理 |
| **游戏 / 3D / 调色专业组** | `hold_keys` / `mouse_move_relative` / `viewport_drag` / `screenshot_region` / `color_probe` / `action_sequence` | 100 键硬件扫描码、3D 相对视角、修饰键视口/滑块精调、直方图色彩探针与 25 步低延迟序列 |

---

## License

[MIT License](LICENSE)
