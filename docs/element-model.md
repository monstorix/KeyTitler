# 字幕模板的元素模型（v2，2026-12-04 修订）

> 本文以**当前实现**为准。旧版本文里的 `pos/font/outline/text/size` 嵌套、`canvas` 键、
> `clips[].text/when/merge/repeat`、以及“v1 自动迁移”都是设计期草案，代码从未实现，
> 现已删除，避免照着文档写出静默失效的模板。
>
> 权威代码：`timing/titlefx_timing/template.py`（读取/归一化/解析）、
> `publish.py`（下发）、`styledlg.py`（编辑）。字段表：`timing/data/fields.json`。

## 1. 三层结构

```json
{
  "id": "newsbar", "name": "播控·底板条", "version": 2, "template": true,
  "usage": "subtitle", "driver": ["sequence"],
  "layout": { "x": 0.5, "y": 0.11 },
  "elements": [
    { "id": "sub", "kind": "text", "role": "subtitle", "name": "字幕文字",
      "to": "group", "dx": 0, "dy": 0,
      "size": 52, "font": "Sans Serif", "color": "#fff2a8",
      "outlineColor": "#20103a", "outlineWidth": 5,
      "align": "center", "lineSpacing": 100 },

    { "id": "sub-plate", "kind": "shape", "role": "plate", "name": "字幕底板",
      "to": "sub", "dx": 0, "dy": -0.012,
      "shape": "rect", "w": 1500, "h": 170, "radius": 24,
      "fill": "#10131a", "fillOpacity": 62, "enabled": true }
  ],
  "clips": [
    { "id": "subtitle", "name": "字幕", "role": "subtitle",
      "elements": ["sub", "sub-plate"],
      "copies": "per_block", "track": "auto" }
  ],
  "animation": "fade",
  "effects": []
}
```

三层分工：

- **usage**：内容域，只影响模板库分组（`subtitle` / `card` / `nameplate`）。
- **driver**：这批内容怎么变成剪辑，可多选：`sequence`（连续多句）、
  `single`（单个区间 + 字段）、`merged`（同人合并）。缺省按 `usage` 推断。
- **presentation**：`static` / `scroll` / `pages`，只在 `single` 驱动下生效。
- **layout**：字幕组的基准点，归一化坐标（0–1，y 从画面底部量）。
- **elements**：每个元素 = 一个图层。**字段是扁平的**，直接对应 `title.*` / `layer_*`
  的参数名；不再有 `pos/font/outline/text` 子对象。`kind` 只认 `text` / `shape`。
- **clips**：哪些元素组成一条输出剪辑、怎么复制、发到哪条轨。

## 2. 位置：`to` + `dx/dy`

元素可以写 `to: "frame" | "group" | "<element-id>"`，默认 `group`。

```
abs(element) = abs(to) + (dx, dy)
abs(group)   = layout
abs(frame)   = (0.5, 0.5)      // 画面中心
```

- `frame` 是**画面中心**，不是左上角原点；画布、对话框、发布器都用这一个约定。
- 引用的父元素必须出现在数组里、且在子元素**之前**；找不到父元素时回退到 `group`
  （不报错，但编辑器会把它画在组位置上）。
- 相对位置只在**发送前**解析成绝对的 `textPosX/textPosY`；宿主没有分组变换，运行时不会联动。
  所以“字幕整体上移 2%”只改 `layout.y`，底板因 `to: "sub"` 自动跟随。

## 3. 字段

### 3.1 文本元素

`size` `font` `color` `bold` `italic` `underline` `strikethrough` `align` `anchor`
`tracking` `lineSpacing` `outlineColor` `outlineWidth` `shadow`
`bgEnabled` `bgColor` `bgOpacity` `enabled` `to` `dx` `dy` `bind` `slot`

### 3.2 形状元素

`shape`（`rect` / `rounded` / `ellipse`）`w` `h` `radius` `fill` `fillOpacity`
`outlineColor` `outlineWidth` `rotation` `opacity` `enabled` `to` `dx` `dy`

映射到宿主参数：`shape→shapeType`、`w→shapeWidth`、`h→shapeHeight`、`radius→cornerRadius`、
`fill→color`、`rotation→layerRotation`、`opacity→layerOpacity`。

### 3.3 剪辑

`id` `name` `role` `elements` `bind` `copies` `track` `plate_track`
`media` `composition` `generator` `effects`

- `copies` 是**唯一真源**，按剪辑用途分派：
  - `per_block`：每块（默认最多 20 句）一条剪辑，块内每句是一个文本副本层；
  - `per_cue`：每句一条剪辑（字幕与非字幕都支持）；
  - `none`：整段只发一条固定文本（绑 `fixed:`）；
  - `merged`：人名条规则使用的合并标记，只在该用途下生效。
