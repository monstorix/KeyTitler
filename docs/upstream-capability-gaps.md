# 上游能力缺口分析：Kinoklip 的 MCP 控制面缺口

日期：2026-12-06

基线：

- Kinoklip：`f5eb82ca`
- KeyTitler：`edb256a`（自检 802 项通过）

KeyTitler 是**通过 MCP 在外围控制 Kinoklip** 的项目：它不嵌入宿主，不注册宿主面板，也不修改宿主源码。
因此这份报告只讨论一件事：

> Kinoklip 内部已经有的能力，MCP 还缺哪个命令、字段或通知。

不讨论渲染器改造、插件架构扩展、宿主 UI 新功能，也不要求上游吸收 KeyTitler 的模板/打轴模型。

## 一、先回答“为什么在 roadmap 之外还值得做”

上游 roadmap 记录的是**编辑器的功能路线**；MCP 是**控制面/集成面**。两者不是同一张待办表。
控制面缺口即使不在 roadmap 上，也有独立价值：

1. **外部工具生态的入口价值**
   MCP 是 Kinoklip 对外的可编程接口。每多一个外部工具（打轴、字幕、图文卡、新闻生产、批量质检），就多一类用户把 Kinoklip 放进既有工作流。控制面不完整，生态只能停在“演示”。

2. **避免外部工具解析工程文件**
   现在读不到标题样式时，KeyTitler 只能 `project.save` 后解析工程 JSON。这会和工程格式强耦合，宿主每次改序列化都可能静默破坏外部工具；`title.get` 这类只读命令能把耦合降为稳定契约。

3. **边际成本低**
   本报告列的缺口，宿主内部都已有模型或实现：标题参数、播放头/选择、撤销事务、字幕轨、轨道对象、复制粘贴。多数只是**命令注册与 JSON 序列化**，不需要新 UI、新数据模型或新编辑器功能。

4. **可测试、可自动化**
   批量事务、读回、状态查询让外部工具可以写确定性回归测试；也让 agent/CI 能在不打开 GUI 的情况下验证编辑操作。这对宿主自身的命令层测试同样有利。

5. **不增加宿主的维护面**
   这些请求不要求宿主理解“打轴”“模板”“图文卡”，只要求把已有对象读写清楚。反过来，若长期缺位，每个外部工具都会各自发明一套工程解析器，维护成本最终仍会回到宿主生态。

一句话：**roadmap 管“编辑器还能做什么”，这份清单管“外部程序能不能可靠地做同一件事”。**

## 二、总表（只列 MCP 面）

| 优先级 | MCP 缺口 | 宿主已有基础 | 最小 MCP 变更 | KeyTitler 当前绕法 |
| --- | --- | --- | --- | --- |
| P0 | 读回标题完整参数 | `ClipData::title`、`ParamSet`、参数序列化 | 新增只读 `title.get` | 只能读层文本；样式靠文档记录或解析工程 |
| P0 | 播放头/选择状态 | 播放头、选择集在控制器内 | 新增只读 `session.state` | 只能猜当前帧/选中对象 |
| P0 | 批量事务 | 命令层已有撤销事务；插件 preset 已能整批一个撤销步 | 新增 `batch.run`（数组命令） | 500 句发布 = 数千命令/撤销步 |
| P0 | 字幕轨寻址 | `TrackType::Subtitle`、`ClipKind::Subtitle`、SRT/VTT | `track.list/add` 与 `clip.add/list` 支持字幕轨 | 用 Title 剪辑模拟字幕 |
| P1 | 事件通知 | 宿主内部有刷新信号 | 新增长轮询 `events.next`（可选通知） | 每 1.5 秒轮询 `track.list/clip.list` |
| P1 | 复制标题/图形剪辑 | 内部复制粘贴、层与关键帧 | 新增 `clip.duplicate` | `title.add` 后逐层重建 |
| P1 | 删除/移动轨道 | 轨道模型与轨道列表 | 新增 `track.delete`、`track.move` | 只能加轨/改名，残留轨无法清理 |
| P2 | 撤销/重做控制 | 撤销栈 | 新增 `edit.undo/redo`（带步数） | 失败发布无法整体回滚 |

这些全部是 MCP 命令/字段级变更，不需要改渲染器、插件系统或宿主 UI。

## 三、P0 逐项

### 1. `title.get`：读回标题完整参数

现状证据：

- 命令只有 `title.add/set/layer_list/layer_add/layer_remove/layer_move/layer_set`，没有 `title.get`。
- `layerJson`（`src/app/commands/GeneratorCommands.cpp:212`）只返回 `layer/index/kind/name/visible`，文本层加 `text`，形状层加 `shape`。
- 标题参数实际都在 `ClipData::title` 的 `ParamSet` 里；特效侧已有参数序列化（`effect.stack` 返回参数与 keyframed），标题侧没有对应读命令。

