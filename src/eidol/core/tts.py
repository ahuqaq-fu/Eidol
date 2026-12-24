"""Smart local TTS engine: pre-rendered custom voice pack (0ms) -> local voice pipeline -> Windows SAPI5.

Priority order:
1. Instant playback (0ms) from local `voice_cache/` (pre-rendered custom GPT-SoVITS/RVC
   clips for done/stopped/error/confirm or cached dynamic utterances).
2. Optional on-demand synthesis via local `auto_voice_pipeline` (if installed on this PC),
   caching the resulting WAV for future instant replay.
3. Graceful fallback to built-in Windows SAPI5 Chinese voice on any other PC.
"""

from __future__ import annotations

import hashlib
import os
import random
import subprocess
import sys
import threading
from pathlib import Path

if sys.platform == "win32":
    import winsound
else:
    winsound = None  # type: ignore[assignment]


class LocalVoiceSpeaker:
    """Non-blocking local voice feedback with instant interruption & custom voice pack support."""

    def __init__(
        self,
        enabled: bool = True,
        *,
        base_dir: Path | None = None,
        pipeline_dir: Path | None = None,
    ) -> None:
        self.enabled = enabled
        self.cache_dir = (base_dir or Path.cwd()) / "voice_cache"
        env_pipe = os.environ.get("EIDOL_VOICE_PIPELINE_DIR", "").strip()
        self.pipeline_dir = pipeline_dir or (Path(env_pipe) if env_pipe else None)
        self._lock = threading.Lock()
        self._proc: subprocess.Popen[bytes] | None = None
        self._rng = random.Random()
        self._shuffle_bags: dict[str, list[Path]] = {}
        self._last_played: dict[str, Path] = {}

    def stop(self) -> None:
        if winsound is not None:
            try:
                winsound.PlaySound(None, winsound.SND_PURGE)
            except Exception:
                pass
        with self._lock:
            proc = self._proc
            self._proc = None
        if proc is not None and proc.poll() is None:
            try:
                proc.kill()
            except Exception:
                pass

    def _play_wav_async(self, wav_path: Path) -> bool:
        if winsound is None or not wav_path.exists():
            return False
        try:
            winsound.PlaySound(
                str(wav_path),
                winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT,
            )
            return True
        except Exception:
            return False

    def _find_cached_clip(self, text: str, event_tag: str = "") -> Path | None:
        if not self.cache_dir.exists():
            return None
        # 1) Exact text hash cache
        h = hashlib.md5(text.encode("utf-8")).hexdigest()[:12]
        by_hash = self.cache_dir / f"txt_{h}.wav"
        if by_hash.exists():
            return by_hash
        # 2) Pre-rendered event voice clips with pseudo-random non-repeating rotation
        #    Supports both `{tag}.wav` and multi-variant `{tag}_*.wav`
        if event_tag:
            candidates: list[Path] = []
            primary = self.cache_dir / f"{event_tag}.wav"
            if primary.exists():
                candidates.append(primary)
            candidates.extend(sorted(self.cache_dir.glob(f"{event_tag}_*.wav")))
            if not candidates:
                return None
            if len(candidates) == 1:
                return candidates[0]
            bag = [p for p in self._shuffle_bags.get(event_tag, []) if p in candidates]
            if not bag:
                bag = list(candidates)
                self._rng.shuffle(bag)
                last = self._last_played.get(event_tag)
                if last is not None and len(bag) > 1 and bag[0] == last:
                    bag.append(bag.pop(0))
            picked = bag.pop(0)
            self._shuffle_bags[event_tag] = bag
            self._last_played[event_tag] = picked
            return picked
        return None

    def _speak_sapi(self, clean: str) -> None:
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

    def speak(self, text: str, *, event_tag: str = "") -> None:
        if not self.enabled or sys.platform != "win32":
            return
        clean = " ".join((text or "").strip().split())
        if not clean and not event_tag:
            return
        if len(clean) > 36:
            clean = clean[:36]
        self.stop()

        # Priority 1: Instant 0ms playback from custom voice_cache
        clip = self._find_cached_clip(clean, event_tag=event_tag)
        if clip is not None and self._play_wav_async(clip):
            return

        # Priority 2: Fallback to built-in Windows SAPI5 Chinese voice
        if clean:
            self._speak_sapi(clean)
