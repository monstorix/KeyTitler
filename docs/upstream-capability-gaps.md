# 上游能力缺口分析：Kinoklip 对 KeyTitler 的缺口

日期：2026-12-06

基线：

- Kinoklip：`f5eb82ca`（2026-12-06 工作区）
- KeyTitler：`edb256a`（自检 802 项通过）

这份报告只列“Kinoklip 当前架构已经具备、但控制层没有暴露”的能力缺口，供向上游提 Ideas。
不把 KeyTitler 自己的模板、打轴、图文卡业务模型算作宿主缺口，也不建议上游吸收这些模型。

## 判定标准

一条能力进入本清单，需要同时满足：

1. Kinoklip 内部已有对应模型、渲染或编辑实现；
2. 控制层（MCP / 命令注册表）没有对应命令、事件或可读字段；
3. KeyTitler 在真实工作流里已经因此绕路（解析工程文件、轮询、字符数折行、用 Title 剪辑模拟字幕等）；
4. 补上后不要求宿主理解 KeyTitler 的业务概念。

## 一页结论

| 优先级 | 缺口 | 宿主已有基础 | KeyTitler 当前绕法 | 预估 |
| --- | --- | --- | --- | --- |
| P0 | `title.get`：读回标题层完整参数 | `ClipData::title`、`ParamSet`、`paramValueJson` | 只能读层文本/形状；样式靠文档自己记，或解析工程文件 | S |
| P0 | `session.state`：播放头与选中对象 | 播放头、选择集在 UI/控制器内 | 只能猜当前帧；新建卡/接管无法跟随编辑位置 | S |
| P0 | 事件订阅：工程/选择/播放头变化 | 宿主内部有信号与刷新 | 每 1.5 秒轮询 `track.list`/`clip.list` | M |
| P0 | 通用批量事务：一次撤销步执行多条命令 | 命令层已按一次调用一个撤销步；插件 preset 已能整批一个撤销步 | 500 句发布产生数千条命令、数千个撤销步 | M |
| P0 | 字幕轨可寻址：`track.list/add` 与 `clip.add` 支持字幕轨 | `TrackType::Subtitle`、`ClipKind::Subtitle`、SRT/VTT、字幕剪辑 | 用 Title 剪辑模拟字幕，放弃原生字幕轨 | L |
| P1 | `clip.duplicate`：复制标题/图形剪辑 | 内部复制粘贴、标题层与关键帧完整 | 重新 `title.add` 再逐层重建 | S |
| P1 | `track.delete` / `track.move` | 轨道模型与轨道列表 | 只能加轨/改名，发布残留轨无法清理 | S |
| P1 | 标题自动换行 / 文本框 | `TitleRenderer` 已有逐行排版、对齐、行距 | 发布器按字符数硬折行 | M |
| P2 | 自定义 title preset 注册/导出 | 内置 title preset 与参数默认值 | 自管模板 JSON，宿主 Inspector 不认识 | M |
| P2 | 插件注册 MCP 工具/面板 | 插件已有 effect/transition/preset/script | 只能外部进程连 MCP | L |
| P2 | `project.open/close`、`undo/redo` 命令 | 工程与撤销栈 | 只能对当前工程操作，失败发布无法整体回滚 | M |

不建议提：内置转写/自动字幕、合成节点命令、富文本/逐词动画、把打轴/模板模型放进宿主。原因见第七节。

## 二、P0：读回与就地编辑

### 1. `title.get`

现状证据：

- 命令注册表只有 `title.add/set/layer_list/layer_add/layer_remove/layer_move/layer_set`，没有 `title.get`。
- `layerJson`（`src/app/commands/GeneratorCommands.cpp:212`）只返回 `layer/index/kind/name/visible`，文本层加 `text`，形状层加 `shape`。
- 标题的字体、字号、颜色、坐标、描边、背景、滚动等都在 `ClipData::title` 的 `ParamSet` 里；特效侧已有 `paramValueJson` 能把参数和关键帧读出来，标题侧没有复用。

KeyTitler 卡点：

- 接管宿主上已有的标题时，只能读层文本，读不到样式，只能按文档模板重绘。
- 做“就地编辑”时，无法判断宿主上的标题是否被用户改过字号/颜色/位置。
- 深读只能 `project.save` 后解析工程 JSON，代价高且依赖工程格式。

Idea 提法：

> Add a read-only `title.get` command. Given `clip=<id>`, return the title's layers with the same parameter serialization as `paramValueJson` (values plus optional keyframes), including text, font, size, color, position, outline, background, scroll and shape parameters. This lets external tools adopt or inspect an existing title without parsing the project file.

验收：

- `title.get` 不产生撤销步；
- 返回的参数可直接传给 `title.layer_set`，渲染结果一致；
- 可选 `keyframes=true` 返回 `keyframe.list` 同等结构。

