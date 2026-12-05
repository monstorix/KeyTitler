# 工作流理顺研判：宿主快捷建片段 → 打轴台联动（2026-12-05）

> 本文回答：给定 Kinoklip 当前命令层能力，如何把现有“打轴台 + 插件”理顺成一条
> **在 Kinoklip 里便捷建片段 → 打轴台联动拉取/编辑（设计）/打轴/发布** 的链路，
> 同时由打轴台承担模板管理、绑定与简易设计，复杂图文样式借 Kinoklip 能力实现。
> 本文只做研判与分期，不改代码。

## 0. 结论

理想工作流是**可以做通的**，但受 Kinoklip 命令层边界约束，**“双向联动”要降级为“半联动 + 读取接管”**：

- 便捷建片段：继续用 **Effects > Titles 预设双击 + 插件预设**（两步），这是宿主里最快的建法；
- 联动拉取：打轴台用 `clip.list + title.layer_list + keyframe.list` **扫描并一键接管**，时间直接从宿主剪辑读回，**不必再手抄时间码**（M5.3 已具备，缺“一键批量接管”）；
- 编辑/设计：打轴台承担**模板管理、字段绑定、位置与动效的简易设计**；宿主 Inspector 只当预览；
- 打轴/发布：仍由打轴台独占（不变量 2/3）；
- 复杂图文样式：**节点合成（Composition）没有 `comp.*` 命令**，只能在宿主合成页手工建，打轴台把做好的 composition 当媒体/底板放置；程序化的复杂样式用 **生成器 + 剪辑特效（含 DCTL）+ 关键帧 + 转场** 表达，这些打轴台都能发。

一句话：**宿主负责“建一条可被读回的 Title/合成”，打轴台负责“读回→接管→设计→打轴→发布”**。

## 1. Kinoklip 当前能力盘点（复核自 `kinoklip/` 源码）

命令层（`src/app/commands/`）注册的命令，与打轴台相关：

| 类 | 命令 | 说明 |
|---|---|---|
| 读 | `clip.list` | 剪辑 id/name/kind/track/start/duration/transform |
| 读 | `title.layer_list` | 每层文本/可见/名字（**读不回字号/颜色/位置/动效**） |
| 读 | `keyframe.list` | 只列已有关键帧的参数；`at` 是时间线帧 |
| 读 | `frame.view` | 某一帧画面（PNG），需显式传帧号 |
| 读 | `timeline.list / timeline.select` | 多时间线：列出/切换活动时间线 |
| 读 | `media.list / track.list / marker.list / effect.list / effect.stack / transition.list` | 素材/轨道/标记/特效/转场 |
| 写 | `title.add/set/layer_*`、`keyframe.set`、`effect.add/set/remove` | 建标题、图层、关键帧、特效 |
| 写 | `clip.add/move/trim/delete/set/split`、`track.add` | 剪辑与轨道；`clip.set` 能写剪辑名（打轴台用它写 `titlefx:` 标记） |
| 写 | `generator.add`、`transition.add/set/remove`、`marker.add/delete`、`media.import`、`project.save` | 生成器、转场、标记、素材、保存 |
| 插件 | `plugin.list/install/validate/render_preview/...` | 插件自检与出图（待真机用） |

**不存在的命令**（决定边界，均经 `grep` 确认）：

| 想要 | 现状 | 后果 |
|---|---|---|
| `transport.*` / `playhead.get` | 无 | 打轴台读不到播放头/走带位置，只能自己走带 + `frame.view` 单帧 |
| `selection.*`（读当前选中/活动剪辑） | 无 | 无法“拖入联动”或“读取选中项”；插件也不能注入宿主 UI |
| `subtitle.*` | 无 | 字幕只能是 Title 剪辑 |
| `comp.*`（建/连线/改节点图） | 无 | 节点合成只能宿主界面建，打轴台只放置 composition |
| `title.get`（读图层参数） | 无 | 接管能还原内容/时间，样式只能按模板重绘 |
| `clip.duplicate` / `preset.apply` | 无 | “设计一条 → 复制 N 份 → 换词”的真模板做不到 |
| 脚本参数 / 选择集 | 无 | 插件脚本无 `argv`、无对话框，只按状态文件/轨道批量 |

**已有、可借力的新能力**（相对早期评估）：`clip.set`（写剪辑名）、`clip.split`、
`timeline.list/select`、`transition.list/set/remove`、`media.clone`、完整 `plugin.*`。
`title.add` 的 `preset` 参数可用，宿主标题预设（`title_lower_third_* / title_scroll /
title_typewriter / title_text_box`）只是一组标题参数默认值，打轴台已在卡片里固化等价参数。

## 2. 理想工作流 → 现实映射

