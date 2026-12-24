"""Cross-platform 16kHz PCM mic capture (native-rate resample, gain, push/toggle & VAD) and 24kHz playback."""

from __future__ import annotations

import io
import queue
import threading
import time
import wave
from collections.abc import Callable

import numpy as np


def pcm16_to_wav_bytes(pcm16: bytes, sample_rate: int = 16000) -> bytes:
    """Wrap raw 16-bit LE mono PCM bytes into an in-memory WAV container."""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm16)
    return buf.getvalue()


def resample_and_gain_pcm16(
    pcm16: bytes,
    *,
    src_rate: int,
    dst_rate: int = 16000,
    gain: float = 1.0,
) -> tuple[bytes, float]:
    """Apply soft-limited software gain, anti-aliased resample int16 mono PCM to dst_rate, and return (bytes, rms)."""
    if not pcm16:
        return b"", 0.0
    samples = np.frombuffer(pcm16, dtype=np.int16).astype(np.float32)
    if samples.size == 0:
        return b"", 0.0

    # Remove DC offset so quiet mics don't trigger false VAD RMS.
    samples = samples - float(np.mean(samples))

    if src_rate != dst_rate and samples.size > 1:
        if src_rate > dst_rate and src_rate % dst_rate == 0:
            # Fast boxcar low-pass decimation (e.g. 48kHz -> 16kHz = 3x) prevents aliasing distortion.
            factor = src_rate // dst_rate
            usable = (samples.size // factor) * factor
            if usable >= factor:
                samples = samples[:usable].reshape(-1, factor).mean(axis=1)
        else:
            dst_len = max(1, round(samples.size * (dst_rate / float(src_rate))))
            x_old = np.linspace(0.0, 1.0, samples.size, endpoint=False)
            x_new = np.linspace(0.0, 1.0, dst_len, endpoint=False)
            samples = np.interp(x_new, x_old, samples).astype(np.float32)

    if gain != 1.0:
        samples = samples * float(gain)
        # Soft limiter above 28000 prevents harsh clipping distortion when user shouts "停止！".
        peak = float(np.max(np.abs(samples)))
        if peak > 28000.0:
            samples = 32000.0 * np.tanh(samples / 32000.0)

    rms = float(np.sqrt(np.mean(samples ** 2)))
    out = np.clip(np.rint(samples), -32768, 32767).astype(np.int16).tobytes()
    return out, rms


class AudioStreamManager:
    """Manages native-rate mic capture resampled to 16kHz PCM and interruptible 24kHz playback."""

    def __init__(
        self,
        *,
        input_sample_rate: int = 16000,
        output_sample_rate: int = 24000,
        trigger_mode: str = "push_or_toggle",
        mute_while_acting: bool = True,
        vad_rms_threshold: float = 180.0,
        mic_gain: float = 2.0,
        chunk_ms: int = 100,
        on_level: Callable[[float], None] | None = None,
    ) -> None:
        self.input_sample_rate = input_sample_rate
        self.output_sample_rate = output_sample_rate
        self.trigger_mode = trigger_mode  # "push_or_toggle" | "vad"
        self.mute_while_acting = mute_while_acting
        self.vad_rms_threshold = float(vad_rms_threshold)
        self.mic_gain = max(0.5, min(8.0, float(mic_gain)))
        self.chunk_ms = chunk_ms
        self.on_level = on_level

        self._capture_rate = input_sample_rate
        self.device_name: str = ""
        self._mic_enabled = trigger_mode == "vad"
        self._acting_muted = False
        self._on_audio_chunk: Callable[[bytes], None] | None = None
        self._on_stream_end: Callable[[], None] | None = None
        self._in_stream = None
        self._out_stream = None
        self._play_queue: queue.Queue[bytes] = queue.Queue(maxsize=200)
        self._play_thread: threading.Thread | None = None
        self._running = False

    def set_trigger_mode(self, mode: str) -> None:
        self.trigger_mode = mode
        if mode == "vad":
            self._mic_enabled = True

    def set_mic_gain(self, gain: float) -> None:
        self.mic_gain = max(0.5, min(8.0, float(gain)))

    def set_mic_active(self, active: bool) -> None:
        """Toggle mic capture on/off; notify upstream audio_stream_end when muted."""
        was_enabled = self._mic_enabled
        self._mic_enabled = bool(active)
        if was_enabled and not self._mic_enabled and self._on_stream_end is not None:
            self._on_stream_end()

    def set_acting_mute(self, acting: bool) -> None:
        """Mute microphone while executing desktop actions if configured."""
        self._acting_muted = bool(acting) and self.mute_while_acting

    def should_transmit_pcm(self, pcm16: bytes, rms: float | None = None) -> bool:  # noqa: ARG002
        """Stream continuously while mic is active so Gemini server-side VAD detects end-of-speech."""
        if not pcm16 or self._acting_muted:
            return False
        return self._mic_enabled

    def enqueue_playback(self, pcm24k: bytes) -> None:
        """Queue 24kHz 16-bit LE mono PCM audio for speaker playback."""
        if not pcm24k:
            return
        try:
            self._play_queue.put_nowait(pcm24k)
        except queue.Full:
            try:
                self._play_queue.get_nowait()
            except queue.Empty:
                pass
            try:
                self._play_queue.put_nowait(pcm24k)
            except queue.Full:
                pass

    def clear_playback(self) -> None:
        """Immediately flush queued playback audio on user barge-in / interruption."""
        while True:
            try:
                self._play_queue.get_nowait()
            except queue.Empty:
                break

    def start(
        self,
        on_audio_chunk: Callable[[bytes], None],
        on_stream_end: Callable[[], None] | None = None,
    ) -> None:
        """Start sounddevice streams using the mic's native sample rate when available."""
        if self._running:
            return
        import sounddevice as sd

        self._on_audio_chunk = on_audio_chunk
        self._on_stream_end = on_stream_end
        self._running = True

        # Prefer device native sample rate (e.g. 48000/44100Hz for USB/wireless headsets)
        # to avoid driver-level attenuation at 16000Hz, then resample cleanly to 16kHz.
        try:
            in_idx = sd.default.device[0]
            dev_info = sd.query_devices(in_idx if in_idx is not None and in_idx >= 0 else None, "input")
            self.device_name = str(dev_info.get("name", "默认麦克风"))
            native_sr = int(round(float(dev_info.get("default_samplerate", self.input_sample_rate))))
            self._capture_rate = native_sr if native_sr >= 8000 else self.input_sample_rate
        except Exception:
            self.device_name = "默认麦克风"
            self._capture_rate = self.input_sample_rate

        block_frames = max(160, int(self._capture_rate * self.chunk_ms / 1000))

        def _in_cb(indata, frames, time_info, status) -> None:  # noqa: ARG001
            if not self._running:
                return
            pcm16, rms = resample_and_gain_pcm16(
                bytes(indata),
                src_rate=self._capture_rate,
                dst_rate=self.input_sample_rate,
                gain=self.mic_gain,
            )
            if self.on_level is not None:
                # Normalize RMS into [0.0, 1.0] for UI level meter.
                self.on_level(min(1.0, rms / 3500.0))
            if self.should_transmit_pcm(pcm16, rms=rms) and self._on_audio_chunk is not None:
                self._on_audio_chunk(pcm16)

        self._in_stream = sd.RawInputStream(
            samplerate=self._capture_rate,
            channels=1,
            dtype="int16",
            blocksize=block_frames,
            callback=_in_cb,
        )
        self._in_stream.start()

        self._out_stream = sd.RawOutputStream(
            samplerate=self.output_sample_rate,
            channels=1,
            dtype="int16",
        )
        self._out_stream.start()

        self._play_thread = threading.Thread(
            target=self._playback_loop,
            name="SkydiveAudioPlayback",
            daemon=True,
        )
        self._play_thread.start()

    def _playback_loop(self) -> None:
        while self._running:
            try:
                chunk = self._play_queue.get(timeout=0.1)
            except queue.Empty:
                continue
            if self._out_stream is not None and self._running:
                try:
                    self._out_stream.write(chunk)
                except Exception:
                    pass

    def stop(self) -> None:
        self._running = False
        self.clear_playback()
        if self._in_stream is not None:
            try:
                self._in_stream.stop()
                self._in_stream.close()
            except Exception:
                pass
            self._in_stream = None
        if self._out_stream is not None:
            try:
                self._out_stream.stop()
                self._out_stream.close()
            except Exception:
                pass
            self._out_stream = None
        if self._play_thread is not None and self._play_thread.is_alive():
            self._play_thread.join(timeout=1.5)
        self._play_thread = None


class VoiceCommandListener:
    """Local utterance-based voice listener (replaces Google Live WebSocket).

    Captures speech at native mic rate -> resamples to 16kHz with gain ->
    detects end-of-speech pause (VAD) or manual button release -> emits WAV bytes
    directly to any high-intelligence brain (Gemini 3 Flash / AGY CLI / GPT / Ollama).
    """

    def __init__(
        self,
        *,
        sample_rate: int = 16000,
        trigger_mode: str = "vad",
        vad_rms_threshold: float = 180.0,
        mic_gain: float = 2.0,
        silence_commit_sec: float = 0.55,
        min_speech_sec: float = 0.30,
        on_level: Callable[[float], None] | None = None,
    ) -> None:
        self.sample_rate = sample_rate
        self.trigger_mode = trigger_mode
        self.vad_rms_threshold = float(vad_rms_threshold)
        self.mic_gain = max(0.5, min(8.0, float(mic_gain)))
        self.silence_commit_sec = silence_commit_sec
        self.min_speech_sec = min_speech_sec
        self.on_level = on_level

        self.device_name = "默认麦克风"
        self._capture_rate = sample_rate
        self._stream = None
        self._running = False
        self._busy_locked = False
        self._on_utterance: Callable[[bytes], None] | None = None

        self._buffer = bytearray()
        self._in_speech = False
        self._last_voice_ts = 0.0
        self._speech_start_ts = 0.0
        self._lock = threading.Lock()

    def set_mic_gain(self, gain: float) -> None:
        self.mic_gain = max(0.5, min(8.0, float(gain)))

    def set_busy_locked(self, busy: bool) -> None:
        """Task-lock protection: ignore stray voice while a command is actively running."""
        with self._lock:
            self._busy_locked = bool(busy)
            if busy:
                self._buffer.clear()
                self._in_speech = False

    def feed_pcm(self, pcm16: bytes, rms: float, now: float | None = None) -> bytes | None:
        """Process one 16kHz PCM chunk; returns complete WAV bytes when an utterance finishes."""
        ts = time.monotonic() if now is None else now
        with self._lock:
            if self._busy_locked:
                return None

            if self.trigger_mode == "push_or_toggle":
                self._buffer.extend(pcm16)
                return None

            # VAD utterance segmentation
            if rms >= self.vad_rms_threshold:
                if not self._in_speech:
                    self._in_speech = True
                    self._speech_start_ts = ts
                    self._buffer.clear()
                self._last_voice_ts = ts
                self._buffer.extend(pcm16)
                return None

            if self._in_speech:
                self._buffer.extend(pcm16)
                if (ts - self._last_voice_ts) >= self.silence_commit_sec:
                    duration = self._last_voice_ts - self._speech_start_ts
                    raw = bytes(self._buffer)
                    self._buffer.clear()
                    self._in_speech = False
                    if duration >= self.min_speech_sec and len(raw) >= 3200:
                        return pcm16_to_wav_bytes(raw, self.sample_rate)
            return None

    def flush_manual_utterance(self) -> bytes | None:
        """Commit buffered audio immediately when user clicks mute in push_or_toggle mode."""
        with self._lock:
            raw = bytes(self._buffer)
            self._buffer.clear()
            self._in_speech = False
            if len(raw) >= 3200:
                return pcm16_to_wav_bytes(raw, self.sample_rate)
            return None

    def start(self, on_utterance: Callable[[bytes], None]) -> None:
        if self._running:
            return
        import sounddevice as sd

        self._on_utterance = on_utterance
        self._running = True
        with self._lock:
            self._buffer.clear()
            self._in_speech = False

        try:
            in_idx = sd.default.device[0]
            dev_info = sd.query_devices(in_idx if in_idx is not None and in_idx >= 0 else None, "input")
            self.device_name = str(dev_info.get("name", "默认麦克风"))
            native_sr = int(round(float(dev_info.get("default_samplerate", self.sample_rate))))
            self._capture_rate = native_sr if native_sr >= 8000 else self.sample_rate
        except Exception:
            self.device_name = "默认麦克风"
            self._capture_rate = self.sample_rate

        block_frames = max(160, int(self._capture_rate * 0.1))

        def _cb(indata, frames, time_info, status) -> None:  # noqa: ARG001
            if not self._running:
                return
            pcm16, rms = resample_and_gain_pcm16(
                bytes(indata),
                src_rate=self._capture_rate,
                dst_rate=self.sample_rate,
                gain=self.mic_gain,
            )
            if self.on_level is not None:
                self.on_level(min(1.0, rms / 3500.0))
            wav = self.feed_pcm(pcm16, rms)
            if wav is not None and self._on_utterance is not None:
                self._on_utterance(wav)

        self._stream = sd.RawInputStream(
            samplerate=self._capture_rate,
            channels=1,
            dtype="int16",
            blocksize=block_frames,
            callback=_cb,
        )
        self._stream.start()

    def stop(self) -> None:
        self._running = False
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception:
                pass
            self._stream = None

