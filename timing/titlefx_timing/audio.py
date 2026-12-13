# SPDX-License-Identifier: GPL-3.0-or-later
"""播放与时钟。

优先用 PySide6 自带的 QtMultimedia（Qt 6 自带 FFmpeg 后端，不依赖系统 ffplay）；
没有 QtMultimedia 或没有 QApplication 时退回 ffplay + monotonic 秒表。
Qt 路径直接读播放器自己的位置，最稳；ffplay 路径要减去用户校准的延迟。
"""

from __future__ import annotations

from .i18n import T

import os
import shutil
import subprocess
import threading
import time


class Player:
    def __init__(self, path: str = ""):
        self.path = path
        self.latency_ms = 0
        self._process: subprocess.Popen | None = None   # ffplay 兜底
        self._anchor = 0.0     # 起播时的媒体秒
        self._t0 = 0.0         # 起播瞬间的 monotonic
        self._paused_at: float | None = 0.0
        self._limit: float | None = None
        self.error = ""
        self._engine = None            # QMediaPlayer
        self._audio = None             # QAudioOutput
        self._qurl = None
        self._status = None            # QMediaPlayer.MediaStatus
        self._state = None             # QMediaPlayer.PlaybackState
        self._source = ""
        self._pending_start: float | None = None
        self._init_engine()

    # ---- 引擎 ----
    def _init_engine(self) -> None:
        """有 QApplication 就优先用 QtMultimedia；失败时保留 ffplay 兜底。"""
        try:
            from PySide6.QtCore import QUrl
            from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
            from PySide6.QtWidgets import QApplication
        except Exception:
            return
        if QApplication.instance() is None:
            return
        try:
            engine = QMediaPlayer()
            audio = QAudioOutput(engine)
            engine.setAudioOutput(audio)
        except Exception:
            return
        engine.errorOccurred.connect(self._engine_error)
        engine.mediaStatusChanged.connect(self._engine_status)
        self._engine, self._audio, self._qurl = engine, audio, QUrl
        self._status = QMediaPlayer.MediaStatus
        self._state = QMediaPlayer.PlaybackState

    @property
    def engine_name(self) -> str:
        return "qt" if self._engine is not None else "ffplay"

    def _engine_error(self, _error, message: str) -> None:
        if message:
            self.error = T("播放失败：%s") % message

    def _engine_status(self, status) -> None:
        """源加载完成后补一次定位：起播时媒体可能还在加载。"""
        if self._engine is None:
            return
        if status == self._status.InvalidMedia:
            message = self._engine.errorString()
            if message:
                self.error = T("播放失败：%s") % message
            return
        if status == self._status.EndOfMedia:
            self._pending_start = None
            self._paused_at = self._engine.duration() / 1000.0
            self._limit = None
            return
        if self._pending_start is None:
            return
        if status in (self._status.LoadedMedia, self._status.BufferedMedia):
            self._engine.setPosition(int(self._pending_start * 1000))
            self._pending_start = None
            self._engine.play()

    # ---- 配置 ----
    def set_source(self, path: str) -> None:
        self.stop()
        self.path = path or ""
        self._paused_at = 0.0
        self.error = ""
        if self._engine is not None:
            self._pending_start = None
            self._source = ""
            if self.path:
                self._engine.setSource(self._qurl.fromLocalFile(self.path))
                self._source = self.path

    def set_latency(self, ms: int) -> None:
        self.latency_ms = int(ms)

    @property
    def available(self) -> bool:
        return self._engine is not None or bool(shutil.which("ffplay"))

    @property
    def playing(self) -> bool:
        if self._engine is not None:
            return self._engine.playbackState() == self._state.PlayingState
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
        if not os.path.isfile(self.path):
            self.error = T("找不到媒体文件：%s") % self.path
            return False
        if self._engine is None and not self.available:
            self.error = T("找不到 ffplay（安装 FFmpeg 后可试听）")
            return False
        if (self._engine is not None and self._source == self.path
                and self._engine.mediaStatus() == self._status.InvalidMedia):
            message = self._engine.errorString()
            self.error = T("播放失败：%s") % message if message else T("播放失败")
            return False
        from_s = max(0.0, float(from_s))
        self.error = ""
        self._limit = from_s + length_s if length_s is not None else None
        self._paused_at = None
        if self._engine is not None:
            if self._source != self.path:
                self._engine.setSource(self._qurl.fromLocalFile(self.path))
                self._source = self.path
            self._engine.setPosition(int(from_s * 1000))
            # 源已在内存里就不要留 pending，否则播放中的 Buffering→Buffered
            # 会把播放头拉回起播点。
            if self._engine.mediaStatus() in (self._status.LoadedMedia,
                                              self._status.BufferedMedia):
                self._pending_start = None
            else:
                self._pending_start = from_s
            self._engine.play()
            return True
        args = ["ffplay", "-nodisp", "-autoexit", "-loglevel", "quiet",
                "-ss", "%.3f" % from_s]
        if length_s is not None:
            args += ["-t", "%.3f" % length_s]
        args.append(self.path)
        try:
            self._process = subprocess.Popen(args, stdout=subprocess.DEVNULL,
                                             stderr=subprocess.PIPE)
        except OSError as error:
            self.error = T("启动 ffplay 失败：%s") % error
            return False
        self._anchor = from_s
        self._t0 = time.monotonic()
        return True

    def pause(self) -> float:
        if self._engine is not None:
            self._pending_start = None
            playing = self.playing
            position = self._engine.position() / 1000.0 if playing \
                else (self._paused_at or 0.0)
            self._engine.stop()
            self._paused_at = position
            self._limit = None
            return self._paused_at
        position = self.position()
        self.stop()
        self._paused_at = position if position is not None else self._paused_at
        self._limit = None
        return self._paused_at or 0.0

    def stop(self) -> None:
        self._pending_start = None
        if self._engine is not None:
            self._engine.stop()
            return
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

    def _ffplay_tail(self, process) -> str:
        """ffplay 立刻退出时把 stderr 最后一行带出来，别让走带无声停住。"""
        stderr = getattr(process, "stderr", None)
        if stderr is None:
            return ""
        try:
            text = (stderr.read() or b"").decode("utf-8", "replace").strip()
        except (OSError, ValueError):
            return ""
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        return lines[-1][:160] if lines else ""

    def position(self) -> float | None:
        """当前媒体秒；停止时返回暂停位置。"""
        if self._engine is not None:
            if self.playing:
                position = self._engine.position() / 1000.0
                if self._limit is not None and position >= self._limit:
                    limit = self._limit
                    self.pause()
                    self._paused_at = limit
                    return limit
                return position
            value = self._paused_at
            if value is None:
                value = self._engine.position() / 1000.0
            if self._limit is not None:
                value = min(value, self._limit)
            return max(0.0, value)
        if self._process is not None:
            if self._process.poll() is not None:
                process, self._process = self._process, None
                # 自然播完/异常退出时停在结束处，不要跳回 0。
                self._paused_at = self._end_position()
                if not self.error and time.monotonic() - self._t0 < 1.0:
                    tail = self._ffplay_tail(process)
                    if tail:
                        self.error = T("ffplay 播放失败：%s") % tail
                return self._paused_at
            return self._end_position()
        return self._paused_at

    def seek(self, seconds: float) -> None:
        was_playing = self.playing
        self.pause()
        self._paused_at = max(0.0, float(seconds))
        self._pending_start = None
        if self._engine is not None:
            self._engine.setPosition(int(self._paused_at * 1000))
        if was_playing:
            self.play(self._paused_at)
