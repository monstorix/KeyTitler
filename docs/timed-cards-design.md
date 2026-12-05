# 定时图文卡（Timed Cards）设计方案

> 日期：2026-12-04
> 状态：M1/M2/M3 已实现，M4 部分实现（cue 绑定、模板另存、滚动用宿主预设）；
> 模型 + static/scroll/pages 发布 + 转场 + 独立轨道/占用/幂等 +
> “图文卡”页签 + 编辑对话框 + 四套内置模板 + 回归）。
> 目标：在不改 Kinoklip 源码、不破坏现有“多句字幕”工作流的前提下，把**单独人名条、新闻标题条 + 记者署名、片尾滚动字幕、翻页公告**纳入同一套可发布对象。

## 0. 结论

新增一种与 `cues` 平级的文档对象 **card（图文卡）**：

- **一张卡 = 一个时间区间 + 一个模板 + 一组字段**；
- 模板仍是现有 v2 结构（`elements` + `clips`），只是约定 **元素 id 就是字段名**，发布时按 id 取 `fields`，不需要新的绑定语言；
- 按模板顶层的 `card.mode` 分三种渲染方式：
  - `static`：一条标题剪辑，多图层（人名条、新闻标题条）；
  - `scroll`：一条长标题剪辑，文本层 `scroll=true`，由宿主内建滚动（片尾字幕）；
  - `pages`：同一模板按页拆成 N 条相邻剪辑，页间用宿主转场（翻页公告）。
- 发布器新增一个 `publish_cards()` 过程，排在现有字幕/人名条/固定文本/底板之后；卡片走**独立的图文轨**（默认在最高视频轨之上），与字幕轨完全隔离；
- 卡片按自身签名幂等：模板、字段、时间、轨道、转场任一变化才重建，未变的卡整卡跳过；
- 只使用现有 MCP 命令，**不需要宿主新增接口**：`title.add` / `title.layer_add` / `title.layer_set` / `keyframe.set` / `effect.add` / `transition.add` / `clip.move` / `clip.delete`。

**M1/M2 落地说明（2026-12-04）**：`doc.Card` 与 `Document.cards/card_lanes/card_clips` 已加入；
`publish_cards()` 实现 `static`/`scroll`/`pages`，模板从 `templates/cards/*.json` 读取，内置
`lower_third`、`credits`、`announcement` 三份。pages 按 `fields.pages` 拆页、自动注入
`page_label`/`page_index`/`page_count`、正文按 `card.wrap` 折行、页间 `transition.add`
（类型/帧数取 `card.transition`，缺省模板的 `card.transition` 或 wipe）。测试见
`timing/tests/selftest.py` 的 `test_cards()` 与 `test_card_pages()`。

这样复杂度集中在一个新增发布函数和一个小型编辑面板，现有 `publish_clips` / `publish_blocks` / `publish_nameplates` / `publish_statics` 不动机理。

---

## 1. 现状：哪些能直接复用，哪些不能

### 1.1 可直接复用的

| 现有件 | 位置 | 对卡片的用途 |
|---|---|---|
| v2 模板（扁平元素 + clips） | `timing/titlefx_timing/template.py` | 卡片模板沿用同一份 normalize/apply_override |
| 样式对话框与字段表 | `timing/titlefx_timing/styledlg.py`、`timing/data/fields.json` | 用来做卡片模板；第一版不新增编辑器 |
| 轨道解析/补轨/占用检查 | `publish.py` 的 `track_above`、`lane_tracks`、`check_occupancy`、`clips_exist` | 图文轨选择与冲突检查 |
| 图层/关键帧/特效命令封装 | `publish.py` 的 `add_cue_layer`、`apply_cue_keys`、`apply_effects` | 静态卡、滚动卡、翻页卡的图层生成 |
| 幂等“签名 + 存在性”模式 | `nameplate_sig` / `static_sig` | 卡片签名与跳过 |
| 媒体/生成器/合成底板 | `place_media`、`place_plate`、`find_composition` | 标题条底图、公告满屏背景（可选） |

### 1.2 不能直接复用的

- `cues` 的编辑链路绑定“每句有起止、文本、说话人、打轴”，不适合一张 30 秒的滚动字幕；
- 现有 `nameplate` 只能从 `kind=sync/live` 的 cue 派生，不能独立定时；
- 现有 `statics` 是模板里 `fixed:` 元素的全局固定文本，没有“每条一个时间区间/字段组”的概念；
- 现有模板的 `copies`（per_block/per_cue）对卡片没有意义，卡片一律“一卡一条（或一页一条）”。

