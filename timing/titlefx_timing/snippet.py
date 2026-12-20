# SPDX-License-Identifier: GPL-3.0-or-later
"""字幕片段库（cue snippets）：常用句组的文本 + 相对时值。

片段是打轴台的**输入素材库**，不是第二真源：

- 用户目录：`<用户数据目录>/snippets/<id>.json`（可写、可删、可导出分享）
- 内置目录：`titlefx_timing/data/snippets/<id>.json`（只读示例；同名用户文件优先）

一个片段是一组有序 cue：`offset` 相对首句起点（首句为 0）、`duration` 单句时长，
单位是源 `fps` 下的帧。插入时按目标文档 fps 换算并锚定到指定帧，只写进当前文档。
不保存 uid / paragraph / clip / layer / block / pub / style / motion 等发布与工程状态。
"""

from __future__ import annotations

import json
import math
import os
import re
from dataclasses import dataclass, field

from . import paths

FORMAT = "titlefx-snippets/1"
FORMAT_PREFIX = "titlefx-snippets/"
BUILTIN_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "snippets")


def _round_half_up(value: float) -> int:
    return int(math.floor(float(value) + 0.5))


def _to_int(value, default: int = 0) -> int:
    try:
        number = int(float(value))
    except (TypeError, ValueError):
        return default
    return number


def user_dir() -> str:
    return os.path.join(paths.data_dir(), "snippets")


def builtin_dir() -> str:
    return BUILTIN_DIR


def dirs() -> list:
    """查找顺序：用户目录优先，其次内置目录。"""
    return [user_dir(), builtin_dir()]


def id_from_name(name: str) -> str:
    """把名称变成安全的文件名 id（保留中文/字母数字/_/-）。"""
    slug = "".join(ch for ch in str(name or "").strip()
                   if ch.isalnum() or ch in "_-")
    return slug or "snippet"


def _valid_id(snippet_id: str) -> str:
    name = str(snippet_id or "").strip()
    if not name or name in (".", ".."):
        return ""
    if any(ch in name for ch in "/\\") or os.sep in name:
        return ""
    return name


def _path_in(folder: str, snippet_id: str) -> str:
    name = _valid_id(snippet_id)
    if not name:
        return ""
    return os.path.join(folder, "%s.json" % name)


def _has(folder: str, snippet_id: str) -> bool:
    path = _path_in(folder, snippet_id)
    return bool(path) and os.path.isfile(path)


def _ids_in(folder: str) -> list:
    if not os.path.isdir(folder):
        return []
    found = []
    for name in os.listdir(folder):
        if name.endswith(".json") and len(name) > 5:
            found.append(name[:-5])
    return found


def exists(snippet_id: str) -> bool:
    """用户或内置目录里有这个 id（同名用户文件算存在）。"""
    return any(_has(folder, snippet_id) for folder in dirs())


def is_user(snippet_id: str) -> bool:
    return _has(user_dir(), snippet_id)


def is_builtin(snippet_id: str) -> bool:
    """只在内置目录（用户目录没有同名覆盖）。"""
    return not is_user(snippet_id) and _has(builtin_dir(), snippet_id)


def unique_id(base: str) -> str:
    """按名称生成不冲突的 id：重名时追加 _2、_3…"""
    stem = id_from_name(base)
    if not exists(stem):
        return stem
    index = 2
    while exists("%s_%d" % (stem, index)):
        index += 1
    return "%s_%d" % (stem, index)


@dataclass
class SnippetCue:
    offset: int = 0
    duration: int = 1
    text: str = ""
    kind: str = ""
    content: str = ""
    speaker: str = ""

    def to_json(self) -> dict:
        return {"offset": self.offset, "duration": self.duration,
                "text": self.text, "kind": self.kind,
                "content": self.content, "speaker": self.speaker}

    @staticmethod
    def from_json(data: dict) -> "SnippetCue | None":
        if not isinstance(data, dict):
            return None
        text = str(data.get("text") or "")
        if not text.strip():
            return None
        return SnippetCue(offset=max(0, _to_int(data.get("offset"), 0)),
                          duration=max(1, _to_int(data.get("duration"), 1)),
                          text=text,
                          kind=str(data.get("kind") or ""),
                          content=str(data.get("content") or ""),
                          speaker=str(data.get("speaker") or ""))


