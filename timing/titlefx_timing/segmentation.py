# SPDX-License-Identifier: GPL-3.0-or-later
"""把一句长话切成能上屏的字幕句（不是语法断句，是"每句 ≤N 字"的切分）。

口播稿常常一逗到底（整段没有一个句号），所以不能只按 `。！？` 切。

切法是**在整句上做一次动态规划**，而不是从左往右贪心：

* 每片不超过 `max_chars`，除整句外每片不短于 `min_tail`（避免尾字+标点独立成句）；
* 断点优先度：分句符后 > 连词前 > 词首 > 硬切（权重在下方常量）；
* 再加长度均衡项（离平均长度越远罚分越多），避免"长句 + 残句"的组合；
* 装了 jieba 就用它的词首做候选（不拆词），没装就退化为禁则 + 均衡，仍可用。

**词表与阈值不在代码里**：句末符、禁则、连词、标点集、字数上限都读
`data/languages/<语言>.json`（可被 `~/.local/share/titlefx/languages/` 同名文件覆盖）。
`mode: chars` 按字断（中文），`mode: words` 按词断（西文）。断点权重属于算法参数，留在代码里。

另外提供 `strip_punctuation`：播出字幕不显示标点，但**文档里保留**（打轴时看结构有用）。
"""

from __future__ import annotations

from .i18n import T

import math
import re

from . import rules

_DEFAULTS = {
    "cue": {"max_chars": 18, "min_tail": 6, "slack": 2},
    "sentence_end": "。！？!?",
    "clause_end": "，、；：,;:",
    "opening": "（【「『“‘《〈",
    "closing": "）】」』”’》〉",
    "connectives": [],
    "punctuation": "",
    "half_punctuation": "",
    "no_line_start": "",
}

# 模块级常量：由 apply_profile() 按语言重绑（单文档应用，不并发）。
MAX_CHARS = 18
MIN_TAIL = 6
SLACK = 2
SENTENCE_END = "。！？!?"
CLAUSE_END = "，、；：,;:"
OPENING = "（【「『“‘《〈"
CLOSING = "）】」』”’》〉"
FORBIDDEN_START = CLOSING + CLAUSE_END + SENTENCE_END
NO_LINE_START = ""
CONNECTIVES = ()
PUNCTUATION = set()
HALF_PUNCTUATION = set()
MODE = "chars"
_FORBIDDEN = 1000.0
# 断点质量：分句符（0）远优于连词（5）与词首（12）与硬切（25）；
# “的/地/得”类开头的断点比硬切更差，但优于不可断。
_CONNECTIVE = 5.0
_NO_START = 40.0
_WORD = 12.0
_HARD = 25.0
_BALANCE = 0.25


def apply_profile(profile: dict) -> dict:
    """按一份语言配置重绑断句参数（缺的键用内置默认）。"""
    global MAX_CHARS, MIN_TAIL, SLACK, SENTENCE_END, CLAUSE_END, OPENING, CLOSING
    global FORBIDDEN_START, NO_LINE_START, CONNECTIVES, PUNCTUATION, HALF_PUNCTUATION, MODE
    seg = dict(rules.merge(_DEFAULTS, (profile or {}).get("segmentation") or {}))
    cue = seg.get("cue") or {}
    MAX_CHARS = int(cue.get("max_chars", 18))
    MIN_TAIL = int(cue.get("min_tail", 6))
    SLACK = int(cue.get("slack", 2))
    SENTENCE_END = str(seg.get("sentence_end") or _DEFAULTS["sentence_end"])
    CLAUSE_END = str(seg.get("clause_end") or _DEFAULTS["clause_end"])
    OPENING = str(seg.get("opening") or _DEFAULTS["opening"])
    CLOSING = str(seg.get("closing") or _DEFAULTS["closing"])
    FORBIDDEN_START = CLOSING + CLAUSE_END + SENTENCE_END
    NO_LINE_START = str(seg.get("no_line_start") or "")
    CONNECTIVES = tuple(seg.get("connectives") or ())
    PUNCTUATION = set(str(seg.get("punctuation") or ""))
    HALF_PUNCTUATION = set(str(seg.get("half_punctuation") or ""))
    MODE = str((profile or {}).get("mode") or "chars")
    return seg


def set_language(language: str) -> dict:
    profile = rules.load_language(language)
    apply_profile(profile)
    return profile


apply_profile(rules.load_language("zh-Hans"))

_jieba = None
_jieba_tried = False
_prewarmed = False