因此不把卡片塞进 `cues`（会污染波形、断句、增量、发布模式），而是新增平级列表。

---

## 2. 宿主能力核对（决定方案边界）

以下均在本工作区的 `kinoklip/` 源码中核对，不改上游。

### 2.1 标题层参数

`src/render/TitleRenderer.cpp` 的 `resolveLayerStyle()` 读取：

- 文本：`text`、`font`、`size`、`bold/italic/underline/strikethrough`、`align`、`anchor`、`color`、`outlineColor/Width`、`shadow`、`bgEnabled/bgColor/bgOpacity`、`tracking`、`lineSpacing`、`writeOnStart/End`、`textPosX/Y`、`scroll`、`layerOpacity`、`layerRotation`；
- 形状：`shapeType`（rect/rounded/ellipse/line）、`shapeWidth/Height`、`cornerRadius`、`color`、`fillOpacity`、`outlineColor/Width`、`rotation`、`opacity`。

关键结论：

- 文本按 `\n` 分行（`s.text.split('\n')`），**不会自动换行**；
- `scroll=true` 时，文本块从画面下边缘外进入、从上边缘外离开，按 `localFrame/(duration-1)` 线性推进，`textPosY` 不参与（`ParamKeys.h` 注释与 `TitleRenderer.cpp` 的 `top` 计算）；因此片尾滚动**不需要逐帧关键帧**；
- 标题层没有硬性“每剪辑几层”的小上限；渲染器有 24 条标题图缓存（`GlRenderer.cpp:50 kTitleCacheSize=24`），滚动会逐帧改变缓存键，30 秒滚动建议实测一次性能。

### 2.2 转场

`src/app/commands/TransitionCommands.cpp`：

- `transition.add`：`clip`、`edge=head|tail`、`type`（`cross_dissolve` / `dip_to_color` / `wipe` / `push`，以及 Iris/Shape 等目录）、`duration`（帧，≥1）；
- 放在剪辑边缘，放不下返回 `edit_refused`；
- `wipe` 参数 `direction`、`softness`；`push` 参数 `direction`。

翻页公告的两页相邻时，可在第 2..N 页 `edge=head` 加 `wipe`/`push`/`cross_dissolve`；若宿主因边缘空间拒绝，退回“页内 `reveal` 效果动画”，不阻断发布。

### 2.3 插件能力

- `dev.kinoklip.titlefx` 的 `reveal`：参数 `position`（0 全遮 → 1 全显）、`softness`、`direction`、`rim`，可关键帧；
- `glow`、`gradient_fill`、`glitch`：适合标题条/公告的装饰；
- 插件的 `titlefx_lib.py` 批量脚本面向“逐句字幕”，不参与卡片；卡片由打轴台直接走 MCP。

### 2.4 MCP 命令（无需新增）

| 用途 | 命令 |
|---|---|
| 建卡 | `title.add at= duration= track= text=` |
| 加图层 | `title.layer_add clip= kind=text|shape text= shape=` |
| 设参数 | `title.layer_set clip= layer= set=["textPosX=…","size=…","scroll=true"]` |
| 动画 | `keyframe.set clip= layer= param= at= value= interp=` |
| 特效 | `effect.add clip= type=plugin:dev.kinoklip.titlefx/reveal set=[...]` |
| 页间转场 | `transition.add clip= edge=head type=wipe duration=12` |
| 清理 | `clip.delete clip=[id,...]`、`clip.move` |

`title.add` 返回 `{"clip":{"id":…}}`；`clip.add` 返回 `{"clips":[…]}`（已在 P1 修正）。

### 2.5 Kinoklip 自带模板/预设怎么用