最小 MCP 提案：

```json
{
  "command": "title.get",
  "arguments": {"clip": 123, "keyframes": true}
}
```

返回：

```json
{
  "clip": 123,
  "layers": [
    {
      "layer": 0, "index": 0, "kind": "text", "name": "字幕",
      "visible": true,
      "params": {"text": {"value": "..."}, "size": {"value": 52}},
      "keyframes": {"layerOpacity": [{"at": 100, "value": 0, "interp": "linear"}]}
    }
  ]
}
```

约束：

- 只读，不产生撤销步；
- 复用现有参数序列化，不新增参数模型；
- 可选 `keyframes`，默认不带，避免大响应；
- 返回值可直接喂给 `title.layer_set`，渲染一致。

为什么值得在 roadmap 外做：

- 外部工具能“接管/就地编辑”已有标题，而不是删除重绘；
- 不再依赖 `project.save` 解析工程文件；
- 为宿主自身增加可回读、可回归的标题状态契约。

### 2. `session.state`：播放头与选择

现状证据：

- `project.info` 只返回工程设置、时间线、素材数量（`ProjectCommands.cpp:248`）。
- `session.info` 只返回 file/live 模式和当前工程（`ProjectCommands.cpp:236`）。
- 没有 `playhead.get`、`selection.get` 或等价命令。

最小 MCP 提案：

```json
{"command": "session.state"}
```

```json
{
  "mode": "live",
  "timeline": {"id": 1, "name": "Timeline 1"},
  "playhead": {"frame": 1234, "timecode": "00:00:41:09"},
  "selection": {"clips": [55], "tracks": ["V2"]}
}
```

约束：

- 只读；
- file 模式返回 `null` 播放头/选择；
- 响应小，可 2–5 次/秒轮询；
- 不要求事件推送也能先用。

为什么值得在 roadmap 外做：

- “在当前帧新建字幕/图文卡”不再靠猜；
- 外部工具能跟随用户在宿主里的操作位置，而不是要求用户回到外部工具再定位。

### 3. `batch.run`：一次撤销步执行多条命令

现状证据：

- 每条 MCP 命令一个撤销步；
- 插件 `presets` 已能把固定命令配方合成一个撤销步，但不能携带运行时参数；
- 插件 `scripts` 每条命令仍是一个撤销步（`docs/plugins/writing-plugins.md:334-414`）。

最小 MCP 提案：

```json
{
  "command": "batch.run",
  "arguments": {
    "stopOnError": true,
    "commands": [
      {"command": "title.add", "arguments": {"track": "V2", "at": 0, "duration": 40, "text": "..."}},
      {"command": "title.layer_add", "arguments": {"clip": "$0.clip.id", "kind": "text"}}
    ]
  }
}
```

返回：

```json
{
  "results": [{"ok": true, "result": {"clip": {"id": 900}}}, {"ok": true, "result": {"layer": 1}}],
  "undoSteps": 1
}
```

约束：

- 复用现有命令注册表与校验器，不新增“批量专用”语法；
- 整批一个撤销步；`stopOnError` 默认 true；
- 支持引用前一条结果（如上例 `$0.clip.id`）或至少支持预分配 id；
- live 模式优先；有数量上限与明确错误下标。

为什么值得在 roadmap 外做：

- 500 句发布从“数千个撤销步”变成 1 个；
- 失败可整批回滚，不再留下半成品；
- 减少 RPC 次数，降低外部控制延迟。

### 4. 字幕轨寻址

现状证据：

- 宿主内部已有 `TrackType::Subtitle`、`ClipKind::Subtitle`、`MediaItemKind::Subtitle`、SRT/WebVTT 解析与字幕剪辑。
- 但 `parseTrack` 只接受 `Vn/An`，并明确注释 “Subtitle tracks are not addressable”（`CommandSupport.h:22`）。
- `track.list` 只遍历 Video/Audio（`TrackCommands.cpp:33`）；`track.add` 只加空视频/音频轨；`clip.add` 不能把剪辑放到字幕轨。

最小 MCP 提案（分两步，避免一次改太多）：

1. **只读先通**：`track.list` 返回 `S1` 等字幕轨；`clip.list track=S1` 返回字幕剪辑及 cue 摘要。
2. **写入再通**：`track.add type=subtitle`；`clip.add track=S1` 接受 `cues` 数组（或 `subtitle.add`）。

```json
{
  "command": "clip.add",
  "arguments": {
    "track": "S1",
    "at": 0,
    "cues": [
      {"start": 0, "end": 30, "text": "第一句"},
      {"start": 30, "end": 60, "text": "第二句"}
    ]
  }
}
```

