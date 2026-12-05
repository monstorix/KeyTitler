# 时间线已有“本工具字幕元素”的读取、接管与 C2 研判（修正版）

> 日期：2026-12-04
> 修正说明：上一版把“原生 subtitle 剪辑”也纳入讨论，理解有偏差。本文的范围是
> **打轴台自己创建的标题剪辑**：V2 以上的 title 剪辑，内含文字层，通常还带一个
> 底板（shape）层；块模式下一个块一条剪辑、逐条模式下一句一条。原生 Subtitle 轨
> 不在讨论范围内。
> 背景：拖放联动不可行后，用户问——打轴台能否读取、显示并管理时间线上已经存在的
> 这些字幕元素，窗体按类型切换控件？这与 C2 对账是否同源？
> 已拍板：接受单模型；直接做统一对象列表；旧样式迁移后清理。
> 本文只做研判与设计，不改代码。

---

## 0. 结论（修正后）

1. **本工具创建的字幕元素，读取是可行的，而且比外部标题可靠得多**：
   - `clip.list` 拿到剪辑 id、轨道、起止、时长、kind；
   - `title.layer_list` 拿到每个文字层的文本、可见性，以及底板 shape 层；
   - `keyframe.list` 拿到每层 `layerOpacity` 的关键帧（时间是**时间线帧**，
     因为宿主返回 `clip.start + key.frame`），可以据此还原“哪一句从哪帧到哪帧”。
   也就是说：**文本、时间、层结构、底板存在与否都能读回来**。
2. **样式仍然读不回来**：字号、字体、颜色、对齐、文本坐标、描边、背景、动效参数都是
   `title.layer_set` 写进去的静态值，没有 `title.get`；`keyframe.list` 只列已有关键帧的
   参数。因此“接管”能恢复内容与时间，不能从宿主反推模板。
3. **管理是可行的**：接管后把 `cue.clip/layer`（或 `card.clip_ids`）写回文档，
   下次发布走增量；改文字/时间直接对原剪辑 `title.set` / `clip.move` / `clip.trim`；
   要改样式则按文档模板重绘（会覆盖宿主样式）。
4. **识别“这是本工具发的”目前没有持久标记**，只能靠文档记录或启发式。建议从下一版
   起在发布时写入可读标记（剪辑名或隐藏基础层文本），让“孤儿工程”也能被可靠识别。
5. **C2 值得做，且与读取同源**：轻对账只比较能读到的字段（存在、轨道、起止、
   每层文本、层数、可见性、底板层），样式改动不检测；深度读取（工程 JSON）另行按需。

---

## 1. 本工具发布出来的结构（读取的依据）

### 块模式（per_block）

- 一条 title 剪辑，命名/占位文本为 `字幕块 %d`（实际是基础层的文本，不是剪辑名）。
- 层 0：基础层，`visible=false`，文本 `字幕块 %d`。
- 之后每句一层：`title.layer_add kind=text`，文本为该句 `shown`，并打 `layerOpacity` 关键帧：
  - 块首句：`cue_start=100 hold` → `cue_end=0`（无入场时）；
  - 非首句：`block_at=0` → `cue_start=100` → `cue_end=0`；
  - 有入场：更早的 `begin=0` → `cue_start=100`；有出场：`fade_from=100` → `cue_end=0`。
- 底板：一个 shape 层（role=plate，`layer_move by=-index` 压到最底），带自己的
  opacity/位置关键帧。

### 逐条模式（per_cue）

- 一句一条 title 剪辑；一个文字层 + 可选底板层；同样有 `layerOpacity` 关键帧，
  但一条剪辑只有一句，起止直接取 clip.start/duration 即可。

### 卡片

- static/scroll：一条 title，多文字层（元素 id 对应字段），没有“逐句”的 opacity 段。
- pages：每页一条 title，页间是 `transition.add`，不是同一剪辑内的层。

**关键点**：块模式的“句子边界”不在剪辑结构里，而在**每层 opacity 的关键帧**里；
这是能还原句子的唯一可靠来源。

---

## 2. 读取与还原算法

```
scan_tool_titles():
  for track in track.list(type=video) where Vn, n>=2:
    for clip in clip.list(track) where kind == "title":
      layers = title.layer_list(clip)
      for layer in layers:
        keys = keyframe.list(clip, layer=layer.id, param="layerOpacity")
        parse segments: value 0->100 = start, 100->0 = end
        if no keys: whole clip is one segment
      build Cue(text=layer.text, start, end, clip=clip.id, layer=layer.id)
      plate = any(layer.kind=="shape" and layer.index==0)
```

- 段解析：按 `at` 排序；`0→100` 记 start，`100→0` 记 end；首键为 100 时 start=clip.start；
  末键为 100 时 end=clip.end；忽略 hold 之外的非 0/100 中间值（理论上没有）。