### 2. `session.state`（播放头 + 选中对象）

现状证据：

- `project.info` 只返回工程设置、时间线、素材数量（`ProjectCommands.cpp:248`）。
- `session.info` 只返回 file/live 模式和当前工程（`ProjectCommands.cpp:236`）。
- 控制层没有 `playhead.get`、`selection.get` 或等价命令。

KeyTitler 卡点：

- “在当前帧新建字幕/图文卡”只能取本机上次已知位置，无法跟随用户在 Kinoklip 里移动播放头。
- 接管、插入新段、拖拽后定位都缺少“用户现在选了什么”的上下文。

Idea 提法：

> Add a read-only `session.state` command returning `playhead` (frame and timecode), `selection` (selected clip ids and tracks), and the active `timeline` id/name. In file mode return nulls. It should be cheap enough to poll a few times per second.

验收：live 模式下与 UI 播放头/选择一致；不改变工程；不需要新的 MCP 传输。

### 3. 事件订阅

现状证据：

- MCP 只实现请求/响应和 `notifications/progress`；`McpServer::setNotifier` 仅在工具执行中发进度。
- 没有 resources/subscriptions，也没有 project/selection/playhead 变更通知。

KeyTitler 卡点：

- 外部标题扫描只能定时轮询；用户在宿主里改完标题，打轴台要等下一次扫描。
- 发布前的轻对账只能手动触发或发布时触发。

Idea 提法：

> Add a minimal event channel for live mode: `project.changed`, `selection.changed`, `playhead.changed` (throttled), delivered as MCP notifications or a long-poll `events.next` command. Events should carry ids and frames, not full project snapshots.

验收：订阅后不轮询也能在 100–200ms 内看到播放头/选择变化；不订阅时行为不变。

### 4. 通用批量事务

现状证据：

- 每条 MCP 命令一个撤销步。
- 插件 `presets` 可以把固定命令配方合成一个撤销步，但不能携带运行时参数；`scripts` 每条命令仍是一个撤销步（`docs/plugins/writing-plugins.md:334-414`）。

KeyTitler 卡点：

- 发布 500 句会产生约 2500 条命令、上千个撤销步；用户按一次 Ctrl+Z 只能撤回一小步。
- 发布失败时无法把整次发布作为一个可回滚事务。

Idea 提法：

> Add `batch.run`: execute an ordered array of `{command, arguments}` in one live-mode edit, returning per-command results, one undo step, stop-on-error by default. This is a general version of what plugin presets already do, but with runtime arguments.

验收：批量中的命令共享一次撤销；失败时按 `stopOnError` 决定回滚或继续；有数量上限和明确错误定位。

### 5. 字幕轨可寻址

现状证据：

- 宿主内部有 `TrackType::Subtitle`、`ClipKind::Subtitle`、`MediaItemKind::Subtitle`、SRT/WebVTT 解析与字幕剪辑。
- 但 `parseTrack` 只接受 `Vn/An`，并明确注释 “Subtitle tracks are not addressable”（`CommandSupport.h:22`）。
- `track.list` 只遍历 Video/Audio（`TrackCommands.cpp:33`）；`track.add` 只加空视频/音频轨；`clip.add` 不能把剪辑放到字幕轨。

KeyTitler 卡点：

- 只能用 Title 剪辑模拟字幕，无法复用宿主的字幕轨、字幕样式与字幕导出。
- 与宿主原生字幕工作流是两套对象，用户无法在两者间切换。

Idea 提法：

> Make subtitle tracks addressable from the command layer: `track.list` includes `S1`, `track.add type=subtitle`, and `clip.add`/a new `subtitle.add` accepts a subtitle track plus cues or an SRT/VTT file. Read back cue text, start/end and style. This lets external cueing tools write native subtitles instead of title clips.

验收：能创建字幕轨、写入多条 cue、读回并与 UI 一致；不要求宿主做自动转写。

## 三、P1：对象操作与排版

### 6. `clip.duplicate`

现状：没有命令；内部复制粘贴与标题层复制已存在。

卡点：复制一条带多层/关键帧的标题，只能 `title.add` 后逐层重建，慢且易丢参数。

Idea：`clip.duplicate clip=<id> at=<frame> track=<name>`，返回新剪辑 id，保留标题层、关键帧、特效、转场；一次撤销。

### 7. `track.delete` / `track.move`

现状：只有 `track.list/add/set/bounce`；没有删除或重排。

卡点：发布器创建的轨道无法清理；用户删掉字幕轨后，记录轨名失效只能整批重建。

Idea：`track.delete track=V3 [force]`（非空默认拒绝，`force` 明确删除内容）；`track.move track=V3 to=<index>`。两者各一次撤销。

### 8. 标题自动换行 / 文本框

现状：`TitleRenderer.cpp:332` 只按 `\n` 分行；每行独立排版，没有框宽、最大行数、省略号。

