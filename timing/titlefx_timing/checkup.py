# SPDX-License-Identifier: GPL-3.0-or-later
"""对帧体检：用人声的**语音段起点**量一量这批轴的一致性。

不要拿“任意能量上升”当句子开头：一句轻声开始的话，靠全局峰值百分比会晚触发 100–200 ms，
再配到“最近的一个上升”，误差就被放大。这里改成：

1. 自适应阀值（底噪 ×倍数 与响亮段 ×小比例 取大）切出**语音段**，段间停顿 ≥120 ms 才算断开；
2. 用**段起点**（而不是每个音节）做候选，回退一格到上升沿；
3. 算每句与最近段起点的差，取中位数作为“整批的提前/滞后”，剩下的叫残差；
4. 匹配率不够（<70%）就直说“这条素材不适合自动体检”，不给建议。

它**只读**：不改工程、不改文档，也不动延迟校准（那只影响以后的打点，会与已打的轴错位）。
"""

from __future__ import annotations

from .i18n import T

import bisect
import statistics
from dataclasses import dataclass, field

try:
    import numpy as np
except Exception:  # pragma: no cover
    np = None

HOP = 0.01          # 包络时间步长（秒）
WINDOW = 0.30       # 只在 ±0.3 s 内找最近的语音段起点
MATCH = 0.08        # 算“对上”的距离（秒）
MIN_GAP = 0.12      # 语音段之间至少这么长的停顿才算断开
MIN_LEN = 0.08      # 短于这个的段当噪声
TOLERANCE_FRAMES = 2
MIN_COVERAGE = 0.70  # 低于这个匹配率就说结果不可靠