def _tokenizer():
    """可选依赖：装了 jieba 就用它的词边界，没装也不影响可用性。"""
    global _jieba, _jieba_tried
    if not _jieba_tried:
        _jieba_tried = True
        try:
            import jieba

            jieba.setLogLevel(20)
            _jieba = jieba
        except Exception:      # pragma: no cover - 没有依赖时走退化路径
            _jieba = None
    return _jieba


def has_tokenizer() -> bool:
    return _tokenizer() is not None


def prewarm() -> bool:
    """把 jieba 的字典先加载好（首次 lcut 要 0.3–0.8 s，不要在粘贴时卡一下）。"""
    global _prewarmed
    if _prewarmed:
        return has_tokenizer()
    tokenizer = _tokenizer()
    if tokenizer is None:
        _prewarmed = True
        return False
    try:
        list(tokenizer.lcut("预热"))
    except Exception:          # pragma: no cover
        pass
    _prewarmed = True
    return True


def split_sentences(text: str) -> list:
    """按句末标点切（省略号不切：中文里常是句中停顿）。"""
    out = []
    for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        line = line.strip()
        if not line:
            continue
        start = 0
        for index, char in enumerate(line):
            if char in SENTENCE_END:
                piece = line[start:index + 1].strip()
                if piece:
                    out.append(piece)
                start = index + 1
        tail = line[start:].strip()
        if tail:
            out.append(tail)
    return out


def _word_starts(text: str) -> set:
    tokenizer = _tokenizer()
    if tokenizer is None:
        return set()
    starts = set()
    position = 0
    try:
        for word in tokenizer.lcut(text):
            if word:
                starts.add(position)
                position += len(word)
    except Exception:          # pragma: no cover
        return set()
    return starts


def _break_penalty(text: str, index: int, words: set) -> float:
    """在 index 处断开的代价；不可断返回 _FORBIDDEN（> 100）。"""
    if index <= 0 or index >= len(text):
        return 0.0
    previous, following = text[index - 1], text[index]
    if following in FORBIDDEN_START or previous in OPENING:
        return _FORBIDDEN
    if previous.isascii() and previous.isalnum() and following.isascii() and following.isalnum():
        return _FORBIDDEN          # 别把 2024 或 iPhone 劈开
    if previous in CLAUSE_END:
        return 0.0
    if following in NO_LINE_START:
        return _NO_START           # 别让“的/地/得/和/但…”落到句首
    if any(text.startswith(word, index) for word in CONNECTIVES):
        return _CONNECTIVE
    if index in words:
        return _WORD
    return _HARD


def _choose_cuts(text: str, max_chars: int, min_tail: int, words: set) -> list:
    """动态规划：总代价最小的断点组合（每片 ≤max，除整句外 ≥min_tail）。"""
    length = len(text)
    target = length / max(1.0, math.ceil(length / max_chars))
    best = [_FORBIDDEN * 10] * (length + 1)
    back = [-1] * (length + 1)
    best[0] = 0.0
    for end in range(1, length + 1):
        for size in range(1, min(max_chars, end) + 1):
            start = end - size
            if best[start] >= _FORBIDDEN:
                continue
            if start > 0 and size < min_tail:
                continue
            penalty = _break_penalty(text, start, words)
            if penalty >= _FORBIDDEN:
                continue
            total = best[start] + penalty + _BALANCE * abs(size - target)
            if total < best[end]:
                best[end] = total
                back[end] = start
    if back[length] < 0:
        return _even_cuts(length, max_chars)
    cuts = []
    end = length
    while end > 0:
        start = back[end]
        if start <= 0:
            break
        cuts.append(start)
        end = start
    return sorted(reversed(cuts))


def _even_cuts(length: int, max_chars: int) -> list:
    count = max(1, math.ceil(length / max_chars))
    step = length / count
    return [int(round(step * index)) for index in range(1, count)]


def _split_words(text: str, limit: int, min_tail: int) -> list:
    """words 模式：按空白分词组，每组不超过 limit 个词，尽量不丢尾词。"""
    words = text.split()
    if len(words) <= limit or limit <= 0:
        return [" ".join(words)] if words else []
    pieces, start = [], 0
    while start < len(words):
        remaining = len(words) - start
        take = min(limit, remaining)
        if 0 < remaining - take < max(1, min_tail) and take > 1:
            take = max(1, remaining - max(1, min_tail))
        pieces.append(" ".join(words[start:start + take]))
        start += take
    return pieces


def split_cue(sentence: str, max_chars: int = MAX_CHARS, min_tail: int = MIN_TAIL) -> list:
    """一句（可含逗号）→ 若干片上屏句。拼回去等于原文。"""
    text = (sentence or "").strip()
    if not text:
        return []
    if MODE == "words":
        return _split_words(text, max_chars, min_tail)
    if max_chars <= 0 or len(text) <= max_chars:
        return [text]
    cuts = _choose_cuts(text, max_chars, min_tail, _word_starts(text))
    bounds = [0] + cuts + [len(text)]
    return [text[start:end].strip()
            for start, end in zip(bounds, bounds[1:]) if text[start:end].strip()]