@dataclass
class Snippet:
    id: str = ""
    name: str = ""
    description: str = ""
    tags: list = field(default_factory=list)
    fps: float = 25.0
    cues: list = field(default_factory=list)   # list[SnippetCue]

    def total(self) -> int:
        return max([0] + [cue.offset + cue.duration for cue in self.cues])

    def to_json(self) -> dict:
        return {"format": FORMAT, "id": self.id, "name": self.name,
                "description": self.description, "tags": list(self.tags),
                "fps": self.fps,
                "cues": [cue.to_json() for cue in self.cues]}

    @staticmethod
    def from_json(data) -> "Snippet | None":
        if not isinstance(data, dict):
            return None
        fmt = str(data.get("format") or "")
        if not fmt.startswith(FORMAT_PREFIX):
            return None
        raw_cues = data.get("cues")
        if not isinstance(raw_cues, list):
            return None
        cues = [cue for cue in (SnippetCue.from_json(item) for item in raw_cues)
                if cue is not None]
        if not cues:
            return None
        cues.sort(key=lambda cue: (cue.offset, cue.duration))
        base = cues[0].offset
        for cue in cues:
            cue.offset = max(0, cue.offset - base)
        try:
            fps = float(data.get("fps") or 25.0)
        except (TypeError, ValueError):
            fps = 25.0
        if not math.isfinite(fps) or fps <= 0:
            fps = 25.0
        tags = []
        raw_tags = data.get("tags")
        if isinstance(raw_tags, str):
            raw_tags = parse_tags(raw_tags)
        if isinstance(raw_tags, list):
            for tag in raw_tags:
                text = str(tag or "").strip()
                if text and text not in tags:
                    tags.append(text)
        return Snippet(id=str(data.get("id") or ""),
                       name=str(data.get("name") or ""),
                       description=str(data.get("description") or ""),
                       tags=tags, fps=fps, cues=cues)


def parse_tags(text: str) -> list:
    tags = []
    for part in re.split(r"[,，、\s]+", str(text or "").strip()):
        part = part.strip()
        if part and part not in tags:
            tags.append(part)
    return tags


def from_cues(cues, fps: float = 25.0, keep_gaps: bool = True,
              name: str = "", description: str = "", tags=None, id: str = "") -> Snippet:
    """从文档的一段 cue 生成片段：首句归零，保留句间间隔（或紧贴重排）。"""
    picked = [cue for cue in cues if cue is not None and str(cue.text or "").strip()]
    picked.sort(key=lambda cue: (int(cue.start), int(cue.end)))
    try:
        rate = float(fps)
    except (TypeError, ValueError):
        rate = 25.0
    if not math.isfinite(rate) or rate <= 0:
        rate = 25.0
    out = []
    if picked:
        anchor = int(picked[0].start)
        cursor = 0
        for cue in picked:
            duration = max(1, int(cue.end) - int(cue.start))
            offset = max(0, int(cue.start) - anchor) if keep_gaps else cursor
            out.append(SnippetCue(offset=offset, duration=duration,
                                  text=str(cue.text),
                                  kind=str(getattr(cue, "kind", "") or ""),
                                  content=str(getattr(cue, "content", "") or ""),
                                  speaker=str(getattr(cue, "speaker", "") or "")))
            cursor = offset + duration
    tag_list = parse_tags(tags) if isinstance(tags, str) else list(tags or [])
    return Snippet(id=id, name=name, description=description,
                   tags=tag_list, fps=rate, cues=out)


def _scale_frames(value: int, src_fps: float, dst_fps: float, minimum: int) -> int:
    try:
        src, dst = float(src_fps), float(dst_fps)
    except (TypeError, ValueError):
        return int(value)
    if src <= 0 or dst <= 0 or not math.isfinite(src) or not math.isfinite(dst):
        return int(value)
    if abs(src - dst) < 1e-6:
        return int(value)
    return max(minimum, _round_half_up(int(value) * dst / src))


