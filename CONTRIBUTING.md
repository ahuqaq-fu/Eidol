# 贡献指南 (Contributing)

欢迎为 `SkydiveLocal` 提交 Bug 反馈、功能建议以及跨平台适配（尤其是 Linux / macOS 的 PAL 驱动完善）。

## 提交流程

1. **Fork 本仓库**并从 `main` 创建新分支：
   ```bash
   git checkout -b feat/your-feature
   ```
2. **本地安装开发环境并运行测试**：
   ```bash
   uv venv --python 3.12 .venv
   uv pip install --python .venv/Scripts/python.exe -e ".[dev]"
   .venv/Scripts/python.exe -m pytest -q
   ```
3. **保持改动最小化与代码整洁**：
   - 平台相关代码统一放在 `src/skydive/pal/<os>/` 下，不要破坏核心层跨平台隔离。
   - **严禁提交任何个人密钥、`config.json`、`memory/`、`logs/` 或调试截图**。
4. **提交 Pull Request**：按 PR 模板说明改动原因、影响范围及测试结果。

## 授权说明

提交 PR 即表示你同意你的贡献遵循本仓库 [LICENSE](LICENSE)。如需基于本项目进行二次修改并公开发布/分发，请事先告知原作者并获得同意。