- `track` / `plate_track`：`auto`（默认）、`above`、`V3` 这样的显式轨名。
  显式轨不存在时**发布前**拒绝，不会删完旧剪辑才发现。
- 底板来源优先级：`generator` > `composition` > `media`；三者都空则不发布底板，
  底板元素 `enabled: false` 时也一样。

### 3.4 元素级 bind

`bind` 可写在元素或剪辑上，元素优先。支持：

`cue.text`（默认）、`cue.speaker`、`cue.speaker.name`、`cue.speaker.title`、`fixed:任意文本`。

### 3.5 元素槽位 `slot`

`slot` 是 `bind` 的显式版，发布器优先读它；旧模板不写 `slot` 时行为不变。

```json
{
  "id": "name", "kind": "text",
  "slot": {
    "source": "cue.speaker.name",
    "fallback": "field:name",
    "prefix": "记者："
  },
  "text": "备用文本"
}
```

- 解析顺序：`source` → `fallback` → 元素自带 `text` → 空（空层不建，发布时跳过）。
- `source` 支持 `cue.text` / `cue.speaker` / `cue.speaker.name` / `cue.speaker.title` /
  `cue.kind` / `field:<名字>` / `fixed:<文本>`。
- `prefix` 只在取到值时拼接；放在槽位里，样式模板不携带具体内容。
- `field:` 在卡片里指字段；字幕发布没有字段上下文，会落到 `fallback`。
- `slot` 参与结构指纹，改绑定会触发重建，不会继续用旧剪辑。

## 4. animation 与 effects

- `animation`：字符串（`fade` / `pop` / `slide_up` / `slide_x`，或用户
  `~/.local/share/titlefx/data/animations/*.json` 的名字）或字典：
  `{ "in_frames": 6, "in_interp": "easeOut", "in_shift_y": -0.06,
     "in_scale": -12, "out_frames": 4, "out_interp": "easeIn" }`。
  空字符串 = 硬切。
- `effects`：顶层与剪辑级各一份，形状为
  `{"type": "plugin:io.github.monstorix.keytitler/glow", "params": {...}, "keys": [...]}`。
  发布器把 `params` 字典转成 `effect.add` 的 `set` 列表；`keys` 里的 `at` 是**相对剪辑头**的帧。
  剪辑级 `effects` 参与结构指纹：改了会重建该块。

## 5. 与命令层的映射

| 模型 | 发布命令 |
|---|---|
| `clips[i]` 第一个 `text` 元素 | `title.add set=…`（基础层） |
| 其余元素 | `title.layer_add kind=text/shape set=…` |
| 块内每句 | `title.layer_add duplicate=0` + 显式 `visible=true` |
| 层序 | `elements` 数组顺序从下到上；底板保证在最底 |
| 相对位置 | 解析成绝对 `textPosX/textPosY` 再发 |

硬约束：每条剪辑**只有一个**可复制文本层（宿主 `duplicate` 从第 0 层复制）；
元素数 × 句数受 24 个纹理状态限制，块内最多 20 句。

## 6. 覆盖：`doc.style_override`

样式对话框返回**只含改动**的稀疏字典：

```json
{"layout": {"y": 0.13},
 "elements": {"sub": {"size": 60}},
 "clips": {"subtitle": {"copies": "per_cue"}}}
```

- 结构变化（增删元素/剪辑、改元素顺序、改剪辑的 `elements`）返回全量 `{"template": …}`。
- 键存在即覆盖，不写“删除”；应用顺序是 layout 逐键、elements/clips 按 id 逐键。
- 切换文档样式时**清空** `style_override`，避免旧样式的覆盖层叠到新样式上。

## 7. 其余约定

- **v1（`title`/`plate` 两槽）不迁移、不兼容**：`normalize()` 只读 `elements`/`clips`，
  旧文件会降级为一份默认单字幕模板（`normalize()` 会补默认元素与剪辑）。
  这是有意的取舍，`goal-and-scope.md` 也写明“无旧样式包袱”。
- 人名条不是一份 `clips[].when` 配置，而是独立的
  `timing/data/nameplate.json`（字段 `lead_frames` / `lag_frames` / `merge_gap_frames`），
  发布器按 `sync` / `live` 且有说话人的 cue 自动分组。
- 字段表 `fields.json` 只驱动**元素级**控件（文本/形状）。剪辑级的
  media / composition / generator / effects 是专用面板，不走字段表；新增这三类能力要改 UI。

## 8. 验收

- 改 `layout.y`：文字与底板一起移动，发布输出的其它键不变；
- 元素数组顺序 = 图层顺序，底板必须在文字之下；
- 稀疏覆盖只改一个值时不丢剪辑、不丢模式；
- 显式轨缺失时发布前报 `unknown_track`；
- 含三个元素的模板能发布出三层；v1 文件**明确不支持**，不做“自动迁移”的假承诺。
