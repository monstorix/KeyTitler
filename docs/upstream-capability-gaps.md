# 上游能力缺口：MCP 现在完全读不到什么

日期：2026-12-06

基线：Kinoklip `f5eb82ca`，KeyTitler `edb256a`。

> 2026-12-09 补记：Kinoklip 1.16.1 已加入标题层参数、播放头/选择、原生字幕 cue、批处理和可检查撤销。本文保留为当时的缺口基线；最新核实与适配方案见 [upstream-1.16-assessment.md](upstream-1.16-assessment.md)。

KeyTitler 通过 MCP 在外围控制 Kinoklip，不嵌入、不注册面板、不改宿主源码。
所以这份报告不按功能模块铺开，只按一件事组织：

> **哪些信息现在完全读不到，导致外部工具只能猜、只能解析工程文件、只能重建。**

## 一页清单

| 读不到的信息 | 现在能读到 | 外部工具只能怎么绕 | 最小 MCP 读接口 |
| --- | --- | --- | --- |
| 标题的静态样式：字体、字号、颜色、对齐、坐标、描边、阴影、背景、滚动、字距/行距 | 层号、层类型、层名、可见性、层文本 | 按自己的文档重绘；或 `project.save` 解析工程 | `title.get clip=<id>` |
| 标题的完整参数（含预设生成的参数） | 层文本/形状；动画参数可用 `keyframe.list` 读 | 不知道宿主上的标题是不是被改过样式；重建时丢参数 | `title.get`（含 `params`） |
| 播放头与当前选择 | 工程设置、时间线、素材数 | 猜当前帧；要求用户回打轴台再定位 | `session.state` |
| 字幕轨与字幕内容 | 只有 V/A 轨；字幕轨不可寻址 | 用 Title 剪辑模拟字幕 | `track.list` 含 `S1`；`clip.list track=S1` |
| 变更事件：工程/选择/播放头改了什么 | 只能拉全量快照对比 | 每 1.5 秒轮询 `track.list/clip.list` | `events.next`（长轮询） |
| 撤销栈状态：当前几步、上一步是什么 | 无 | 失败发布无法整体回滚 | `edit.undo/redo`（带步数与描述） |

这张表就是缺口本身。下面只解释其中三项为什么最值得先补。

## 为什么这三项先补

### 1. `title.get`：读回标题，外部工具才能“接管”而不是“重绘”

现在 `title.layer_list` 只回：

`layer / index / kind / name / visible / text|shape`

标题真正的参数都在 `ClipData::title` 的 `ParamSet` 里；特效侧已有参数序列化，标题侧没有对应读命令。

最小接口：

```json
{"command": "title.get", "arguments": {"clip": 123, "keyframes": false}}
```

```json
{
  "clip": 123,
  "layers": [
    {"layer": 0, "kind": "text", "name": "字幕", "visible": true,
     "params": {"text": {"value": "..."}, "size": {"value": 52},
                "color": {"value": "#ffffff"}, "text-x": {"value": 0.5},
                "text-y": {"value": 0.08}}}
  ]
}
```

约束：只读、不产生撤销步；复用现有参数序列化；返回值可直接喂给 `title.layer_set`。

价值：外部工具可以就地编辑/接管已有标题，不再依赖 `project.save` 解析工程格式。

### 2. `session.state`：读回播放头与选择，外部工具才能“跟着用户走”

`project.info` 只有工程设置/时间线/素材数；`session.info` 只有 file/live 模式与当前工程。
没有 `playhead.get`、`selection.get` 或等价命令。

最小接口：

```json
{"command": "session.state"}
```

```json
{"mode": "live", "playhead": {"frame": 1234, "timecode": "00:00:41:09"},
 "selection": {"clips": [55], "tracks": ["V2"]}}
```

约束：只读；file 模式返回 null；响应小，可每秒轮询几次。

价值：“在当前帧新建字幕/图文卡”不再靠猜；外部工具能跟随用户在宿主里的位置。

### 3. `events.next`：读回“变了什么”，外部工具才能不轮询