- **Titles 预设**：宿主 Effects 库里有 `text_title`、`title_lower_third_left/middle/right`、`title_scroll`、`title_typewriter`、`title_text_box`（`core/TitlePresets.h`）。它们只是同一组标题参数的默认值；MCP 的 `title.add` 没有 `preset` 参数，所以卡片模板**固化等价的参数**，不依赖预设 id，也不复制宿主的预设实现。
- **手工路径仍然可用**：Effects > Titles 选 Lower Third / Scroll，再套插件预设，适合临时改一两条；卡片路径把同样的参数存进模板，适合批量、可重复。
- **插件预设**：`look_broadcast` / `look_film` / `look_variety` 是 `title.set` + 关键帧的宏；卡片模板直接采用它们的字号/位置/描边等参数即可。第一版不解析 `presets/*.json`，避免把脚本层依赖带进发布器。
- **插件着色器**：`reveal`、`glow`、`gradient_fill`、`glitch` 以 `plugin:dev.kinoklip.titlefx/<id>` 挂在卡片模板的 `effects` 上；`reveal` 同时是页间转场的兜底（宿主 `transition.add` 放不下时）。
- **插件批量脚本**：`titlefx_build` / `titlefx_markers` / `titlefx_export` 面向逐句字幕，不参与卡片；卡片只由打轴台经 MCP 发布。

---

## 3. 场景到机制的映射

| 场景 | 卡模式 | 关键机制 | 模板要点 |
|---|---|---|---|
| 单独人名条 | `static` | 一条剪辑，姓名 + 职务两行文字，可带底板形状 | 两个文本元素（`name` / `title`），入场 `slide_x`/`fade` |
| 新闻标题条 + 记者署名 | `static` | 一条剪辑，标题 + 署名两个文本元素，署名可空则隐藏 | 顶栏形状 + `title` + `reporter`（`prefix: "记者："`） |
| 片尾滚动字幕 | `scroll` | 一条长剪辑，文本层 `scroll=true`，`\n` 分行 | 单文本元素 `credits`，`align=center`、`lineSpacing`、可选 `glow` |
| 翻页公告 | `pages` | 一条卡拆 N 条相邻剪辑，每页字段不同，页间转场 | 满屏形状 + `title` + `body` + `page_label` |

四类都是“标题剪辑 + 参数”，没有一类需要宿主改源码。

---

## 4. 数据模型

### 4.1 `Document` 新增字段（全部有默认值，旧文档不受影响）

```python
cards: list[Card] = []
card_lanes: int = 2          # 允许同时出现的卡片条数（图文轨数）
card_clips: list[int] = []   # 上一轮发布的所有卡片剪辑 id（删卡时清理用）
```

`Card`：

```python
@dataclass
class Card:
    id: int = 0
    kind: str = "static"     # static / scroll / pages，只作 UI 分类，渲染以模板为准
    start: int = 0           # 时间线帧（与 cue 同时基）
    end: int = 0
    template: str = ""       # 模板 id，如 cards/news_bar
    fields: dict = {}        # 字段名 → 文本（或 pages 列表）
    track: str = ""          # 空=自动图文轨；显式 Vn 则校验
    transition: dict = {}    # {"type":"wipe","frames":12}，仅 pages 用
    clip_ids: list = []      # 本卡发布的剪辑 id
    sig: str = ""            # 幂等签名
```

`to_json` / `load` 与现有字段同风格；`cards` 缺失时为空列表，`card_lanes` 缺失时 2。

### 4.2 文档里的样子

```json
"cards": [
  {
    "id": 1,
    "kind": "static",
    "start": 240, "end": 360,
    "template": "cards/news_bar",
    "fields": {"title": "台风“海燕”今晚登陆", "reporter": "本台记者 张三"},
    "track": "",
    "transition": {},
    "clip_ids": [318],
    "sig": "…"
  },
  {
    "id": 2,
    "kind": "credits",
    "start": 5400, "end": 6600,
    "template": "cards/credits",
    "fields": {"credits": ["出品", "某某工作室", "", "导演", "某某", "…"]}
  },
  {
    "id": 3,
    "kind": "pages",
    "start": 0, "end": 300,
    "template": "cards/announcement",
    "fields": {"pages": [
      {"title": "停水通知", "body": "因管网改造，…"},
      {"title": "影响范围", "body": "…"}
    ]},
    "transition": {"type": "push", "frames": 10}
  }
]
```

### 4.3 模板约定

卡片模板仍放 `templates/cards/<id>.json`，结构就是现有 v2，但只取**一个 clip**；顶层多一个可选的 `card` 元数据：

```json
{
  "version": 2,
  "card": {"mode": "pages", "wrap": 22, "scroll_speed": 90},
  "elements": [ … ],
  "clips": [{"id": "card", "elements": ["bg", "title", "body", "page_label"]}]
}
```

- `mode`：`static|scroll|pages`；
- `wrap`：滚动/正文每行最大字符数（发布器负责折行，因为宿主不自动换行）；
- `scroll_speed`：仅用于 UI 估算时长/速度，不参与渲染。