约束：

- 只暴露现有字幕轨/字幕剪辑，不要求宿主新增字幕编辑器；
- 不做自动转写；
- 样式可选：先只读写文本与时间，样式沿用宿主默认。

为什么值得在 roadmap 外做：

- 外部打轴工具可以写原生字幕轨，而不是用 Title 剪辑模拟；
- 与宿主字幕 UI、SRT/VTT 导入导出天然互通；
- 避免“字幕在宿主里是一套、在外部工具里是另一套”的长期分裂。

## 四、P1/P2：仍然只动 MCP

### `clip.duplicate`

- 现状：没有命令；内部复制粘贴、层与关键帧复制已存在。
- MCP：`clip.duplicate {clip, at, track}` → 新 clip id；保留标题层、关键帧、特效、转场；一次撤销。
- 价值：复制带多层/关键帧的标题不必逐层重建，外部工具不会因重建丢参数。

### `track.delete` / `track.move`

- 现状：只有 `track.list/add/set/bounce`。
- MCP：`track.delete {track, force?}`（非空默认拒绝）；`track.move {track, to}`（索引/相邻轨）。
- 价值：发布器可以清理自己创建的轨道；用户删轨后外部工具能恢复一致状态。

### `events.next`（长轮询）

- 现状：MCP 只有请求/响应和 progress；没有工程/选择/播放头通知。
- MCP：`events.next {after, timeout_ms}` 返回变更列表；不需要改 MCP 协议或宿主 UI。
- 价值：替代 1.5 秒轮询；外部工具能近实时跟随。
- 这是“命令”，不是“架构改造”，可作为 `session.state` 的后续优化。

### `edit.undo/redo`

- 现状：撤销栈在宿主内，MCP 没有控制命令。
- MCP：`edit.undo {steps}` / `edit.redo {steps}`，返回步数与描述。
- 价值：失败发布可整体回滚；批量操作可原子化。
- 注意：这是控制语义变更，优先级低于 P0；只建议暴露已有栈，不要求新历史模型。

## 五、明确不建议放进这轮 MCP Ideas

| 方向 | 为什么不建议 |
| --- | --- |
| 标题自动换行/文本框 | 这是 `TitleRenderer` 的排版功能，不是 MCP 接口；会引入渲染与参数模型变更。应作为独立的“渲染特性”讨论，不要混进控制面请求。 |
| 自定义 title preset 注册/导出 | 涉及预设持久化、命名空间与 UI；KeyTitler 的模板 JSON 已能自管，宿主不必吸收。 |
| 插件注册 MCP 工具/面板 | 扩大插件安全面与宿主架构；KeyTitler 作为外部 MCP 客户端已够用。 |
| `project.open/close` | 涉及工程生命周期与安全边界，不是单纯读接口。 |
| 内置转写/自动字幕 | 产品方向大，且 KeyTitler 已把转写外置；上游 roadmap 也列为 open/missing。 |
| 合成/节点命令 | KeyTitler 不程序化搭节点图；现有 composition 引用已够。 |
| 富文本/逐词逐字动画 | 渲染与编辑成本高；KT 可用多图层 + 关键帧近似。 |
| 拖放事件 | 不要为外部应用单独造拖放协议；若需要，统一放进 `events.next`。 |

## 六、建议的 Ideas 拆分与提交顺序

第一批只开三个，都是“薄封装、不改架构”的 P0：

1. **`title.get`**：读回标题层参数（含可选关键帧）。
2. **`session.state`**：播放头 + 选择 + 当前时间线。
3. **`batch.run`**：数组命令、一个撤销步、失败可回滚。

第二批：

4. 字幕轨只读（`track.list`/`clip.list` 先支持 S 轨）。
5. `clip.duplicate`、`track.delete/move`（小而独立，可并行）。
6. `events.next` 长轮询（替代轮询）。

第三批（可选）：

7. 字幕轨写入（`clip.add track=S1` / `subtitle.add`）。
8. `edit.undo/redo`。

每个 issue 的正文固定四段：

1. **现状**：引用当前命令/源码，说明宿主已有什么；
2. **缺什么**：只写 MCP 命令/字段/通知，不写 UI 或渲染改造；
3. **为什么现有替代不够**：解析工程、轮询、字符数折行、数千撤销步等具体代价；
4. **最小验收**：请求/响应示例、是否产生撤销步、错误码、数量上限。

## 七、给上游的一句话定位

> 这些不是“把 KeyTitler 的功能搬进 Kinoklip”，而是“把 Kinoklip 已经有的对象与状态，通过 MCP 暴露给外部工具”。
> 控制面完整后，宿主不需要增加任何编辑器功能，就能被更多专业工作流复用。
