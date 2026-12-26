---
name: desktop-control
description: >
  Windows 混合式自主桌面操作系统引擎（desktop-control v6.0 Singularity）——全面打破“一切靠点鼠标”的认知茧房，融合并超越 cua-driver 与 OSWorld 2.0 治理范式：
  首创「六级混合执行金字塔」：Tier 0 应用原生协议直通桥（Excel/WPS 表格、Word/WPS 文字、PPT/WPS 演示活体 COM + 资源管理器 Shell.Application，零点击零抢焦点）→ Tier 1 全 7 大 UIA+MSAA 语义总线 → Tier 2 ElementFromPoint 坐标升维 → Tier 3 递归子句柄 PostMessage → Tier 4 Win32 合成触控 InjectTouchInput（0.0px 物理光标移动）→ Tier 5 25ms 闪点兜底；
  感知层实现三模态原子融合 `observe_window()`（PrintWindow 穿透遮挡截图 + UIA 能力树 + 自动离线 WinRT OCR 融合统一 Token `e*/o*` + 跨帧 `stable_id` + 语义差分 `delta` 省 91% Token）+ 2.4× 多尺度精微放大 `inspect_micro_region()` + 稳态视觉等待 `wait_for_settled()`；
  治理层内置 OSWorld 2.0 级 TVAE 运行时自愈内核：高危不可逆操作防误点熔断器（Blast-Radius Guard）、动作后局部像素+语义双模态验真（杜绝假成功）、模态弹窗阻塞雷达（`GetLastActivePopup`）、死循环/乒乓震荡熔断器与事务级文件/剪贴板一键回滚检查点（`task_checkpoint`）；
  同时保留 140FPS Win32 Per-Pixel Alpha Gemini 液态极光 2.0 呼吸边框、目标锁定四角框、防遮挡灵动岛、液态玻璃中文虚拟输入法，以及 100 键硬件扫描码、3D 相对视角、无过冲视口/滑块拖拽与像素直方图色彩探针。
  不要用于：普通网页浏览与 Web 应用操作（优先使用内置 browser 子代理）、纯文件/命令行可完成的任务（优先用 run_command）、带内核级反作弊的联机竞技网游。
---

# Windows 混合式自主操控指南（Gemini 液态极光 v6.0 Singularity）

配套全局 MCP 服务器 `desktop-control`（共 49 个正交工具：`server.py` + `native_bridge.py` + `bg_driver.py` + `state_engine.py` + `reliability.py` + `vision_tools.py` + `overlay.py` + `pro_input.py` + `typing_engine.py` + `_winrt_ocr.ps1`）。

## 一、核心原则：能走原生协议绝不盲点界面，每一步必须可验真、可防呆、可回滚

### 1. Tier 0 · 应用原生协议直通（零点击、零焦点劫持、100% 确定性）
在点任何 GUI 按钮之前，如果目标属于以下应用，**优先直接走 Tier 0**：
- **Windows 资源管理器**：`explorer_live_state()` 直接枚举所有已打开的文件夹标签页、精确本地路径和当前选中的文件列表（0 截图、0 点击）。
- **活体 Excel / WPS 表格**：`office_excel(action="info"|"read"|"write", cell_range="A1:F10", values_json=...)` 直接附着到用户已打开的工作簿，毫秒级批量读写任意二维单元格区域，完全不碰鼠标焦点。
- **活体 Word / WPS 文字**：`office_word(action="info"|"read"|"append"|"insert_at_cursor", text=...)` 直接读写活动文档正文。
- **活体 PowerPoint / WPS 演示**：`office_ppt(action="info"|"read_slide"|"add_slide", ...)` 直接读取/新增幻灯片内容。
- **进程与模态弹窗雷达**：`window_radar(title_keyword)` 秒查目标窗口所属进程及是否正被意外模态对话框（报错框/保存框/确认框）锁死。

### 2. Tier 1–5 · 三模态原子闭环（Observe → Act & Verify → Diff）
对没有原生 COM 接口的任意桌面应用，遵循黄金四步闭环：
1. **原子融合观测 `observe_window(title_keyword, include_ocr="auto", diff_only=False)`**：
   - 单次调用返回：`PrintWindow` 穿透遮挡截图 + 全量 UIA 7 大 Pattern 能力树 + 自绘界面自动融合离线 WinRT OCR + 统一短 Token（`e1..eN` / `o1..oM`）+ 跨帧抗漂移 `stable_id` + **`modal_blocker` 弹窗预警** + **语义差分 `delta`**。
   - 动作后的复查传 `diff_only=True`，只返回发生变化的控件与状态文本，实测可省 **60%–91% Token**！
