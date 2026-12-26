---
name: desktop-control
description: >
  Windows 混合式自主桌面操作系统引擎（desktop-control v6.5 Singularity HITL）——融合六级混合执行金字塔、OSWorld 2.0 TVAE 自愈治理与 2026 人机协同自纠决策架构：
  Tier 0 应用原生协议直通桥（活体 Excel/WPS 表格、Word/WPS 文字、PPT/WPS 演示 COM + 资源管理器 Shell.Application，零点击零抢焦点）→ Tier 1 全 7 大 UIA+MSAA 语义总线 → Tier 2 ElementFromPoint 坐标升维 → Tier 3 递归子句柄 PostMessage → Tier 4 Win32 合成触控 InjectTouchInput（0.0px 物理光标移动）→ Tier 5 25ms 闪点兜底；
  感知层：三模态原子融合 `observe_window()`（PrintWindow 穿透遮挡 + UIA 能力树 + 自动离线 WinRT OCR 统一 Token `e*/o*` + 跨帧 `stable_id` + 语义差分省 91% Token）+ 2.4× 多尺度精微放大 `inspect_micro_region()` + 稳态等待 `wait_for_settled()`；
  自纠与人机协同层（v6.5）：智能内容删除与精准自纠重写（`delete_text` / `correct_and_rewrite` / `undo_redo`，内置 AI 写入账本自动区分“自己刚写错的”与“主人原有内容”，动手前自动留底无损内存快照随时 `restore_snapshot`），遇到高风险或不确定时自动弹出跟随 Windows 系统明暗主题（读取 `AppsUseLightTheme`，绝不按昼夜乱切）的极简圆角决策卡片 `ask_user_decision()`，附载荷预览与 2–4 个清晰选项；
  治理层：Blast-Radius 高危防误点熔断、动作后局部像素+语义双模态验真、模态弹窗雷达、死循环/乒乓震荡熔断器与事务级文件/剪贴板回滚检查点（`task_checkpoint`）；
  视觉与创作层：140FPS Win32 Per-Pixel Alpha 液态极光 2.0 呼吸边框（遮挡/最小化后灵动岛顶中常驻）、目标锁定四角框、液态玻璃中文虚拟输入法、100 键硬件扫描码、3D 相对视角、无过冲视口/滑块拖拽与像素直方图色彩探针。
  不要用于：普通网页浏览与 Web 应用操作（优先使用内置 browser 子代理）、纯文件/命令行可完成的任务（优先用 run_command）、带内核级反作弊的联机竞技网游。
---

# Windows 混合式自主操控指南（Gemini 液态极光 v6.5 Singularity HITL）

配套全局 MCP 服务器 `desktop-control`（共 **53 个正交工具**：`server.py` + `native_bridge.py` + `bg_driver.py` + `state_engine.py` + `reliability.py` + `edit_engine.py` + `decision_dialog.py` + `vision_tools.py` + `overlay.py` + `pro_input.py` + `typing_engine.py` + `_winrt_ocr.ps1`）。

## 一、核心原则：原生协议优先、删前先思考、不确定清晰问、出错秒级撤回

### 1. Tier 0 · 应用原生协议直通（零点击、零焦点劫持）
- **资源管理器**：`explorer_live_state()` 秒读所有打开的标签页路径与选中文件。
- **活体 Office / WPS**：`office_excel` / `office_word` / `office_ppt` 直接附着已打开的活体进程读写单元格/正文/幻灯片。
- **模态弹窗与进程雷达**：`window_radar()` 秒查目标窗口是否正被报错框/保存框等模态弹窗锁死。

