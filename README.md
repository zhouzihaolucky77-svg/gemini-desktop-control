# Gemini Desktop Control (`gemini-desktop-control`)

> **无打扰、高颜值、最高 140 FPS 的 Windows 桌面自动化 MCP Server & Agent Skill（v4.0 Ultra）**  
> *Non-intrusive, up to 140 FPS Windows Desktop Automation MCP Server featuring Set-of-Mark Visual Grounding, Offline Native WinRT OCR, Occlusion-Proof Background Capture, Aurora 2.0 Target Lock Overlay & Adaptive Frosted-Glass Virtual IME.*

![Light Mode Preview](assets/ime_light.png)

---

## 🚀 v4.0 Ultra 旗舰大更新 / What's New in v4.0 Ultra

对标 2025–2026 前沿 Windows GUI Agent 架构（Microsoft UFO2 / OmniParser SoM / WinRT 原生通道），在**零重型第三方依赖、理论 358 FPS 满帧性能**的基础上，全面补齐「看得穿、找得准、点不偏、绝不抢鼠」四大核心能力：

- **🎯 Set-of-Mark (SoM) 视觉编号定位（`annotated_screenshot` + `click_mark`）**：
  - 自动深层扫描目标窗口全部可交互 UIA 控件，在截图上叠加谷歌四色圆角数字标牌 `[1]..[N]` 并缓存几何中心；AI 只需喊 `click_mark(14)` 即可 **99%+ 精准点击**，彻底告别盲猜像素坐标。
- **👁️ 零依赖原生离线 WinRT OCR（`ocr_find` + `ocr_click`）**：
  - 直连 Windows 10/11 系统内置 `Windows.Media.Ocr` 引擎（零 pip 依赖、零显存占用、中英混排高精度），哪怕遇到**剪映、Photoshop、游戏菜单、自绘画布**等无 UIA 树界面，屏幕上有字就能秒定位并精准点击！
- **🪟 穿透遮挡后台窗口截图（`capture_window`）**：
  - 调用 Win32 `PrintWindow(PW_RENDERFULLCONTENT)` + `DwmGetWindowAttribute(DWMWA_EXTENDED_FRAME_BOUNDS)` 自动裁掉 Win11 阴影黑边——**即使目标窗口被你正在用的软件完全盖在底层，AI 也能清晰看见完整画面**，真正做到 100% 不切窗、不置顶。
- **🖱️ 25ms 闪点归位 + 同窗感知「主人优先礼让」**：
  - 彻底消灭 `physical=True` 拖走鼠标的顽疾：所有物理点击/划选均自动记录并瞬移归位真实光标；
  - `ui_invoke` 升级原生 COM + 28 层深层 BFS（全面覆盖 Chrome / Edge / Electron 深层网页链接），新增 `read_ui_text(scroll_pages=N)` 后台翻页读长文与 `select_text()` 划选复制；
  - **智能同窗礼让守卫（Window-Scoped Human Yield）**：仅当检测到主人正在操作**同一个被绑定窗口**时才温和礼让暂停 1.4 秒；主人在别的窗口办公/刷网页时，AI 后台全速运转绝不中断。
- **⚡ 智能等待、多显示器、剪贴板与无打扰分屏**：
  - 新增 `wait_for_change()`（后台像素差分等待画面加载稳定）与 `wait_for_text()`（WinRT OCR 等待目标文字出现），告别盲目 `sleep`；
  - 新增 `list_monitors()` 与 `screenshot(monitor=0/1/2)` 多屏支持、`clipboard_get/set` 以及不抢焦点的 `window_manage`（`snap_left` / `snap_right` / `center` / `move_resize`）。
- **✨ 极光 2.0 视觉进化（`overlay.py`）**：
  - **目标锁定微光框（Target Lock Reticle）**：触发 `click_mark` / `ui_invoke` / `ocr_click` 前，在控件四周闪现 0.48s 蓝紫渐变四角锁定框；
  - **灵动岛防遮挡自动避让**：鼠标靠近顶部灵动岛时自动淡出至 16% 透明度，绝不挡住浏览器标签页，并支持步骤进度细条显示。

![Set-of-Mark v4.0 Preview](assets/som_v4_preview.png)

---

