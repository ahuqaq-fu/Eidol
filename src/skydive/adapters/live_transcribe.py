"""Real-time streaming speech-to-text using gemini-transcribe-live-1 (v1beta).

Streams 16kHz mono PCM while the user speaks, emits interim live captions
immediately, and commits the final transcript as soon as speech ends.
"""

from __future__ import annotations

import asyncio
from collections import deque
import contextlib
import re
import threading
import time
from collections.abc import Callable

from google import genai
from google.genai import types

from skydive.core.audio import resample_and_gain_pcm16


_ZH_DESKTOP_VOCAB = [
    "停止",
    "停止运行",
    "停下",
    "停下来",
    "取消任务",
    "暂停",
    "别动",
    "不要动",
    "急停",
    "哔哩哔哩",
    "B站",
    "微信",
    "QQ",
    "抖音",
    "小红书",
    "网易云音乐",
    "记事本",
    "计算器",
    "浏览器",
    "资源管理器",
    "设置",
    "桌面",
    "文件夹",
    "截图",
    "软件",
    "客户端",
    "网页",
    "网站",
    "打开",
    "关闭",
    "返回",
    "点击",
    "双击",
    "右键",
    "搜索",
    "输入",
    "回车",
    "滚动",
    "上滑",
    "下滑",
    "取消",
    "最小化",
    "最大化",
]


_STOP_COMMAND_KEYWORDS = (
    "停止运行",
    "停止执行",
    "停止任务",
    "停止操作",
    "立刻停止",
    "马上停止",
    "全部停止",
    "停下来",
    "快停下",
    "停止",
    "停下",
    "急停",
    "终止运行",
    "终止任务",
    "中止运行",
    "中止任务",
    "取消运行",
    "取消执行",
    "取消任务",
    "别动了",
    "不要动",
    "别动",
    "先停",
    "stop",
    "cancel",
)


_FILLER_UTTERANCES = {
    "嗯", "啊", "哦", "呃", "哎", "唉", "哼", "哈", "喂", "嘿", "哟", "呀",
    "嗯嗯", "啊啊", "哦哦", "呃呃", "哈哈", "呵呵", "嗯哼",
}
_PUNCT_SPACE_RE = re.compile(r"[\s\W_]+", re.UNICODE)


def is_stop_command(text: str) -> bool:
    """Return True when the utterance is an explicit stop/interrupt command."""
    cleaned = _PUNCT_SPACE_RE.sub("", (text or "").strip()).lower()
    if not cleaned or len(cleaned) > 16:
        return False
    return any(kw in cleaned for kw in _STOP_COMMAND_KEYWORDS)


def is_meaningful_command(text: str) -> bool:
    """Allow all real short/long commands (>=2 chars); only reject noise & pure fillers."""
    cleaned = _PUNCT_SPACE_RE.sub("", (text or "").strip())
    if len(cleaned) < 2:
        return False
    if cleaned in _FILLER_UTTERANCES:
        return False
    return True


