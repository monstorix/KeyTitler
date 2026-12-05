# 标题设计器的工作流（2026-12-05 统一入口）

> 本文原为“左栏 clips、右栏合成预览”的设计稿。实现时改成**两栏**：左栏属性、右栏画布，
> 输出剪辑用左栏顶部的下拉切换。2026-12-05 起，同一对话框统一为「标题设计器」：
> 字幕模板、图文卡模板、人名条模板都从这里编辑；人名条在文档模式下是页签，
> 模板模式下可单独编辑规则与元素。
> 下面是**现状**；没实现的设计项已明确标注，不再当作已完成。
>
> 代码：`timing/titlefx_timing/styledlg.py`、`template.py`、`publish.py`。

## 1. 现在的结构

```
┌───────────────────────────────┬──────────────────────────────┐
│ 输出剪辑 [字幕 ▾] [人名条 ▾]   │ 画布（16:9）                  │
│ 剪辑名/绑定/复制/轨道/底板轨   │ 只画当前剪辑；底板显示为示意   │
│ 组位置 / 动效 / 选中元素属性   │ 选中/拖动/缩放/双击改字        │
│ 特效表                        │                              │
│ 图层列表（钉在底部，可增删排序）│                              │
└───────────────────────────────┴──────────────────────────────┘
```

- 左栏**不是**输出剪辑列表（没有“新建/复制/删除剪辑”的 UI）；字幕与人名条由数据模型固定：
  `data/<style>.json` 里的 `clips[role=subtitle]` 与 `data/nameplate.json`。
- 输出剪辑下拉切换的是**元素组**（字幕 / 人名条），不是任意多的输出物；
  字幕剪辑可以有多个（`clips[]`），但下拉只列 role=subtitle 的第一个和 nameplate。
- 画布只画当前剪辑，**没有多剪辑同屏合成**，也没有“其它元素降到 60%”的淡化。
- 图层列表支持加元素、删元素、上移/下移（顺序 = 底→顶）。

## 2. 数据模型

```json
{
  "layout": { "x": 0.5, "y": 0.11 },
  "elements": [
    { "id": "sub",   "kind": "text",  "role": "subtitle", "to": "group", "size": 52 },
    { "id": "plate", "kind": "shape", "role": "plate",    "to": "sub",  "dy": -0.005 }
  ],
  "clips": [
    { "id": "subtitle", "name": "字幕", "role": "subtitle",
      "elements": ["sub", "plate"], "bind": "cue.text",
      "copies": "per_block", "track": "auto" }
  ]
}
```

| 字段 | 现状 | 说明 |
|---|---|---|
| `bind` | ✅ | `cue.text` / `cue.speaker` / `cue.speaker.name` / `cue.speaker.title` / `fixed:…`；元素级优先于剪辑级 |
| `copies` | ✅ | `per_block`（块）/ `per_cue`（逐条，字幕与非字幕剪辑都支持）/ `none`（固定文本整段）/ `merged`（人名条，规则驱动） |
| `track` | ✅ | `auto`（默认，`above` 等同）/ 显式 `V3`；显式轨缺失发布前拒绝 |
| `plate_track` | ✅ | `auto` / 显式轨；与文字同轨时拒绝发布底板 |
| `elements` | ✅ | 元素 id 数组，顺序=底→顶 |
| `when` | ❌ | 未实现；人名条按 `kind in (sync,live)` 且有 speaker 自动生成 |
| `lead`/`lag`/`merge_gap` | ❌ | 写在 `clips[]` 里**不会生效**；权威值在 `data/nameplate.json` 顶层 |

发布器不是“遍历 clips 泛化”：仍是 `publish_blocks`/`publish_clips` 处理字幕、
`publish_nameplates` 处理人名条、`publish_statics` 处理 `fixed:` 剪辑。
“加第三种输出只加一个 clip”目前**不成立**，需要改发布器。

## 3. 结构改动怎么落盘

- 只改值：稀疏覆盖 `{"elements":{"sub":{"size":60}}}`，换样式时仍跟随；
- 改结构（增删元素/剪辑、改顺序、改 `elements`、改绑定）：
  全量 `{"template": …}`，这份文档的模板即定稿，不再跟随样式文件；
- 判定：`ClipPage.structure()` 比元素 id/顺序与每个剪辑的 `(id, elements, bind, copies, track, plate_track)`；
  变了就写全量。
- 稀疏覆盖由 `template.sparse_diff(baseline, draft)` 生成：只写真正改了的键；
  基线是“打开对话框时的本文档样式”，不是插件里的原始样式文件。

## 4. 硬约束