### 2. Tier 1–5 · 三模态原子闭环（Observe → Act & Verify → Diff）
1. `observe_window(title_keyword, include_ocr="auto", diff_only=False)`：单次返回 `PrintWindow` 穿透截图 + UIA 全能力树 + 自动离线 WinRT OCR 统一 Token（`e*`/`o*`）+ `modal_blocker` 预警 + 语义差分 `delta`（`diff_only=True` 实测省 `91%` Token）。
2. `inspect_micro_region(ref, zoom=2.4)`：无损 `PrintWindow` 2.4× 精微放大 + 高对比原始坐标标尺 + 局部 OCR。
3. `act_element(ref, action, value, delivery_mode="background", verify=True)`：走五级零光标后台投递（全 7 UIA/MSAA → `ElementFromPoint` → 递归 `PostMessage` → Win32 `InjectTouchInput` 0.0px 光标移动 → 仅 `auto` 兜底），自带 Blast-Radius 防误点熔断、局部像素+语义双模态验真（杜绝假完成）与死循环/乒乓震荡熔断。
4. `wait_for_settled()` / `wait_for_state_change()`：稳态静止与语义条件等待。

### 3. 智能删除、自纠重写与人机协同决策弹窗（v6.5 核心）
- **删前自主思考 + 无损留底**：
  - `delete_text(mode="clear_all"|"delete_last_ai_write"|"replace"|"backspace"|"delete_forward"|"delete_line", ask_if_uncertain=True)`：
    - 先读出当前内容并对照 **AI 写入账本**——如果是本会话 AI 自己刚写错的内容，自动判定为低风险静默自纠；如果是主人原有的未保存/多行旧内容，自动评估风险并弹出极简决策卡片确认！
    - 任何删除/替换前都会自动在内存中留存全文快照，随时可用 `undo_redo(action="restore_snapshot")` 100% 无损恢复（或用 `undo` / `redo` 调用原生撤销栈）。
  - `correct_and_rewrite(new_text, scope="last_ai_write"|"all"|"replace", human_like=True)`：发现写错时一键完成「风险自评 → 留底备份 → 精准删错 → 液态玻璃虚拟输入法重写」。
- **极简系统主题决策弹窗（`ask_user_decision`）**：
  - 当 AI 在任何桌面操作中遇到歧义（同名按钮、未知弹窗、是否覆盖旧内容、死循环选方向）时，调用 `ask_user_decision(title, problem, options_json, context_preview, target_badge)`；
  - 弹窗**严格读取 Windows 系统注册表主题 `AppsUseLightTheme`**（系统浅色就浅色、系统深色就深色，绝不按昼夜瞎变色），简洁说明哪一步出了问题、展示受影响内容摘要并列出 2–4 个清晰选项（支持鼠标点击、数字键 `1–4`、`Enter` 选推荐、`ESC` 取消与“本次会话记住选择”防审批疲劳）。
- **事务级文件/剪贴板回滚（`task_checkpoint`）**：长程高危操作前先 `create`，出错一键 `rollback`。

### 4. 140FPS 液态极光 2.0 视觉与专业创作扩展（游戏 / 3D / 调色）
- `focus_window` / `observe_window` / `act_element` 全部自动绑定极光边框与虚拟光标；窗口被遮挡或最小化时边框严格裁剪不穿模，顶部毛玻璃灵动岛自动滑驻屏幕顶中常驻提示，按 **`ESC`** 全局急停，结束后务必 `end_session()`。
- 完整支持拟人液态玻璃中文输入法（`type_text`）、单机/沙盒游戏 100 键硬件扫描码与 3D 相对视角（`hold_keys` / `mouse_move_relative` / `action_sequence`）、Blender/CAD 视口精调（`viewport_drag`）与 Lightroom/PS 直方图量化调色（`color_probe` + `screenshot_region`）。

## 二、安全与反作弊红线
- 严禁用于带内核级反作弊的联机竞技网游；仅限单机游戏、创意沙盒、办公与专业创作软件。
- 遇到密码、支付/转账、验证码/人机校验（CAPTCHA）、UAC 管理员提权弹窗，立刻 `end_session()` 并交由用户亲自操作。
