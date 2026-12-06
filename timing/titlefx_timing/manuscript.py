# SPDX-License-Identifier: GPL-3.0-or-later
"""记者稿件的解析：把标签与「姓名/职务：」拆成待打轴的 cue。

稿件常见的两种写法：

* 标签在前、正文在后；
* 标签与内容都写在括号里，内容可能带「姓名或职务：」，一段里还可能换人。

判定规则（标签归类、职务词、非人名词、说话人长度）在 `data/languages/<语言>.json` 的
`manuscript` 段；代码只留“怎么切”的算法，换语言只改配置。
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from . import rules, segmentation
from .i18n import T

_DEFAULTS = {
    "tags": {"sync": [], "live": []},
    "titles": [],
    "not_speakers": [],
    "speaker": {"max_len": 15, "plain_min": 2, "plain_max": 4},
    # 内容类型：role 优先、kind 次之；cue 决定上屏归类（vo/sync/live）
    "content_types": [],
}

DEFAULT_CONTENT_TYPES = (
    {"id": "lead", "label": "导语", "cue": "vo", "roles": ["lead"]},
    {"id": "vo", "label": "正文", "cue": "vo", "roles": ["body", ""],
     "kinds": ["normal"]},
    {"id": "sync", "label": "同期声", "cue": "sync", "kinds": ["sync"]},
    {"id": "live", "label": "现场声", "cue": "live", "kinds": ["scene"]},
)
CONTENT_TYPES = tuple(DEFAULT_CONTENT_TYPES)

# 模块级：由 apply_profile() 按语言重绑。
SYNC_WORDS = ()
LIVE_WORDS = ()
TITLE_WORDS = ()
_NOT_SPEAKER = ()
_MAX_LEN = 15
_PLAIN_MIN = 2
_PLAIN_MAX = 4


def apply_profile(profile: dict) -> dict:
    """按语言配置重绑标签/职务词/说话人长度（缺的键用内置默认）。"""
    global SYNC_WORDS, LIVE_WORDS, TITLE_WORDS, _NOT_SPEAKER
    global _MAX_LEN, _PLAIN_MIN, _PLAIN_MAX, _TAG, _COLONS, CONTENT_TYPES
    data = rules.merge(_DEFAULTS, (profile or {}).get("manuscript") or {})
    tags = data.get("tags") or {}
    speaker = data.get("speaker") or {}
    SYNC_WORDS = tuple(tags.get("sync") or ())
    LIVE_WORDS = tuple(tags.get("live") or ())
    TITLE_WORDS = tuple(data.get("titles") or ())
    _NOT_SPEAKER = tuple(data.get("not_speakers") or ())
    _MAX_LEN = int(speaker.get("max_len", 15))
    _PLAIN_MIN = int(speaker.get("plain_min", 2))
    _PLAIN_MAX = int(speaker.get("plain_max", 4))
    opening = re.escape(str(data.get("tag_open") or "【"))
    closing = re.escape(str(data.get("tag_close") or "】"))
    _TAG = re.compile("%s([^%s]{0,4096})%s" % (opening, closing, closing))
    _COLONS = str(data.get("colons") or "：:")
    custom = data.get("content_types") or []
    CONTENT_TYPES = tuple(custom) if custom else tuple(DEFAULT_CONTENT_TYPES)
    return data


def content_types() -> list:
    """当前语言的内容类型（导语/正文/同期声/现场声，可扩展）。"""
    return [dict(item) for item in CONTENT_TYPES]


def content_type(role: str, kind: str) -> dict:
    """按 role 优先、kind 次之判断内容类型；都不匹配时按“正文”。

    以前回退到第一个类型（导语），一条没标 role/kind 的普通段落会被当成导语，
    上屏后 cue.kind 也跟着错；正文是更安全的默认。
    """
    role = str(role or "")
    kind = str(kind or "")
    for item in CONTENT_TYPES:
        if role and role in (item.get("roles") or []):
            return item
    for item in CONTENT_TYPES:
        if kind and kind in (item.get("kinds") or []):
            return item
    for item in CONTENT_TYPES:
        if item.get("id") == "vo":
            return item
    return CONTENT_TYPES[0] if CONTENT_TYPES else {"id": "vo", "label": "正文", "cue": "vo"}


def set_language(language: str) -> dict:
    profile = rules.load_language(language)
    apply_profile(profile)
    return profile


apply_profile(rules.load_language("zh-Hans"))
_TAG = re.compile(r"【([^】]{0,4096})】")   # apply_profile 也会重绑
_SPEAKER = re.compile(r"^([^：:\n。！？!?]{1,24})[：:]\s*(.*)$", re.S)
_COLONS = "：:"


@dataclass
class Piece:
    kind: str = "vo"        # vo（正文）| sync（同期声）
    speaker: str = ""
    text: str = ""


def kind_of_tag(tag: str) -> str:
    """方括号里的标签 → 类型：现场声（live）/ 同期声（sync）/ 正文（vo）。"""
    if any(word in tag for word in LIVE_WORDS):
        return "live"
    if any(word in tag for word in SYNC_WORDS):
        return "sync"
    return "vo"


def _split_tag(inner: str) -> tuple[str, str]:
    """'同期声 张三：…' → ('同期声', '张三：…')；'正文' → ('正文', '')。"""
    inner = inner.strip()
    head, separator, tail = inner.partition(" ")
    if separator:
        return head.strip(), tail.strip()
    for cut in ("：", ":"):
        if cut in inner:
            head, _, tail = inner.partition(cut)
            return head.strip(), tail.strip()
    return inner, ""


def _speaker_of(text: str) -> tuple[str, str]:
    match = _SPEAKER.match(text.strip())
    if not match:
        return "", text.strip()
    return match.group(1).strip(), match.group(2).strip()


def _looks_like_speaker(candidate: str, at_start: bool = True) -> bool:
    """冒号前的这一段像不像“姓名/职务”？

    含职务词的一律算；纯 2–4 个汉字只在**句首/段首**算（句中容易误伤）。
    """
    candidate = candidate.strip()
    if not candidate or len(candidate) > _MAX_LEN:
        return False
    if any(char in candidate for char in "，、；。！？…"):
        return False
    if candidate in _NOT_SPEAKER:
        return False
    if any(word in candidate for word in TITLE_WORDS):
        return True
    if not at_start:
        return False
    compact = candidate.replace(" ", "")
    return (_PLAIN_MIN <= len(compact) <= _PLAIN_MAX
            and all("\u4e00" <= char <= "\u9fff" for char in compact))


def _name_tokens(speaker: str) -> list:
    """从「职务 + 空格 + 姓名」里取出可重用的姓名片段（2–4 个汉字）。"""
    tokens = []
    for part in speaker.replace("\u3000", " ").split():
        part = part.strip()
        if 2 <= len(part) <= 4 and all("\u4e00" <= char <= "\u9fff" for char in part):
            tokens.append(part)
    return tokens


def speaker_segments(text: str, known=()) -> list:
    """把一段话拆成 [(说话人, 内容)]：现场声里常有「甲：…。乙：…」多人对白。

    @p known 是已知的 (姓名片段, 规范说话人)：现场声里介绍过的人，
    后面同期声再出现（哪怕“村名 + 姓名”或姓名/职务顺序反过来）也能认出来，不会留在对白里。
    """
    text = (text or "").strip()
    if not text:
        return []
    marks = []
    for index, char in enumerate(text):
        if char not in _COLONS:
            continue
        start = max((text.rfind(end, 0, index) for end in segmentation.SENTENCE_END),
                    default=-1) + 1
        candidate = text[start:index]
        trim = max((candidate.rfind(char) for char in "，、；"), default=-1)
        if trim >= 0:
            start = start + trim + 1
            candidate = text[start:index]
        at_start = start == 0 or text[start - 1] in segmentation.SENTENCE_END
        speaker = ""
        compact = candidate.replace(" ", "").strip()
        for token, canonical in known:
            if token and token in compact:
                speaker = canonical      # 认得出来就归到同一个说话人
                break
        if not speaker and _looks_like_speaker(candidate, at_start):
            speaker = candidate.strip()
        if speaker:
            marks.append((start, index, speaker))
    if not marks:
        return [("", text)]
    segments = []
    lead = text[:marks[0][0]].strip()
    if lead:
        segments.append(("", lead))
    for position, (start, colon, speaker) in enumerate(marks):
        end = marks[position + 1][0] if position + 1 < len(marks) else len(text)
        body = text[colon + 1:end].strip()
        if body:
            segments.append((speaker, body))
    return segments


def _sentences(text: str) -> list:
    return segmentation.split_sentences(text)


def parse(text: str, max_chars: int = segmentation.MAX_CHARS) -> list:
    """稿件 → [Piece]。没有【】标签时整段当正文；长句按 max_chars 补切。"""
    body = (text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not body:
        return []
    matches = list(_TAG.finditer(body))
    raw: list = []
    if not matches:
        raw.append(Piece("vo", "", body))
    else:
        lead = body[:matches[0].start()].strip()
        if lead:
            raw.append(Piece("vo", "", lead))
        for index, match in enumerate(matches):
            tag, inline = _split_tag(match.group(1))
            kind = kind_of_tag(tag)
            end = matches[index + 1].start() if index + 1 < len(matches) else len(body)
            after = body[match.end():end].strip()
            pieces = " ".join(part for part in (inline, after) if part)
            if pieces:
                raw.append(Piece(kind, "", pieces))

    # 第一遍：只用严格规则，收集“现场声里介绍过的人”（后文复现时能认出来）
    known: list = []
    seen = set()
    for piece in raw:
        if piece.kind == "vo":
            continue
        for speaker, _content in speaker_segments(piece.text, ()):
            if speaker and speaker not in seen:
                seen.add(speaker)
                for token in _name_tokens(speaker):
                    known.append((token, speaker))

    out: list = []
    for piece in raw:
        segments = (speaker_segments(piece.text, known) if piece.kind in ("sync", "live")
                    else [("", piece.text)])
        for speaker, content in segments:
            for sentence in _sentences(content):
                for cue in segmentation.split_cue(sentence, max_chars):
                    out.append(Piece(piece.kind, speaker, cue))
    return out


def summary(pieces: list) -> str:
    vo = sum(1 for piece in pieces if piece.kind == "vo")
    sync = sum(1 for piece in pieces if piece.kind == "sync")
    live = sum(1 for piece in pieces if piece.kind == "live")
    parts = [T("正文 %d 句") % vo, T("同期声 %d 句") % sync]
    if live:
        parts.append(T("现场声 %d 句") % live)
    speakers = sorted({piece.speaker for piece in pieces if piece.speaker})
    text = " / ".join(parts)
    if speakers:
        text += T("（说话人：%s）") % T("、").join(speakers[:3])
    return text
