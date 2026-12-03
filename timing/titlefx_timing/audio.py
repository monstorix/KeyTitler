# SPDX-License-Identifier: GPL-3.0-or-later
"""播放与时钟。

打轴台自己的走带：`ffplay` 出声，`monotonic` 秒表当时钟（再减去用户校准的延迟）。
不去读 Kinoklip 的播放头——它没有这个命令，而且也不需要。
"""

from __future__ import annotations

import shutil
import subprocess
import time


class Player:
    def __init__(self, path: str = ""):
        self.path = path
        self.latency_ms = 0
        self._process: subprocess.Popen | None = None
        self._anchor = 0.0     # 起播时的媒体秒
        self._t0 = 0.0         # 起播瞬间的 monotonic
        self._paused_at: float | None = 0.0
        self.error = ""

    # ---- 配置 ----
    def set_source(self, path: str) -> None:
        self.stop()
        self.path = path or ""
        self._paused_at = 0.0

    def set_latency(self, ms: int) -> None:
        self.latency_ms = int(ms)

    @property
    def available(self) -> bool:
        return bool(shutil.which("ffplay"))

    @property
    def playing(self) -> bool:
        return self._process is not None

    # ---- 走带 ----
    def play(self, from_s: float) -> bool:
        return self._launch(from_s, None)

    def play_segment(self, start_s: float, length_s: float) -> bool:
        """从 @p start_s 播 @p length_s 秒（逐句巡检用）。"""
        return self._launch(start_s, max(0.05, float(length_s)))

    def _launch(self, from_s: float, length_s: float | None) -> bool:
        self.stop()
        if not self.path:
            self.error = "没有媒体文件"
            return False
        if not self.available:
            self.error = "找不到 ffplay（安装 FFmpeg 后可试听）"
            return False
        from_s = max(0.0, float(from_s))
        args = ["ffplay", "-nodisp", "-autoexit", "-loglevel", "quiet",
                "-ss", "%.3f" % from_s]
        if length_s is not None:
            args += ["-t", "%.3f" % length_s]
        args.append(self.path)
        try:
            self._process = subprocess.Popen(args, stdout=subprocess.DEVNULL,
                                             stderr=subprocess.DEVNULL)
        except OSError as error:
            self.error = "启动 ffplay 失败：%s" % error
            return False
        self._anchor = from_s
        self._t0 = time.monotonic()
        self._paused_at = None
        return True

    def pause(self) -> float:
        position = self.position()
        self.stop()
        self._paused_at = position if position is not None else self._paused_at
        return self._paused_at or 0.0

    def stop(self) -> None:
        if self._process is not None:
            try:
                self._process.terminate()
                self._process.wait(timeout=1.0)
            except (OSError, subprocess.SubprocessError):
                try:
                    self._process.kill()
                except OSError:
                    pass
            self._process = None

    def position(self) -> float | None:
        """当前媒体秒；停止时返回暂停位置。"""
        if self._process is not None:
            if self._process.poll() is not None:
                self._process = None
                return self._paused_at
            elapsed = time.monotonic() - self._t0 - self.latency_ms / 1000.0
            return max(0.0, self._anchor + elapsed)
        return self._paused_at

    def seek(self, seconds: float) -> None:
        was_playing = self.playing
        self.pause()
        self._paused_at = max(0.0, float(seconds))
        if was_playing:
            self.play(self._paused_at)
