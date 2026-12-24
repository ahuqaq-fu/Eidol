"""Zero-API-Key offline speech recognizer fallback (Windows native System.Speech.Recognition).

Allows any user who only has ChatGPT Plus / Google Pro / Claude / local Ollama (and no
GEMINI_API_KEY) to still use hands-free voice control out of the box with zero extra downloads.
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import threading
from collections.abc import Callable
from pathlib import Path

from skydive.adapters.live_transcribe import is_stop_command

_LOCAL_ASR_PS = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
Add-Type -AssemblyName System.Speech

$culture = $null
foreach ($rec in [System.Speech.Recognition.SpeechRecognitionEngine]::InstalledRecognizers()) {
    if ($rec.Culture.Name -like 'zh*') { $culture = $rec.Culture; break }
}
if ($null -ne $culture) {
    $sre = New-Object System.Speech.Recognition.SpeechRecognitionEngine($culture)
} else {
    $sre = New-Object System.Speech.Recognition.SpeechRecognitionEngine
}

$sre.LoadGrammar((New-Object System.Speech.Recognition.DictationGrammar))
$sre.SetInputToDefaultAudioDevice()

Register-ObjectEvent -InputObject $sre -EventName SpeechDetected -Action {
    Write-Output '{"event":"start"}'
    [Console]::Out.Flush()
} | Out-Null

Register-ObjectEvent -InputObject $sre -EventName SpeechHypothesized -Action {
    $txt = $Event.SourceEventArgs.Result.Text
    if ($txt) {
        $obj = @{ event = 'interim'; text = $txt }
        Write-Output (ConvertTo-Json -Compress -InputObject $obj)
        [Console]::Out.Flush()
    }
} | Out-Null

Register-ObjectEvent -InputObject $sre -EventName SpeechRecognized -Action {
    $res = $Event.SourceEventArgs.Result
    if ($res -and $res.Text -and $res.Confidence -ge 0.35) {
        $obj = @{ event = 'final'; text = $res.Text; conf = [math]::Round($res.Confidence, 2) }
        Write-Output (ConvertTo-Json -Compress -InputObject $obj)
        [Console]::Out.Flush()
    }
} | Out-Null

$sre.RecognizeAsync([System.Speech.Recognition.RecognizeMode]::Multiple)
Write-Output '{"event":"ready"}'
[Console]::Out.Flush()

while ($true) {
    Start-Sleep -Milliseconds 300
}
"""


class LocalOfflineTranscriber:
    """Offline fallback voice listener powered by Windows System.Speech (zero API key needed)."""

    def __init__(
        self,
        *,
        on_interim: Callable[[str], None] | None = None,
        on_final: Callable[[str], None] | None = None,
        on_stop_command: Callable[[str], None] | None = None,
        on_speech_start: Callable[[], None] | None = None,
        on_speech_end: Callable[[], None] | None = None,
        on_level: Callable[[float], None] | None = None,
        on_error: Callable[[str], None] | None = None,
    ) -> None:
        self.on_interim = on_interim
        self.on_final = on_final
        self.on_stop_command = on_stop_command
        self.on_speech_start = on_speech_start
        self.on_speech_end = on_speech_end
        self.on_level = on_level
        self.on_error = on_error

        self._busy_locked = False
        self._running = False
        self._proc: subprocess.Popen[str] | None = None
        self._thread: threading.Thread | None = None
        self._script_path: Path | None = None

    def set_busy_locked(self, locked: bool) -> None:
        self._busy_locked = bool(locked)

    def set_mic_gain(self, gain: float) -> None:
        _ = gain  # Managed by OS microphone device level in SAPI mode

    def start(self) -> None:
        if sys.platform != "win32":
            if self.on_error:
                self.on_error("当前系统暂不支持本地离线语音识别兜底。")
            return
        if self._running:
            return
        self._running = True
        self._thread = threading.Thread(target=self._run_loop, name="SkydiveLocalASR", daemon=True)
        self._thread.start()

    def _run_loop(self) -> None:
        try:
            tf = tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                suffix=".ps1",
                prefix="skydive_asr_",
                delete=False,
            )
            tf.write(_LOCAL_ASR_PS)
            tf.close()
            self._script_path = Path(tf.name)

            creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            self._proc = subprocess.Popen(
                [
                    "powershell",
                    "-NoProfile",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-File",
                    str(self._script_path),
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="ignore",
                creationflags=creation_flags,
            )
            assert self._proc.stdout is not None
            for raw in self._proc.stdout:
                if not self._running:
                    break
                line = raw.strip()
                if not line.startswith("{"):
                    continue
                try:
                    evt = json.loads(line)
                except Exception:
                    continue
                kind = evt.get("event")
                text = str(evt.get("text", "")).strip()
                if kind == "start":
                    if self.on_level:
                        self.on_level(0.35)
                    if not self._busy_locked and self.on_speech_start:
                        self.on_speech_start()
                elif kind == "interim" and text:
                    if self.on_level:
                        self.on_level(0.55)
                    if is_stop_command(text) and self.on_stop_command:
                        self.on_stop_command(text)
                    elif not self._busy_locked and self.on_interim:
                        self.on_interim(text)
                elif kind == "final" and text:
                    if self.on_level:
                        self.on_level(0.0)
                    if is_stop_command(text) and self.on_stop_command:
                        self.on_stop_command(text)
                    elif len(text) >= 2 and self.on_final:
                        self.on_final(text)
                    if not self._busy_locked and self.on_speech_end:
                        self.on_speech_end()
        except Exception as exc:
            if self._running and self.on_error:
                self.on_error(f"本地离线语音识别启动失败：{exc}")
        finally:
            self._cleanup_proc()

    def _cleanup_proc(self) -> None:
        proc = self._proc
        self._proc = None
        if proc is not None and proc.poll() is None:
            try:
                proc.kill()
            except Exception:
                pass
        if self._script_path is not None:
            try:
                self._script_path.unlink(missing_ok=True)
            except Exception:
                pass
            self._script_path = None

    def stop(self) -> None:
        self._running = False
        self._cleanup_proc()