卡点：KeyTitler 发布器按字符数折行，遇到中英混排/标点/字体变化会不准；设计器也只能画字符数框。

Idea：

> Add optional text box parameters to title layers: `textWidth` (canvas fraction), `wrap` (`none|char|word`), `maxLines`, `ellipsis`. The renderer breaks lines inside the box and aligns each line; existing titles without these params keep current behavior.

验收：同一文本在 `textWidth` 内折行，`maxLines` 超出省略；不改变未设置参数的渲染。

## 四、P2：生态与工程控制

### 9. 自定义 title preset 注册/导出

现状：`title.add preset=` 只认内置 `text_title`、`title_lower_third_*`、`title_scroll`、`title_typewriter`、`title_text_box`；没有保存/导出/注册自定义标题预设的命令。

卡点：KeyTitler 的模板只能在打轴台内使用，宿主 Inspector 不认识；用户无法在 Kinoklip 里直接新建同款标题。

Idea：`title.preset.list/save/export/import`，允许工程级或用户级预设；`title.add preset=<custom>`。可先只做“工程级”，不做插件级。

### 10. 插件注册 MCP 工具/面板

现状：插件只有 effect/transition/preset/script；不能注册 MCP 工具、面板或菜单入口。

卡点：KeyTitler 只能作为外部进程连 MCP；无法在宿主内提供“打轴/图文卡”入口。

Idea（长期）：允许插件声明只读/编辑型 MCP 工具与简单面板，复用现有权限模型。短期不建议，因为会扩大插件安全面。

### 11. `project.open/close`、`undo/redo` 命令

现状：只能操作当前打开的工程；MCP 没有 undo/redo。

卡点：失败发布无法整体回滚；批处理无法切换到另一个工程。

Idea：`undo`/`redo` 至少暴露步数与描述；`project.open` 仅在 live 模式且用户确认后允许。优先级低于 P0。

## 五、已经具备、不要再提的能力

以下能力当前源码已有，避免把“历史缺口”当现状：

- 关键帧插值：`linear/easeIn/easeOut/easeInOut/smooth` 等（`KeyframeCommands.cpp:23`）。
- 已应用转场可读：`clip.list` 返回 `transitionIn/Out` 的类型与时长；`transition.set` 可按 clip/edge 改。
- 剪辑特效可读：`effect.stack` 返回特效实例、参数与是否有关键帧。
- 标记颜色/备注/时长：`marker.add` 支持 `color/note/duration`。
- 标题多图层、层复制、层排序、层可见性：`title.layer_*` 已具备。
- 标题滚动、Write On、Typewriter、下划线/删除线、背景、描边、阴影：渲染器已具备。
- 字幕文件解析：宿主内部已有 SRT/VTT（只是控制层不可寻址）。
- 批量固定配方：插件 `presets` 已能一个撤销步执行整批（缺的是运行时参数）。

## 六、建议提交顺序

1. `title.get`（最小、收益最大；接管/对账/就地编辑的前提）
2. `session.state`（播放头/选择；配合“当前帧新建”）
3. `batch.run`（发布不再污染撤销栈；实现可复用 preset 的批量基础设施）
4. 事件订阅（联动体验；协议改动较大，可后置）
5. 字幕轨可寻址（原生字幕工作流；需要定义 cue 负载与样式）
6. `clip.duplicate`、`track.delete/move`（小而独立，可并行）
7. 标题自动换行（渲染改动，需回归基线）
8. 自定义 title preset、插件工具、project.open/undo（生态与工程控制，长期）

## 七、不建议提的

- **内置转写/自动字幕**：产品方向大，且 KeyTitler 已把转写外置；宿主 roadmap 也把它列为 open/missing，不适合作为小切口 Idea。
- **合成/节点命令**：KeyTitler 不程序化搭节点图；现有 composition 引用已够用。
- **富文本 / 逐词逐字动画**：渲染与编辑成本高；KeyTitler 可用多图层 + 关键帧近似。
- **把打轴/模板/图文卡模型放进宿主**：会让宿主理解 KeyTitler 的业务概念，违背“宿主负责画面、打轴台负责时间与文字”的边界。
- **拖放/选择事件本身**：如果要做，统一放进“事件订阅”，不要单独要求宿主为外部应用实现拖放协议。

## 八、给上游的 issue 拆分建议

每个 Idea 单独开 issue，标题用“能力 + 场景”，正文固定四段：

1. 现在能做什么（引用当前命令/源码）；
2. 缺什么（具体命令/字段/事件）；
3. 为什么现有替代方案不够（性能、正确性、工程格式依赖）；
4. 最小验收（命令示例、返回结构、是否产生撤销步）。

第一批建议只开三个：`title.get`、`session.state`、`batch.run`。这三个都不改变宿主的产品边界，且能直接解锁“接管/就地编辑/大发布”。
