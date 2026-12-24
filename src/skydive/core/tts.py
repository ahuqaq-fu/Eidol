"""Zero-latency offline Chinese TTS voice feedback (Windows native SAPI5).

Speaks short natural confirmations ("搞定了", "已停止") without blocking the UI
or spending any API quota, and supports instant interruption on stop or new speech.
"""

from __future__ import annotations

import subprocess
import sys
import threading


class LocalVoiceSpeaker:
    """Non-blocking local TTS helper with instant interruption."""

    def __init__(self, enabled: bool = True) -> None:
        self.enabled = enabled
        self._lock = threading.Lock()
        self._proc: subprocess.Popen[bytes] | None = None

    def stop(self) -> None:
        with self._lock:
            proc = self._proc
            self._proc = None
        if proc is not None and proc.poll() is None:
            try:
                proc.kill()
            except Exception:
                pass

    def speak(self, text: str) -> None:
        if not self.enabled or sys.platform != "win32":
            return
        clean = " ".join((text or "").strip().split())
        if not clean:
            return
        # Keep spoken reply brief and natural
        if len(clean) > 36:
            clean = clean[:36]
        self.stop()
        safe = clean.replace("'", "''").replace('"', "")
        ps_cmd = (
            "Add-Type -AssemblyName System.Speech; "
            "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
            "$zh = $s.GetInstalledVoices() | Where-Object { $_.VoiceInfo.Culture.Name -like 'zh*' } | Select-Object -First 1; "
            "if ($zh) { $s.SelectVoice($zh.VoiceInfo.Name) }; "
            "$s.Rate = 1; $s.Volume = 88; "
            f"$s.Speak('{safe}')"
        )
        creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            proc = subprocess.Popen(
                ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps_cmd],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=creation_flags,
            )
            with self._lock:
                self._proc = proc
        except Exception:
            pass