- 文本取 `title.layer_list` 的 `text`；若文本被关键帧驱动（打字机），这里拿到的是静态值，
  不是当前帧值——接管时按静态值处理，并标注“文本可能含动画”。
- 底板：`layer_list` 里最底部的 shape 层；没有则说明该剪辑没有底板。
- 轨道：V2 以上；V1 视为画面轨，不扫描（避免把画面上的外部标题当字幕）。

**读不到**：字号、字体、颜色、对齐、行距、字距、文本坐标、描边、背景、滚动、
动效/特效参数、每层名字（只有默认 displayName）。所以还原出的 cue 不能还原样式，
只能还原“文本 + 时间 + 层结构”。

---

## 3. 识别：怎么知道这是本工具发的

优先级：

1. **文档记录**（最可靠）：`document.cues[].clip/layer`、`card.clip_ids`、
   `nameplate_clips`、`static_clips`、`plate_clips`。打开同一 `.titlefx.json` 时直接用。
2. **块占位层**：块模式的基础层隐藏文本是 `字幕块 %d`；可识别块剪辑。
3. **结构启发式**（弱）：V2+ 的 title、文字层数≥1、底部有 shape、时长与句数匹配。
   外部标题也可能满足，**不能单独作为接管依据**，只能提示“可能是本工具的字幕”。
4. **新增持久标记（建议）**：发布时把 `name` 设为 `titlefx:cues` / `titlefx:card:<id>`，
   或把基础层文本设为 `titlefx:cues`（对外不可见）。宿主 `clip.list` 能读 `name`，
   `layer_list` 能读文本，成本极低；从下一版开始写，旧剪辑仍靠 1–3 识别。

没有标记时，“孤儿工程”只能做到“列出候选 + 用户确认”，不能自动认定。

---

## 4. 接管设计

### 4.1 接管为字幕（块模式）

- 读取：每个文字层 = 一句；opacity 段 = 起止；`clip.id/layer.id` 记录。
- 写入文档：
  ```python
  Cue(start=seg.start, end=seg.end, text=layer.text,
      clip=clip.id, layer=layer.id, block=0,
      style=<用户选的模板>, pub=<快照>)
  ```
- 快照要能让下一次发布**走增量而不是重建**：写入 `start/end/text/style/motion`、
  `shown`、`style_hash`、`effects_hash`、`structure_hash`。这需要发布器提供
  “按现有剪辑生成快照”的辅助函数，M5.3 实现时验证。
- 样式：文档模板成为以后改样式的依据；宿主里的现有样式在“只改文字/时间”时不会被碰，
  一旦用户改样式或结构，发布器会按模板重绘（这是预期行为，要在 UI 说明）。
- 底板：保留原 shape 层；若模板也有底板，刷新/重建时以模板为准。

### 4.2 接管为字幕（逐条模式）

- 一条剪辑一句：`start/duration` 直接用；`layer` 取第一个可见文字层；
  `block=0`；其余同上。

### 4.3 接管为卡片

- 文字层 → 字段（按层顺序，字段名让用户映射，因为读不到元素 id）；
  起止取 clip；模板由用户选；`clip_ids=[clip.id]`。
- 卡片发布器在 `sig` 为空时会删旧重建，等于按模板重绘；UI 必须写明
  “接管后首次发布会按模板重绘”。
- 若要“接管但保留原样”，需要 `Card.adopted=True` 与“不重建”分支；首期不做。

### 4.4 接管后的一致性

- 接管只写文档，不立刻改宿主；第一次发布时按快照判断：
  - 文本/时间没变 → 走增量，只发变化的层；
  - 样式变了 → 重建；
  - 结构变了 → 重建。
- 接管记录要保留 `origin_clip`，宿主里删了该剪辑后能检测到“已丢失”，提示重建或移除。

---

## 5. C2 轻对账（只针对本工具对象）

| 字段 | 来源 | 能否检测 | 差异处理 |
|---|---|---|---|
| 剪辑是否存在 | `clip.list` | 是 | 缺失 → 重建 |
| 轨道 | `clip.list.track` | 是 | 变了 → 更新文档或提示 |
| 起止/时长 | `clip.list.start/duration` | 是 | 变了 → 提示“以宿主/文档为准” |
| 每层文本 | `title.layer_list` | 是 | 变了 → 提示 |
| 层数 | `title.layer_list` | 是 | 变了 → 提示（重建会覆盖） |
| 层可见性 | `title.layer_list.visible` | 是 | 变了 → 提示 |
| 底板层在不在 | `layer_list.kind/index` | 是 | 缺失 → 提示/重建 |
| 字号/颜色/位置/动效 | 无读取命令 | 否 | 不检测；深度读取另做 |