## 🔥 v3.5 Pro 历史核心特性（全部完整保留）

本次升级在保持**零额外第三方依赖**与**最高 140 FPS 极光悬浮层**的基础上，正式把适用边界从日常办公软件拓展至**单机/沙盒游戏、3D 建模与专业摄影调色**，并补齐了**长时间连续运行加固**：

- **🎮 单机 / 沙盒游戏操控引擎（新增 `pro_input.py`）**：
  - 新增 `hold_keys`：纯 Win32 `SendInput` **100 键硬件扫描码长按**（兼容 DirectInput / RawInput，如 `W+Shift` 奔跑），`ESC` 急停必逆序释放，绝不卡键；
  - 新增 `mouse_move_relative`：Minimum-Jerk S 曲线 **3D 相对视角转向**（支持锁鼠标视角与 `hold_button="right"` 右键转镜头）；
  - 新增 `action_sequence`：单次调用低延迟串联最多 25 步复合动作，显著降低往返延迟。
- **🧊 3D 建模软件视口精调（Blender / CAD / Fusion 360 / Maya / Unity）**：
  - 新增 `viewport_drag`：原生支持修饰键视口操作——中键 Orbit 旋转、`Shift+中键` Pan 平移、`Ctrl+中键` Zoom 缩放；
  - 扫描码表内置小键盘 `num0`～`num9`，直接切换前/右/顶/摄像机三视图，配合 `action_sequence` 走快捷键 + 精准数值变换。
- **🎨 Lightroom / Photoshop / DaVinci 量化调色闭环**：
  - 新增 `screenshot_region`：局部高清放大（最高 3x）并叠加原始屏幕坐标网格，精准定位调色滑块与直方图；
  - 新增 `color_probe`：像素吸管与直方图分析，直接返回 `RGB / HEX / HSL`、亮度均值、反差、暖冷/绿洋红偏色及死黑/高光溢白百分比，拒绝肉眼瞎猜；
  - `viewport_drag` 末尾内置 45ms 稳态停顿，精细拉动滑块零过冲。
- **⚡ 极致 140Hz 流畅度引擎（v3.5.1 渲染与定时重构）**：
  - **四边条预烘焙极光渲染**：仅着色窗口四周窄边条（告别全屏 8.3MB 大图分配模糊），单帧峰值耗时从 `62.92 ms` 暴降至 **`4.79 ms`**（平均 **`3.02 ms`**，理论 **`330+ FPS`**），彻底消灭周期性掉帧卡顿并让极光升级为原生满帧流动；
  - **脏矩形增量合成 + Win32 `UpdateLayeredWindowIndirect(prcDirty)` + DWM VSync 硬件锁帧**，仅提交画面变化区域；
  - **双模式光标运动学**：点对点滑行用三次贝塞尔最小急动度曲线，拖拽/视口旋转自动切入 `cursor_mode="track"` 140Hz 临界阻尼零复位追踪 + 时间衰减拖尾；
  - **120–140Hz 1ms 高精度输入引擎**：`pro_input.py` 全面接入 `winmm.timeBeginPeriod(1)` 与微秒级锁帧（实测 140Hz 定时抖动均值仅 **`0.010 ms`**）。
- **🔋 长续航连续作业加固**：
  - 自动滚动清理 `%TEMP%\agy_desktop_shots` 临时截图（默认仅保留最新 30 张），连续跑几小时不撑爆磁盘；
  - 每 30 秒周期心跳同步 + 目标窗口关闭自动清理失效句柄，`desktop_info()` 新增运行时长与缓存计数观测。
- **🛡️ 明确安全与反作弊红线**：
  - 全链路物理工具接入前台守卫，窗口退到后台自动拦截防误触；**仅限单机游戏、创意沙盒与专业创作软件，严禁用于带内核级反作弊的联机竞技网游**。

---

## 核心特性 / Highlights