def split_text(text: str, max_chars: int = MAX_CHARS) -> list:
    """整段文本 → 上屏句列表（先按句号切，再按长度切）。"""
    pieces = []
    for sentence in split_sentences(text):
        pieces.extend(split_cue(sentence, max_chars))
    return pieces


def split_cue_times(text: str, start: int, end: int,
                    max_chars: int = MAX_CHARS) -> list:
    """重新断句 + 按字数比例分配时间：[(文本, 入帧, 出帧), …]。

    没时间（end ≤ start）就全留空（0,0）；帧数不够分就原样返回，不硬拆。
    """
    pieces = split_cue(text, max_chars)
    if len(pieces) <= 1:
        return [(pieces[0] if pieces else text, start, end)]
    if end <= start:
        return [(piece, 0, 0) for piece in pieces]
    total = end - start
    if total < len(pieces):
        return [(text, start, end)]
    weights = [max(1, len(piece)) for piece in pieces]
    summary = float(sum(weights))
    cuts = [start]
    accumulated = 0
    for weight in weights[:-1]:
        accumulated += weight
        cuts.append(start + int(round(total * accumulated / summary)))
    cuts.append(end)
    for index in range(1, len(cuts)):        # 保证严格递增、每段 ≥ 1 帧
        if cuts[index] <= cuts[index - 1]:
            cuts[index] = cuts[index - 1] + 1
    if cuts[-1] > end:
        return [(text, start, end)]
    return [(piece, cuts[index], cuts[index + 1]) for index, piece in enumerate(pieces)]


def _join(left: str, right: str) -> str:
    """并句时只把句末的句号降成逗号，其余原样。"""
    left, right = left.strip(), right.strip()
    if not left:
        return right
    if not right:
        return left
    if left[-1] in SENTENCE_END:
        left = left[:-1] + "，"
    return left + right


def tidy(items, max_chars: int = MAX_CHARS, min_chars: int = MIN_TAIL,
         slack: int = SLACK):
    """整理孤立短句：{(text, start, end)} → (新条目, 每条目的来源下标)。

    * 短于 min_chars 的句子：能与邻居合就合（不超过 max_chars + slack）；
    * 合不下就“并起来再均分”（拆句），保证两段都不短于 min_chars；
    * 无解时跳过，不硬改。时间总长不变。
    """
    work = [(text, start, end, [index]) for index, (text, start, end) in enumerate(items)]
    blocked = set()
    index = 0
    guard = 0
    while index < len(work) and guard < len(items) * 8 + 10:
        guard += 1
        text, _start, _end, members = work[index]
        if len(text) >= min_chars or tuple(members) in blocked:
            index += 1
            continue
        left = index - 1 if index > 0 else index
        if left + 1 >= len(work):
            break
        first, second = work[left], work[left + 1]
        merged_text = _join(first[0], second[0])
        merged = (merged_text, first[1], second[2], first[3] + second[3])
        if len(merged_text) <= max_chars + slack:
            work[left:left + 2] = [merged]
            index = left
            continue
        pieces = split_cue_times(merged_text, merged[1], merged[2], max_chars)
        if len(pieces) >= 2 and all(len(piece[0]) >= min_chars for piece in pieces):
            work[left:left + 2] = [(piece[0], piece[1], piece[2], merged[3])
                                   for piece in pieces]
            index = left
            continue
        blocked.add(tuple(members))
        index += 1
    return ([(text, start, end) for text, start, end, _m in work],
            [members for _t, _s, _e, members in work])


def strip_punctuation(text: str) -> str:
    """播出字幕不显示标点：去掉中英文标点，但保留小数/区间里的 . 与 -，以及换行。"""
    if not text:
        return text
    out = []
    for index, char in enumerate(text):
        if char in "\r\n":
            out.append(char)
            continue
        if char == "\u3000":
            out.append(" ")
            continue
        if char in PUNCTUATION:
            continue
        if char in HALF_PUNCTUATION:
            previous = text[index - 1] if index else ""
            following = text[index + 1] if index + 1 < len(text) else ""
            if char == "." and previous.isdigit() and following.isdigit():
                out.append(char)
                continue
            if char == "-" and previous.isalnum() and following.isalnum():
                out.append(char)
                continue
            continue
        out.append(char)
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in "".join(out).split("\n")]
    return "\n".join(line for line in lines if line)
