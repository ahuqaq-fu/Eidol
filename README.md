# SkydiveLocal

[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-blue.svg)](https://www.python.org/)
[![Platform](https://img.shields.io/badge/Platform-Windows%20%7C%20Linux%20%7C%20macOS-lightgrey.svg)](#跨平台说明)
[![License: Custom Source-Available](https://img.shields.io/badge/License-Source--Available%20%7C%20%E6%94%B9%E5%8A%A8%E5%8F%91%E5%B8%83%E9%9C%80%E5%90%8C%E6%84%8F-orange.svg)](LICENSE)
[![Release](https://img.shields.io/github/v/release/ahuqaq-fu/SkydiveLocal)](https://github.com/ahuqaq-fu/SkydiveLocal/releases)

一个装在本地电脑上的 **类 Skydive 可挂机、离机语音自动完成任务的桌面 AI 操控助手**。  
平时直接挂机留在桌面，不用守在电脑前、也不用碰鼠标键盘——**人离机也能开口说话发指令**，它会自动看懂当前屏幕、打开本地软件、点按钮、输中文、连续多步完成任务，干完还会语音告诉你；也可以切到“教学模式”，只画透明框指给你看该点哪。

---

## 它能干什么

- **可挂机、离机语音直接干活**：接入实时流式语音识别与离线语音回复，挂机待命几乎 **0 消耗**，键盘敲击和环境杂音不误触发；干活途中还能随时语音插话改方向，或喊“停止”瞬间急停。
- **自动识别当前电脑可用模型与套餐**：装到任何电脑上都会自动扫描本机已登录的订阅 CLI、API Key 与本地 Ollama，并标明走的什么额度：
  - 本机 **Codex CLI**（ChatGPT Plus / Pro / Team 订阅，0 API 费，支持同任务多轮连续记忆）
  - 本机 **Gemini CLI**（Google Pro / Ultra 订阅，0 API 费，支持多轮连续记忆）
  - 本机 **Claude CLI**（Claude Pro / Max 订阅） / **Antigravity CLI**
  - `Gemini 3 Flash` / `Gemini 3.1 Flash-Lite`（API Key 1~2 秒极速响应）
  - OpenAI 兼容接口（通义千问 / 豆包 / GPT 等）与本地 **Ollama**（离线永久免费）
- **能分清“本地软件”和“网站”**：说“打开哔哩哔哩软件 / 微信 / 记事本”优先置顶已开窗口或自动扫描开始菜单/桌面启动客户端；说“打开 XX 网站”才开浏览器。
- **标尺精定位 + 经验自学习**：截屏自动叠加 `0~1000` 标尺网格与未生效红圈纠偏，完整跑通的任务自动沉淀本地经验库，越用越顺手。
- **双形态极简悬浮球**：右键一键在 **极光光核（极简科技风）** 与 **极光飞翼（灵动萌宠风）** 之间切换，不挡画面且对 AI 截屏隐身。
- **安全与隐私兜底**：
  - 所有 API Key 加密存在系统凭据库（Windows 凭据管理器 / macOS Keychain / Linux Secret Service），不存明文。
  - 删除文件、关程序、`Win+R` 这类高危操作会先弹窗确认。
  - 打开密码管理器等黑名单软件时，自动暂停上传截图。
  - 随时**双击键盘 `Esc`** 或点红色 `■` 按钮立刻停手。

---

## 快速上手

### 方式一：直接下载成品（Windows 推荐，不用装 Python）
1. 打开右侧 [Releases](https://github.com/ahuqaq-fu/SkydiveLocal/releases) 下载最新版 `SkydiveLocal-v0.1.0-win64.zip`。
2. 解压到任意文件夹，双击 `SkydiveLocal.exe` 就能用。
3. 点主控台里的 **“密钥设置”** 填上你的 API Key（或者切到本机 `AGY CLI` / `Gemini CLI` / `Ollama` 免填 Key）。
4. 点悬浮胶囊上的 `🎙` 麦克风图标，直接开口说话下命令。

### 方式二：从源码运行（开发者）
```bash
git clone https://github.com/ahuqaq-fu/SkydiveLocal.git
cd SkydiveLocal

# 建议用 Python 3.12 独立环境
uv venv --python 3.12 .venv
uv pip install --python .venv/Scripts/python.exe -e ".[dev]"

# 跑一遍全部测试
.venv/Scripts/python.exe -m pytest -v

# 启动软件
.venv/Scripts/python.exe -m skydive.app
```

### 自己打包 Windows 独立版
```bash
uv pip install --python .venv/Scripts/python.exe pyinstaller
.venv/Scripts/pyinstaller.exe --noconfirm SkydiveLocal.spec
```
打完包在 `dist/SkydiveLocal/` 里，整目录拷给别的 Windows 电脑都能直接双击跑。

---

## 模型与扣费说明（说清楚，不藏着掖着）

| 你选的大脑 | 走哪里扣费 | 说明 |
| --- | --- | --- |
| Gemini 3 Flash / 3.1 Flash Lite | Google AI Studio API Key | 免费层 0 元（有每日额度限制），绑卡后按量扣费 |
| 本机 AGY CLI / Gemini CLI | **不走 API Key** | 直接复用你电脑上已登录的 Antigravity / Google 账号额度 |
| GPT / 通义千问 / 豆包 | 对应厂家的 API 余额 | 填对应的 Base URL 和 Key，按 Token 扣费 |
| 本地 Ollama | **永久 0 元** | 跑在你自己电脑上，完全离线 |

> 挂机不说话时不会连服务器，也不扣任何额度。

---

## 跨平台说明

底层通过 5 个极简平台接口（抓屏、键鼠注入、控件树、透明画布、急停钩子）把系统和核心逻辑隔开了：
- **Windows**：完整实现并实机验收通过（支持高 DPI 缩放、多屏负坐标、Win32 `SendInput`、局部点击穿透画布）。
- **Linux / macOS**：已按统一接口补齐基础驱动（`src/skydive/pal/linux/`、`src/skydive/pal/macos/`），欢迎在对应系统下提 PR 完善。

---

## 目录一览

```text
SkydiveLocal/
├── src/skydive/
│   ├── core/       # 坐标引擎、动作协议、配置与加密存储、熔断日志、音频采集
│   ├── adapters/   # Gemini / OpenAI 兼容 / 本机 CLI / 实时流式语音识别
│   ├── pal/        # 平台抽象接口 + Windows / Linux / macOS 驱动
│   └── ui/         # 主控台、动态语音悬浮胶囊、系统托盘
├── tests/          # 29 项单元测试与集成测试
├── config.example.json
├── DESIGN.md       # 完整设计方案与决策记录
└── CHANGELOG.md
```

## 开源与授权声明

- **开放使用**：本项目源码公开，欢迎个人免费下载使用、研究学习。
- **借用与改动发布须知**：如需借用本项目代码/设计、进行二次修改后公开发布、重新分发或用于商业用途，**必须事先告知原作者并获得明确同意**（可通过本仓库 Issues 联系），同时须保留原作者署名与协议说明。详情见 [LICENSE](LICENSE)。