**元素 id 即字段名**：

- 发布时先看 `fields[element.id]`；
- 再看 `bind`：`field:<name>` / `fixed:<text>`（兼容现有约定）；
- 都没有就用元素自带 `text`；
- `element.prefix`（新增可选字符串）在取值前拼接，例如 `"prefix": "记者："`；
- 取值为空且该 id 出现在 `fields` 里 → 该层 `visible=false`（署名条可选）；
- `pages` 模式下，每页的 dict 按键覆盖 `fields`，并自动注入 `page_label`（`"2 / 5"`）、`page_index`、`page_count`。

这样模板作者只需要给图层起名 `title`、`name`、`reporter`、`credits`，不需要学新语法；字段表也可以从模板元素 id 自动生成。

---

## 5. 发布器

### 5.1 新函数

`publish.py` 增加：

```python
def publish_cards(session: _Session) -> None:
    cards = [c for c in session.doc.cards if c.end > c.start]
    if not cards:
        return
    base = session.card_tracks()          # 自动图文轨或显式轨
    lanes = _lanes(cards, len(base))      # 复用现有区间分配
    for card, lane in zip(cards, lanes):
        try:
            session.publish_card(card, base[lane])
        except KinoError as error:
            session.report.errors.append("图文卡 %d：%s" % (card.id, error.message))
```

`publish()` 末尾在 `publish_plate_media(...)` 之后调用 `publish_cards(session)`；卡片失败只记 `Report.errors`，不影响字幕/人名条。

### 5.2 轨道

- `card_tracks()`：`doc.card_lanes`（默认 2）条，从当前最高视频轨往上补；**绝不使用 V1**；
- 显式 `card.track` 时校验存在且不在字幕轨/底板轨/人名条轨上，冲突直接报 `unknown_track`/`track_busy`；
- 占用检查把本卡旧 `clip_ids` 作为 `extra_own`，避免自己的旧剪辑把自己挡住；
- 多卡重叠时按 lane 分配；所有 lane 都忙则继续 `track.add`，不静默重叠。

### 5.3 幂等

```python
sig = docmod.style_hash([
    tplmod.normalize(template),
    card.fields, card.start, card.end, track, card.transition,
    session.doc.preset, session.doc.clean_punctuation,
])
```

- `sig` 相同且 `clips_exist(card.clip_ids)` → `skipped += 1`，不删不建；
- 否则先 `clip.delete` 自己的旧 id（只删本卡记录的），再按模式重建；
- 重建后写回 `clip_ids`、`sig`。

这沿用现有“签名 + 存在性 + 先查后删”的成熟路径，不引入新机制。

### 5.4 三种模式

**static**

1. `title.add at=anchor+start duration=end-start track=lane text=首元素文本`；
2. 其余元素按模板顺序 `layer_add`：文本层带 `text`，形状层带 `shape`；
3. `layer_set` 逐个设 `size/color/textPosX/textPosY/anchor/lineSpacing/...`；
4. 复用 `apply_cue_keys` 的入场/出场逻辑（把 card 的 `start/end` 当作 cue 时间）；
5. `apply_effects` 套模板顶层 effects（可选）。

**scroll**

1. 同 static 建一条剪辑，取 `content` 元素；
2. `layer_set set=["scroll=true","align=center","lineSpacing=140", …]`；
3. `fields.credits` 若是列表 → `"\n".join`；先按 `card.wrap` 逐行折行（中文按字符，英文按词）；
4. `keyframe.set` 只需可选的 opacity 淡入/淡出；滚动本身交给宿主；
5. 时长决定速度，UI 显示估算值：`(2*h + blockHeight) / duration`，超过 140 px/s 给提示。

**pages**

1. `pages = fields.pages`；`N=len(pages)`；每页时长 `d=(end-start)//N`，余数给最后一页；每页至少 1 帧；
2. 逐页 `title.add` 相邻放置（第 i 页 at = start + i*d）；
3. 每页用该页 dict 解析元素文本，注入 `page_label`；
4. 第 2..N 页 `transition.add clip=page_i edge=head type=card.transition.type duration=frames`；`edit_refused` 时 note 并继续；
5. 转场时长不得超过页时长，否则截断到 `d-1` 并提示。

### 5.5 边界

