# SPDX-License-Identifier: GPL-3.0-or-later
"""把 Kinoklip 的**粗剪**拼成一条可播放的音轨。

工作流前提：编辑拿到的就是记者交来的粗剪，对白/同期声已经在时间线上剪好了。
所以打轴要听的不是某个源文件，而是这条时间线的混音。命令层没有"导出混音"的可用入口
（`track.bounce` 会往工程里加一条音轨+一个剪辑，而且没有删轨命令），
于是我们自己按 `clip.list` 的字段把音频段拼起来：

    ffmpeg -ss <sourceInUs> -t <duration/fps*speed> -ac 1 -ar 16000 -f f32le -

按时间线位置叠加，应用片段音量与淡入淡出，尊重轨道静音/独奏。工程一个字节都不改。
"""

from __future__ import annotations

import os
import shutil
import subprocess
import wave
from dataclasses import dataclass, field

from .i18n import T
from .kino import KinoError

try:
    import numpy as np
except Exception:  # pragma: no cover
    np = None

MIX_RATE = 16000


@dataclass
class Span:
    """一条音频剪辑在时间线上的位置。"""
    track: str = ""
    start: int = 0          # 时间线帧
    duration: int = 0       # 时间线帧
    source_us: int = 0      # 源内起点
    speed: float = 1.0
    volume_db: float = 0.0
    fade_in: int = 0        # 帧
    fade_out: int = 0       # 帧
    enabled: bool = True
    media: str = ""

    def seconds(self, fps: float) -> float:
        return self.duration / max(fps, 1e-6)


@dataclass
class Timeline:
    fps: float = 25.0
    frames: int = 0
    spans: list = field(default_factory=list)
    title_clips: list = field(default_factory=list)   # V2+ 上的标题候选（同步时一并预读）
    audio_tracks: list = field(default_factory=list)
    muted: set = field(default_factory=set)
    solo: set = field(default_factory=set)
    timelines: int = 0      # 工程里有几条时间线（>1 时提醒：clip.list 只看当前活动的那条）
    path: str = ""          # 工程文件路径（用来给文档取默认名字）
    name: str = ""          # 宿主工程显示名
    active_timeline: str = ""  # 当前活动时间线名称
    single_file: bool = False   # Kinoklip 1.16.8 的 .kinoklip 单文件工程：媒体在容器里
    offline: list = field(default_factory=list)  # 时间线用到、但宿主标为离线的媒体路径

    def usable(self) -> list:
        """去掉静音轨/未独奏轨/关掉的片段。"""
        tracks = self.audio_tracks
        if self.solo:
            tracks = [name for name in tracks if name in self.solo]
        keep = set(tracks) - set(self.muted)
        return [span for span in self.spans
                if span.enabled and span.media and span.track in keep and span.duration > 0]


def read(kino) -> Timeline:
    """从打开着的工程读时间线结构（只读命令）。"""
    info = kino.project_info()
    timeline = Timeline(fps=float(info.get("fps") or 25.0),
                        path=info.get("path") or "",
                        name=str(info.get("name") or ""))
    all_timelines = info.get("timelines") or []
    timeline.timelines = len(all_timelines)
    durations = []
    for item in all_timelines:
        if not isinstance(item, dict) or not item.get("active"):
            continue
        durations.append(int(item.get("durationFrames") or 0))
        if not timeline.active_timeline:
            timeline.active_timeline = str(item.get("name")
                                           or item.get("timelineName") or "")
    if durations:
        timeline.frames = durations[0]
    try:
        session = kino.session_info() or {}
    except Exception:
        session = {}
    if isinstance(session, dict):
        if not timeline.active_timeline:
            timeline.active_timeline = str(session.get("activeTimelineName") or "")
        if not timeline.name:
            timeline.name = str(session.get("name") or "")

    media_items = kino.media_list() or []
    media_paths = {}
    offline_paths = set()
    for item in media_items:
        path = str(item.get("path") or "")
        if not path:
            continue
        media_paths[str(item.get("id"))] = path
        if item.get("offline"):
            offline_paths.add(path)
    # 单文件工程的媒体在 ".kinoklip" 容器里，路径只是宿主内部的虚拟路径。
    timeline.single_file = (str(timeline.path).lower().endswith(".kinoklip")
                            or any(".kinoklip/" in path.replace("\\", "/").lower()
                                   for path in media_paths.values()))

    video_tracks = []
    for track in kino.track_list():
        name = track.get("track")
        if track.get("type") == "video":
            if name and name != "V1":
                video_tracks.append(name)
            continue
        if track.get("type") != "audio":
            continue
        timeline.audio_tracks.append(name)
        if track.get("muted"):
            timeline.muted.add(name)
        if track.get("solo"):
            timeline.solo.add(name)

    # 标题候选也在这里预读：同步对话框不再单独发 track/clip 命令。
    for track in video_tracks:
        try:
            items = kino.clip_list(track)
        except KinoError:
            continue
        for clip in items or []:
            if str(clip.get("kind") or "") not in ("", "title"):
                continue
            item = dict(clip)
            item["track"] = track
            timeline.title_clips.append(item)

    for clip in kino.clip_list():
        track = clip.get("track") or ""
        if not track.startswith("A"):
            continue
        media = media_paths.get(str(clip.get("mediaId")))
        if not media:
            continue
        if media in offline_paths:
            timeline.offline.append(media)
        timeline.spans.append(Span(
            track=track,
            start=int(clip.get("start") or 0),
            duration=int(clip.get("duration") or 0),
            source_us=int(clip.get("sourceInUs") or 0),
            speed=float(clip.get("speed") or 1.0),
            volume_db=float(clip.get("volumeDb") or 0.0),
            fade_in=int(clip.get("fadeIn") or 0),
            fade_out=int(clip.get("fadeOut") or 0),
            enabled=bool(clip.get("enabled", True)),
            media=media))
        timeline.frames = max(timeline.frames, timeline.spans[-1].start + timeline.spans[-1].duration)
    timeline.offline = sorted(set(timeline.offline))
    return timeline


