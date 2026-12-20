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

from . import manuscript, paths, segmentation

DEFAULT_BASE = "http://192.168.1.89/api"
ENV_TOKEN = "TITLEFX_API_TOKEN"
ENV_BASE = "TITLEFX_API_BASE"
USER_CONFIG = os.path.join(paths.config_dir(), "api.json")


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
        raise ApiError(T("无法连接稿件系统：%s") % error.reason, "network")


class Client:
    def __init__(self, base: str = "", token: str = "", timeout: float = 8.0,
                 transport=None):
        config = load_config()
        self.base = (base or config["base"]).rstrip("/")
        self.token = token or config["token"]
        self.timeout = timeout
        self._transport = transport or _default_transport

    # ---- 传输 ----
    def _request_envelope(self, path: str, params: dict | None = None,
                          retry: bool = True) -> dict:
        """按 v1.5 信封 `{ok, data, meta?}` 发请求；`meta` 在顶层（不在 data 里）。"""
        if not self.token:
            raise ApiError(T("未配置 token：请设置 TITLEFX_API_TOKEN，或在仓库根目录 .env 中写入 token"),
                           "no_token")
        url = self.base + path
        query = {key: value for key, value in (params or {}).items()
                 if value not in (None, "")}
        if query:
            url += "?" + urllib.parse.urlencode(query)
        headers = {"Authorization": "Bearer %s" % self.token, "Accept": "application/json"}
        status, body = self._transport(url, headers, self.timeout)
        if status >= 500 and retry:
            status, body = self._transport(url, headers, self.timeout)
        try:
            payload = json.loads(body) if body else {}
        except ValueError:
            payload = {}
        if not isinstance(payload, dict):
            payload = {}
        error = payload.get("error") if isinstance(payload.get("error"), dict) else {}
        detail = str(error.get("message") or "")
        if status == 401:
            raise ApiError(T("token 无效或已被吊销（%s）") % mask(self.token), "unauthorized", 401)
        if status == 403:
            hint = detail or T("需要 docs.read / docs.text（串联单需要 rundowns.read，"
                               "回收站需要 docs.deleted.read）")
            raise ApiError(T("token 权限不足：%s") % hint, "forbidden", 403)
        if status == 404:
            fallback = (T("串联单不存在或超出令牌可见范围")
                        if path.startswith("/v1/rundowns")
                        else T("稿件不存在、已进回收站或超出令牌可见范围"))
            raise ApiError(T("%s：%s") % (fallback, detail) if detail else fallback,
                           "not_found", 404)
        if status >= 400 or not payload.get("ok", status < 300):
            raise ApiError(detail or T("请求失败（HTTP %d）") % status,
                           str(error.get("code") or ""), status)
        return payload

    def _request(self, path: str, params: dict | None = None, retry: bool = True) -> dict:
        payload = self._request_envelope(path, params, retry)
        data = payload.get("data")
        return data if isinstance(data, dict) else {}

    def _paged(self, path: str, params: dict | None = None,
               page_size: int = 100) -> tuple:
        """按清单信封的顶层 `meta.pages` 翻页；兼容把 meta 放在 data 里的旧宿主。"""
        items, page, meta = [], 1, {}
        query = dict(params or {})
        query["page_size"] = int(page_size or 100)
        while page <= 1000:
            query["page"] = page
            payload = self._request_envelope(path, query)
            data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
            batch = data.get("items") or []
            items.extend(batch)
            raw_meta = payload.get("meta") or data.get("meta") or {}
            meta = raw_meta if isinstance(raw_meta, dict) else {}
            pages = int(meta.get("pages") or 0)
            if not batch:
                break
            if pages:
                if page >= pages:
                    break
            elif len(batch) < query["page_size"]:
                break
            page += 1
        return items, meta

    # ---- 接口（稿件系统 v1.5）----
    def docs_page(self, date: str = "", status=1, page_size: int = 100,
                  date_to: str = "", platform: str = "", reporter: int | None = None,
                  tag: int | None = None, updated_since: str = "",
                  include_deleted: bool = False) -> tuple:
        """稿件列表：返回 `(items, meta)`。`status=""` 表示不筛状态（全部）。"""
        params = {"gjdata_from": date, "gjdata_to": date_to or date,
                  "status": status, "platform": platform, "reporter": reporter,
                  "tag": tag, "updated_since": updated_since,
                  "include_deleted": "1" if include_deleted else ""}
        return self._paged("/v1/docs", params, page_size)

    def docs(self, date: str = "", status=1, page_size: int = 100, **filters) -> list:
        return self.docs_page(date, status=status, page_size=page_size, **filters)[0]

    def content(self, doc_id: int, include_deleted: bool = False) -> dict:
        return self._request("/v1/docs/%s/content" % int(doc_id), {
            "format": "paragraphs", "include_deleted": "1" if include_deleted else ""})

    def meta(self, doc_id: int, include_deleted: bool = False) -> dict:
        return self._request("/v1/docs/%s" % int(doc_id), {
            "include_deleted": "1" if include_deleted else ""})

    # ---- 串联单与字典（v1.5 新增；串联单需 scope rundowns.read）----
    def rundowns(self, date: str = "", date_to: str = "", col: str = "",
                 status=None, kw: str = "", page_size: int = 100) -> list:
        """串联单列表：`GET /v1/rundowns`，可按日期、栏目、状态、关键词过滤。"""
        return self._paged("/v1/rundowns", {
            "rdate_from": date, "rdate_to": date_to or date,
            "col": col, "status": status, "kw": kw}, page_size)[0]

    def rundown(self, rundown_id: int) -> dict:
        """串联单详情与条目（条目带 `doc_id`）。"""
        return self._request("/v1/rundowns/%s" % int(rundown_id))

    def rundown_cols(self) -> list:
        """栏目字典：`[{id, name, sortno}]`。"""
        return self._request("/v1/rundown-cols").get("items") or []

    def tags(self, kind: int | None = None) -> list:
        """标签字典：kind 1 平台 / 2 类型 / 3 专栏；返回 `[{id, name, kind}]`。"""
        return self._request("/v1/tags", {"kind": kind}).get("items") or []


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
    status: int = 0
    gjdata: str = ""
    platform: str = ""
    platform_code: str = ""
    doctype: str = ""
    tags: tuple = ()
    review_stage: str = ""
    review_outdated: bool = False

    @classmethod
    def from_item(cls, item: dict) -> "DocSummary":
        item = item or {}
        reporter = item.get("reporter") or {}
        platform = item.get("platform") or {}
        if not isinstance(platform, dict):
            platform = {"name": str(platform or "")}
        tags = tuple(str(tag.get("name") or "") for tag in (item.get("tags") or [])
                     if isinstance(tag, dict) and tag.get("name"))
        return cls(id=int(item.get("id") or 0), title=str(item.get("title") or ""),
                   reporter=str(reporter.get("name") or ""),
                   updated_at=str(item.get("updated_at") or ""),
                   version=int(item.get("ver") or 0), etag=str(item.get("etag") or ""),
                   status=int(item.get("status") or 0),
                   gjdata=str(item.get("gjdata") or ""),
                   platform=str(platform.get("name") or platform.get("code") or ""),
                   platform_code=str(platform.get("code") or ""),
                   doctype=str(platform.get("doctype_label") or ""),
                   tags=tags,
                   review_stage=str(item.get("review_stage") or ""),
                   review_outdated=bool(item.get("review_outdated")))


def platform_label(item: dict) -> str:
    """列表/正文里的平台显示名（v1.5 起有 `platform` 对象；旧响应为空）。"""
    platform = (item or {}).get("platform") or {}
    if isinstance(platform, dict):
        return str(platform.get("name") or platform.get("code") or "")
    return str(platform or "")


def tag_label(item: dict, sep: str = "、") -> str:
    """列表/正文里的标签名串。"""
    return sep.join(str(tag.get("name") or "") for tag in ((item or {}).get("tags") or [])
                    if isinstance(tag, dict) and tag.get("name"))


def review_note(item: dict) -> str:
    """审核提示：通过后改稿待复审优先，其次审核阶段名。"""
    item = item or {}
    if item.get("review_outdated"):
        return T("通过后改稿，待复审")
    return str(item.get("review_stage") or "")
