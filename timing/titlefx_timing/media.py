# SPDX-License-Identifier: GPL-3.0-or-later
"""媒体解码与波形峰值（只依赖 ffmpeg 可执行文件）。"""

from __future__ import annotations

import json
import os
import shutil
import subprocess

try:
    import numpy as np
except Exception:  # pragma: no cover - numpy 缺失时波形退化为空
    np = None

RATE = 8000  # 波形/对齐只需要 8 kHz 单声道


def have_tools() -> tuple[bool, bool]:
    return bool(shutil.which("ffmpeg")), bool(shutil.which("ffprobe"))


def duration(path: str) -> float:
    if not path or not os.path.isfile(path):
        return 0.0
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        return 0.0
    try:
        out = subprocess.run([ffprobe, "-v", "quiet", "-print_format", "json",
                              "-show_format", path],
                             capture_output=True, timeout=20)
        info = json.loads(out.stdout.decode("utf-8", "replace") or "{}")
        return float((info.get("format") or {}).get("duration") or 0.0)
    except (OSError, ValueError, subprocess.SubprocessError):
        return 0.0


def decode(path: str, rate: int = RATE) -> "np.ndarray":
    """整段解码成 float32 单声道。失败返回空数组（波形区显示提示）。"""
    if np is None or not path or not os.path.isfile(path):
        return np.zeros(0, dtype="float32") if np is not None else []
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return np.zeros(0, dtype="float32")
    try:
        out = subprocess.run([ffmpeg, "-v", "quiet", "-i", path, "-vn", "-ac", "1",
                              "-ar", str(rate), "-f", "f32le", "-"],
                             capture_output=True, timeout=600)
    except (OSError, subprocess.SubprocessError):
        return np.zeros(0, dtype="float32")
    if not out.stdout:
        return np.zeros(0, dtype="float32")
    return np.frombuffer(out.stdout, dtype="<f4").astype("float32")


def peaks(samples, rate: int, start_s: float, end_s: float, columns: int):
    """[start_s, end_s) 内每列的最小/最大值。"""
    if np is None or samples is None or len(samples) == 0 or columns <= 0 or end_s <= start_s:
        return None, None
    first = max(0, int(start_s * rate))
    last = min(len(samples), int(end_s * rate))
    if last <= first:
        return None, None
    chunk = samples[first:last]
    if len(chunk) < columns:
        chunk = np.repeat(chunk, int(np.ceil(columns / max(1, len(chunk)))))
    edges = np.linspace(0, len(chunk), columns + 1).astype(int)
    lows = np.empty(columns, dtype="float32")
    highs = np.empty(columns, dtype="float32")
    for index in range(columns):
        piece = chunk[edges[index]:edges[index + 1]]
        if len(piece) == 0:
            lows[index] = highs[index] = 0.0
            continue
        lows[index] = float(piece.min())
        highs[index] = float(piece.max())
    return lows, highs
