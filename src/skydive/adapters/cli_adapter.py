"""Local AI CLI brain adapter (agy / gemini / codex / claude) reusing existing subscriptions.

Passes multi-line prompts via stdin (never broken Windows CLI quoting) and runs inside
a clean per-step temporary working directory containing the fresh screenshot.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from skydive.adapters.base import SYSTEM_PROMPT, StepModelAdapter
from skydive.core.protocol import ActionPlan, parse_action_payload
from skydive.pal.interfaces import FrameData, UIElement


def _find_native_codex_exe() -> str | None:
    if sys.platform != "win32":
        return None
    appdata = os.environ.get("APPDATA", "")
    if not appdata:
        return None
    candidate = (
        Path(appdata)
        / "npm"
        / "node_modules"
        / "@openai"
        / "codex"
        / "vendor"
        / "x86_64-pc-windows-msvc"
        / "bin"
        / "codex.exe"
    )
    return str(candidate) if candidate.exists() else None


def _kill_process_tree(proc: asyncio.subprocess.Process) -> None:
    if proc.returncode is not None:
        return
    try:
        if sys.platform == "win32" and proc.pid:
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                timeout=3.0,
                check=False,
            )
        else:
            proc.kill()
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


def _extract_codex_thread_id(stdout_text: str) -> str:
    for line in stdout_text.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            obj = json.loads(line)
        except Exception:
            continue
        tid = obj.get("thread_id")
        if isinstance(tid, str) and tid:
            return tid
    return ""


def _build_cli_command(
    cli_tool: str,
    model: str,
    prompt: str,
    *,
    shot_path: Path | None = None,
    output_file: Path | None = None,
    session_id: str = "",
) -> tuple[list[str], str | None]:
    tool = cli_tool.strip().lower()
    exe = _find_native_codex_exe() if tool == "codex" else None
    if not exe:
        exe = (
            shutil.which(tool)
            or shutil.which(f"{tool}.exe")
            or shutil.which(f"{tool}.cmd")
            or shutil.which(f"{tool}.ps1")
        )
    if not exe:
        raise RuntimeError(f"本机未找到 CLI 工具 '{cli_tool}'，请确认已安装并在 PATH 中。")

    if exe.lower().endswith(".ps1"):
        base = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", exe]
    else:
        base = [exe]

    if tool == "agy":
        cmd = base + ["--disable-slash-commands"]
        if model:
            cmd += ["--model", model]
        cmd += ["-p", prompt]
        return cmd, None
    if tool == "gemini":
        cmd = base + ["--skip-trust", "-p", "Read stdin and output ONLY the required JSON object."]
        if model:
            cmd += ["-m", model]
        return cmd, prompt
    if tool == "claude":
        cmd = base + ["-p", "Read stdin and output ONLY the required JSON object."]
        if model:
            cmd += ["--model", model]
        return cmd, prompt
    if tool == "codex":
        if session_id:
            cmd = base + [
                "exec",
                "resume",
                session_id,
                "--skip-git-repo-check",
                "--ignore-user-config",
                "--web-search",
                "disabled",
                "--effort",
                "low",
                "--reasoning-summary",
                "none",
            ]
        else:
            cmd = base + [
                "exec",
                "--skip-git-repo-check",
                "--ignore-user-config",
                "--no-read-memories",
                "--no-subagents",
                "--web-search",
                "disabled",
                "--sandbox",
                "read-only",
                "--color",
                "never",
                "--effort",
                "low",
                "--reasoning-summary",
                "none",
                "--json",
            ]
        if shot_path is not None:
            cmd += ["-i", str(shot_path)]
        if output_file is not None:
            cmd += ["-o", str(output_file)]
        if model:
            cmd += ["-m", model]
        cmd += ["-"]
        return cmd, prompt
    return base, prompt


class LocalCLIAdapter(StepModelAdapter):
    """Bridges SkydiveLocal to an already-signed-in local AI CLI (zero extra API billing)."""

    def __init__(self, *, cli_tool: str = "agy", model: str = "") -> None:
        self.cli_tool = cli_tool.strip().lower() or "agy"
        self.provider_name = f"cli_{self.cli_tool}"
        self.model_name = model.strip()
        self._session_id: str = ""

    def reset_session(self) -> None:
        self._session_id = ""

    async def next_plan(
        self,
        *,
        instruction: str,
        frame: FrameData,
        mode: str,
        history: list[str],
        ui_elements: list[UIElement] | None = None,
        audio_wav: bytes | None = None,  # noqa: ARG002
    ) -> ActionPlan:
        with tempfile.TemporaryDirectory(prefix="skydive_cli_") as tmp:
            shot_path = Path(tmp) / "screen.jpg"
            shot_path.write_bytes(frame.jpeg_bytes)

            is_codex_resume = self.cli_tool == "codex" and bool(self._session_id)
            if is_codex_resume:
                # Multi-turn continuity: reuse existing Codex thread without re-sending SYSTEM_PROMPT
                lines = [
                    f"继续完成任务：{instruction}",
                    f"最新桌面截图已附带（含 0~1000 标尺网格）。",
                ]
                if history:
                    lines.append("最近执行与反馈：\n" + "\n".join(history[-4:]))
            else:
                lines = [
                    SYSTEM_PROMPT,
                    f"当前桌面截图文件：{shot_path}",
                    f"用户指令：{instruction}",
                    f"运行模式：{'教学指引(画框为主)' if mode == 'guide' else '自动操控(直接执行)'}",
                ]
                if history:
                    lines.append("已执行历史：\n" + "\n".join(history[-6:]))
            if ui_elements:
                hints = [
                    f"- {el.control_type}:{el.name} center=({(el.box.x1 + el.box.x2) / 2:.0f},{(el.box.y1 + el.box.y2) / 2:.0f}) box=[{el.box.x1:.0f},{el.box.y1:.0f},{el.box.x2:.0f},{el.box.y2:.0f}]"
                    for el in ui_elements[:35]
                ]
                lines.append("可见控件参考(优先用center坐标)：\n" + "\n".join(hints))
            lines.append("请严格只输出一个合法 JSON 对象，不要调用多余工具或输出额外解释。")
            prompt = "\n\n".join(lines)

            out_file = Path(tmp) / "codex_last.txt"
            cmd, stdin_data = _build_cli_command(
                self.cli_tool,
                self.model_name,
                prompt,
                shot_path=shot_path,
                output_file=out_file if self.cli_tool == "codex" else None,
                session_id=self._session_id if is_codex_resume else "",
            )
            env = os.environ.copy()
            env["GEMINI_CLI_TRUST_WORKSPACE"] = "true"
            creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdin=asyncio.subprocess.PIPE if stdin_data is not None else asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=tmp,
                env=env,
                creationflags=creation_flags,
            )
            try:
                stdout_b, stderr_b = await asyncio.wait_for(
                    proc.communicate(stdin_data.encode("utf-8") if stdin_data is not None else None),
                    timeout=35.0,
                )
            except (asyncio.CancelledError, asyncio.TimeoutError):
                _kill_process_tree(proc)
                try:
                    await asyncio.wait_for(proc.wait(), timeout=2.0)
                except Exception:
                    pass
                raise
            stdout_text = (stdout_b.decode("utf-8", errors="ignore") if stdout_b else "").strip()
            if self.cli_tool == "codex" and not is_codex_resume:
                tid = _extract_codex_thread_id(stdout_text)
                if tid:
                    self._session_id = tid
            output = ""
            if self.cli_tool == "codex" and out_file.exists():
                output = out_file.read_text(encoding="utf-8", errors="ignore").strip()
            if not output:
                output = stdout_text
            if not output:
                if is_codex_resume:
                    self._session_id = ""
                err = (stderr_b.decode("utf-8", errors="ignore") if stderr_b else "").strip()
                raise RuntimeError(f"CLI ({self.cli_tool}) 无输出 (code={proc.returncode}): {err[:240]}")
            return parse_action_payload(output)