def cues_for(snippet: Snippet, anchor: int, fps: float) -> list:
    """把片段摊成待写入文档的字幕句（字典）：跨 fps 按秒换算、锚定到 anchor。"""
    if snippet is None or not snippet.cues:
        return []
    anchor = max(0, int(anchor))
    src = float(snippet.fps or 25.0)
    out = []
    for cue in snippet.cues:
        start = anchor + _scale_frames(max(0, int(cue.offset)), src, fps, 0)
        duration = _scale_frames(max(1, int(cue.duration)), src, fps, 1)
        out.append({"start": start, "end": start + duration,
                    "text": cue.text, "kind": cue.kind,
                    "content": cue.content, "speaker": cue.speaker})
    return out


def overlap_count(specs: list, cues, skip=()) -> int:
    """统计现有 cue 中有多少句与新片段的时间区间重叠（跳过被替换的下标）。"""
    skip_set = set(skip or ())
    count = 0
    for index, cue in enumerate(cues):
        if index in skip_set:
            continue
        start, end = int(cue.start), int(cue.end)
        for spec in specs:
            if int(spec["start"]) < end and start < int(spec["end"]):
                count += 1
                break
    return count


def list_ids() -> list:
    found = []
    for folder in dirs():
        for snippet_id in _ids_in(folder):
            if snippet_id not in found:
                found.append(snippet_id)
    return sorted(found)


def load(snippet_id: str) -> Snippet | None:
    path = ""
    for folder in dirs():
        candidate = _path_in(folder, snippet_id)
        if candidate and os.path.isfile(candidate):
            path = candidate
            break
    if not path:
        return None
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return None
    snippet = Snippet.from_json(data)
    if snippet is None:
        return None
    snippet.id = os.path.splitext(os.path.basename(path))[0]
    if not snippet.name:
        snippet.name = snippet.id
    return snippet


def list_snippets() -> list:
    snippets = []
    seen = set()
    for snippet_id in list_ids():
        if snippet_id in seen:
            continue
        seen.add(snippet_id)
        snippet = load(snippet_id)
        if snippet is not None:
            snippets.append(snippet)
    snippets.sort(key=lambda item: (item.name.casefold(), item.id))
    return snippets


def save(snippet: Snippet) -> str:
    """写入用户片段目录；返回落盘路径。"""
    if snippet is None:
        raise ValueError("empty snippet")
    data = snippet.to_json()
    normalized = Snippet.from_json(data)
    if normalized is None or not normalized.cues:
        raise ValueError("snippet needs at least one cue")
    snippet_id = _valid_id(snippet.id) or id_from_name(snippet.name)
    if not _valid_id(snippet_id):
        raise ValueError("invalid snippet id")
    normalized.id = snippet_id
    if not normalized.name:
        normalized.name = snippet_id
    snippet.id = normalized.id
    snippet.name = normalized.name
    snippet.tags = list(normalized.tags)
    folder = user_dir()
    os.makedirs(folder, exist_ok=True)
    path = _path_in(folder, snippet_id)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(normalized.to_json(), handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    return path


def delete(snippet_id: str) -> bool:
    """只删用户目录里的片段；内置片段只读。"""
    path = _path_in(user_dir(), snippet_id)
    if not path or not os.path.isfile(path):
        return False
    try:
        os.remove(path)
    except OSError:
        return False
    return True


def rename(snippet_id: str, name: str) -> bool:
    """重命名用户片段（id 不变）。"""
    if not is_user(snippet_id):
        return False
    snippet = load(snippet_id)
    if snippet is None:
        return False
    title = str(name or "").strip()
    if not title:
        return False
    snippet.name = title
    try:
        save(snippet)
    except (OSError, ValueError):
        return False
    return True


def export_file(snippet_id: str, path: str) -> str:
    snippet = load(snippet_id)
    if snippet is None or not path:
        return ""
    try:
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(snippet.to_json(), handle, ensure_ascii=False, indent=2)
            handle.write("\n")
    except OSError:
        return ""
    return path


def import_file(path: str) -> Snippet | None:
    """导入片段 JSON：校验格式后按名称生成不冲突的新 id 存进用户目录。"""
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return None
    snippet = Snippet.from_json(data)
    if snippet is None:
        return None
    stem = os.path.splitext(os.path.basename(path))[0]
    name = str(snippet.name or stem or "").strip() or "snippet"
    snippet.name = name
    snippet.id = unique_id(name)
    try:
        save(snippet)
    except (OSError, ValueError):
        return None
    return snippet