- **绝不抢占真实鼠标与前台焦点**：默认走 UI Automation（`InvokePattern` / `SelectionItemPattern` / `ValuePattern`）与 Win32 后台 `PostMessage`（含 Emoji UTF-16 代理对支持），你的物理鼠标和正在使用的前台窗口完全不受打扰。
- **最高 140 FPS 极光液态玻璃悬浮层（Win32 Per-Pixel Alpha）**：
  - 常驻零拷贝 Win32 DIB 缓冲 + `winmm.timeBeginPeriod(1)` 1ms 高精度锁帧，自动匹配显示器刷新率（最高 **140 FPS**），硬件级 DWM 柔和淡入/淡出。
  - **Z-Order 实时窗口遮挡裁剪**：特效与目标窗口严格处于同一层级，被其他窗口遮挡多少就自动裁剪多少，绝不“穿模”盖住别的软件。
  - 贴合 Windows 11 8px 圆角柔和极光细边，绝不晃眼。
- **人类曲线变速虚拟光标**：
  - 4x 超采样实心圆角三角 Gemini 极光渐变光标，沿三次贝塞尔自然弧线 + 人类最小急动度 S 型曲线（$10t^3 - 15t^4 + 6t^5$）变速滑行，配费茨定律自适应时长与速度感应微拖尾。
- **明暗自适应毛玻璃虚拟输入法 + 拟人打字引擎**：
  - 自动检测目标窗口明暗底色，切换 Win11 珍珠白磨砂 / 深邃烟熏毛玻璃候选框（`Segoe UI` 比例拼音 + `jieba` / `pypinyin` 真实中文词库候选词动态收窄），**绝不干扰系统真实输入法状态**。
  - 自动按 **任务性质**（`chat` 聊天 / `document` 文档 / `search` 搜索 / `form` 表单 / `code` 代码 / `fast` 极速）与 **文本字数** 平衡打字节奏：短句舒缓有呼吸感，长文自动提速连拼并平滑封顶总时长。
- **v3.5 Pro 多场景扩展（单机/沙盒游戏 · 3D 建模 · Lightroom/PS 调色）**：
  - 纯 Win32 `SendInput` **100 键硬件扫描码长按**（DirectInput / RawInput 游戏与 Blender 小键盘视角均可识别，`ESC` 急停必释放防卡键）；
  - **S 曲线 3D 相对视角转向**（支持锁鼠标视角与按住右键/修饰键拖镜头）；
  - **修饰键视口/滑块精调拖拽**（Blender 中键 Orbit / Shift+中键 Pan / Ctrl+中键 Zoom、Lightroom 滑块零过冲微调）；
  - **局部高清网格放大 + 像素直方图色彩探针**（量化测量 RGB/HEX/HSL、亮度均值、暖冷/绿洋红偏色及死黑/溢白占比）；
  - **长续航会话加固**：自动滚动清理临时截图（默认保留最近 30 张）、30 秒心跳保活、目标窗口关闭自动清理失效句柄，适配长时间连续作业。
- **完善的安全护栏**：
  - 全局 **`ESC` 一键急停**（~25–40ms 响应，自动释放所有按住的按键与鼠标键）；
  - 针对微信/QQ/WPS/Electron/游戏/3D 等需要前台输入的软件，内置前台守卫，自动拦截非前台误粘贴与误触发快捷键，杜绝误操作其他窗口；
  - **反作弊红线**：仅限单机游戏、创意沙盒（如 Minecraft 单人、Roblox Studio）与专业创作软件，**严禁用于带内核级反作弊的联机竞技网游**。

---

## 视觉预览 / Previews

| 暗色编辑器（代码模式） | 实心极光圆角三角光标（明/暗背景） |
| :---: | :---: |
| ![Dark Mode Preview](assets/ime_dark.png) | ![Cursor Preview](assets/cursor_solid.png) |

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
看到输出屏幕分辨率、前台窗口 JSON 即表示环境就绪。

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
*(若使用 Antigravity，可将本仓库中的 `SKILL.md` 一并放入 `~/.gemini/config/skills/desktop-control/` 获得最佳引导效果。)*

---

## 提供给 AI 的 MCP 工具一览

