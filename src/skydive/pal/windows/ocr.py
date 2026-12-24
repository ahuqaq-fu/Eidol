"""Zero-dependency Windows native WinRT OCR (Windows.Media.Ocr) for high-precision text grounding.

Maintains a single hidden PowerShell WinRT worker process so repeated screen OCR takes
~100-200ms with zero extra binary/model bloat and full zh-Hans-CN + en-US support.
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

from skydive.core.coords import NormBox
from skydive.pal.interfaces import FrameData, UIElement

_OCR_WORKER_PS = r"""
$ErrorActionPreference = 'Stop'
[Console]::InputEncoding = [System.Text.Encoding]::UTF8
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Storage.StorageFile, Windows.Storage, ContentType=WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics.Imaging, ContentType=WindowsRuntime]
$null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType=WindowsRuntime]
$null = [Windows.Globalization.Language, Windows.Globalization, ContentType=WindowsRuntime]

$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
})[0]

function Await-WinRT($WinRtTask, $ResultType) {
    $netTask = $asTaskGeneric.MakeGenericMethod($ResultType).Invoke($null, @($WinRtTask))
    $netTask.Wait(-1) | Out-Null
    return $netTask.Result
}

$engine = $null
try {
    $zh = [Windows.Globalization.Language]::new('zh-Hans-CN')
    if ([Windows.Media.Ocr.OcrEngine]::IsLanguageSupported($zh)) {
        $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($zh)
    }
} catch {}
if ($null -eq $engine) {
    $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
}

Write-Output '{"ready":true}'
[Console]::Out.Flush()

while ($true) {
    $line = [Console]::In.ReadLine()
    if ($null -eq $line) { break }
    $path = $line.Trim()
    if (-not $path -or $path -eq '__EXIT__') { break }
    try {
        $file = Await-WinRT ([Windows.Storage.StorageFile]::GetFileFromPathAsync($path)) ([Windows.Storage.StorageFile])
        $stream = Await-WinRT ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
        $decoder = Await-WinRT ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
        $bitmap = Await-WinRT ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
        $res = Await-WinRT ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
        $w = [double]$bitmap.PixelWidth
        $h = [double]$bitmap.PixelHeight
        $items = @()
        foreach ($ln in $res.Lines) {
            $txt = ($ln.Text -replace '\s+', ' ').Trim()
            if (-not $txt) { continue }
            $minX = 999999.0; $minY = 999999.0; $maxX = 0.0; $maxY = 0.0
            foreach ($wd in $ln.Words) {
                $r = $wd.BoundingRect
                if ($r.X -lt $minX) { $minX = $r.X }
                if ($r.Y -lt $minY) { $minY = $r.Y }
                if (($r.X + $r.Width) -gt $maxX) { $maxX = $r.X + $r.Width }
                if (($r.Y + $r.Height) -gt $maxY) { $maxY = $r.Y + $r.Height }
            }
            if ($w -gt 0 -and $h -gt 0 -and $maxX -gt $minX -and $maxY -gt $minY) {
                $items += @{
                    t = $txt
                    b = @(
                        [math]::Round($minX / $w * 1000.0, 1),
                        [math]::Round($minY / $h * 1000.0, 1),
                        [math]::Round($maxX / $w * 1000.0, 1),
                        [math]::Round($maxY / $h * 1000.0, 1)
                    )
                }
            }
        }
        $stream.Dispose()
        Write-Output (ConvertTo-Json -Compress -InputObject $items)
    } catch {
        Write-Output '[]'
    }
    [Console]::Out.Flush()
}
"""


class WindowsNativeOCR:
    """Persistent hidden WinRT OCR worker returning 0~1000 normalized text elements."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._proc: subprocess.Popen[str] | None = None
        self._script_path: Path | None = None

    def _ensure_worker(self) -> subprocess.Popen[str] | None:
        if sys.platform != "win32":
            return None
        if self._proc is not None and self._proc.poll() is None:
            return self._proc
        try:
            if self._script_path is None or not self._script_path.exists():
                tf = tempfile.NamedTemporaryFile(
                    mode="w",
                    encoding="utf-8",
                    suffix=".ps1",
                    prefix="skydive_ocr_",
                    delete=False,
                )
                tf.write(_OCR_WORKER_PS)
                tf.close()
                self._script_path = Path(tf.name)

            creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            proc = subprocess.Popen(
                [
                    "powershell",
                    "-NoProfile",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-File",
                    str(self._script_path),
                ],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
                errors="ignore",
                creationflags=creation_flags,
            )
            ready = proc.stdout.readline().strip() if proc.stdout else ""
            if '"ready":true' not in ready:
                proc.kill()
                return None
            self._proc = proc
            return proc
        except Exception:
            return None

    def recognize_frame(self, frame: FrameData, max_elements: int = 40) -> list[UIElement]:
        """Run fast native WinRT OCR on a FrameData JPEG and return normalized UIElements."""
        if sys.platform != "win32" or not frame.jpeg_bytes or len(frame.jpeg_bytes) < 64:
            return []
        with self._lock:
            proc = self._ensure_worker()
            if proc is None or proc.stdin is None or proc.stdout is None:
                return []
            tmp_img = None
            try:
                tf = tempfile.NamedTemporaryFile(suffix=".jpg", prefix="skydive_ocr_img_", delete=False)
                tf.write(frame.jpeg_bytes)
                tf.close()
                tmp_img = Path(tf.name)

                proc.stdin.write(str(tmp_img) + "\n")
                proc.stdin.flush()
                raw = proc.stdout.readline().strip()
                if not raw:
                    return []
                parsed = json.loads(raw)
                if isinstance(parsed, dict):
                    parsed = [parsed]
                if not isinstance(parsed, list):
                    return []

                elements: list[UIElement] = []
                for item in parsed[:max_elements]:
                    text = str(item.get("t", "")).strip()
                    box = item.get("b")
                    if not text or not isinstance(box, list) or len(box) != 4:
                        continue
                    elements.append(
                        UIElement(
                            name=text[:48],
                            control_type="OCRText",
                            box=NormBox(float(box[0]), float(box[1]), float(box[2]), float(box[3])).normalized(),
                        )
                    )
                return elements
            except Exception:
                self.close()
                return []
            finally:
                if tmp_img is not None:
                    try:
                        tmp_img.unlink(missing_ok=True)
                    except Exception:
                        pass

    def close(self) -> None:
        proc = self._proc
        self._proc = None
        if proc is not None and proc.poll() is None:
            try:
                if proc.stdin:
                    proc.stdin.write("__EXIT__\n")
                    proc.stdin.flush()
            except Exception:
                pass
            try:
                proc.kill()
            except Exception:
                pass


_SHARED_OCR: WindowsNativeOCR | None = None


def get_windows_ocr() -> WindowsNativeOCR:
    global _SHARED_OCR
    if _SHARED_OCR is None:
        _SHARED_OCR = WindowsNativeOCR()
    return _SHARED_OCR