- 卡片时间与字幕重叠：允许，因为不同轨；同一条图文轨上的卡不重叠（lane 分配保证）；
- 卡片超出项目时长：不截断（与现有发布一致），由宿主裁切；
- 空字段：整卡没有可显示文本时跳过并 note；
- 删除卡：发布开始时先对比 `doc.card_clips` 与当前所有卡的 `clip_ids`，前者中不在后者的 id 直接 `clip.delete`（只删卡片记录过的 id），发布结束后用本轮 id 覆盖 `doc.card_clips`；不会误删字幕/人名条/底板。

---

## 6. 模板与 UI

### 6.1 四个内置模板（首批）

| 文件 | mode | 元素 | 说明 |
|---|---|---|---|
| `templates/cards/lower_third.json` | static | `bg`(shape)、`name`、`title` | 左下人名条，姓名 52px、职务 26px，`slide_x` 入场 |
| `templates/cards/news_bar.json` | static | `bg`(shape)、`title`、`reporter` | 顶部通栏，标题 44px、署名 24px；`reporter` 带 `prefix:"记者："` |
| `templates/cards/credits.json` | scroll | `credits` | 居中、`lineSpacing=140`、`scroll` 由发布器打开；可选 `glow` |
| `templates/cards/announcement.json` | pages | `bg`(满屏 shape)、`title`、`body`、`page_label` | 公告页；`bg` 用 3840×2160 过扫保证任意画幅铺满 |

卡片模板与字幕模板共用「标题设计器」（2026-12-05 W3）：模板库「编辑…」或卡片对话框「编辑模板…」打开，
左栏可直接改卡片元数据（模式/每行字数/页间转场）与元素；宿主 Inspector 只作预览。
模板库统一列出字幕与图文卡条目，支持“从字幕样式派生图文卡”（T1/T3）与资产筛选
（程序化模板 / 合成引用）。

### 6.2 打轴台界面（M3 已实现）

- 主区改为 `QTabWidget`：**台词**（现有表）/ **图文卡**；
- 图文卡页：表格列 `开始 | 结束 | 模板 | 模式 | 内容`，按钮 `新建卡/编辑/删除`；
  双击行也可编辑；删除只改文档，旧剪辑由下次发布清理；
- 编辑对话框（`timing/titlefx_timing/cardui.py`）：
  - 新建卡默认以打轴台当前播放头为起点、3 秒；`字幕 → 在当前帧新建图文卡…` / 工具条「当前帧卡」
    可显式从当前帧开始；对话框内「看开始帧」用 `frame.view` 确认画面、「用当前播放头」重设起点；
  - 模板下拉 +「编辑模板…」（进统一标题设计器）、开始/结束（帧）、轨道（留空=自动）、
    转场类型/时长（仅 pages 可编辑）；
  - 字段区按模板文字元素的 id 自动生成：普通字段单行，`credits` 用多行文本（一行一条）；
  - pages 用表格：一行一页、一列一个字段，可“加一页/删一页”，页码由发布器注入；
  - 右侧只读画布复用 `CanvasEditor`，直接把字段写进模板文本层预览；
  - scroll 卡在字段下方显示“约 N 行，建议至少 M 帧”的滚动时长估算；
- 四套内置模板齐备：`lower_third`、`news_bar`、`credits`、`announcement`；
- 发布仍自动包含所有卡片（没有额外开关），报告 `cards` 计数与错误。

第一版不做时间线拖拽编辑、卡片模板另存为、卡片绑定 cue；M4 已补后两项，
时间线拖拽与 A/B 轨真翻页仍未做。

---

## 7. 分期与工作量（单人）

| 阶段 | 内容 | 估时 |
|---|---|---|
| M1 | `Card` 模型 + 文档读写 + `publish_cards` static/scroll + 轨道/占用/幂等 + 单元测试 | 3 天 |
| M2 | pages 拆分 + 转场 + `page_label` + 折行/滚动时长估算 + 测试 | 2 天 |
| M3 | 图文卡表格 + 编辑对话框 + 四个内置模板 + 文档（已完成） | 4 天 |
| M4（可选，部分完成） | 卡片模板另存为、字幕 cue 绑定卡片、滚动用 `title_scroll` 预设（已完成）；卡片时间线拖拽、A/B 轨真翻页（未做） | 3–5 天 |

先做 M1+M2（发布能力），M3 可以先用 JSON/脚本录卡；这样不阻塞“先能用”。

---

## 8. 风险与边界

