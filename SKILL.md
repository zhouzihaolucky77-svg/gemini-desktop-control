---
name: desktop-control
description: >
  通过配套的 Windows 桌面操控 MCP 服务（desktop-control v3.5 Pro）实现无打扰、高审美的 Gemini 液态极光桌面自动化：
  采用 Win32 Per-Pixel Alpha 渲染 140FPS Gemini 蓝紫粉青柔光呼吸边框（实时追踪目标窗口，绝不粗暴强置顶）与星辉虚拟光标，
  办公软件优先走 UIA / PostMessage 后台无打扰通道；同时内置纯 Win32 SendInput 硬件扫描码、3D 相对视角、修饰键视口/滑块精调与像素直方图色彩探针，
  支持操控常规桌面软件（记事本、微信、WPS、Excel、剪映、系统设置）、单机/沙盒游戏人物、3D 建模软件（Blender/CAD/Fusion 360/Unity）及摄影调色（Lightroom/Photoshop/DaVinci）。
  不要用于：普通网页浏览与 Web 应用操作（优先使用内置 browser 子代理）、纯文件/命令行可完成的任务（优先用 run_command）、带内核级反作弊的联机竞技网游。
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
| **单机 / 沙盒游戏（如 Minecraft 单人、Roblox）** | `hold_keys` + `mouse_move_relative` + `action_sequence` | DirectInput 硬件扫描码长按与相对视角转向，需游戏窗口在前台 |
| **3D 建模（Blender / CAD / Fusion 360 / Unity）** | `viewport_drag` + `hold_keys(num1/3/7)` + `action_sequence` | 中键 Orbit / Shift+中键 Pan / Ctrl+中键 Zoom，变换优先走快捷键+精准数值输入 |
| **摄影调色（Lightroom / PS / DaVinci）** | `screenshot_region` + `color_probe` + `viewport_drag` | 先放大滑块区并用吸管量化色偏/曝光，再精细慢拉滑块或双击数值框精确输入 |

> 当目标软件拒绝后台输入且不在前台时，`type_text` / `hotkey` / `press_key` / `hold_keys` / `mouse_move_relative` / `viewport_drag` 会自动拦截并返回提示，**绝不会误粘贴或把按键发到用户当前正在用的其他窗口**。

## 专业多场景扩展实战指南（v3.5 Pro）

### 1. 单机 / 沙盒游戏操控（走位、视角与组合动作）
- **人物移动与奔跑**：调用 `hold_keys(keys=["w", "shift"], duration=1.2)` 发送 Win32 硬件扫描码（DirectInput / RawInput 均可识别）；松手或触发 `ESC` 急停时会在 `finally` 中逆序释放全部按键，绝不卡键。
- **3D 视角转向**：锁鼠标的第一人称/第三人称视角调用 `mouse_move_relative(dx=240, dy=-30, duration=0.28)`；需要按住右键拖镜头（如部分 RPG / Unity / Unreal 场景漫游）时加 `hold_button="right"`。
- **低延迟连招 / 组合路径**：用 `action_sequence(steps=[...])` 一次性下发最多 25 步串联动作（如「助跑 → 转向 → 跳跃 → 交互」），减少往返延迟且每步前实时检查 `ESC` 急停。
- **读取 HUD / 背包 / 小地图**：用 `screenshot_region(x, y, w, h, scale=1.8)` 局部高清放大，避免全屏压缩看不清小字。

### 2. 3D 建模软件（Blender / CAD / Fusion 360 / Maya）
- **视口操控**：
  - 旋转 Orbit：`viewport_drag(x1, y1, x2, y2, button="middle", duration=0.45)`
  - 平移 Pan：`viewport_drag(x1, y1, x2, y2, button="middle", modifiers=["shift"])`
  - 缩放 Zoom：`viewport_drag(x1, y1, x2, y2, button="middle", modifiers=["ctrl"])` 或 `mouse_scroll`
  - Maya / Substance 视口：`mouse_move_relative(dx, dy, hold_button="left", modifiers=["alt"])`
  - 预设三视图：`hold_keys(["num1"], 0.08)`（前）、`num3`（右）、`num7`（顶）、`num0`（摄像机）。
- **精准建模铁律**：做移动 / 旋转 / 缩放时，**优先用 `action_sequence` 走快捷键 + 轴锁定 + 精准数值输入**（例如 Blender：`press_key("g")` → `press_key("x")` → `type_text("2.5", press_enter=True, human_like=False, physical=True)`），比肉眼硬拖准得多；必要时还可结合 Blender Python API 脚本批处理复杂拓扑。

### 3. Lightroom / Photoshop / DaVinci 量化调色闭环
调色最忌讳仅凭压缩截图肉眼瞎猜，必须采用 **「局部放大定位 → 吸管量化采样 → 精准微调 → 复测收敛」** 闭环：
1. **局部放大面板**：先用 `screenshot_region(x, y, width, height, scale=1.6, grid=True)` 放大右侧直方图与基本调色滑块区（网格标注的是原始屏幕坐标，可直接瞄准滑块或数值输入框）。
2. **量化测色（`color_probe`）**：对照片主体（人脸肤色、天空高光、暗部阴影、白平衡灰点）调用 `color_probe(x, y, width=64, height=64)`，获取精确的 `RGB / HEX / HSL`、`luma_avg`（亮度）、`contrast_std`（反差）、`warm_cool_bias`（R-B 暖冷偏）、`green_magenta_tint`（绿/洋红偏）以及 `crushed_black / clipped_white`（死黑/高光溢白百分比）。
3. **零过冲微调**：
   - 拖动滑块：用 `viewport_drag(x1, y1, x2, y2, button="left", duration=0.55)`（Minimum-Jerk S 曲线 + 释放前 45ms 稳态停顿，杜绝松手回弹）；
   - 精确数值：直接双击滑块旁的数值框，用 `type_text("+0.35", press_enter=True, human_like=False, physical=True)` 精准写入。
4. **复测对比**：每调 2～3 个滑块后再次调用 `color_probe` + `screenshot_region` 检查高光是否溢白、肤色是否偏绿/偏黄，直到达成目标风格。

## 安全与反作弊红线

- **严禁用于带内核级反作弊的联机竞技网游**：本工具仅使用标准用户态 Win32 `SendInput`，**仅限单机游戏、创意沙盒（如 Minecraft 单人、Roblox Studio）、游戏引擎编辑器与专业创作软件**；绝不可用于、也不应尝试绕过任何内核级反作弊系统（如 Riot Vanguard、腾讯 ACE、Easy Anti-Cheat、BattlEye、Ricochet 等）或用于联机外挂/脚本刷分。
- 遇到 **密码输入、支付/转账确认、验证码 / 人机校验（CAPTCHA）、UAC 管理员提权弹窗** 时，立刻 `end_session()` 并请用户亲自操作。
- 不可逆高危操作（删除重要文件、卸载软件、覆盖原片/工程未备份、对外群发重要消息）前先征得用户确认。
