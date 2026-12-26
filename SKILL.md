---
name: desktop-control
description: >
  Windows 混合式自主桌面操作系统引擎（desktop-control v6.6 Cognitive HITL）——融合六级混合执行金字塔、OSWorld 2.0 TVAE 自愈治理与 2026 认知级人机协同自纠决策架构：
  Tier 0 应用原生协议直通桥（活体 Excel/WPS 表格、Word/WPS 文字、PPT/WPS 演示 COM + 资源管理器 Shell.Application，零点击零抢焦点）→ Tier 1 全 7 大 UIA+MSAA 语义总线 → Tier 2 ElementFromPoint 坐标升维 → Tier 3 递归子句柄 PostMessage → Tier 4 Win32 合成触控 InjectTouchInput（0.0px 物理光标移动）→ Tier 5 25ms 闪点兜底；
  感知层：三模态原子融合 `observe_window()`（PrintWindow 穿透遮挡 + UIA 能力树 + 自动离线 WinRT OCR 统一 Token `e*/o*` + 跨帧 `stable_id` + 语义差分省 91% Token）+ 2.4× 多尺度精微放大 `inspect_micro_region()` + 稳态等待 `wait_for_settled()`；
  认知自纠与人机协同层（v6.6）：意图×内容价值二维研判引擎（`delete_text` / `correct_and_rewrite` / `undo_redo`），自动识别「临时废稿 / 正式工作文档 / 高危敏感内容」并穿透扫描多标签页——用户明确要求清空且当前是废稿时零弹窗自动留底秒清；若误停在已保存文件且隔壁开着草稿，或含密钥/密码/正式长文/混合尾段，自动脱敏预览并弹出跟随 Windows 系统明暗主题（读取 `AppsUseLightTheme`，绝不按昼夜乱切）的极简圆角目标决策卡片 `ask_user_decision()`（带语义证据徽章与“切草稿页/先备份再清/只清尾段/另开新页”等目标推进选项），动手前自动无损快照随时 `restore_snapshot`；
  治理层：Blast-Radius 高危防误点熔断、动作后局部像素+语义双模态验真、模态弹窗雷达、死循环/乒乓震荡熔断器与事务级文件/剪贴板回滚检查点（`task_checkpoint`）；
  视觉与创作层：140FPS Win32 Per-Pixel Alpha 液态极光 2.0 呼吸边框（遮挡/最小化后灵动岛顶中常驻）、目标锁定四角框、输入框内真拼音 + 1px 精准跟随中文候选栏液态玻璃虚拟输入法、100 键硬件扫描码、3D 相对视角、无过冲视口/滑块拖拽与像素直方图色彩探针。
  不要用于：普通网页浏览与 Web 应用操作（优先使用内置 browser 子代理）、纯文件/命令行可完成的任务（优先用 run_command）、带内核级反作弊的联机竞技网游。
---

# Windows 混合式自主操控指南（Gemini 液态极光 v6.6 Cognitive HITL）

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

### 3. 认知级内容价值判断、多标签防误清与极简决策卡片（v6.6 核心）
- **意图 × 内容价值二维思考（不傻问“清不清”，而是判断“该清什么、怎么护盘”）**：
  - `delete_text(mode="clear_all"|"delete_last_ai_write"|"replace"|"backspace"|"delete_forward"|"delete_line", ask_if_uncertain=True, user_explicit_delete=False)`：
    - **三维内容价值分类器**：自动把当前编辑区研判为 `disposable_draft`（临时短草稿 / AI 演示文本）、`valuable_work`（已保存正式文件 / 代码 / 结构化方案 / 长正文）或 `critical_sensitive`（含 API 密钥/Token、账号密码、手机号/身份证/银行卡或财务合同信息），并穿透扫描多标签编辑器（如 Win11 记事本）的隔壁标签页。
    - **废稿零打扰直清**：当用户已明确要求清空重写（`user_explicit_delete=True`）且研判为 `disposable_draft` 时，**零弹窗打扰**，自动留底内存快照后直接清理！
    - **多标签防误清（`wrong_tab_guard`）**：若当前误停在已保存正式文件、隔壁正开着草稿页，弹出目标确认卡（推荐「切到草稿页清空重写」/「新建空白标签页」/「先备份当前文件再清空」）。
    - **高价值/混合正文范围选择（`valuable_content_scope`）**：检测到重要或敏感内容时，预览区**自动对密钥、密码、手机号/卡号脱敏打码**，附上多行语义证据标签，并给出目标推进选项（先自动磁盘备份再清空 / 留住上方正文只清末尾草稿段 / 另开新页来写 / 确认无用直接清空）。
    - **100% 无损留底快照**：任何删除/替换前自动留存内存快照，随时 `undo_redo(action="restore_snapshot")` 无损还原。
  - `correct_and_rewrite(new_text, scope="last_ai_write"|"all"|"replace", user_explicit_delete=False, human_like=True)`：一键闭环完成「价值研判 → 目标/范围决策 → 留底备份 → 精准清删并自动对齐文末光标 → 输入框内实时英文拼音 + 1px 精准跟随候选栏重写」（切标签页或新开标签页后自动延续窗口句柄无缝续写）。
