# SPDX-License-Identifier: GPL-3.0-or-later
"""播放与时钟。

打轴台自己的走带：`ffplay` 出声，`monotonic` 秒表当时钟（再减去用户校准的延迟）。
不去读 Kinoklip 的播放头——它没有这个命令，而且也不需要。
"""

from __future__ import annotations

from .i18n import T

import shutil
import subprocess
import threading
import time


class Player:
    def __init__(self, path: str = ""):
        self.path = path
        self.latency_ms = 0
        self._process: subprocess.Popen | None = None
        self._anchor = 0.0     # 起播时的媒体秒
        self._t0 = 0.0         # 起播瞬间的 monotonic
        self._paused_at: float | None = 0.0
        self._limit: float | None = None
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
            self.error = T("没有媒体文件")
            return False
        if not self.available:
            self.error = T("找不到 ffplay（安装 FFmpeg 后可试听）")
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
            self.error = T("启动 ffplay 失败：%s") % error
            return False
        self._anchor = from_s
        self._t0 = time.monotonic()
        self._paused_at = None
        self._limit = from_s + length_s if length_s is not None else None
        return True

    def pause(self) -> float:
        position = self.position()
        self.stop()
        self._paused_at = position if position is not None else self._paused_at
        return self._paused_at or 0.0

    def stop(self) -> None:
        # 退出 ffplay 不在 UI 线程里干等：先 SIGTERM，50 ms 内不退就 SIGKILL，
        # 剩下的收尸放到后台线程。点击/暂停不会再被 1 秒的 wait 卡住。
        process, self._process = self._process, None
        if process is None or process.poll() is not None:
            return
        try:
            process.terminate()
            process.wait(timeout=0.05)
        except (OSError, subprocess.SubprocessError):
            try:
                process.kill()
            except OSError:
                pass
        if process.poll() is None:
            threading.Thread(target=process.wait, daemon=True).start()

    def _end_position(self) -> float:
        elapsed = max(0.0, time.monotonic() - self._t0 - self.latency_ms / 1000.0)
        position = self._anchor + elapsed
        if self._limit is not None:
            position = min(position, self._limit)
        return max(0.0, position)

    def position(self) -> float | None:
        """当前媒体秒；停止时返回暂停位置。"""
        if self._process is not None:
            if self._process.poll() is not None:
                self._process = None
                # 自然播完/异常退出时停在结束处，不要跳回 0。
                self._paused_at = self._end_position()
                return self._paused_at
            return self._end_position()
        return self._paused_at

    def seek(self, seconds: float) -> None:
        was_playing = self.playing
        self.pause()
        self._paused_at = max(0.0, float(seconds))
        if was_playing:
            self.play(self._paused_at)
