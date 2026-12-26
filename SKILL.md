---
name: desktop-control
description: >
  Windows 微内核混合式自主桌面操作系统引擎（desktop-control v7.0 Microkernel Foundation）——微内核 + 插件目录 + 独立 140FPS 渲染守护进程 + 统一 ElementIR 中间表示 + 采集层隐私黑名单与像素脱敏 + 核心常驻工具与动态工具组/元路由架构：
  默认仅常驻暴露 16 个精简 MCP 工具（12 核心常驻 + 4 元路由/工具组/隐私控制，Schema 体积直降 71.9%），其余 41 个专项工具按 6 大插件组（`vision` / `input` / `window` / `hitl_extra` / `office` / `creative`）收束，通过 `invoke_tool(tool, args)` 零膨胀直调或 `manage_tool_groups(action="activate", groups=[...])` 动态按需挂载（`--all-tools` 保留全量兼容）。
  内置六级零抢鼠混合执行金字塔（Tier 0 活体 Office/WPS/资源管理器 COM → Tier 1 全 7 大 UIA+MSAA → Tier 2 ElementFromPoint → Tier 3 PostMessage → Tier 4 Win32 InjectTouchInput 0.0px 光标移动 → Tier 5 25ms 闪点兜底）、三模态统一 `ElementIR` 原子观测与语义差分（省 91% Token）、采集层隐私硬拦截（密码管理器/UAC/网银/收银台禁止采集 + 密码输入框像素实时模糊打码 + UIA/OCR/剪贴板密钥 PII 自动脱敏）、意图×内容价值二维认知自纠 HITL 与跟随 Windows 系统主题（`AppsUseLightTheme`）决策卡、独立 140FPS Win32 Per-Pixel Alpha 极光 2.0 渲染进程（`renderer/overlay_daemon.py`）、通用跨软件输入框光标淡入弧线点击编排与行内真拼音 1px 跟随虚拟输入法。
  不要用于：普通网页浏览与 Web 应用操作（优先使用内置 browser 子代理）、纯文件/命令行可完成的任务（优先用 run_command）、带内核级反作弊的联机竞技网游。
---

# Windows 微内核自主操控指南（desktop-control v7.0 Microkernel）

## 一、v7.0 微内核分层架构

```
desktop-control/
├── server.py               # ~160 行微内核启动器（默认仅挂载 16 个核心+元路由工具，--all-tools 兼容全量）
├── kernel/
│   ├── element_ir.py       # 统一 ElementIR / WindowSnapshotIR 数据结构（UIA/OCR/SoM 同构）
│   ├── privacy_guard.py    # 采集层隐私黑名单（硬阻断 UAC/密码库/收银台 + 像素模糊遮罩 + 文本脱敏）
│   ├── context.py          # 可注入 RuntimeContext（窗口绑定、同窗礼让、独立渲染客户端、输入框激活）
│   └── registry.py         # 微内核插件注册表 + 动态工具组挂载/卸载 + 统一元路由
├── renderer/
│   ├── overlay_daemon.py   # 独立 140FPS Win32 渲染守护进程（含父进程心跳自愈，绝不残留僵尸层）
│   └── overlay_client.py   # 0.05ms 本机 UDP 零锁 IPC 视觉编排客户端
└── plugins/                # 6 大领域插件目录（共注册全部 53 个领域工具 + 4 个内核路由工具）
    ├── core_session.py     # 会话、窗口枚举/绑定、多屏与弹窗雷达
    ├── perception.py       # ElementIR 三模态融合、SoM、离线 WinRT OCR、局部放大、调色探针
    ├── actions.py          # 统一元素操控、通用虚拟输入法、零光标后台键鼠、UIA 读文与脱敏剪贴板
    ├── hitl_edit.py        # 认知内容价值删除/自纠重写、系统主题决策卡、无损快照撤销与事务检查点
    ├── office_native.py    # Tier-0 活体 Excel/WPS、Word/WPS、PPT/WPS 与资源管理器 COM 直通桥
    └── pro_creative.py     # 100 键硬件扫描码、3D 相对视角、视口/滑块精调与 25 步低延迟序列
```

## 二、核心常驻工具（12 个）+ 动态工具组与元路由（4 个）

默认 MCP 暴露面仅 **16 个工具**（较平铺 57 个减少 **71.9%** 上下文 Schema 开销）：

### 1. 12 个核心常驻工具（覆盖 95% 日常桌面任务）
- **会话与绑定**：`start_session` / `end_session` / `desktop_info` / `list_windows`（含 `privacy_blocked` 与进程名） / `focus_window(bring_to_front=False)`
- **统一 ElementIR 感知与等待**：`observe_window(title_keyword, include_ocr="auto", diff_only=False)` / `wait_for_settled()`
- **统一操控与跨软件虚拟输入法**：`act_element(ref, action, value)` / `type_text(..., bring_to_front=True, auto_end=True)`
- **认知自纠与系统主题 HITL**：`delete_text` / `correct_and_rewrite(..., bring_to_front=True, auto_end=True)` / `ask_user_decision`

### 2. 4 个微内核元路由、动态工具组与隐私控制工具
- `list_tool_groups(group="")`：查看 6 大插件组（`vision` / `input` / `window` / `hitl_extra` / `office` / `creative`）及内部工具签名。
- `manage_tool_groups(action="activate"|"deactivate"|"status", groups=[...])`：运行时动态挂载/卸载专项工具组。
- `invoke_tool(tool, args={})`：**统一元路由**，无需加载全量 Schema 即可一键直调任意专项工具，例如：
  - `invoke_tool(tool="office_excel", args={"action": "read", "cell_range": "A1:F10"})`
  - `invoke_tool(tool="ocr_click", args={"text": "导出", "title_keyword": "剪映"})`
  - `invoke_tool(tool="undo_redo", args={"action": "restore_snapshot"})`
- `privacy_guard(action="status"|"add_rule"|"remove_rule"|"test_text", ...)`：查看/扩展自定义隐私黑名单并测试脱敏效果（UAC / 密码管理器 / 收银台硬护栏不可关闭）。

## 三、高效调用最佳实践
1. **单轮极速闭环**：写文字/清空重写直接用 `correct_and_rewrite(..., title_keyword=..., bring_to_front=True, auto_end=True)` 或 `type_text(..., title_keyword=..., bring_to_front=True, auto_end=True)`，**1 轮调用**即可完成「绑定窗口 → 价值自评与快照 → 光标淡入弧线点击输入框 → 行内真拼音 + 1px 跟随候选栏打字 → 淡出收尾」。
2. **原生协议优先**：操作活体 Office/WPS 或资源管理器时优先走 `invoke_tool(tool="office_excel"|"office_word"|"office_ppt"|"explorer_live_state", ...)`，零点击零抢焦点。
3. **隐私与反作弊红线**：
   - 采集层会自动拒捕密码管理器、UAC、支付收银台并对密码框像素模糊打码；遇到验证码（CAPTCHA）或需人工授权的操作，立刻 `end_session()` 交由用户亲自处理。
   - 严禁用于带内核级反作弊的联机竞技网游；`ESC` 随时全局急停。
