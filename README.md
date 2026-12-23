# SkydiveLocal

跨平台桌面实时语音与视觉操控助手（Skydive 开源平替），采用 **PAL（平台抽象接口）** 架构，Windows 优先深度打穿并内置 Linux / macOS 驱动适配。

## 核心特性
- **多大脑自由切换**：
  - `Gemini 3 Flash` / `Gemini 3.1 Flash Lite`（原声多模态 + 高清看屏）
  - 本机 CLI 大脑桥接：`agy`（Antigravity CLI）、`gemini`（Google Gemini CLI），复用已登录订阅额度
  - OpenAI 兼容接口（GPT / 阿里云百炼通义千问 / 豆包等）
  - 本地 `Ollama`（离线免费）
- **实时流式语音识别 + 双层防环境音过滤**：
  - 接入 `gemini-transcribe-live-1` 边说边出字，平时静默待机 0 消耗
  - 声学连续人声帧确认（防键盘/咳嗽/关门爆音）+ 语义语气词过滤
  - 任务执行期锁定保护，避免随口插话打断当前命令
- **全虚拟桌面 `0~1000` 归一化坐标 & 通用本地软件发现**：
  - 屏蔽高 DPI 缩放与多屏负坐标差异
  - 严格区分“本地软件/客户端”（自动扫描开始菜单与桌面快捷方式，排除卸载项）与“网站/网页”
- **Skydive 风格动态悬浮胶囊 + 透明穿透画布**：
  - 自动操控模式（不画框直接执行）与教学指引模式（按需局部透明画框，不挡点击、不扰任务栏）分离
  - 动态 5 柱语音波形悬浮胶囊 + 系统托盘常驻
- **安全与隐私保护**：
  - API Key 通过系统凭据库（`keyring`：Windows 凭据管理器 / macOS Keychain / Linux Secret Service）加密保存，严禁明文落盘
  - 规则分级高危动作弹窗确认、隐私应用黑名单暂停上传、自定义步数/费用上限熔断、双击 `Esc` 全局急停
  - 默认仅记录纯文本日志，不保存截图

## 快速运行（开发模式）
```bash
# 建议使用 Python 3.11 / 3.12 虚拟环境
uv venv --python 3.12 .venv
uv pip install --python .venv/Scripts/python.exe -e ".[dev]"

# 运行单元测试
.venv/Scripts/python.exe -m pytest -v

# 启动桌面应用
.venv/Scripts/python.exe -m skydive.app
```

## 打包 Windows 独立绿色版
```bash
uv pip install --python .venv/Scripts/python.exe pyinstaller
.venv/Scripts/pyinstaller.exe --noconfirm SkydiveLocal.spec
```
生成的 `dist/SkydiveLocal/` 包含完整 Python 运行时，复制到任意 Windows 电脑即可双击 `SkydiveLocal.exe` 直接运行。

## 目录结构
- `src/skydive/core/`：跨平台核心引擎、坐标映射、动作协议、安全熔断、音频与分句收音
- `src/skydive/adapters/`：多模型适配器（Gemini / OpenAI 兼容 / 本地 CLI / 实时流式转写 / 高精度视觉定位）
- `src/skydive/pal/`：5 个极简 PAL 抽象接口及 `windows/`、`linux/`、`macos/` 平台驱动与自动工厂
- `src/skydive/ui/`：PyQt6 深色主控台、动态语音波形悬浮胶囊与系统托盘
- `tests/`：全链路单元与集成测试（29 项）
- `DESIGN.md`：完整架构与设计决策记录