class StreamingTranscriber:
    """Live edge-to-cloud streaming transcriber with ambient-noise & filler rejection."""

    def __init__(
        self,
        *,
        api_key: str,
        sample_rate: int = 16000,
        mic_gain: float = 2.0,
        vad_rms_threshold: float = 190.0,
        silence_commit_sec: float = 0.85,
        min_speech_frames: int = 2,
        on_level: Callable[[float], None] | None = None,
        on_speech_start: Callable[[], None] | None = None,
        on_speech_end: Callable[[], None] | None = None,
        on_interim: Callable[[str], None] | None = None,
        on_final: Callable[[str], None] | None = None,
        on_stop_command: Callable[[str], None] | None = None,
        on_error: Callable[[str], None] | None = None,
    ) -> None:
        self.api_key = api_key
        self.sample_rate = sample_rate
        self.mic_gain = max(0.5, min(8.0, float(mic_gain)))
        self.vad_rms_threshold = float(vad_rms_threshold)
        self.silence_commit_sec = silence_commit_sec
        self.min_speech_frames = max(1, int(min_speech_frames))
        self.on_level = on_level
        self.on_speech_start = on_speech_start
        self.on_speech_end = on_speech_end
        self.on_interim = on_interim
        self.on_final = on_final
        self.on_stop_command = on_stop_command
        self.on_error = on_error

        self.device_name = "默认麦克风"
        self._capture_rate = sample_rate
        self._running = False
        self._busy_locked = False
        self._last_stop_emit_ts = 0.0
        self._thread: threading.Thread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._stop_event: asyncio.Event | None = None
        self._pcm_queue: asyncio.Queue[bytes | None] | None = None
        self._stream = None

        self._in_speech = False
        self._last_voice_ts = 0.0
        self._pre_speech_frames: list[bytes] = []
        # Keep 300ms rolling pre-roll so the first syllable is never clipped.
        self._pre_roll: deque[bytes] = deque(maxlen=3)

    def set_mic_gain(self, gain: float) -> None:
        self.mic_gain = max(0.5, min(8.0, float(gain)))

    def set_busy_locked(self, busy: bool) -> None:
        """While busy, keep listening exclusively for voice stop commands (barge-in)."""
        self._busy_locked = bool(busy)

    def _emit_stop_if_matched(self, text: str) -> bool:
        if not is_stop_command(text):
            return False
        now = time.monotonic()
        if (now - self._last_stop_emit_ts) < 1.2:
            return True
        self._last_stop_emit_ts = now
        if self.on_stop_command is not None:
            self.on_stop_command(text.strip())
        return True

    def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._thread = threading.Thread(
            target=self._run_thread,
            name="SkydiveLiveTranscribe",
            daemon=True,
        )
        self._thread.start()

    def stop(self) -> None:
        self._running = False
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception:
                pass
            self._stream = None
        if self._loop is not None and self._stop_event is not None:
            self._loop.call_soon_threadsafe(self._stop_event.set)
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=2.0)
        self._thread = None

    def _enqueue_pcm(self, item: bytes | None) -> None:
        if self._loop is None or self._pcm_queue is None or not self._running:
            return

        def _put() -> None:
            if self._pcm_queue is None:
                return
            try:
                self._pcm_queue.put_nowait(item)
            except asyncio.QueueFull:
                try:
                    self._pcm_queue.get_nowait()
                    self._pcm_queue.put_nowait(item)
                except Exception:
                    pass

        self._loop.call_soon_threadsafe(_put)

    def _start_mic_stream(self) -> None:
        import sounddevice as sd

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

            # Keep full sensitivity while busy so "停止 / 停止运行" cuts through immediately.
            active_threshold = self.vad_rms_threshold
            now = time.monotonic()
            if rms >= active_threshold:
                self._last_voice_ts = now
                if not self._in_speech:
                    self._pre_speech_frames.append(pcm16)
                    if len(self._pre_speech_frames) >= self.min_speech_frames:
                        self._in_speech = True
                        if not self._busy_locked and self.on_speech_start is not None:
                            self.on_speech_start()
                        for pre in self._pre_roll:
                            self._enqueue_pcm(pre)
                        self._pre_roll.clear()
                        for pre in self._pre_speech_frames:
                            self._enqueue_pcm(pre)
                        self._pre_speech_frames.clear()
                else:
                    self._enqueue_pcm(pcm16)
            else:
                self._pre_speech_frames.clear()
                if self._in_speech:
                    self._enqueue_pcm(pcm16)
                    if (now - self._last_voice_ts) >= self.silence_commit_sec:
                        self._in_speech = False
                        # Flush current utterance immediately so server finalizes in <300ms.
                        self._enqueue_pcm(None)
                else:
                    self._pre_roll.append(pcm16)

        self._stream = sd.RawInputStream(
            samplerate=self._capture_rate,
            channels=1,
            dtype="int16",
            blocksize=block_frames,
            callback=_cb,
        )
        self._stream.start()

    def _run_thread(self) -> None:
        try:
            asyncio.run(self._async_main())
        except Exception as exc:
            if self._running and self.on_error is not None:
                self.on_error(str(exc))

    async def _async_main(self) -> None:
        self._loop = asyncio.get_running_loop()
        self._stop_event = asyncio.Event()
        self._pcm_queue = asyncio.Queue(maxsize=120)
        self._start_mic_stream()

        client = genai.Client(api_key=self.api_key, http_options={"api_version": "v1beta"})
        config = types.LiveConnectConfig(
            response_modalities=["TEXT"],
            input_audio_transcription=types.AudioTranscriptionConfig(
                mode="SMART",
                language_codes=["zh-CN"],
                custom_vocabulary=_ZH_DESKTOP_VOCAB,
            ),
        )

        # Auto-reconnect cleanly if a turn completes or the 120s inactivity window resets.
        while self._running and not self._stop_event.is_set():
            # Wait for first audio chunk before opening a WebSocket so idle costs nothing.
            first_item = await self._wait_for_chunk()
            if first_item is None:
                continue
            if not self._running:
                break

            try:
                async with client.aio.live.connect(model="gemini-transcribe-live-1", config=config) as session:
                    final_text = ""

                    async def _recv() -> None:
                        nonlocal final_text
                        async for msg in session.receive():
                            sc = getattr(msg, "server_content", None)
                            if sc is None:
                                continue
                            interim = getattr(sc, "interim_input_transcription", None)
                            if interim and interim.text:
                                interim_txt = interim.text.strip()
                                if interim_txt:
                                    if self._busy_locked and self._emit_stop_if_matched(interim_txt):
                                        break
                                    if not self._busy_locked and self.on_interim is not None:
                                        self.on_interim(interim_txt)
                            inp = getattr(sc, "input_transcription", None)
                            if inp and inp.text is not None:
                                final_text = inp.text.strip()
                                if final_text:
                                    if self._busy_locked and self._emit_stop_if_matched(final_text):
                                        break
                                    if not self._busy_locked and self.on_interim is not None:
                                        self.on_interim(final_text)
                            if getattr(sc, "generation_complete", False) or getattr(sc, "turn_complete", False):
                                break

                    recv_task = asyncio.create_task(_recv())
                    try:
                        await session.send_realtime_input(
                            audio=types.Blob(data=first_item, mime_type=f"audio/pcm;rate={self.sample_rate}")
                        )
                        while self._running and not recv_task.done():
                            nxt = await self._wait_for_chunk(timeout=0.15)
                            if nxt is None:
                                if not self._running:
                                    break
                                if not self._in_speech:
                                    await session.send_realtime_input(audio_stream_end=True)
                                    break
                                continue
                            await session.send_realtime_input(
                                audio=types.Blob(data=nxt, mime_type=f"audio/pcm;rate={self.sample_rate}")
                            )
                        with contextlib.suppress(asyncio.TimeoutError, asyncio.CancelledError):
                            await asyncio.wait_for(recv_task, timeout=3.0)
                    finally:
                        if not recv_task.done():
                            recv_task.cancel()
                            with contextlib.suppress(asyncio.CancelledError):
                                await recv_task

                    cleaned = final_text.strip()
                    dispatched = False
                    if cleaned and self._running:
                        if self._emit_stop_if_matched(cleaned):
                            dispatched = True
                        elif (
                            is_meaningful_command(cleaned)
                            and not self._busy_locked
                            and self.on_final is not None
                        ):
                            self.on_final(cleaned)
                            dispatched = True
                    if not dispatched and self._running and not self._busy_locked and self.on_speech_end is not None:
                        self.on_speech_end()
            except Exception as exc:
                if self._running and self.on_error is not None:
                    self.on_error(str(exc))
                if self._running and not self._busy_locked and self.on_speech_end is not None:
                    self.on_speech_end()
                await asyncio.sleep(0.5)

    async def _wait_for_chunk(self, timeout: float = 0.5) -> bytes | None:
        assert self._pcm_queue is not None
        try:
            return await asyncio.wait_for(self._pcm_queue.get(), timeout=timeout)
        except asyncio.TimeoutError:
            return None
