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
import uuid
from pathlib import Path

from eidol.adapters.base import SYSTEM_PROMPT, StepModelAdapter
from eidol.core.protocol import ActionPlan, parse_action_payload
from eidol.pal.interfaces import FrameData, UIElement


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


_CLI_HELP_CACHE: dict[tuple[str, tuple[str, ...]], str] = {}


def _probe_help_text(base: list[str], subcmd: tuple[str, ...] = ()) -> str:
    """Probe CLI --help once per process to safely guard optional flags across upstream versions."""
    key = (base[-1].lower(), subcmd)
    cached = _CLI_HELP_CACHE.get(key)
    if cached is not None:
        return cached
    try:
        creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
        res = subprocess.run(
            [*base, *subcmd, "--help"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="ignore",
            timeout=4.0,
            creationflags=creation_flags,
            check=False,
        )
        text = (res.stdout or "") + "\n" + (res.stderr or "")
    except Exception:
        text = ""
    _CLI_HELP_CACHE[key] = text
    return text


def _append_if_supported(cmd: list[str], help_text: str, flag: str, *values: str) -> None:
    if not help_text or flag in help_text:
        cmd.append(flag)
        cmd.extend(values)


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
        cmd = base + ["--skip-trust"]
        if session_id:
            if session_id.startswith("new:"):
                cmd += ["--session-id", session_id[4:]]
            else:
                cmd += ["--resume", session_id]
        cmd += ["-p", "Read stdin and output ONLY the required JSON object."]
        if model:
            cmd += ["-m", model]
        return cmd, prompt
    if tool == "claude":
        cmd = base + ["-p", "Read stdin and output ONLY the required JSON object."]
        if session_id:
            if session_id.startswith("new:"):
                cmd += ["--session-id", session_id[4:]]
            else:
                cmd += ["--resume", session_id]
        if model:
            cmd += ["--model", model]
        return cmd, prompt
    if tool == "codex":
        sub = ("exec", "resume") if session_id else ("exec",)
        help_txt = _probe_help_text(base, sub)
        if session_id:
            cmd = base + ["exec", "resume", session_id]
            _append_if_supported(cmd, help_txt, "--skip-git-repo-check")
            _append_if_supported(cmd, help_txt, "--ignore-user-config")
            _append_if_supported(cmd, help_txt, "--web-search", "disabled")
            _append_if_supported(cmd, help_txt, "--effort", "low")
            _append_if_supported(cmd, help_txt, "--reasoning-summary", "none")
        else:
            cmd = base + ["exec"]
            _append_if_supported(cmd, help_txt, "--skip-git-repo-check")
            _append_if_supported(cmd, help_txt, "--ignore-user-config")
            _append_if_supported(cmd, help_txt, "--no-read-memories")
            _append_if_supported(cmd, help_txt, "--no-subagents")
            _append_if_supported(cmd, help_txt, "--web-search", "disabled")
            _append_if_supported(cmd, help_txt, "--sandbox", "read-only")
            _append_if_supported(cmd, help_txt, "--color", "never")
            _append_if_supported(cmd, help_txt, "--effort", "low")
            _append_if_supported(cmd, help_txt, "--reasoning-summary", "none")
            _append_if_supported(cmd, help_txt, "--json")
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
    """Bridges Eidol to an already-signed-in local AI CLI (zero extra API billing)."""

    def __init__(self, *, cli_tool: str = "agy", model: str = "") -> None:
        self.cli_tool = cli_tool.strip().lower() or "agy"
        self.provider_name = f"cli_{self.cli_tool}"
        self.model_name = model.strip()
        self._session_id: str = ""
        self._task_dir: tempfile.TemporaryDirectory[str] | None = None
        self._consecutive_failures: int = 0

    def reset_session(self) -> None:
        self._session_id = ""
        self._consecutive_failures = 0
        if self._task_dir is not None:
            try:
                self._task_dir.cleanup()
            except Exception:
                pass
            self._task_dir = None

    def _ensure_task_dir(self) -> Path:
        if self._task_dir is None:
            self._task_dir = tempfile.TemporaryDirectory(prefix="skydive_cli_")
        return Path(self._task_dir.name)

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
        tmp_path = self._ensure_task_dir()
        shot_path = tmp_path / "screen.jpg"
        shot_path.write_bytes(frame.jpeg_bytes)

        is_resume = self.cli_tool in ("codex", "gemini", "claude") and bool(self._session_id)
        session_arg = self._session_id
        pending_uuid = ""
        if self.cli_tool in ("gemini", "claude") and not self._session_id:
            pending_uuid = str(uuid.uuid4())
            session_arg = f"new:{pending_uuid}"

        if is_resume:
            shot_ref = "@screen.jpg" if self.cli_tool == "gemini" else str(shot_path)
            lines = [
                f"继续完成任务：{instruction}",
                f"最新桌面截图：{shot_ref}（已含 0~1000 标尺网格与 Set-of-Mark 编号，请务必先看图再决定动作）。",
            ]
            if history:
                lines.append("最近执行与反馈：\n" + "\n".join(history[-4:]))
        else:
            shot_ref = "@screen.jpg" if self.cli_tool == "gemini" else str(shot_path)
            lines = [
                SYSTEM_PROMPT,
                f"当前桌面截图：{shot_ref}",
                f"用户指令：{instruction}",
                f"运行模式：{'教学指引(画框为主)' if mode == 'guide' else '自动操控(直接执行)'}",
            ]
            if history:
                lines.append("已执行历史：\n" + "\n".join(history[-6:]))
        if ui_elements:
            hints = [
                f"[{idx}] {el.control_type}:{el.name} center=({(el.box.x1 + el.box.x2) / 2:.0f},{(el.box.y1 + el.box.y2) / 2:.0f}) box=[{el.box.x1:.0f},{el.box.y1:.0f},{el.box.x2:.0f},{el.box.y2:.0f}]"
                for idx, el in enumerate(ui_elements[:40], start=1)
            ]
            lines.append("可见控件参考(优先用target_id编号，或用center坐标)：\n" + "\n".join(hints))
        lines.append("请严格只输出一个合法 JSON 对象，不要调用多余工具或输出额外解释。")
        prompt = "\n\n".join(lines)

        out_file = tmp_path / "codex_last.txt"
        if out_file.exists():
            try:
                out_file.unlink()
            except Exception:
                pass
        cmd, stdin_data = _build_cli_command(
            self.cli_tool,
            self.model_name,
            prompt,
            shot_path=shot_path,
            output_file=out_file if self.cli_tool == "codex" else None,
            session_id=session_arg,
        )
        env = os.environ.copy()
        env["GEMINI_CLI_TRUST_WORKSPACE"] = "true"
        creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdin=asyncio.subprocess.PIPE if stdin_data is not None else asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=str(tmp_path),
            env=env,
            creationflags=creation_flags,
        )
        try:
            stdout_b, stderr_b = await asyncio.wait_for(
                proc.communicate(stdin_data.encode("utf-8") if stdin_data is not None else None),
                timeout=35.0,
            )
        except asyncio.CancelledError:
            _kill_process_tree(proc)
            try:
                await asyncio.wait_for(proc.wait(), timeout=2.0)
            except Exception:
                pass
            raise
        except asyncio.TimeoutError:
            _kill_process_tree(proc)
            try:
                await asyncio.wait_for(proc.wait(), timeout=2.0)
            except Exception:
                pass
            self._consecutive_failures += 1
            if self._consecutive_failures >= 2:
                raise RuntimeError(
                    f"本机 {self.cli_tool} CLI 连续 {self._consecutive_failures} 次超时，已触发熔断保护；"
                    "请检查登录状态或手动切换其他大脑（不会自动切到收费 API）。"
                )
            raise
        stdout_text = (stdout_b.decode("utf-8", errors="ignore") if stdout_b else "").strip()
        if self.cli_tool == "codex" and not is_resume:
            tid = _extract_codex_thread_id(stdout_text)
            if tid:
                self._session_id = tid
        elif self.cli_tool in ("gemini", "claude") and pending_uuid and proc.returncode == 0:
            self._session_id = pending_uuid

        output = ""
        if self.cli_tool == "codex" and out_file.exists():
            output = out_file.read_text(encoding="utf-8", errors="ignore").strip()
        if not output:
            output = stdout_text
        if not output:
            if is_resume:
                self._session_id = ""
            self._consecutive_failures += 1
            err = (stderr_b.decode("utf-8", errors="ignore") if stderr_b else "").strip()
            if self._consecutive_failures >= 2:
                raise RuntimeError(
                    f"本机 {self.cli_tool} CLI 连续 {self._consecutive_failures} 次失败 (code={proc.returncode})，已触发熔断保护；"
                    f"请检查登录/限流或手动切换其他大脑（不会自动切到收费 API）：{err[:180]}"
                )
            raise RuntimeError(f"CLI ({self.cli_tool}) 无输出 (code={proc.returncode}): {err[:240]}")
        self._consecutive_failures = 0
        return parse_action_payload(output)