1. **滚动性能**：`scroll` 逐帧改变标题图缓存键，长片尾（>60 秒、>100 行）需实测 1080p/4K；必要时把滚动拆成 2–3 段接力，或降低字号/行距。
2. **不自动换行**：公告正文/片尾长行必须由发布器按 `wrap` 折行；英文按词、中文按字，标点行首规则可复用 `segmentation` 的禁则表（可选）。
3. **转场空间**：`transition.add` 在剪辑边缘放不下会 `edit_refused`；方案已设计“记录并继续”，但真机需验证 title 剪辑的可用手柄。
4. **满屏背景**：模板形状按像素写死，跨 1080p/4K 用“过扫”解决；若项目画幅非 16:9，需要按项目宽高设置（发布器可注入 `canvas_width/height` 字段）。
5. **字体**：片尾/公告的字体必须在项目可用字体里；模板里写具体字体名，缺失时宿主回退，需在 UI 提示。
6. **上游变化**：只用公开 MCP 命令与标题参数，不碰源码；`transition.add`/`scroll` 已存在于当前工作区源码，但上游若改参数需回归（已有 `titlefx_bridge_selftest` 模式可扩展）。
7. **不破坏现有工作流**：`cards` 为空时发布路径完全不变；卡片独立轨；不改 `publish_clips/blocks/nameplates/statics` 的判定；现有 572 项测试必须保持全绿。

---

## 9. 验收清单

- [x] 旧文档（无 `cards` 字段）打开、发布结果与现在逐字节一致；
- [x] 单独人名条：一条卡、两行文字、按时出现/消失、可单独删除；
- [x] 新闻标题条：标题 + 记者署名同卡；署名为空时该层隐藏；
- [x] 片尾滚动：一条长剪辑、`scroll=true`、无需逐帧关键帧、滚动速度可估算；
- [x] 翻页公告：N 页相邻剪辑、页间 `wipe`/`push`、页码正确、转场失败不阻断；
- [ ] 同轨两卡重叠时自动分 lane；所有 lane 忙时补轨而非静默覆盖；
- [ ] 改字段/时间/模板/转场才重建，未变卡 `skipped`；
- [ ] 删除卡后旧剪辑被清理，且不误删别的卡/字幕；
- [ ] 卡片失败只进 `Report.errors`，字幕发布不受影响；
- [ ] 发布报告含 `cards` 计数；
- [ ] 真机验证（Kinoklip 1.15+）通过，再宣称可用。

---

## 10. 与现有不变量的关系

- **画面只有 Kinoklip 渲染**：卡片仍是 Title 剪辑，不引入外部渲染；
- **时间只有打轴台拥有**：卡片时间写进 `doc.cards`，发布时换算时间线帧；
- **字幕只有 Title 剪辑 + 图层关键帧**：卡片复用同一套标题层与关键帧，不新开通道；
- **不改宿主源码**：全部走 MCP；
- **旧文档兼容**：新增字段有默认值，加载不迁移、不重写。

---

## 附：可直接照抄的参数样例

新闻标题条（static）：

```text
title.add at=240 duration=120 track=V6 text="台风“海燕”今晚登陆"
title.layer_add clip=… kind=shape shape=rect
title.layer_set clip=… layer=1 set=["shapeWidth=1800","shapeHeight=120","color=#10131a","fillOpacity=80","textPosX=0.5","textPosY=0.86"]
title.layer_add clip=… kind=text text="台风“海燕”今晚登陆"
title.layer_set clip=… layer=2 set=["size=44","color=#ffffff","align=left","anchor=left","textPosX=0.08","textPosY=0.88"]
title.layer_add clip=… kind=text text="记者：张三"
title.layer_set clip=… layer=3 set=["size=24","color=#c8ccd4","align=right","anchor=right","textPosX=0.94","textPosY=0.84"]
```

片尾滚动（scroll）：

```text
title.add at=5400 duration=1200 track=V6 text="出品\n某某工作室\n\n导演\n某某\n…"
title.layer_set clip=… layer=0 set=["scroll=true","size=40","align=center","anchor=center","lineSpacing=140","color=#ffffff"]
```

翻页公告（pages）：

```text
title.add at=0 duration=100 track=V6 text="停水通知"
transition.add clip=<page2> edge=head type=push duration=10
```

> 上述参数名均来自 `ParamKeys.h` 与 `TitleRenderer.cpp`；`transition.add` 的参数来自 `TransitionCommands.cpp`。真机仍需验证边缘空间与字体回退。
