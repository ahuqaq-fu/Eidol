# SkydiveLocal

[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-blue.svg)](https://www.python.org/)
[![Platform](https://img.shields.io/badge/Platform-Windows%20%7C%20Linux%20%7C%20macOS-lightgrey.svg)](#跨平台说明)
[![License: Source-Available](https://img.shields.io/badge/License-Source--Available%20%7C%20%E6%94%B9%E5%8A%A8%E5%8F%91%E5%B8%83%E9%9C%80%E5%90%8C%E6%84%8F-orange.svg)](LICENSE)
[![Release](https://img.shields.io/github/v/release/ahuqaq-fu/SkydiveLocal)](https://github.com/ahuqaq-fu/SkydiveLocal/releases)

类 Skydive 的本地桌面 AI 操控助手，支持**挂机待命与离机语音自动完成任务**。  
挂在桌面即可通过语音驱动看屏、操作软件、输入中文与连续执行多步任务，完成时离线语音播报；也可切换教学指引模式，仅在屏幕上标注操作区域。

---

## 核心特性

- **挂机与离机语音执行**：实时流式语音识别 + 零 Key 本地离线语音识别兜底 + 离线中文语音播报（可一键静音）；执行中途可语音插话调整指令，喊“停止”或双击 `Esc` 立即急停。
- **自动识别本机可用模型与套餐**：启动时自动扫描当前电脑已安装的 CLI 订阅、API Key 与本地 Ollama，并标明对应额度来源。
- **多轮连续记忆与三重精准定位**：全模型支持同任务多轮上下文记忆；结合 UIA 控件树 + Windows 原生 WinRT OCR 文字坐标 + `0~1000` 标尺网格与未生效点击红圈纠偏，完整成功任务自动沉淀本地经验。
- **内置标准 MCP Server**：可作为标准 stdio MCP 桌面驱动（`python -m skydive.mcp_server`），供 Cursor / Claude Code / Codex 等外部 AI 客户端直接调用。
- **桌面应用直达**：优先前置已打开窗口或自动检索本地快捷方式启动应用，区分本地应用与网页访问。
- **极简悬浮交互**：对 AI 截屏隐身，点击呼出快捷控制并自动收回，支持切换动态光环、卡通助手与简约悬浮条。
- **安全与隐私保护**：API Key 加密存于系统凭据库（拒绝明文保存）；高危动作弹窗拦截；隐私黑名单应用自动暂停截屏。

---

## 模型与额度说明

| 大脑选项 | 额度 / 计费方式 | 说明 |
| --- | --- | --- |
| `Codex CLI` | 本机 ChatGPT 订阅（`Plus` / `Pro` / `Team`） | 0 API 费，自动识别当前套餐，支持同任务续聊记忆 |
| `Gemini CLI` | 本机 Google 账号订阅（`Pro` / `Ultra`） | 0 API 费，支持同任务续聊记忆 |
| `Claude CLI` / `Antigravity CLI` | 本机 Claude / Antigravity 订阅 | 0 API 费，已登录即自动识别 |
| `Gemini 3 Flash` / `Gemini 3.1 Flash-Lite` | Google AI Studio API Key | 1~2 秒极速响应，免费层可用，超额按量计费 |
| `OpenAI 兼容接口` | 对应厂家 API 余额 | 支持通义千问、豆包、GPT 等自定义视觉模型 |
| `Ollama` | 本地显卡免费离线 | 100% 离线运行，自动探测本机视觉模型 |

> 挂机不说话时不发起模型请求，不消耗额度。

---

## 快速上手

### 方式一：下载 Windows 成品（无需安装 Python）
1. 前往 [Releases](https://github.com/ahuqaq-fu/SkydiveLocal/releases) 下载最新版 `SkydiveLocal-v0.2.0-win64.zip`。
2. 解压后双击 `SkydiveLocal.exe` 启动，软件会自动检测当前电脑可用的模型与套餐。
3. 如使用 API 模式，在主控台点击 **密钥** 加密填入 API Key；如本机已登录 CLI 订阅或运行 Ollama，可直接选用。
4. 点击悬浮球开启麦克风，直接语音下达任务。

### 方式二：从源码运行
```bash
git clone https://github.com/ahuqaq-fu/SkydiveLocal.git
cd SkydiveLocal

uv venv --python 3.12 .venv
uv pip install --python .venv/Scripts/python.exe -e ".[dev]"

.venv/Scripts/python.exe -m pytest -q
.venv/Scripts/python.exe -m skydive.app
```

### 自行打包 Windows 独立版
```bash
uv pip install --python .venv/Scripts/python.exe pyinstaller
.venv/Scripts/pyinstaller.exe --noconfirm SkydiveLocal.spec
```

---

## 跨平台说明

底层通过 5 个平台抽象接口（抓屏、键鼠注入、控件树、透明画布、急停钩子）与核心逻辑解耦：
- **Windows**：完整实现并实机验证（支持高 DPI 缩放、多屏负坐标、Win32 `SendInput`、截屏隐身、离线 TTS）。
- **Linux / macOS**：已预留标准 PAL 驱动（`src/skydive/pal/linux/`、`src/skydive/pal/macos/`），欢迎补充实机适配。

---

## 目录结构

```text
SkydiveLocal/
├── assets/         # 应用图标资源
├── src/skydive/
│   ├── core/       # 坐标引擎、动作协议、环境检测、标尺纠偏、经验库、离线 TTS
│   ├── adapters/   # Gemini / OpenAI 兼容 / Codex / Gemini / Claude / AGY CLI
│   ├── pal/        # 平台抽象接口 + Windows / Linux / macOS 驱动
│   └── ui/         # 主控台、双形态悬浮球、系统托盘
├── tests/          # 38 项单元与集成测试
├── config.example.json
├── DESIGN.md
└── CHANGELOG.md
```

---

## 开源与授权声明

- **开放使用**：本项目源码公开，允许个人免费下载、学习与自用。
- **借用与改动发布须知**：如需借用本项目源码、界面设计或图标进行二次修改并公开发布、分发或用于商业用途，**必须事先告知原作者并获得同意**（可通过本仓库 Issues 联系），同时须保留原作者署名与协议说明。详见 [LICENSE](LICENSE)。