| 约束 | 为什么 | UI 处理 |
|---|---|---|
| 每条剪辑最多一个可复制文本层 | 宿主副本只从第 0 层复制 | 加第二个文本层时提示；发布只复制第一个 text |
| 剪辑至少要一个文本层 | 没有文本无法绑定 | 删最后一个文本层被拦 |
| `bind` 与 `role` 配套 | 人名条绑 speaker、字幕绑 text | 下拉选，不自由输入 |
| 轨道冲突 | 同轨同时段会盖 | 发布前 `check_occupancy` |

## 5. 实施状态

| 期 | 状态 | 实际结果 |
|---|---|---|
| A：模板加 `clips` | ✅ | 发布器按剪辑取图层；输出与旧版逐条一致 |
| B：双栏编辑器 | ✅ 部分 | 左栏是属性不是 clips 列表；图层可增删排序；结构改动写全量 |
| C：合成预览 | ❌ | 只画当前剪辑；`bind`/`copies`/`track`/`plate_track` 可编辑并由发布器执行 |
| D：新建/复制/删除剪辑 | ✅ | 编辑器可新建固定文本/复制/删除非字幕剪辑；固定文本用 `copies: none` + `bind: fixed:…`，由发布器整段分派 |

**`copies` 是唯一真源**：顶部“模式”只是快捷方式，改模式会把字幕剪辑的 `copies` 写进
`style_override` 并把 `document.mode` 同步成对应值；发布器按 `copies` 分派。

## 6. 统一标题设计器（2026-12-05 W3）

| 项 | 现状 |
|---|---|
| 入口 | `StyleDialog` / `TitleDesigner`；模板库「编辑…」、`CardDialog`「编辑模板…」、`字幕 → 编辑当前模板…` |
| 用途 | `usage = subtitle / card / nameplate`；标题栏与顶部徽标显示“字幕模板 / 图文卡模板 / 字幕与人名条” |
| 图文卡 | 左栏新增「卡片元数据」（模式/每行字数/页间转场），`full_template()` 写回 `template["card"]`；剪辑表单不显示 `copies` |
| 资产 | `template.template_asset()`：有 `composition` 引用 = 合成引用，否则程序化模板；模板库可筛选、可看徽标 |
| 保存 | 模板模式「保存模板」按 usage 存到 `styles/`、`templates/cards/` 或 `templates/nameplates/`；内置模板只读，用户模板原地保存 |
| 内置模板 | 固定参考，不再要求“先另存为用户模板”；需要新视觉时在 Kinoklip 用插件「打轴台 · …」Title 预设，再用「从时间线同步」接管 |
| 人名条 | `default` = 内置 `data/nameplate.json`；用户模板在 `templates/nameplates/`；规则（提前/延后/合并间隔）在模板模式左栏 |
| 跨用途 | 模板库「改为其他用途…」复制并改写 `usage/copies/bind/track`，原文件不动 |
| Inspector | 只作预览；视觉改动一律回标题设计器，卡片对话框只改时间/字段/转场实例值 |

未做：统一对象列表（P3）；主界面混插卡片的评估见 `docs/main-ui-review.md`。

### 6.1 内置模板只读 + 插件 Title 预设（2026-12-05）

内部模板规格还没定，因此不再把内置模板当成“必须另存才能改”的用户预设：

- 打轴台内置模板（字幕/图文卡/人名条）固定只读，模板库/卡片对话框的「编辑…」
  对内置项只提示，不弹另存框；用户模板仍可原地改。
- 新视觉的载体改为插件包 `dev.kinoklip.titlefx` 的「打轴台同步」预设：
  - `打轴台 · 字幕`：把选中的 Title 命名 `titlefx:subtitle` + 播控样式；
  - `打轴台 · 图文卡`：命名 `titlefx:card` + 底板/姓名/职务；
  - `打轴台 · 人名条`：命名 `titlefx:nameplate` + 姓名底板。
- 工作流：宿主里拖入 Title → 把「打轴台 · …」预设拖上去/双击 →
  打轴台「从时间线同步」默认勾选已标记标题 → 接管文本与时间。
- 边界：插件预设只能引用已有剪辑（没有 `$last_clip`），因此不能在一个预设里
  “新建 Title + 多句关键帧”；打轴台也读不回宿主样式（没有 `title.get`）。
  接管后发布仍按打轴台模板重绘，所以插件预设与模板要按同一套规格维护。

## 7. 验收（当前口径）

- 同一份模板发布出的命令序列与旧版逐条一致；
- 稀疏覆盖只改一个值时，不丢剪辑、不丢模式、不丢底板媒体设置；
- 增删元素后重开对话框仍在；切换样式文件会清空本文档覆盖；
- 显式轨缺失时发布前报 `unknown_track`；
- 人名条的 lead/lag/merge_gap 以 `nameplate.json` 为准，改 `clips[]` 里的同名字段无效。
