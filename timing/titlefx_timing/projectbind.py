# SPDX-License-Identifier: GPL-3.0-or-later
"""字幕文档与宿主工程/活动时间线的绑定（纯逻辑，不做 UI 与 IO 写入）。

绑定信息是文档 JSON 的可选顶层 `host` 字段：

    {"project": "news.kkproj", "path": "/abs/news.kkproj", "timeline": "主时间线"}

旧文档没有 `host` 时视为未绑定。sidecar 命名规则：
- 单时间线工程：`<工程名>.titlefx.json`（兼容旧命名）；
- 多时间线工程：`<工程名>.<时间线>.titlefx.json`（时间线名清洗后作文件名）。
"""

from __future__ import annotations

import json
import os
import re

DOC_SUFFIX = ".titlefx.json"
_BAD_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_SPACES = re.compile(r"\s+")


def norm_path(path) -> str:
    text = str(path or "").strip()
    if not text:
        return ""
    return os.path.normpath(os.path.abspath(os.path.expanduser(text)))


def path_key(path) -> str:
    normalized = norm_path(path)
    return os.path.normcase(normalized) if normalized else ""


def _key(text) -> str:
    return str(text or "").strip().casefold()


def _label_key(text) -> str:
    base = os.path.basename(str(text or "").strip())
    stem = os.path.splitext(base)[0] or base
    return _key(stem)


def project_stem(project_path) -> str:
    """工程文件去掉目录与扩展名：/x/news.kkproj → news。"""
    path = str(project_path or "").strip()
    if not path:
        return ""
    name = os.path.basename(os.path.normpath(path))
    base, _ext = os.path.splitext(name)
    return base or name


def project_name(project_path) -> str:
    path = str(project_path or "").strip()
    if not path:
        return ""
    return os.path.basename(os.path.normpath(path))


def sanitize_timeline(name) -> str:
    text = str(name or "").strip()
    text = _BAD_CHARS.sub("_", text)
    text = _SPACES.sub(" ", text).strip(" .")
    if not text:
        text = "timeline"
    return text[:48].rstrip(" .") or "timeline"


def sidecar_path(project_path, timeline="", timelines=1) -> str:
    """宿主工程旁的字幕文档路径；没有工程路径时返回空串。"""
    path = norm_path(project_path)
    if not path:
        return ""
    folder = os.path.dirname(path)
    stem = project_stem(path)
    timeline_text = str(timeline or "").strip()
    try:
        count = int(timelines or 1)
    except (TypeError, ValueError):
        count = 1
    if count > 1 and timeline_text:
        name = "%s.%s%s" % (stem, sanitize_timeline(timeline_text), DOC_SUFFIX)
    else:
        name = stem + DOC_SUFFIX
    return os.path.join(folder, name)


def legacy_sidecar(project_path) -> str:
    return sidecar_path(project_path, "", 1)


def unique_sidecar(path: str, exists=None) -> str:
    """目标 sidecar 已存在时返回 ` (2)` 等不冲突路径；不存在则原样返回。"""
    text = str(path or "")
    if not text:
        return ""
    checker = exists or os.path.exists
    if not checker(text):
        return text
    base = text[:-len(DOC_SUFFIX)] if text.endswith(DOC_SUFFIX) else text
    for number in range(2, 10000):
        candidate = "%s (%d)%s" % (base, number, DOC_SUFFIX)
        if not checker(candidate):
            return candidate
    return "%s (%d)%s" % (base, os.getpid(), DOC_SUFFIX)


def host_binding(project_path="", project=None, timeline="") -> dict:
    """构造可写入文档的 host 绑定；空字段统一省略（空串/空 dict）。"""
    path = norm_path(project_path) if str(project_path or "").strip() else ""
    project_text = str(project or "").strip()
    if not project_text and path:
        project_text = os.path.basename(path)
    timeline_text = str(timeline or "").strip()
    if not (path or project_text or timeline_text):
        return {}
    return {"project": project_text, "path": path, "timeline": timeline_text}


def normalize_binding(raw) -> dict:
    """容错读取 sidecar 的 host 块（旧文件/坏字段按未绑定或忽略坏字段）。"""
    if not isinstance(raw, dict):
        return {}
    path_raw = str(raw.get("path") or "").strip()
    path = norm_path(path_raw) if path_raw else ""
    project = str(raw.get("project") or "").strip()
    if not project and path:
        project = os.path.basename(path)
    timeline = str(raw.get("timeline") or "").strip()
    if not (path or project or timeline):
        return {}
    return {"project": project, "path": path, "timeline": timeline}


def _binding_project_label(binding: dict) -> str:
    project = str(binding.get("project") or "").strip()
    if project:
        return project
    path = str(binding.get("path") or "").strip()
    return os.path.basename(path) if path else ""


def _binding_labels(binding: dict) -> set:
    labels = set()
    project = _label_key(binding.get("project"))
    if project:
        labels.add(project)
    path = binding.get("path") or ""
    if path:
        path_label = _label_key(path)
        if path_label:
            labels.add(path_label)
    return labels