| 理想 | 现实可行性 | 落地形态 |
|---|---|---|
| 在 Kinoklip 便捷建片段 | ✅ 两步：Titles 预设双击（自动选中、直接打字）→ 插件预设套外观 | 保持；插件预设是“建条 + 上样式”的唯一两次双击闭环 |
| 打轴台联动拉取 | ✅ 半联动 | 扫描 V2+ 的 title 剪辑，按 `layerOpacity` 关键帧还原每句/每卡，**一键批量接管**；时间从 `clip.list` 读回，不再手抄 |
| 联动编辑/设计 | ✅ 打轴台侧 | 模板管理、`usage`（字幕/卡片/人名条）、字段绑定、位置/动效/特效表在打轴台完成；宿主 Inspector 只做“看一眼” |
| 打轴 | ✅ 打轴台独占 | 现有键位 + 波形 + 吸附 + 体检不变 |
| 发布 | ✅ 打轴台独占 | 现有发布链路不变 |
| 复杂图文样式 | ⚠️ 分工 | 程序化样式（形状/文字/特效/生成器/DCTL/转场）打轴台可发；**节点合成只能在宿主建**，打轴台按 composition 引用 |

## 3. 推荐的目标工作流（三步）

```
① 建（宿主，两步）
   Effects > Titles > 双击预设（自动选中，直接打字）
   可选：Toolbox > Presets > 字幕特效 > 双击「套用 · …」（上样式，一个撤销步）

② 拉（打轴台，一键）
   「从时间线接管…」→ 扫描 V2+ 标题 → 列表显示每条的文本/起止/轨道
   → 勾选后一键接管为“字幕句 / 图文卡”，时间自动回填
   （已发布的 `titlefx:` 标记命中则静默认领，无标记则用户确认）

③ 改与发（打轴台）
   接管后进入统一列表：改文本/字段、调模板、绑定、打轴、发布
   复杂样式：模板里引用 composition / generator / DCTL / 转场
```

关键改进点：**把“接管”从 M5.3 的“逐条右键确认”升级为“一键批量接管 + 时间自动回填”**，
这样“在宿主建一条”到“在打轴台继续编辑”之间只有一次点击，理想工作流就成立了。

## 4. 分期落地

| 期 | 内容 | 依赖 | 估时 |
|---|---|---|---|
| **W1** | ✅ **完成 2026-12-05**：“从时间线接管…”对话框：扫描 V2+ 未记录标题（含未标记的宿主新建 Title）+ 勾选 + 批量接管为字幕/图文卡，时间自动回填；无关键帧的单条 Title 按整条一句处理 | 已有 `scan_tool_titles` / `title_cue_specs` / `title_card_fields` + 新 `scan_titles` / `adopt_titles` | 2 天 |
| **W2** | “当前帧新建卡/字幕”半联动：用 `frame.view` 确认当前画面 + 手工填帧号，减少来回抄时间码；接管时间线已有标题时默认按宿主时长 | 无新命令 | 1–2 天 |
| **W3** | 模板管理收敛：统一“标题设计器”（subtitle/card/nameplate 一个入口），复杂样式作为“composition 引用”与“程序化模板”两类资产，宿主 Inspector 退为预览 | `workflow-migration-review.md` P2 | 4–5 天 |
| **W4** | 上游建议（见 §5）落地后，解锁“真双向”：`playhead.get`、`title.get`、`clip.duplicate`、脚本参数 | 需 Kinoklip 上游 | 视上游 |

### W1 落地（2026-12-05）

- `publish.scan_titles()`：扫描 V2+、当前文档未记录的标题；`marked_only=False` 时连
  **未标记的宿主新建 Title** 一起列出（V1 不扫、非 title 的剪辑不算）。
- `publish.title_cue_specs(..., include_unkeyed=True)`：整条没有 `layerOpacity` 关键帧时，
  把每个可见文本层当作“整条剪辑一句”，因此宿主里刚建的普通 Title 也能被读回。
- `publish.adopt_titles()`：先读全部候选，再逐条“删宿主 → 写文档”；删不掉的不写文档。
  字幕按关键帧拆句，同一区间多层合并成多行；图文卡按模板文本元素顺序填字段。
- UI：`文件 → 从时间线接管…`（`takeoverdlg.py`）；带 `titlefx:` 标记的默认勾选，
  未标记的默认不勾；可一键全选/全不选，选择“字幕/图文卡”与卡片模板。
- 测试：`test_w1_takeover`（扫描/无关键帧/批量字幕/批量卡片）+ `test_takeover_dialog`（离屏）。

## 5. 上游建议清单（按收益排序，不主动推动）

1. `playhead.get`（读当前帧）——让“当前帧新建/吸附到帧”不再手抄。
2. `title.get` / 读图层参数——接管后能保留宿主样式，不必按模板重绘。
3. `clip.duplicate`（复制整条标题）——真模板：设计一条 → 复制 N 份 → 换词。
4. 读选择集 / `preset.apply`——脚本或预设能作用于“当前选中”。
5. 脚本参数 / 对话框——把插件脚本变成可交互工具。
6. 批量命令 / 撤销分组——一次发布 = 一个撤销步。

在这些落地之前，W1–W3 已经能把“宿主建 → 打轴台拉取/编辑/打轴/发布”的主链路走通，
代价只是“宿主里的样式改不回、要按模板重绘”与“时间不能从播放头直接取”。

## 6. 边界与不变量（不破）

- 画面只由 Kinoklip 渲染；复杂节点图在宿主合成页做，打轴台只引用。
- 时间只由打轴台拥有；宿主剪辑的起止在接管时读回，之后以 sidecar 为准。
- 字幕/图文卡只有 Title 剪辑 + 图层关键帧一种形状。
- 不改 Kinoklip 源码；W4 的能力缺口走“上游建议”，不写工程 JSON 绕过。
