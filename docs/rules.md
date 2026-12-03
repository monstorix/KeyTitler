# 规则模块：按语言一份配置（2026-12-03）

> 目标：断句、标点、行首禁则、稿件标签（同期声/现场声）、职务词、说话人判定
> 全部由**数据**决定；代码只留算法。换语言 = 换 `doc.language`，不改代码。

## 1. 存放位置

```
timing/data/languages/zh-Hans.json     内置：中文（按字断）
timing/data/languages/en.json          内置：英文示例（按词断）
~/.local/share/titlefx/data/languages/…     用户覆盖（递归合并，优先于内置）
```

一层目录一种语言；用户目录里的同名文件只写要改的键即可。

## 2. 结构

```json
{
  "version": 2,
  "id": "zh-Hans",
  "name": "简体中文",
  "mode": "chars",                    // chars（按字）| words（按词）
  "segmentation": {
    "cue": { "max_chars": 18, "min_tail": 6, "slack": 2 },
    "sentence_end": "。！？!?",
    "clause_end": "，、；：,;:",
    "opening": "（【「『“‘《〈",
    "closing": "）】」』”’》〉",
    "connectives": ["但是", "所以", "…"],
    "punctuation": "，。、；：！？…—～·「」『』“”‘’（）《》〈〉【】",
    "half_punctuation": ",.;:!?\"'()[]{}<>",
    "no_line_start": "的地得了着过吗呢吧啊呀嘛和与…"   // 不排句首的字/词
  },
  "manuscript": {
    "tags": { "sync": ["同期声", "采访"], "live": ["现场声", "环境声"] },
    "titles": ["县长", "经理", "…"],          // 职务/身份词
    "not_speakers": ["他说", "也就是说"],      // 看着像冒号前缀但不是人
    "speaker": { "max_len": 15, "plain_min": 2, "plain_max": 4 },
    "tag_open": "【", "tag_close": "】",       // 标签括号（可换成 [SYNC] 之类）
    "colons": "：:",
    "content_types": [                          // 内容类型（参与导入过滤）
      { "id": "lead", "label": "导语", "cue": "vo", "roles": ["lead"] },
      { "id": "vo",   "label": "正文", "cue": "vo", "roles": ["body", ""],
        "kinds": ["normal"] },
      { "id": "sync", "label": "同期声", "cue": "sync", "kinds": ["sync"] },
      { "id": "live", "label": "现场声", "cue": "live", "kinds": ["scene"] }
    ]
  }
}
```

- `content_types`：**role 优先、kind 次之**；`cue` 决定上屏归类（vo/sync/live），
  `label` 就是拉稿对话框里显示的那个勾选项。新增一种标签（如“评论”）只需在这里加一
条，
  对话框、预览计数、过滤与增量守卫全部自动跟随。

- `mode: chars`：按字切，`max_chars` 是每句字数；
- `mode: words`：按空格切词，`max_chars` 是每句词数（英语默认 6）；
- 行首禁则只在 `chars` 模式生效（`words` 模式按词，不按字）。

## 3. 代码怎么用

```python
doc.language = "en"            # 写进文档、随工程保存
docmod.apply_language("en")    # 应用到 segmentation / manuscript
```

- `segmentation.apply_profile(profile)` 重绑句末符、禁则、连词、标点集、字数上限与 `mode`；
- `manuscript.apply_profile(profile)` 重绑标签、职务词、非人名词、说话人长度、标签括号与冒号；
- `publish()` 开头也会 `apply_language(document.language)`，避免只改文档不生效。

界面入口：「字幕 → 语言（断句/判定规则）」，切换写进 `doc.language`，状态栏提示当前语言与模式。

## 4. 怎么定制

1. 拷 `zh-Hans.json` 到 `~/.local/share/titlefx/data/languages/my.json`；
2. 改名字、词表、阈值（或直接替换成另一种语言的规则）；
3. 重启后「字幕 → 语言」里出现「my」；
4. 只想加几个词：只写

```json
{ "manuscript": { "titles": ["网格员", "河长"] } }
```

——`titles` 是列表，会**整段替换**内置列表；不想丢内置词就写全。

## 5. 边界

- 断点权重（分句符 0 / 连词 5 / 词首 12 / 硬切 25 / 虚词首 40）仍是算法参数，留在代码里；
- 说话人识别仍假设「前缀 + 冒号」；冒号集合可配（`colons`），但不支持无冒号的对白改写；
- 英文的“句子切分”仍用 `.?!`，缩写（Mr.）目前会误切，需要时可在 profile 里加缩写表（未实现）。