2. **多尺度精微放大 `inspect_micro_region(ref="e4", radius=160, zoom=2.4)`**：
   - 遇到密集表格、微缩图标、4K 小字或 Lightroom 细滑块看不清时，直接从无损 `PrintWindow` 原图裁出 2.4× 放大特写 + 原始屏幕坐标标尺 + 局部 WinRT OCR。
3. **带 TVAE 自验证的统一执行 `act_element(ref, action, value, delivery_mode="background", verify=True)`**：
   - 自动走 **五级零光标后台投递阶梯**：UIA+MSAA 全模式总线 → `ElementFromPoint` 向上 3 层升维 → 递归子句柄 `PostMessage` → **Win32 合成触控 `InjectTouchInput`（`TOUCH_FEEDBACK_NONE`，0.0px 物理光标移动 + 遮挡防误触守卫）** → 仅 `auto` 模式下才走 25ms 闪点兜底。
   - 支持动作：`click` / `invoke` / `set_value`（静默填表不碰剪贴板）/ `toggle` / `select` / `expand` / `collapse` / `set_range` / `scroll` / `read`。
   - **内置 TVAE 运行时治理**：
     - **Blast-Radius 防误点熔断**：命中“永久删除 / 格式化 / 确认支付 / 转账 / 卸载 / 关机”等高危词时自动拦截，除非获得主人授权后显式传 `confirm_destructive=True`；
     - **双模态自动验真**：自动比对目标控件局部像素差（`local_pixel_diff`）、语义状态变化与新弹窗触发，返回 `verified_effect`，彻底杜绝“点了没生效却以为成功”的假完成幻觉；
     - **死循环与乒乓震荡熔断**：连续 2 次无效果重复或 `A↔B` 震荡时自动触发 `loop_guard` 给出模态切换建议。
4. **稳态与语义等待 `wait_for_settled()` / `wait_for_state_change()`**：
   - 等待加载动画彻底静止（`diff < 0.85` 持续 `settle_sec`）并可选校验 `expect_text` / `expect_modal`，告别盲目 `sleep` 与加载中误点。

### 3. 事务级安全检查点（`task_checkpoint`）
在执行长程、多文件或可能覆盖用户数据的桌面操作前：
- 先调 `task_checkpoint(action="create", label="修改前备份", file_paths=[...], save_clipboard=True)` 留下轻量级字节快照与剪贴板备份；
- 一旦操作失误或需要撤销，一键 `task_checkpoint(action="rollback", checkpoint_id="...")` 原子回滚。

### 4. 140FPS 液态极光 2.0 视觉与专业创作扩展（游戏 / 3D / 调色）
- **无打扰视觉与中文拟人输入法**：`focus_window(title_keyword)`（默认 `bring_to_front=False`）仅绑定窗口并显示 140FPS 柔光追踪边框、Target Lock 四角微光锁定框与防遮挡灵动岛；需要拟人中文输入展示时用 `type_text(text, human_like=True)`（液态玻璃拼音候选框，不干扰系统真实输入法），需要后台极速填表时用 `act_element(ref, "set_value", text)`；按 **`ESC`** 全局急停，结束后务必 `end_session()`。
- **单机/沙盒游戏**：`hold_keys`（100 键硬件扫描码 + 急停防卡键）、`mouse_move_relative`（3D 相对视角）、`action_sequence`（最多 25 步低延迟连招）。
- **3D 建模（Blender/CAD/Fusion 360/Unity）**：`viewport_drag`（中键 Orbit / Shift+中键 Pan / Ctrl+中键 Zoom），数值变换优先快捷键 + 精确输入。
- **摄影调色（Lightroom/PS/DaVinci）**：`inspect_micro_region` / `screenshot_region(grid=True)` + `color_probe`（RGB/HSL/反差/冷暖偏/洋红绿偏/死黑溢白占比）+ `viewport_drag`（Minimum-Jerk S 曲线零过冲滑块）。

## 二、安全与反作弊红线
- 严禁用于带内核级反作弊的联机竞技网游；仅限单机游戏、创意沙盒、办公与专业创作软件。
- 遇到密码、支付/转账、验证码/人机校验（CAPTCHA）、UAC 管理员提权弹窗，立刻 `end_session()` 并交由用户亲自操作。
