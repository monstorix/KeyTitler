# Kinoklip 1.16.1 新能力研判

日期：2026-12-09

基线：Kinoklip `de761d03`（1.16.1，关键提交 `f904d3be`，合并 `0922bda5`）；KeyTitler `ad79da0`（阶段 1/2 提交；阶段 3 后 824 项自检）。

上游 issue：[SeniorMatt/kinoklip#26](https://github.com/SeniorMatt/kinoklip/issues/26)。作者在 1.16.1 发布后回复，明确加入了标题层参数、播放头/选择/撤销位置、原生字幕 cue、批处理和可检查撤销；变更事件仍未做。

本文先做能力核实与适配研判；阶段 1/2 的实施记录见下文“实施进展”。

## 结论

这次更新解决了“读不回来”和“一次改太多”两类问题里最要紧的部分，但没有改变 Kinoklip 仍是“标题剪辑宿主”这一事实。

对 KeyTitler 的价值排序：

1. **`title.layer_list --params` 最有用**：发布从“盲写”变成可核对、可发现宿主手改、可较完整地接管现有标题。它不是简单的 `title.get` 别名，参数值可直接回喂 `title.layer_set`。
2. **`session.info` 次之**：终于能读播放头、当前选择和撤销位置。适合做“在宿主当前帧新建”“定位当前选中的标题”“发布后确认撤销位置”，不适合做实时联动。
3. **`batch.run` 有价值但边界很硬**：最多 200 步，且步骤之间不能引用前一步新生成的剪辑 id。它能大幅减少“更新已有对象”的撤销步，不能让整次发布变成一步。
4. **原生字幕不是 KeyTitler 的能力刚需**：MCP 只能读写 cue，没有显式建/删字幕轨的命令（只在无轨时自动建 ST1），不能设置 cue 样式；一条轨同一时间只能有一个 cue。原生 SRT 轨默认不支持动画，也不能承载多层模板字幕。它最多是“纯文本交付”的可选导出，不列入路线，更不替代现有 Title 字幕管线。

因此建议按三步走：只读核对与宿主上下文（已做）、批量更新和撤销保护（本轮）、再视需要评估纯文本导出。原生字幕工作流不是阶段目标；完整接管宿主样式和事件推送暂缓。

## 实施进展（2026-12-09，阶段 1/2）

阶段 1 和阶段 2 已落在 `timing/`，未改发布主链路：

- **读回**：`publish.read_title_layers(..., with_params=True)` 走 `title.layer_list --params`；旧宿主不支持时回退到无参调用，读不到样式而不是报错。`title_cue_specs(..., with_params=True)` 把每层的有效参数带进拆句结果。
- **样式核对**：`publish.style_changes()` 按当前文档模板现算字体、字号、颜色、对齐、描边、阴影、背景、坐标等；颜色归一 `#rrggbb` / `#aarrggbb`，数值容差 0.01。`inspect_host()` 把样式差异作为只读项报告（`样式 · size` 等），不混入文本/时间差异。
- **样式写回**：`publish.apply_style_to_host()` 只处理样式差异；先读 `title.layer_list --keyframes`，有 keyframes 的层跳过，避免把动画参数写成静态值；再用 `title.layer_set --set` 写回。
- **宿主上下文**：新增 `hostctx.py`，只解析 `session.info` 的 live 状态；UI 每秒轮询一次，状态栏显示播放头与选中数，连续失败停止。非 live 模式不假装可用。
- **两个显式动作**：字幕菜单新增“定位宿主选中的标题”（只选列表行，不 seek）和“在宿主当前帧新建字幕句”（以 host frame 减 anchor 为起点；新句按时间插入，不改变宿主播放头）。
- **核对对话框**：区分可应用差异与只读样式差异；“以宿主为准”只应用前者，另有“按文档修宿主样式”按钮显式写回样式。

### 阶段 3 实施（2026-12-09，部分）

本轮只做“已有剪辑的文本更新”这一条最高频路径，不碰创建：

- `_Session.batch()` 把已知 id 的 `title.layer_set`（块模式逐句改字）和 `title.set`+`clip.set`（逐条模式）收集成步骤，按 200 步切块调用 `batch.run`；每块一个撤销步。
- 批量失败（旧宿主或上游拒绝）自动退回逐条执行，报告注明“已逐条执行”，不因优化阻断发布。
- 样式写回、补标记也走同一批处理（`_run_batch`）；风格差异仍先读 keyframes，动画层跳过。
- 发布前后读 `undo.info`，报告记录 `undo_before/undo_after` 与撤销栈增量；不提供自动“撤销本次发布”动作。
- 创建、改时间、改结构仍逐条；有创建步的发布不承诺“整次发布一步撤销”。
- 仍未做：`keyframe.set/delete`、`clip.delete` 的批量合并，以及基于 `undo.info` 的自动撤销保护。

边界：样式核对只覆盖文本层，不覆盖形状/底板参数；原生字幕按“非刚需、非路线”处理，不作为阶段 4。

### 真机验证（2026-12-09，空白工程）

- 环境：Kinoklip 1.16.1 dev `b0edba9`，24 fps 空白工程；
- 通过：字幕块发布、逐句改字走 `batch.run`（1 个撤销步）、图文卡发布、全屏覆盖确认后发布、
  `inspect_host` 对账 0 差异、`title.layer_list --params` 读回文本/字号；
- 发现：`clip.set` 的 `clip` 在 1.16.1 必须是整数，KeyTitler 原传列表导致 `titlefx:` 标记写不上；已修；
- 未覆盖：20 句压力、宿主手改样式后的漂移检测、冲突面板的真实 UI 点按。

## 一、这次实际加了什么

### 1. 标题层的完整参数

命令：`title.layer_list --params [--keyframes] [--at <frame|timecode>]`

- 每个文本/形状层除 `layer/kind/name/visible/text|shape` 外，新增 `params`。
- `params` 是该时刻的**有效参数**，包含字体、字号、颜色、粗斜体、对齐、位置、描边、阴影、背景、字距、行距等；值的形式就是 `title.layer_set --set` 接收的 `key=value`。
- `--keyframes` 返回每个可动画参数的绝对时间线帧关键帧（`at/value/interp`），隐含 `--params`。
- `--at` 默认读剪辑起点，可读剪辑中任意时刻的动画值。

源码：`src/app/commands/GeneratorCommands.cpp:285`（`layerParamsJson`）、`:313`（`runLayerList`）；规格 `docs/behavior-spec.md:3941`。

这替代了此前报告里的 `title.get` 需求。注意两点：

- 它返回“有效值”，不是“模板里写了什么”。对重绘足够，对反推模板覆盖关系不够。
- 返回值可能很大，尤其是带 `--keyframes` 的多层标题；只应在核对、接管、排障时读，不要每次发布都全量读。

### 2. 播放头、选择与撤销位置

命令：`session.info`

live 模式下新增：

- 活动时间线名与帧率；
- `playhead {frame, timecode}`；
- `selection {clips:[{id,name,track,start,end}], tracks, currentClip}`；
- `undo {index,count,undoText,redoText}`。

file 模式仍只返回 `mode=file` 和空工程，不提供这些状态。

源码：`src/app/commands/ProjectCommands.cpp:130`（`runSessionInfo`）；规格 `docs/behavior-spec.md:3942`。

它解决了“读当前状态”，但没有解决“知道状态变了”：

- 没有事件推送；客户端仍要轮询。
- `session.info` 不能移动播放头，也不能改变选择；只能读。
- 选择里的字幕 cue 会显示为 `ST1`，但标题剪辑仍按 V 轨显示。

### 3. 原生字幕轨与 cue

命令：

- `subtitle.track_list`
- `subtitle.cue_list [track] [from] [to]`
- `subtitle.cue_add`（没有字幕轨时自动建 ST1）
- `subtitle.cue_set`（文本、起止、时长、启用）
- `subtitle.cue_delete`

行为要点：

- cue 是 `ClipKind::Subtitle` 剪辑，时间是 `[start, end)`。
- 同一轨同一时间只能显示一个 cue；`cue_add` / `cue_set` 遇到重叠会拒绝，不会自动挪位。
- `cue_add` 默认长度 3 秒；不传 `track` 时用 ST1。
- `ownStyle` 只可读，不能经 MCP 设置样式、位置或字体。
- 没有 `subtitle.track_add/delete`，也没有轨道级语言/启用/锁定写命令；`track.list/add/set` 仍只管 V/A 轨。

源码：`src/app/commands/SubtitleCommands.cpp:110`；规格 `docs/behavior-spec.md:3943`。

这意味着原生字幕可以作为“纯文本字幕轨”使用，但不能承载 KeyTitler 的模板化字幕：没有逐条样式，没有多层，没有底板/人名条，默认也不支持动画，且 MCP 不能建第二条字幕轨。

### 4. 批处理与撤销

命令：

- `batch.run steps=[{command, arguments}, ...]`
- `undo.info [limit]`
- `undo.undo [steps] [expect]`
- `undo.redo [steps] [expect]`

批处理约束：

- 最多 200 步；空数组拒绝。
- 一个 batch 在窗口里是一个 undo step；任一步失败，整批不保留，错误信息会指出第几步、哪个命令。
- 步骤不能包含 `batch.run`、保存、选择时间线、渲染、创建工程、远程不允许的命令。
- 步骤之间不能引用前一步 `result` 里新生成的 id；没有变量/占位符机制。
- 文件模式下整批只保存一次，失败则不保存。

撤销：

- 仅 live 模式有历史；file 模式无 undo。
- `undo.info` 可列最近 200 步、当前 index、下一步 undo/redo 的文本。
- `undo.undo/redo` 的 `expect` 必须与下一步文本完全一致，否则 `undo_mismatch` 且不改动。

源码：`src/app/commands/SessionCommands.cpp:42`（`runBatch`）、`:79`（`runUndoInfo`）、`:94`（`undo/redo`）；规格 `docs/behavior-spec.md:3944-3945`。

### 5. 仍未做

规格 `docs/behavior-spec.md:3946` 明确列出：

- change feed（客户端仍轮询 `session.info`）；
- `clip.duplicate`；
- `track.delete` / `track.move`。

另外没有：字幕轨增删/样式、标题预设注册、自动换行/富文本、合成命令。此前报告里的这些缺口没有变化。

## 二、对 KeyTitler 的实际影响

KeyTitler 当前仍是“本地文档 + Title 剪辑发布”：

- 发布：`title.add` → `title.layer_add` → `title.layer_set` / `keyframe.set`，逐条建、逐层改；`_Session.call` 直接发命令（`timing/titlefx_timing/publish.py:506`）。
- 核对：`inspect_host` 只比存在性、时间、文本、卡片字段；样式明确不在核对范围（`publish.py:301`）。
- 接管：`adopt_titles` 用 `clip.list` + `title.layer_list` 的文本/可见性重建 cue，样式靠模板重绘（`publish.py:204`）。
- 宿主连接：`session_info` 只在握手时读一次，之后不跟踪播放头/选择（`kino.py:132`、`ui.py:2799`）。

### 能力采用判断

| 能力 | 采用 | 原因 |
| --- | --- | --- |
| 标题层完整参数 | **是，先只读核对** | 能发现宿主手改、验证发布、接管时少丢样式；全量反推模板要另做映射，先不承诺 |
| 播放头/选择/撤销 | **是** | “在宿主当前帧新建”“定位选中的标题”“撤销位置保护”都可落地；事件仍轮询 |
| 批处理 | **是，更新与清理先用** | 已有 id 的层参数/关键帧/删除可批量；创建仍需单步，不能宣称整次发布一步 |
| 原生字幕 cue | **不作为路线；仅保留按需纯文本导出** | 无样式、无多轨管理、重叠拒绝、默认不支持动画；不能替代模板字幕，也不是 KeyTitler 的必需接口 |
| 撤销命令 | **是，做保护而非自动回滚** | `expect` 可防误撤销；跨多次创建仍无法可靠一键回滚 |
| 事件推送 | **暂缓** | 上游未做；轮询 `session.info` 足够 |
| clip 复制/轨道删移 | **暂缓** | 上游未做；清理能力仍受限 |
| 原生字幕样式/多轨 | **暂缓** | 上游命令面没有；强行用会丢 KeyTitler 的模板能力 |

## 三、适配方案

### 阶段 1：读回与核对（优先级最高，风险最低）

目标：发布后能证明“宿主上的结果和文档一致”，并能发现用户在宿主里手改了样式。

改动点：

1. `kino.py` 增加 `title_layers(clip, params=True, keyframes=False, at=None)` 包装；`publish.read_title_layers` 保持只读文本的轻量路径，另加 `read_title_style`。
2. 发布成功后，对每句/每张卡读一次 `title.layer_list --params`，把关键字段归一化成指纹，存到 `Cue.pub["host_style"]` / 卡片 `sig` 旁的轻量字段。不要存整份参数，避免 sidecar 膨胀。
3. `inspect_host` 扩展“样式”一类差异：字体、字号、颜色、对齐、位置、描边、阴影、背景、可见性。差异只报告字段，不自动改文档。
4. 差异处理分两种：
   - “保留宿主样式”：把宿主值写成该对象的局部覆盖/自定义模板快照；
   - “按模板重绘”：维持现有发布，覆盖宿主改动。
5. `adopt_titles` 先只把宿主参数作为**只读参考**显示，不直接反推共享模板；反推映射单独做，避免把一套宿主参数写坏所有同模板字幕。

验收：

- 发布后立即核对，0 误报；
- 在宿主改一个字号/颜色，`inspect_host` 能报出具体字段；
- 关掉 KeyTitler 再打开，仍能凭 sidecar 指纹发现宿主漂移。

风险：

- 参数键与 KeyTitler 模板字段不是一一对应，先做“关键字段”而不是全量；
- 颜色、位置、对齐的表示可能随宿主版本变，指纹要容错；
- `--params` 有成本，只在发布后/核对时读，不放进每条命令的热路径。

### 阶段 2：宿主上下文（小改动，体验明显）

目标：不再要求用户“回打轴台再定位”，但不抢宿主控制权。

改动点：

1. 连接后启动一个低频 `session.info` 轮询（1 秒；窗口不活跃/发布中暂停），缓存 `HostContext`。
2. 界面显示当前宿主播放头/选中剪辑；提供两个显式动作：
   - “在宿主当前帧新建字幕/卡片”：用 `playhead.frame` 减 `document.anchor`，按当前 fps 换算；超出范围时提示，不静默夹取。
   - “定位当前选中的标题”：用 `selection.clips` 的 id 映射到 cue/card，选中列表行；不自动 seek 宿主。
3. “跟随宿主”做成可选开关；默认关闭，避免用户点时间线时打轴台跳来跳去。
4. 发布前记录 `undo.info` 的 `index/text`，发布后显示“本次发布在宿主撤销栈的位置”；不自动 undo。

验收：

- 在宿主把播放头移到 00:00:10:00，点“在当前帧新建”，新 cue 起点与宿主帧一致（允许 1 帧内）；
- 选中一个已发布标题，点“定位”，列表选中对应句，宿主选择不变；
- 轮询断开/非 live 模式时，按钮禁用并说明原因。

### 阶段 3 的后续扩展（本轮只做了文本更新批量）

目标：把更多“更新已有对象”操作合并，并视需要加撤销保护。

不要把 `_Session.call` 直接全局替换成 batch；先做一层操作计划：

1. 已有 `_Session.batch()`；可继续把 `keyframe.set/delete`、`clip.delete`、样式写回纳入步骤收集。
2. 对**已有 id** 的操作批量执行：
   - `title.layer_set`（文本、可见性、样式）；
   - `keyframe.set/delete`；
   - `clip.remove`（清理旧剪辑/旧底板）；
   - 标记/改名（`clip.set`）。
3. 按 200 步切块；每块一个 `batch.run`，记录块数、每块首尾操作。失败时该块整体回滚，已成功的块保留；随后走现有清理逻辑，不留下半套新对象。
4. **创建仍单步**：`title.add` / `title.layer_add` 返回的 id 不能在同批后续步骤里引用；创建后再用 batch 做样式/关键帧。不要把“整次发布一步撤销”写进承诺。
5. 撤销保护：
   - 发布前 `undo.info`，记录 `index` 与下一步 `undoText`；
   - 发布后记录实际产生的 batch 步数与创建步数；
   - 只有**本次发布没有创建新剪辑**、且当前 `undo.index` 仍等于记录值、下一步文本仍是 `Assistant: batch run` 时，才提供“撤销本次发布”；
   - 用 `undo.undo steps=N expect="Assistant: batch run"`；不匹配就拒绝并提示宿主已有其他编辑；
   - 有创建步的发布不提供一键撤销（创建步的 undo 文本各不相同），只显示撤销栈位置；清理走既有的“删除已创建对象”路径，删除本身可批量。
6. 清理仍受上游限制：没有 `track.delete/move`，空轨无法经 MCP 删除；文档里要如实说明。

以下验收是后续扩展目标，本轮尚未实现：

- 1000 个层参数更新切成 5 个 batch，宿主撤销栈只增加 5 步；
- 人为让第 3 块某步失败：该块无残留，前 2 块保留，报告指出失败步骤；
- 仅更新、无创建的发布可一键撤销；有创建的发布不显示该动作；
- 发布后用户在宿主改别的，点“撤销本次发布”被拒绝，不误撤销用户编辑；
- 本轮 824 项自检通过（已覆盖文本批量与旧宿主回退）。

## 1.16.1 下工作流是否已经稳定

结论：**对 KeyTitler 当前“本地文档 → 显式发布 → 轻对账”的工作流，1.16.1 已经够用，可以冻结上游接口诉求。**
前提是真机 1.16.1 验证命令行为；本判断基于源码与假宿主，真机未验的部分仍按边界处理。
读回、宿主上下文、批量更新三条最关键的能力都已落地；剩下的接口缺口要么不进入这条工作流，要么有可接受的本地绕行。

| 能力 | 现状 | 对工作流的影响 |
|---|---|---|
| 标题参数读回 | 有 `title.layer_list --params` | 已能做样式核对与显式写回 |
| 播放头/选择/撤销位置 | 有 `session.info`、`undo.info` | 1 秒轮询足够；没有事件推送，但单机操作不阻塞 |
| 批量更新 | 有 `batch.run` | 文本、样式、标记已合并；创建/改时间仍单步，可接受 |
| 原生字幕轨 | 只支持纯文本，无样式、无动画、无第二条轨 | 不进入模板字幕工作流；不作为路线 |
| 删除/移动轨道 | 没有命令 | 发布残留空轨需要用户在宿主里隐藏/删除；不影响内容正确性 |
| 复制剪辑 | 没有命令 | 重建比复制更符合“文档为准”，不是瓶颈 |
| 自定义标题预设注册 | 没有命令 | KeyTitler 自己管模板，不需要宿主注册 |
| 事件推送 | 没有 | 只在多端并发或超大工程时才明显；当前不做 |

因此不再向上游提“字幕轨寻址、脚本批量、复制/删轨、预设注册”等要求；已有的上游 issue 也不追加。只有真机验证发现**命令行为与 1.16.1 源码不一致**时，才按 bug 反馈，不再按能力缺口提需求。

### 阶段 4：原生字幕纯文本导出（可选，非路线；默认不做）

定位：只在用户明确要“把文本交给宿主原生字幕”时提供单向导出；不是 KeyTitler 的工作流刚需，也不做成主渲染路径。原生 SRT 轨默认不支持动画，不能承载模板字幕的动画与多层样式。

1. **导入**：`subtitle.track_list/cue_list` → 按时间/文本生成 KeyTitler cue；时间减 `anchor`，保留文本；说话人、样式无来源，留空。
2. **重叠处理**：原生一条轨不允许重叠，KeyTitler 可能有多 lane。导入时按区间图着色分配到 lane；一条轨内重叠无法完整导入时，明确报告丢弃/合并了哪些，不静默改时间。
3. **导出**：只在一个显式动作里写 ST1：先 `subtitle.cue_list` 找现有 cue，删除或覆盖；用 `subtitle.cue_add` 逐条写。导出的是“纯文本字幕轨”，不是模板字幕。MCP 没有关闭字幕轨的命令，ST1 会和 Title 字幕重影；导出后必须提示用户在宿主里手动隐藏该轨，不能假装能自动处理。
4. 不做的：用原生字幕替代 Title 发布、给 cue 设样式、自动建 ST2、把 cue 当模板图层。

验收：

- 导入 → 文档 cue 文本/时间与宿主一致（±1 帧）；
- 导出 → 宿主 ST1 的 cue 数量/文本/时间正确，重叠被拒绝时有明确报告；
- 原有 Title 字幕发布不受影响。

## 四、优先级与工作量

| 阶段 | 内容 | 收益 | 风险/工作量 |
| --- | --- | --- | --- |
| 1 | 标题参数读回、样式核对、漂移提示 | 高 | 低；主要是映射与误报控制 |
| 2 | 播放头/选择、当前帧新建、定位选中 | 中高 | 低；轮询与 UI 状态 |
| 3 | 批量更新、撤销保护 | 高 | 中高；要拆发布执行层，创建仍单步 |
| 4 | 原生字幕纯文本导出（可选） | 低 | 中；重叠、单轨、无样式、无动画，收益有限 |

建议顺序：1 → 2 → 3；第 4 项不排期，只有用户明确需要纯文本交付时再做。阶段 1 和 2 不改发布主链路；阶段 3 只覆盖“更新已有剪辑”的路径。

## 五、验证方式

1. **假宿主单元测试**：按上游 `tests/app/test_assistantapi.cpp` 的返回形状构造 `title.layer_list --params`、`session.info`、`batch.run`、`undo.info` 假响应；断言 KeyTitler 发出的参数、分块、失败处理。
2. **真机 1.16.1 集成**：发布 20 句 + 2 张卡；读回参数与期望比对；在宿主手改字号/颜色，确认核对能报出；发布后 undo.info 位置正确。
3. **回归**：现有 824 项自检；本轮已覆盖文本批量与旧宿主回退，自动撤销保护、字幕重叠导入仍未做。
4. **性能**：500 句发布时记录命令数、batch 块数、总耗时、sidecar 大小变化；确认 `--params` 只在核对时调用。

## 六、仍建议向上游提的点

不是这次必须做，但会影响后续上限：

- `batch.run` 支持引用前一步返回的 id（变量/句柄），否则创建类操作无法真正一步完成。
- 字幕轨的 `track_add/delete/set` 与 cue 样式写入——仅当以后确实要做纯文本导出再提；它不是 KeyTitler 当前的能力刚需。
- change feed（`events.next` 或 SSE）；轮询 `session.info` 可用，但不是联动方案。
- `clip.duplicate` 与 `track.delete/move`；清理和重排仍不完整。

KeyTitler 不应把“全量原生字幕工作流”或“整次发布一步撤销”作为对外承诺；原生字幕只保留可选的纯文本导出。

## 七、2026-12-20 复核：1.16.2 ~ 1.17.3（HEAD `048dd43b`）

基线：Kinoklip `de761d03`（1.16.1）→ `048dd43b`（1.17.3，282 commits）。

- **命令层无新增**：命令名仍 83 个（无增删）；`title.*` / `session.info` / `batch.run` / `undo.*` /
  `subtitle.*` 的参数没有变化。
- **插件 API 无变化**：`PresetRecipe` 占位符仍是 `$clip/$start/$end/$duration/$playhead/$last_effect`（无 `$last_clip`），
  `ScriptRunner` 仍无 argv；`PluginManifest` 无 API 2（第二输入 / multi-pass 仍 roadmap `- [ ]`）。
  diff 仅：Windows `python` 查找（`ScriptRunner.cpp`）与 plugin probe 的坏插件容错（`ProbeFailure.h` 等）。
- **命令层代码差异只有三处，对 titlefx 都无收益**：
  1. `transition.add/set` 的 overlap 模式语义（`TransitionCommands.cpp`；titlefx 不发 `transition.*`）；
  2. `.kinoklip` 输出名防误写（`Command.cpp`，file/CLI 模式）；
  3. `plugin.copy_builtin` 的 CRLF 归一（`PluginCommands.cpp`）。
- 发布说明 1.16.2–1.17.3 集中在 UI、特效/转场、追踪、Inspector 预设、性能与导出；
  `docs/behavior-spec.md` 235.7 仍列 change feed / `clip.duplicate` / `track.delete|move` 未做。

结论：**本轮没有 titlefx 可借用的新能力**；维持 1.16.1 已接入的读回 / 宿主上下文 / 批量更新 / 撤销位置记录即可。
本文件列出的“阶段 3 未做项”（`keyframe.delete`/`clip.delete` 批处理、自动撤销保护）与“阶段 4 可选原生字幕导出”
是 titlefx 自己的后续项，不因本轮上游更新而改变。