def compat_problem(cut: Timeline) -> str:
    """打轴前的宿主兼容检查；返回给用户看的阻断原因，空串表示可用。"""
    if cut.single_file:
        return T("该工程为 Single File（.kinoklip）格式，媒体封装在工程容器中，打轴台无法读取音频。\n\n请在 Kinoklip 的 File > Project Settings > Project storage 中改为 Linked，另存后执行「获取时间轴声音」；或先将工程解包为本地文件。")
    missing = []
    for span in cut.spans:
        if not span.media:
            continue
        if span.media in cut.offline or not os.path.isfile(span.media):
            name = os.path.basename(span.media) or span.media
            if name not in missing:
                missing.append(name)
    if not missing:
        return ""
    shown = "、".join(missing[:5])
    more = T(" 等 %d 个") % len(missing) if len(missing) > 5 else ""
    return T("时间线中有 %d 段音频的媒体离线或缺失：%s%s。\n\n请在 Kinoklip 中重新链接素材，再执行「获取时间轴声音」。") % (
                 len(missing), shown, more)


def decode_span(span: Span, fps: float, rate: int = MIX_RATE):
    """解一段：从源内起点取 duration/fps*speed 秒。失败返回 None。"""
    if np is None:
        return None
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg or not os.path.isfile(span.media):
        return None
    length = span.seconds(fps) * max(span.speed, 1e-6)
    args = [ffmpeg, "-v", "quiet", "-ss", "%.6f" % (span.source_us / 1e6),
            "-t", "%.6f" % length]
    if abs(span.speed - 1.0) > 1e-3 and 0.5 <= span.speed <= 2.0:
        args += ["-filter:a", "atempo=%.4f" % span.speed]
    args += ["-i", span.media, "-vn", "-ac", "1", "-ar", str(rate), "-f", "f32le", "-"]
    try:
        out = subprocess.run(args, capture_output=True, timeout=120)
    except (OSError, subprocess.SubprocessError):
        return None
    if not out.stdout:
        return None
    samples = np.frombuffer(out.stdout, dtype="<f4").astype("float32")
    want = int(round(span.seconds(fps) * rate))
    if want <= 0:
        return None
    if len(samples) < want:
        samples = np.pad(samples, (0, want - len(samples)))
    return samples[:want]


def mix(timeline: Timeline, rate: int = MIX_RATE, decode=None, progress=None):
    """按时间线位置叠加，返回 (samples, rate)。decode(span) → float32 或 None。"""
    if np is None:
        return None
    decode = decode or (lambda span: decode_span(span, timeline.fps, rate))
    total = int(round(timeline.frames / max(timeline.fps, 1e-6) * rate)) + rate
    out = np.zeros(max(total, 1), dtype="float32")
    spans = timeline.usable()
    for index, span in enumerate(spans, start=1):
        data = decode(span)
        if data is None or len(data) == 0:
            continue
        gain = 0.0 if span.volume_db <= -96 else float(10.0 ** (span.volume_db / 20.0))
        data = data * gain
        rate_fps = rate / max(timeline.fps, 1e-6)
        fade_in = int(span.fade_in * rate_fps)
        fade_out = int(span.fade_out * rate_fps)
        if fade_in > 0:
            edge = min(fade_in, len(data))
            data[:edge] *= np.linspace(0.0, 1.0, edge, dtype="float32")
        if fade_out > 0:
            edge = min(fade_out, len(data))
            data[len(data) - edge:] *= np.linspace(1.0, 0.0, edge, dtype="float32")
        offset = int(round(span.start * rate_fps))
        end = min(len(out), offset + len(data))
        if end > offset:
            out[offset:end] += data[:end - offset]
        if progress and index % 5 == 0:
            progress(index, len(spans))
    peak = float(np.max(np.abs(out))) if len(out) else 0.0
    if peak > 1.0:
        out /= peak
    return out


def write_wav(samples, rate: int, path: str) -> str:
    """float32 [-1,1] → 16-bit 单声道 WAV（分块写，避免整段再复制一份）。"""
    with wave.open(path, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        step = rate * 30          # 30 秒一块，峰值内存只多几 MB
        for offset in range(0, len(samples), step):
            piece = np.clip(samples[offset:offset + step], -1.0, 1.0)
            handle.writeframes((piece * 32767.0).astype("<i2").tobytes())
    return path