def envelope(samples, rate: int, hop: float = HOP):
    """短时 RMS，每 hop 秒一个值。"""
    if np is None or samples is None or len(samples) == 0 or rate <= 0:
        return None
    step = max(1, int(round(rate * hop)))
    usable = (len(samples) // step) * step
    if usable <= 0:
        return None
    frames = np.asarray(samples[:usable], dtype="float32").reshape(-1, step)
    return np.sqrt(np.mean(np.square(frames), axis=1))


def speech_starts(samples, rate: int, hop: float = HOP, noise_mult: float = 2.5,
                  rel: float = 0.06, min_gap: float = MIN_GAP, min_len: float = MIN_LEN):
    """语音段的起点（秒）：自适应阀值切段，段间停顿 ≥ min_gap 才算断开。"""
    env = envelope(samples, rate, hop)
    if env is None or len(env) < 8:
        return []
    noise = float(np.percentile(env, 20))
    loud = float(np.percentile(env, 90))
    threshold = max(noise * noise_mult, loud * rel, 1e-6)
    active = env > threshold

    runs = []
    start = None
    for index, flag in enumerate(active):
        if flag and start is None:
            start = index
        elif not flag and start is not None:
            runs.append((start, index))
            start = None
    if start is not None:
        runs.append((start, len(active)))
    runs = [item for item in runs if (item[1] - item[0]) * hop >= min_len]

    merged = []
    for first, last in runs:
        if merged and (first - merged[-1][1]) * hop < min_gap:
            merged[-1] = (merged[-1][0], last)
        else:
            merged.append((first, last))
    # 回退一格：阀值穿过总比真实起音稍晚
    return [(max(0, first - 1)) * hop for first, _last in merged]


def nearest(times, target: float, window: float):
    if not times:
        return None
    index = bisect.bisect_left(times, target)
    best = None
    for pos in (index - 1, index):
        if 0 <= pos < len(times):
            delta = abs(times[pos] - target)
            if delta <= window and (best is None or delta < abs(best - target)):
                best = times[pos]
    return best


@dataclass
class Check:
    cues: int = 0
    starts: int = 0
    matched_start: int = 0
    matched_end: int = 0
    median_ms: float = 0.0     # 整批：正 = 字幕比话音早
    std_ms: float = 0.0
    outliers: list = field(default_factory=list)   # (句号, 相对整批的毫秒差)
    coverage: float = 0.0
    unreliable: bool = False
    error: str = ""

    def frames(self, ms: float, fps: float) -> float:
        return ms * max(fps, 1e-6) / 1000.0

    def text(self, fps: float) -> str:
        if self.error:
            return T("对帧体检：%s") % self.error
        head = T("对帧体检：%d 句，找到 %d 个语音段起点") % (self.cues, self.starts)
        if self.unreliable:
            return T("%s\n只有 %d/%d 句（%.0f%%）附近找到语音段起点：这条素材可能几乎没有停顿，\n" \
                   "或底噪太大，不适合自动体检。靠耳朵听吧。") \
                   % (head, self.matched_start, self.cues, self.coverage * 100.0)
        early = self.median_ms >= 0
        if abs(self.frames(self.median_ms, fps)) < 1.0:
            first = T("入点匹配 %d/%d 句：与语音段起点基本重合（%+.0f ms），相对离散 %.1f 帧") \
                    % (self.matched_start, self.cues, self.median_ms,
                       self.frames(self.std_ms, fps))
        else:
            first = T("入点匹配 %d/%d 句：整批字幕比话音起点%s %.1f 帧（%+.0f ms），相对离散 %.1f 帧") \
                    % (self.matched_start, self.cues, T("早") if early else T("晚"),
                       abs(self.frames(self.median_ms, fps)), self.median_ms,
                       self.frames(self.std_ms, fps))
        lines = [head, first]
        if self.matched_end:
            lines.append(T("出点参考：%d/%d 句附近有语音段起点（话音不一定在句尾立刻停）")
                         % (self.matched_end, self.cues))
        if self.outliers:
            lines.append(T("相对整批偏出 ±%d 帧的：") % TOLERANCE_FRAMES)
            for number, residual in self.outliers[:12]:
                lines.append(T("  第 %d 句 %+.1f 帧") % (number, self.frames(residual, fps)))
            if len(self.outliers) > 12:
                lines.append(T("  …… 还有 %d 处") % (len(self.outliers) - 12))
        else:
            lines.append(T("没有相对偏出的句子：这批轴的节奏是一致的。"))
        lines.append(T("说明：整批一致地提前/滞后，常见于“字幕先于话音”的习惯；"
                     "体检不改任何设置。"))
        return "\n".join(lines)


@dataclass
class SnapReport:
    """吸附结果：只动“入点”，结尾跟着平移（时长不变）。"""
    moved: int = 0
    skipped: int = 0
    published: int = 0          # 动了多少已经上屏的句子（下次发布会重建对应块）
    details: list = field(default_factory=list)   # (句号, 旧帧, 新帧)
    error: str = ""

    def text(self, fps: float) -> str:
        if self.error:
            return T("吸附：%s") % self.error
        lines = [T("吸附：移动 %d 句，跳过 %d 句（附近没有语音段起点）") % (self.moved, self.skipped)]
        if self.moved:
            shifts = [(new or 0) - (old or 0) for _n, old, new in self.details if old is not None]
            if shifts:
                lines.append(T("位移中位 %+.1f 帧，范围 %+d … %+d 帧")
                             % (statistics.median(shifts), min(shifts), max(shifts)))
        if self.published:
            lines.append(T("其中 %d 句已经上屏：下次发布会重建它们所在的块") % self.published)
        return "\n".join(lines)


def snap(cues, fps: float, samples, rate: int, lead_frames: int = 2,
         window_s: float = 0.2, min_gap: int = 0) -> SnapReport:
    """把每句的入点吸到最近的语音段起点，再加 @p lead_frames 帧前置。

    只动入点，结尾跟着平移，所以时长不变；不跨句重叠（按时间顺序限制），找不到就跳过。
    """
    report = SnapReport()
    if np is None:
        report.error = T("缺 numpy")
        return report
    times = speech_starts(samples, rate)
    if not times:
        report.error = T("没有找到语音段起点（音轨可能没声音）")
        return report
    fps = max(float(fps), 1e-6)
    previous_end = -1
    for number, cue in sorted(enumerate(cues, start=1), key=lambda item: (item[1].start, item[1].end)):
        if cue.duration() <= 0:
            report.skipped += 1
            continue
        hit = nearest(times, cue.start / fps, window_s)
        if hit is None:
            report.skipped += 1
            continue
        start = int(round(hit * fps)) + int(lead_frames)
        start = max(0, start, previous_end + int(min_gap))
        if start >= cue.end:
            report.skipped += 1
            continue
        if start != cue.start:
            if cue.is_published():
                report.published += 1
            report.details.append((number, cue.start, start))
            delta = start - cue.start
            cue.start = start
            cue.end += delta
            report.moved += 1
        previous_end = cue.end
    return report


def check(cues, fps: float, samples, rate: int,
          window: float = WINDOW, tolerance_frames: int = TOLERANCE_FRAMES) -> Check:
    """比较这批轴与语音段起点，返回报告（不改任何东西）。"""
    result = Check(cues=len(cues))
    if np is None:
        result.error = T("缺 numpy")
        return result
    times = speech_starts(samples, rate)
    result.starts = len(times)
    if not times:
        result.error = T("没有找到语音段起点（音轨可能没声音）")
        return result
    fps = max(float(fps), 1e-6)
    deltas: list = []
    for number, cue in enumerate(cues, start=1):
        if cue.duration() <= 0:
            continue
        hit = nearest(times, cue.start / fps, window)
        if hit is not None:
            deltas.append((number, (hit - cue.start / fps) * 1000.0))
        if nearest(times, cue.end / fps, window) is not None:
            result.matched_end += 1
    result.matched_start = len(deltas)
    result.coverage = len(deltas) / max(1, result.cues)
    if not deltas:
        result.error = T("没有一句的入点附近有语音段起点")
        return result
    result.median_ms = statistics.median(value for _number, value in deltas)
    result.std_ms = (statistics.pstdev(value for _number, value in deltas)
                     if len(deltas) > 1 else 0.0)
    tolerance_ms = tolerance_frames * 1000.0 / fps
    result.outliers = [(number, value - result.median_ms) for number, value in deltas
                       if abs(value - result.median_ms) > tolerance_ms]
    result.outliers.sort(key=lambda item: -abs(item[1]))
    result.unreliable = result.coverage < MIN_COVERAGE
    return result