MCP 现在只有请求/响应和 progress；没有工程/选择/播放头变更通知。

最小接口：

```json
{"command": "events.next", "arguments": {"after": 120, "timeout_ms": 1000}}
```

```json
{"events": [{"type": "playhead.changed", "frame": 1300},
            {"type": "selection.changed", "clips": [56]}]}
```

约束：长轮询命令即可，不改 MCP 协议；事件只带 id/frame，不带全量快照；可合并、可丢弃。

价值：替代每 1.5 秒的 `track.list/clip.list` 轮询；外部工具能近实时跟随。

## 读不到导致的另一类缺口：没有字幕轨入口

宿主内部有 `TrackType::Subtitle`、`ClipKind::Subtitle`、SRT/VTT 和字幕剪辑。
但 `parseTrack` 只认 `Vn/An`，`track.list` 只遍历 Video/Audio，`track.add` 只能加视频/音频轨。

第一步只读：

```json
{"command": "track.list"}
// S1 也出现在列表里
{"command": "clip.list", "arguments": {"track": "S1"}}
// 返回字幕剪辑与 cue 摘要
```

第二步再写：

```json
{"command": "clip.add", "arguments": {"track": "S1", "at": 0,
  "cues": [{"start": 0, "end": 30, "text": "第一句"}]}}
```

先只读、后写入，避免一次改变字幕对象语义；也不要求宿主做自动转写。

## 写入侧的两个连带缺口（不是“读不到”，但同样只动 MCP）

- **`batch.run`**：现在每条命令一个撤销步；500 句发布会产生上千个撤销步。插件 preset 已能整批一个撤销步，但只能固定配方。需要数组命令 + 一个撤销步 + 失败回滚。
- **`clip.duplicate` / `track.delete/move`**：复制带多层/关键帧的标题、清理发布残留轨，现在只能重建或加轨。都是已有内部对象的薄命令。

## 为什么值得在 roadmap 之外做

roadmap 记的是“编辑器还能做什么”，MCP 记的是“外部程序能不能可靠地做同一件事”。控制面缺口有独立价值：

1. **外部工具生态的入口**：MCP 是 Kinoklip 的可编程面；每多一个外部工具，就多一类用户把 Kinoklip 放进既有工作流。
2. **降低工程格式耦合**：读不到标题样式，外部工具只能解析工程文件；宿主一改序列化就可能静默破坏外部工具。
3. **边际成本低**：宿主已有标题参数、播放头/选择、字幕轨、撤销事务、复制粘贴；多数只是命令注册与 JSON 序列化。
4. **不增加宿主维护面**：不要求新 UI、新数据模型，也不要求宿主理解打轴/模板/图文卡。

一句话：**roadmap 管编辑器功能，这份清单管控制面完整性。**

## 不建议混进这轮 MCP 请求

- 标题自动换行/文本框：这是 `TitleRenderer` 的排版功能，不是 MCP 接口；应作为独立渲染特性讨论。
- 自定义 title preset 注册：涉及持久化、命名空间与 UI，外部工具可自管模板。
- 插件注册 MCP 工具/面板：扩大插件安全面与宿主架构。
- `project.open/close`：工程生命周期与安全边界，不是单纯读接口。
- 内置转写/自动字幕、合成命令、富文本/逐词动画、拖放协议：产品/架构范围过大，或已有替代。

## 建议的 issue 形态

只开一个 umbrella issue，不按批拆成多个请求，避免给上游制造排队负担。按优先级写在同一份里：

1. 读：`title.get`
2. 读：`session.state`
3. 读：`events.next`
4. 读：`track.list` / `clip.list` 支持字幕轨；`edit.undo/redo` 的状态
5. 写：`clip.add track=S1`、`batch.run`、`clip.duplicate`、`track.delete/move`、`edit.undo/redo`

每个条目四段：现状（引用命令/源码）→ 缺什么（只写 MCP）→ 现有替代为什么不够 → 最小验收（请求/响应、是否产生撤销步）。