def mismatch(binding, current) -> str:
    """返回 `""`（一致/无法判定）、`"project"` 或 `"timeline"`。"""
    left = normalize_binding(binding)
    right = normalize_binding(current)
    if not left or not right:
        return ""
    if left.get("timeline") and right.get("timeline") \
            and _key(left["timeline"]) != _key(right["timeline"]):
        return "timeline"
    if left.get("path") and right.get("path"):
        if path_key(left["path"]) != path_key(right["path"]):
            return "project"
        return ""
    left_label = _binding_project_label(left)
    right_label = _binding_project_label(right)
    if left_label and right_label \
            and _label_key(left_label) != _label_key(right_label):
        return "project"
    return ""


def matches(binding, current) -> bool:
    """文档 host 是否明确属于当前宿主（用于从同目录候选里找对应文档）。"""
    left = normalize_binding(binding)
    right = normalize_binding(current)
    if not left or not right:
        return False
    if not left.get("timeline") or not right.get("timeline"):
        return False
    if _key(left["timeline"]) != _key(right["timeline"]):
        return False
    if left.get("path") and right.get("path"):
        if path_key(left["path"]) == path_key(right["path"]):
            return True
        # 工程搬目录/改名后的同目录回退：工程名一致仍视为同一工程。
        return bool(_binding_labels(left) & _binding_labels(right))
    left_label = _binding_project_label(left)
    right_label = _binding_project_label(right)
    if not left_label or not right_label:
        return False
    return bool(_binding_labels(left) & _binding_labels(right))


def same_project(binding, current) -> bool:
    """两个绑定是否指向同一宿主工程（不看时间线；同目录按工程名回退）。"""
    left = normalize_binding(binding)
    right = normalize_binding(current)
    if not left or not right:
        return False
    left_path = left.get("path") or ""
    right_path = right.get("path") or ""
    if left_path and right_path:
        if path_key(left_path) == path_key(right_path):
            return True
        return bool(_binding_labels(left) & _binding_labels(right))
    return bool(_binding_labels(left) & _binding_labels(right))


def is_moved_binding(binding, current, document_path="") -> bool:
    """候选 sidecar 与当前工程同目录且工程名一致（宿主工程搬过目录）。"""
    left = normalize_binding(binding)
    right = normalize_binding(current)
    if not left or not right:
        return False
    left_path = left.get("path") or ""
    right_path = right.get("path") or ""
    if not left_path or not right_path:
        return False
    if path_key(left_path) == path_key(right_path):
        return False
    if not (_binding_labels(left) & _binding_labels(right)):
        return False
    doc_dir = os.path.dirname(path_key(document_path)) if document_path else ""
    project_dir = os.path.dirname(norm_path(right_path))
    return bool(doc_dir) and os.path.normcase(doc_dir) == os.path.normcase(project_dir)


def identity_key(identity) -> tuple:
    """轮询检测用的宿主身份键：(工程路径或名称, 活动时间线, fps)。"""
    ident = identity if isinstance(identity, dict) else {}
    binding = normalize_binding(ident.get("binding") or ident)
    path = binding.get("path") or ""
    project = path_key(path) if path else _label_key(
        ident.get("name") or binding.get("project"))
    timeline = _key(ident.get("timeline") or binding.get("timeline"))
    try:
        fps = round(float(ident.get("fps") or 0.0), 3)
    except (TypeError, ValueError):
        fps = 0.0
    return (project, timeline, fps)


def identity_from_binding(binding, name="", fps=0.0) -> dict:
    binding = normalize_binding(binding)
    if not binding:
        return {}
    ident = {
        "name": str(name or binding.get("project") or ""),
        "timeline": str(binding.get("timeline") or ""),
        "fps": float(fps or 0.0),
        "binding": binding,
    }
    ident["key"] = identity_key(ident)
    return ident


def sibling_candidates(project_path) -> list:
    """宿主工程同目录里的 *.titlefx.json（按文件名排序）。只读目录列表。"""
    path = norm_path(project_path)
    if not path:
        return []
    folder = os.path.dirname(path)
    try:
        names = sorted(os.listdir(folder))
    except OSError:
        return []
    out = []
    for name in names:
        if not name.endswith(DOC_SUFFIX):
            continue
        candidate = os.path.join(folder, name)
        if os.path.isfile(candidate):
            out.append(candidate)
    return out


def read_host(path: str) -> dict:
    """只读一个 sidecar 的 host 块；坏文件/旧文件返回空 dict。"""
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError, TypeError):
        return {}
    if not isinstance(data, dict):
        return {}
    return normalize_binding(data.get("host"))


def find_matching(project_path, project_name="", timeline="", exclude="") -> list:
    """在同目录找绑定到当前（工程, 时间线）的字幕文档。"""
    target = host_binding(project_path, project_name, timeline)
    if not target.get("timeline"):
        return []
    excluded = path_key(exclude)
    out = []
    for path in sibling_candidates(project_path):
        if excluded and path_key(path) == excluded:
            continue
        host = read_host(path)
        if host and matches(host, target):
            out.append({"path": path, "host": host})
    return out