- **极简系统主题决策弹窗（`ask_user_decision`）**：
  - 严格读取 Windows 注册表系统主题 **`AppsUseLightTheme`**（系统浅色就浅色、系统深色就深色，绝不按昼夜乱切）；支持语义证据徽章自动换行、脱敏预览、2–4 个清晰选择卡（鼠标点击 / 数字键 `1–4` / `Enter` 选推荐 / `ESC` 取消 / “本次会话同类情况记住选择”）。
- **事务级文件/剪贴板回滚（`task_checkpoint`）**：长程高危操作前先 `create`，出错一键 `rollback`。

### 4. 跨软件通用输入框编排、极速单轮调用与 140FPS 液态极光 2.0（v6.7）
- **记事本只是范例，全套体验跨软件通用**：`edit_engine.find_editable_control()` 自动适配 **记事本 / Word / WPS / VS Code / Chrome / Edge / QQ / 微信 / 资源管理器 / 系统设置 / 表单与搜索框**——优先锁定当前焦点或真正可写的 `EditControl` / `DocumentControl`（绝不误抓网页正文或聊天记录），并在聊天软件里自动优先定位底部发消息输入框！
- **标志性视觉编排（光标淡入 → 曲线滑行 → 点击选中对话框 → 虚拟输入法打字）**：每次 `type_text` / `correct_and_rewrite` 都会先让极光虚拟光标在窗口内自然淡化冒出（`0→1`），沿贝塞尔弧线丝滑飞向真实输入框（配四角锁定框），以可见极光水波纹 + **零光标真实后台点击激活输入框**（UIA `SetFocus` / `WM_LBUTTONDOWN` / `InjectTouchInput`），随后光标优雅淡出、无缝切入输入框内真英文拼音 + 1px 精准跟随中文候选栏输入！
- **极速少轮次调用原则（大幅降低反重力等待耗时）**：
  - 优先单步直达：`type_text(..., title_keyword=..., bring_to_front=True, auto_end=True)` 或 `correct_and_rewrite(..., title_keyword=..., bring_to_front=True, auto_end=True)` 可在 **1 个工具调用内** 完成「绑定窗口 → 价值自评与清删 → 光标淡入弧线点击输入框 → 真拼音打字 → 淡出收尾」，无需拆成 `list_windows` → `focus_window` → `delete_text` → `type_text` → `end_session` 5 轮空耗！
  - 完整支持单机/沙盒游戏 100 键硬件扫描码与 3D 相对视角（`hold_keys` / `mouse_move_relative` / `action_sequence`）、Blender/CAD 视口精调（`viewport_drag`）与 Lightroom/PS 直方图量化调色（`color_probe` + `screenshot_region`）。

## 二、安全与反作弊红线
- 严禁用于带内核级反作弊的联机竞技网游；仅限单机游戏、创意沙盒、办公与专业创作软件。
- 遇到密码、支付/转账、验证码/人机校验（CAPTCHA）、UAC 管理员提权弹窗，立刻 `end_session()` 并交由用户亲自操作。
