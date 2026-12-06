"""Screen capture as a WebRTC video track.

On Windows it uses DXGI Desktop Duplication (via dxcam): the GPU hands over a
new frame only when something on screen changed, so a still screen costs
almost nothing. Elsewhere, or if DXGI is unavailable, it falls back to mss.
"""

from __future__ import annotations

import asyncio
import logging
import time
from concurrent.futures import ThreadPoolExecutor

import av
import mss
import numpy as np
from aiortc import VideoStreamTrack
from aiortc.mediastreams import VIDEO_CLOCK_RATE, VIDEO_TIME_BASE

log = logging.getLogger("wisp.capture")

_MSS = getattr(mss, "MSS", None) or mss.mss


def tune_encoders(max_bitrate: int) -> None:
    """Raises aiortc's conservative bitrate caps; screen text needs more bits than webcam video."""
    from aiortc.codecs import h264, vpx

    for module in (vpx, h264):
        if hasattr(module, "MAX_BITRATE"):
            module.MAX_BITRATE = max_bitrate
        if hasattr(module, "DEFAULT_BITRATE"):
            module.DEFAULT_BITRATE = min(max_bitrate, 2_500_000)


class _DxgiSource:
    """Grabs one display with DXGI Desktop Duplication. Returns None when nothing changed."""

    name = "DXGI"

    def __init__(self, index: int) -> None:
        import dxcam

        self.camera = dxcam.create(output_idx=index, output_color="BGRA")
        if self.camera is None:
            raise RuntimeError("dxcam could not open the display")
        rect = self.camera._output.desc.DesktopCoordinates
        self.rect = {"left": rect.left, "top": rect.top,
                     "width": rect.right - rect.left, "height": rect.bottom - rect.top}

    def grab(self) -> np.ndarray | None:
        return self.camera.grab()


class _MssSource:
    """Portable GDI/X11/Quartz capture; slower, returns every frame."""

    name = "GDI"

    def __init__(self, index: int) -> None:
        with _MSS() as sct:
            monitors = sct.monitors[1:]
        if not 0 <= index < len(monitors):
            raise ValueError(f"monitor {index + 1} does not exist; found {len(monitors)}")
        m = monitors[index]
        self.rect = {k: m[k] for k in ("left", "top", "width", "height")}
        self._sct = None

    def grab(self) -> np.ndarray:
        if self._sct is None:  # mss must be created on the thread that uses it
            self._sct = _MSS()
        shot = self._sct.grab(self.rect)
        return np.frombuffer(shot.bgra, dtype=np.uint8).reshape(shot.height, shot.width, 4)


class ScreenTrack(VideoStreamTrack):
    """Captures one monitor (index from 0) at a steady frame rate."""

    def __init__(self, index: int = 0, fps: int = 30, max_width: int = 1920) -> None:
        super().__init__()
        self.fps = fps
        # One dedicated thread: capture objects are not thread-safe.
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="wisp-capture")
        self._source = self._executor.submit(self._open_source, index).result()
        self.monitor = self._source.rect
        self.backend = self._source.name

        width, height = self.monitor["width"], self.monitor["height"]
        if width > max_width:
            height = round(height * max_width / width)
            width = max_width
        self.out_width = width - width % 2  # the encoder wants even dimensions
        self.out_height = height - height % 2

        self._last: av.VideoFrame | None = None
        self._start: float | None = None
        self._next = 0.0

    @staticmethod
    def _open_source(index: int):
        try:
            return _DxgiSource(index)
        except Exception as exc:  # missing package, remote session, unsupported GPU...
            log.info("DXGI capture unavailable (%s); using GDI capture.", exc)
            return _MssSource(index)

    def _next_frame(self) -> av.VideoFrame:
        pixels = self._source.grab()
        if pixels is None and self._last is not None:
            return self._last  # screen unchanged: resend the previous frame, no conversion needed
        if pixels is None:
            pixels = np.zeros((self.monitor["height"], self.monitor["width"], 4), dtype=np.uint8)
        frame = av.VideoFrame.from_ndarray(pixels, format="bgra")
        self._last = frame.reformat(width=self.out_width, height=self.out_height,
                                    format="yuv420p", interpolation="FAST_BILINEAR")
        return self._last

    async def recv(self) -> av.VideoFrame:
        now = time.monotonic()
        if self._start is None:
            self._start = self._next = now
        delay = self._next - now
        if delay > 0:
            await asyncio.sleep(delay)
        self._next = max(self._next + 1 / self.fps, time.monotonic())

        frame = await asyncio.get_running_loop().run_in_executor(self._executor, self._next_frame)
        frame.pts = int((time.monotonic() - self._start) * VIDEO_CLOCK_RATE)
        frame.time_base = VIDEO_TIME_BASE
        return frame
