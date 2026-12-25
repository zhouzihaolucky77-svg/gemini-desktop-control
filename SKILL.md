---
name: desktop-control
description: >
  通过配套的 Windows 桌面操控 MCP 服务（desktop-control v3）实现无打扰、高审美的 Gemini 液态极光桌面自动化：
  采用 Win32 Per-Pixel Alpha 渲染 Gemini 蓝紫粉青柔光呼吸边框（实时追踪目标窗口，绝不粗暴强置顶）与 4x 抗锯齿星辉虚拟光标，
  优先通过 UI Automation Pattern 与 Win32 PostMessage 后台默默操控，绝不抢占用户的真实鼠标与前台焦点，同时支持 ESC 一键急停与边看屏自主排错闭环。
  当用户要求操控本机 Windows 桌面软件（如记事本、微信、WPS、Excel、剪映、系统设置等）时使用。
  不要用于：普通网页浏览与 Web 应用操作（优先使用内置 browser 子代理）、纯文件/命令行可完成的任务（优先用 run_command）。
---

# Windows 桌面无打扰操控指南（Gemini 液态极光 v3）

本技能与全局 MCP 服务器 `desktop-control`（`server.py` + `overlay.py`，已注册于 `~/.gemini/config/mcp_config.json`）配套使用。

## 核心哲学：像隐形助手一样默默干活，绝不打扰用户

1. **绝不抢真实鼠标**：
   - 默认全部采用 **后台无打扰通道**：按钮点击优先用 `ui_invoke(name_keyword)`（UI Automation `InvokePattern` / `SelectionItemPattern`）或 `mouse_click(..., physical=False)`（Win32 `PostMessage`）；文字输入优先用 `type_text(..., physical=False)`（后台 `WM_CHAR` / `ValuePattern`）。
   - 用户的物理鼠标完全自由，可以同时点击任何窗口或按钮；屏幕上只由精致的 **Gemini 星辉虚拟光标** 独立展示 AI 的操作轨迹与径向点击涟漪。
   - 只有在极少数纯自绘、拒绝后台消息的软件里，才显式传 `physical=True` 兜底。
2. **拟人打字与液态玻璃虚拟输入法（默认开启）**：
   - `type_text(text, human_like=True, task_type="auto", speed=1.0)` 会在目标输入光标附近浮现 **Gemini 液态玻璃虚拟输入法候选框**（逐键拼出拼音、实时刷新真实中文词库候选词、空格上屏高亮闪烁），**完全不干扰用户系统的真实输入法状态**。
   - 打字速度与节奏会自动根据 **任务性质**（`auto` 自动识别 `chat` 聊天 / `document` 文档 / `search` 搜索 / `form` 表单 / `code` 代码 / `fast` 极速）与 **文本字数** 动态平衡：短句自然舒缓有呼吸感，长文自动进入熟练连拼盲打模式并智能封顶总时长，不急躁也不拖沓。
   - 仅当需要瞬间粘贴超长原始内容时，才显式传 `human_like=False`。
3. **绝不粗暴强置顶**：
   - 调用 `focus_window(title_keyword)`（默认 `bring_to_front=False`）仅绑定目标窗口 `hwnd` 并让 **Gemini 液态极光柔光边框** 实时跟随它发光，绝不抢占用户正在使用的前台窗口；最小化的窗口也保持最小化（后台输入照样生效）。
   - **除非用户明确要求，严禁传 `bring_to_front=True`**，也不要自己调用 `SetForegroundWindow` / 弹出测试窗口，否则会把窗口突然顶到最上面打扰用户。
   - 特效只在目标窗口露出来的部分显示：被其他窗口挡住的区域会自动裁剪掉，不会穿模。
   - 用户拖动或缩放该窗口时，柔光边框会实时丝滑跟随。
3. **边看屏、遇错自恢复**：
   - 关键步骤后调用 `screenshot()` + `read_file` 观察真实画面；遇到异常弹窗、按钮未响应或焦点问题，自主识别并换方案重试，直到真正完成用户目标。
4. **随时可急停与优雅收尾**：
   - 顶部毛玻璃灵动岛提示按 **`ESC`** 一键全局急停（工具返回 `aborted: true` 时立即停手）。
   - 任务全部验证完成后，**务必调用 `end_session()`** 优雅撤掉柔光边框。

## 常见 Windows 软件适配速查

| 软件类型 | 推荐通道 | 适配要点 |
| :--- | :--- | :--- |
| **记事本 / Notepad++ / 传统 Win32 对话框** | 默认后台（`physical=False`） | 完美支持后台 `WM_CHAR`（含 Emoji UTF-16 代理对）与无打扰输入法候选框，完全不抢焦点 |
| **系统设置 / 计算器 / 资源管理器** | `ui_invoke` + 后台通道 | 按钮优先 `ui_invoke(name_keyword)`，零鼠标劫持 |
| **微信 / QQ (QQNT)** | 确认在前台后 `physical=True` | 自绘/Electron 输入框拒绝后台 `WM_CHAR`；`task_type="chat"` 自动用 `Shift+Enter` 换行防误发 |
| **WPS / Word / Excel** | 按钮用 `ui_invoke`，正文 `physical=True` | Ribbon 菜单按钮支持 UIA，文档正文与单元格输入需前台聚焦后 `physical=True` |
| **VS Code / Chrome / Edge / Electron** | `screenshot(grid=True)` + `physical=True` | UIA 树深（已加 2.8s 防卡死保护），网页操作仍优先用内置 `browser` 子代理 |
| **剪映 / Qt / 自绘创意软件** | `screenshot(grid=True)` + `physical=True` | 纯自绘界面结合网格坐标截图精准点击与输入 |

> 当目标软件拒绝后台输入且不在前台时，`type_text` / `hotkey` / `press_key` 会自动拦截并返回提示，**绝不会误粘贴或误触发快捷键到用户当前正在用的其他窗口**。

## 安全红线

- 遇到 **密码输入、支付/转账确认、验证码 / 人机校验（CAPTCHA）、UAC 管理员提权弹窗** 时，立刻 `end_session()` 并请用户亲自操作。
- 不可逆高危操作（删除重要文件、卸载软件、对外群发重要消息）前先征得用户确认。
