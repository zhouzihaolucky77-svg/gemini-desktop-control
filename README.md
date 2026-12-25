# Gemini Desktop Control (`gemini-desktop-control`)

> **无打扰、高颜值、最高 140 FPS 的 Windows 桌面自动化 MCP Server & Agent Skill**  
> *Non-intrusive, up to 140 FPS Windows Desktop Automation MCP Server with Adaptive Frosted-Glass Virtual IME & Curved Minimum-Jerk Virtual Cursor.*

![Light Mode Preview](assets/ime_light.png)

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
- **完善的安全护栏**：
  - 全局 **`ESC` 一键急停**（~40ms 响应）；
  - 针对微信/QQ/WPS/Electron 等拒绝后台输入的软件，自动拦截非前台误粘贴与误触发快捷键，杜绝误操作其他窗口。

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
| `start_session` / `end_session` | 开启 / 优雅淡出关闭液态玻璃极光悬浮层 |
| `list_windows` / `desktop_info` | 枚举可见窗口、分辨率与当前绑定状态 |
| `focus_window(title_keyword, bring_to_front=False)` | 绑定目标窗口并开启实时追踪（默认绝不抢前台） |
| `screenshot(grid=False)` | 截屏观察（可选叠加坐标网格辅助视觉定位） |
| `inspect_ui` / `ui_invoke` | 后台遍历 UIA 控件树并静默触发点击（2.8s 防卡死保护） |
| `mouse_move` / `mouse_click` / `mouse_drag` / `mouse_scroll` | 曲线变速虚拟光标移动、后台点击、拖拽与滚轮 |
| `type_text(text, human_like=True, task_type="auto", speed=1.0)` | 虚拟输入法 + 拟人自适应节奏输入（支持中英混排与 Emoji） |
| `hotkey` / `press_key` / `wait_seconds` | 带前台防误触保护的快捷键与按键 |

---

## 常见 Windows 软件适配

| 软件类型 | 推荐通道 | 说明 |
| :--- | :--- | :--- |
| 记事本 / Notepad++ / Win32 对话框 | 默认后台（`physical=False`） | 完美后台输入与虚拟输入法追踪，零焦点打扰 |
| 系统设置 / 计算器 / 资源管理器 | `ui_invoke` + 后台通道 | 按钮静默点击 |
| 微信 / QQ (QQNT) | 前台聚焦后 `physical=True` | 自动使用 `Shift+Enter` 换段防误发送 |
| WPS / Word / Excel | 菜单用 `ui_invoke`，正文 `physical=True` | Ribbon 支持 UIA，正文需前台 |
| VS Code / Chrome / 剪映 / 自绘软件 | `screenshot(grid=True)` + `physical=True` | 结合网格截图视觉定位 |

---

## License

[MIT License](LICENSE)