| 工具名 | 说明 |
| :--- | :--- |
| `start_session` / `end_session` | 开启 / 优雅淡出关闭液态玻璃极光 2.0 悬浮层 |
| `list_windows` / `list_monitors` / `desktop_info` | 枚举可见窗口、多显示器虚拟坐标与当前绑定状态 |
| `focus_window(title_keyword, bring_to_front=False)` | 绑定目标窗口并开启实时追踪（默认绝不抢前台） |
| `capture_window(title_keyword)` | **v4.0** Win32 `PrintWindow` 穿透遮挡后台窗口截图（不切窗、自动去阴影边） |
| `annotated_screenshot` / `click_mark(id)` | **v4.0** Set-of-Mark 自动编号标注截图 + 目标锁定框精准点击 |
| `ocr_find(text)` / `ocr_click(text)` | **v4.0** Windows 原生离线 WinRT OCR 中英文识字找点与点击（通吃自绘/游戏/剪映） |
| `wait_for_change` / `wait_for_text` | **v4.0** 智能像素变化检测与 OCR 文字出现等待，告别盲目 sleep |
| `read_ui_text(scroll_pages)` / `select_text` | **v4.0** 后台自动滚轮多屏读文 + 无感划选复制并归位光标 |
| `clipboard_get` / `clipboard_set` / `window_manage` | **v4.0** 安全剪贴板读写与无打扰贴边分屏/窗口管理 |
| `screenshot(grid=False, monitor=1)` | 多屏截屏观察（可选叠加坐标网格辅助视觉定位） |
| `inspect_ui` / `ui_invoke` | 深层 28 级 UIA 控件遍历与静默触发（拒绝静默时 25ms 闪点归位） |
| `mouse_move` / `mouse_click` / `mouse_drag` / `mouse_scroll` | 曲线变速虚拟光标移动、后台点击、拖拽与滚轮 |
| `type_text(text, human_like=True, task_type="auto", speed=1.0)` | 虚拟输入法 + 拟人自适应节奏输入（支持中英混排与 Emoji） |
| `hotkey` / `press_key` / `wait_seconds` | 带前台防误触保护的快捷键与按键 |
| `hold_keys(keys, duration)` | Win32 硬件扫描码多键长按（游戏移动/冲刺、Blender 小键盘视角），绝不卡键 |
| `mouse_move_relative(dx, dy, ...)` | S 曲线相对鼠标增量（3D 游戏视角、右键/Alt 视口旋转） |
| `viewport_drag(x1, y1, x2, y2, button, modifiers)` | 修饰键视口/滑块精调拖拽（Blender Orbit/Pan/Zoom、Lightroom 零过冲拉滑块） |
| `screenshot_region(x, y, w, h, scale, grid)` | 局部高清放大截图（HUD、直方图、调色滑块与属性面板），标注原始屏幕坐标 |
| `color_probe(x, y, width, height)` | 像素吸管与直方图分析（RGB/HEX/HSL、亮度、暖冷/绿洋红偏色、死黑/溢白占比） |
| `action_sequence(steps)` | 单次调用低延迟串联最多 25 步复合动作（游戏连招、建模宏、多滑块调色） |

---

## 常见 Windows 软件适配

| 软件类型 | 推荐通道 | 说明 |
| :--- | :--- | :--- |
| 记事本 / Notepad++ / Win32 对话框 | 默认后台（`physical=False`） | 完美后台输入与虚拟输入法追踪，零焦点打扰 |
| 系统设置 / 计算器 / 资源管理器 | `ui_invoke` + 后台通道 | 按钮静默点击 |
| 微信 / QQ (QQNT) | 前台聚焦后 `physical=True` | 自动使用 `Shift+Enter` 换段防误发送 |
| WPS / Word / Excel | 菜单用 `ui_invoke`，正文 `physical=True` | Ribbon 支持 UIA，正文需前台 |
| VS Code / Chrome / 剪映 / 自绘软件 | `screenshot(grid=True)` + `physical=True` | 结合网格截图视觉定位 |
| 单机 / 沙盒游戏（Minecraft 单人 / Roblox 等） | `hold_keys` + `mouse_move_relative` + `action_sequence` | DirectInput 硬件扫描码与相对视角，严禁用于带反作弊联机网游 |
| 3D 建模（Blender / CAD / Fusion 360 / Unity） | `viewport_drag` + `hold_keys(num1/3/7)` + `action_sequence` | 修饰键视口导航 + 快捷键/精准数值变换 |
| 摄影与视频调色（Lightroom / PS / DaVinci） | `screenshot_region` + `color_probe` + `viewport_drag` | 局部放大 + 量化测色 + 零过冲滑块微调闭环 |

---

## License

[MIT License](LICENSE)