**结论**：C2 值得做，成本低（一次发布涉及的对象，按轨道 `clip.list` + 每剪辑
`layer_list` + 每层 `keyframe.list`），能挡住“删除/移动/裁剪/改字/隐藏层/删底板”
这类会导致下一次发布覆盖或错位的改动。样式类改动交给手动“深度检查”，不默认跑。

**时机**：发布前只对本次涉及对象做；另提供“检查宿主改动”按钮跑全量。
发现差异默认提示，批量时提供“全部以宿主为准/全部以文档为准”。

---

## 6. 统一对象列表（已拍板）

- 行类型：`cue` / `card` / `external`（external 只包含“疑似本工具但未接管”的标题）。
- 外部行只读，inspector 显示：轨道、起止、层数、每层文本、底板有无、识别依据
  （文档/占位层/启发式），按钮“接管为字幕/卡片”。
- 接管后变成正常 cue/card 行，参与发布与增量。
- 列表列：类型、开始、结束、时长、内容摘要、模板/来源、轨道、状态
  （已发布/待发布/外部/已丢失）。
- 选中类型驱动右侧堆叠页：句属性 / 卡片字段 / 外部只读；这就是“按类型切换控件”。

**实施顺序**（不变）：

1. M5.1 统一列表（cues+cards，行为不变）——**已完成**（2026-12-04）；
2. M5.2 模板 `usage` + 统一加载器 + 用户目录优先——**已完成**（2026-12-04）；
3. M5.3 `scan_tool_titles()` + 外部只读行 + 接管——**已完成**（2026-12-04）：
   发布写 `titlefx:cues` / `titlefx:nameplate` / `titlefx:static` /
   `titlefx:plate` / `titlefx:card:<id>`；外部行只读，右键/双击确认后接管，
   接管删除宿主旧剪辑，卡片按 `lower_third` 模板重绘；
4. M5.4 轻对账——**已完成**（2026-12-04）：发布前/菜单检查可读字段，
   差异先提示，可选“以文档为准/以宿主为准”；块模式文本差异不套用；
5. M5.5 深度读取（工程 JSON）作为可选检查；
6. **W1 批量接管**（2026-12-05）：`文件 → 从时间线接管…` 扫描 V2+ 未记录标题
   （含未标记的宿主新建 Title），勾选后批量接管为字幕/图文卡；无关键帧的单条 Title
   按整条一句处理；见 `docs/workflow-ideal.md`。

---

## 7. 与上一版结论的差异

| 上一版 | 修正后 |
|---|---|
| 把原生 Subtitle 也纳入读取/接管 | 明确排除；只讨论本工具创建的 title 剪辑 |
| 认为外部标题只能读文本/时间 | 本工具剪辑还能靠 opacity 关键帧还原**每句边界**，并识别底板层 |
| 认为“读不到样式所以管理受限” | 管理仍可行：内容/时间可改，样式按模板重绘；接管后走增量 |
| C2 对“所有标题”轻对账 | C2 只对“本工具对象”轻对账；外部标题不参与发布，不需要对账 |
| 未提识别问题 | 明确“无持久标记”是当前最大障碍，建议下一版写入 `titlefx:` 标记 |

---

## 8. 已确认（2026-12-04，m03261）

1. **写入持久标记**：下一版发布时把剪辑名写成 `titlefx:cues` / `titlefx:card:<id>`
   （只改我们自己写的剪辑名，不影响宿主）。
2. **卡片接管允许首次发布按模板重绘**：接管后第一次发布会按所选模板重建，UI 必须提示。
3. **轻对账先提示**：默认只列出差异，不自动接管、不自动改写；批量差异由用户选择。
4. **样式以文档模板为准**：接管后宿主现有样式只在“未改样式”时保留；一旦改样式或结构，
   发布器按模板重绘，属预期行为，UI 要写明。

---

## 9. 证据来源

- `kinoklip/src/app/commands/ClipCommands.cpp`：`clip.list` 返回 `clipToJson`（id/name/kind/track/start/duration/transform）。
- `kinoklip/src/app/commands/GeneratorCommands.cpp`：`layerJson` 只含 layer/index/kind/name/visible/text|shape；
  `title.layer_list` 按底→顶列出。
- `kinoklip/src/app/commands/KeyframeCommands.cpp`：`keysJson` 的 `at = clip.start + key.frame`
  （时间线帧）；`keyframe.list` 只列已有关键帧的参数。
- `titlefx/timing/titlefx_timing/publish.py`：`apply_cue_keys` 的 `layerOpacity` 打点规则；
  `publish_blocks` 的基础层 `visible=False` 与 `字幕块 %d` 占位文本；`publish_clips` 的逐条结构。
- 源码对齐日期 2026-12-04（kinoklip `13a3361e`），未做真机读取验证。
