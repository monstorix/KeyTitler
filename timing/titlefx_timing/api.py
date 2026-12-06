# SPDX-License-Identifier: GPL-3.0-or-later
"""稿件系统 API 客户端（研判见 docs/manuscript-api.md）。

约定：

* token 只从环境变量 / 仓库根 `.env` / 用户配置读，**不打印、不写日志**；
* 传输层可注入（`transport`），单测不碰网络；
* 段落映射复用本地 `segmentation` 与 `manuscript`，API 的 `kind` 只是预分类。
"""

from __future__ import annotations

from .i18n import T

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass

from . import manuscript, segmentation

DEFAULT_BASE = "http://192.168.1.89/api"
ENV_TOKEN = "TITLEFX_API_TOKEN"
ENV_BASE = "TITLEFX_API_BASE"
USER_CONFIG = os.path.join(os.path.expanduser("~"), ".config", "titlefx", "api.json")


def repo_root() -> str:
    return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def mask(token: str) -> str:
    if not token:
        return T("（未配置）")
    return token[:3] + "…" + token[-2:] if len(token) > 8 else "…"


def read_env_file(path: str) -> dict:
    """支持两种写法：`TITLEFX_API_TOKEN=…` 或文件里只放一行 token。"""
    if not os.path.isfile(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as handle:
            lines = handle.read().splitlines()
    except OSError:
        return {}
    values: dict = {}
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if "=" in line:
            key, value = line.split("=", 1)
            values[key.strip()] = value.strip().strip('"').strip("'")
        elif line.startswith("oa_"):
            values.setdefault("TITLEFX_API_TOKEN", line)
    return values


def load_config(env_path: str | None = None, user_path: str = USER_CONFIG) -> dict:
    """优先级：环境变量 → 仓库根 .env / dotenv → 用户配置（均只读）。"""
    values = dict(read_env_file(env_path or os.path.join(repo_root(), ".env")))
    if not values.get("TITLEFX_API_TOKEN"):
        values.update(read_env_file(os.path.join(repo_root(), "dotenv")))
    try:
        if os.path.isfile(user_path):
            with open(user_path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
                if isinstance(data, dict):
                    values.setdefault("TITLEFX_API_TOKEN", str(data.get("token") or ""))
                    values.setdefault("TITLEFX_API_BASE", str(data.get("base") or ""))
    except (OSError, ValueError):
        pass
    return {"token": os.environ.get(ENV_TOKEN) or values.get("TITLEFX_API_TOKEN") or "",
            "base": os.environ.get(ENV_BASE) or values.get("TITLEFX_API_BASE") or DEFAULT_BASE}


class ApiError(Exception):
    def __init__(self, message: str, code: str = "", status: int = 0):
        super().__init__(message)
        self.message = message
        self.code = code
        self.status = status


def _default_transport(url: str, headers: dict, timeout: float) -> tuple:
    request = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, response.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as error:
        return error.code, error.read().decode("utf-8", "replace")
    except urllib.error.URLError as error:
        raise ApiError(T("连不上稿件系统：%s") % error.reason, "network")


class Client:
    def __init__(self, base: str = "", token: str = "", timeout: float = 8.0,
                 transport=None):
        config = load_config()
        self.base = (base or config["base"]).rstrip("/")
        self.token = token or config["token"]
        self.timeout = timeout
        self._transport = transport or _default_transport

    # ---- 传输 ----
    def _request(self, path: str, params: dict | None = None, retry: bool = True) -> dict:
        if not self.token:
            raise ApiError(T("没有配置 token：设 TITLEFX_API_TOKEN，或在仓库根 .env 写一行 token"),
                           "no_token")
        url = self.base + path
        if params:
            url += "?" + urllib.parse.urlencode(params)
        headers = {"Authorization": "Bearer %s" % self.token, "Accept": "application/json"}
        status, body = self._transport(url, headers, self.timeout)
        if status >= 500 and retry:
            status, body = self._transport(url, headers, self.timeout)
        try:
            payload = json.loads(body) if body else {}
        except ValueError:
            payload = {}
        if status == 401:
            raise ApiError(T("token 无效或已被吊销（%s）") % mask(self.token), "unauthorized", 401)
        if status == 403:
            raise ApiError(T("token 权限不足：需要 docs.read 与 docs.text"), "forbidden", 403)
        if status == 404:
            raise ApiError(T("稿件不存在或已进回收站"), "not_found", 404)
        if status >= 400 or not payload.get("ok", status < 300):
            error = (payload.get("error") or {}) if isinstance(payload, dict) else {}
            raise ApiError(str(error.get("message") or T("请求失败（HTTP %d）") % status),
                           str(error.get("code") or ""), status)
        return payload.get("data") or {}

    # ---- 接口 ----
    def docs(self, date: str, status: int = 1, page_size: int = 100) -> list:
        items, page = [], 1
        while True:
            data = self._request("/v1/docs", {
                "gjdata_from": date, "gjdata_to": date, "status": status,
                "page": page, "page_size": page_size})
            batch = data.get("items") or []
            items.extend(batch)
            meta = data.get("meta") or {}
            pages = int(meta.get("pages") or 1)
            if page >= pages or not batch:
                break
            page += 1
        return items

    def content(self, doc_id: int) -> dict:
        return self._request("/v1/docs/%s/content" % doc_id, {"format": "paragraphs"})

    def meta(self, doc_id: int) -> dict:
        return self._request("/v1/docs/%s" % doc_id)


def pieces(paragraphs, title: str = "", contents=None) -> list:
    """段落 → 规范化片段：跳过署名/纯标签行/重复标题，剥掉段首标签。

    内容类型由 `manuscript.content_types()` 规则决定（导语/正文/同期声/现场声…），
    @p contents 给出要的 id 集合，None = 全部。
    """
    out = []
    wanted = None if contents is None else set(contents)
    wanted_title = (title or "").strip()
    if wanted_title.startswith("【") and "】" in wanted_title:
        wanted_title = wanted_title[wanted_title.index("】") + 1:].strip()
    seen = 0
    for paragraph in paragraphs or []:
        role = str(paragraph.get("role") or "")
        if role == "signature":
            continue
        text = str(paragraph.get("text") or "").strip()
        marker = str(paragraph.get("marker") or "")
        if marker and text.startswith(marker):
            text = text[len(marker):].strip()
        elif text.startswith("【") and "】" in text:
            text = text[text.index("】") + 1:].strip()
        if not text or (text.startswith("【") and text.endswith("】")):
            continue
        if wanted_title and seen < 3 and text == wanted_title:
            continue
        seen += 1
        spec = manuscript.content_type(role, str(paragraph.get("kind") or ""))
        if wanted is not None and spec.get("id") not in wanted:
            continue
        out.append({"content": str(spec.get("id") or "vo"),
                    "kind": str(spec.get("cue") or "vo"),
                    "text": text, "index": paragraph.get("index")})
    return out


def to_cues(paragraphs, max_chars: int | None = None, title: str = "",
            contents=None) -> list:
    """段落 → 待打轴 cue：按内容类型断句与拆说话人。"""
    limit = int(max_chars or segmentation.MAX_CHARS)
    cues = []
    for piece in pieces(paragraphs, title, contents):
        if piece["kind"] == "vo":
            for part in segmentation.split_cue(piece["text"], limit):
                cues.append({"content": piece["content"], "kind": "vo",
                             "speaker": "", "text": part,
                             "index": piece["index"]})
            continue
        for speaker, body in manuscript.speaker_segments(piece["text"]):
            for part in segmentation.split_cue(body, limit):
                cues.append({"content": piece["content"], "kind": piece["kind"],
                             "speaker": speaker, "text": part,
                             "index": piece["index"]})
    return cues


def paragraph_map(paragraphs) -> dict:
    """段落 → {index: 原文}，用于增量比对。"""
    return {str(piece.get("index")): str(piece.get("text") or "")
            for piece in paragraphs or [] if piece.get("index") is not None}


def diff_paragraphs(old: dict, new: dict) -> tuple:
    """返回 (新增, 改动, 删除) 的 index 列表（都是字符串）。"""
    old = old or {}
    new = new or {}
    added = [key for key in new if key not in old]
    removed = [key for key in old if key not in new]
    changed = [key for key in new if key in old and new[key] != old[key]]
    return added, changed, removed


def same_version(current: dict, meta: dict) -> bool:
    """同一篇且 etag/ver 未变（`current` 是 doc.api）。"""
    if not current or not meta:
        return False
    if int(current.get("id") or 0) != int(meta.get("id") or 0):
        return False
    if current.get("etag") and meta.get("etag"):
        return str(current["etag"]) == str(meta["etag"])
    return int(current.get("ver") or -1) == int(meta.get("ver") or -2)


@dataclass
class DocSummary:
    id: int
    title: str
    reporter: str
    updated_at: str
    version: int
    etag: str = ""

    @classmethod
    def from_item(cls, item: dict) -> "DocSummary":
        reporter = item.get("reporter") or {}
        return cls(id=int(item.get("id") or 0), title=str(item.get("title") or ""),
                   reporter=str(reporter.get("name") or ""),
                   updated_at=str(item.get("updated_at") or ""),
                   version=int(item.get("ver") or 0), etag=str(item.get("etag") or ""))
