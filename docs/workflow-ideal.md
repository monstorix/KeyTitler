# 工作流理顺研判：宿主快捷建片段 → 打轴台联动（2026-12-05）

> 本文回答：给定 Kinoklip 当前命令层能力，如何把现有“打轴台 + 插件”理顺成一条
> **在 Kinoklip 里便捷建片段 → 打轴台联动拉取/编辑（设计）/打轴/发布** 的链路，
> 同时由打轴台承担模板管理、绑定与简易设计，复杂图文样式借 Kinoklip 能力实现。
> 本文只做研判与分期，不改代码。

## 0. 结论

理想工作流是**可以做通的**，但受 Kinoklip 命令层边界约束，**“双向联动”要降级为“半联动 + 读取接管”**：

- 便捷建片段：宿主里拖/双击 **Effects > Titles 预设**建一条 Title（一步，无需插件预设），这是宿主里最快的建法；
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
| 在 Kinoklip 便捷建片段 | ✅ 一步：Titles 预设双击（自动选中、直接打字） | 保持；插件预设已移除，建条即可被打轴台扫描接管 |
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
| **W2** | ✅ **完成 2026-12-05**：“当前帧新建卡/字幕”半联动：以打轴台播放头为起点新建，卡片对话框用 `frame.view` 看开始帧；菜单/按钮入口 | 无新命令 | 1–2 天 |
| **W3** | ✅ **完成 2026-12-05**：模板管理收敛为「标题设计器」（字幕/图文卡共用，人名条仍在同一设计器的页签里）；卡片元数据进设计器；模板库按「程序化模板 / 合成引用」标注与筛选；宿主 Inspector 退为预览 | `workflow-migration-review.md` P2 | 4–5 天 |
| **W4** | **暂缓（2026-12-05 决定）**：上游仍在迭代，不主动推动；`playhead.get`、`title.get`、`clip.duplicate`、脚本参数等落地后再启动 | 需 Kinoklip 上游 | 视上游 |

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

### W2 落地（2026-12-05）

- `CardDialog` 支持 `start_frame` / `kino`：新建卡默认以打轴台当前播放头为起点、默认 3 秒；
  对话框内可用「看开始帧」调 `frame.view` 确认画面，用「用当前播放头」重设起点并保留时长。
- 主界面：`字幕 → 在当前帧新建字幕句`、`字幕 → 在当前帧新建图文卡…`；
  图文卡工具条新增「当前帧卡」按钮；主「+ 图文卡」也改为以当前播放头为起点。
- 新建字幕句复用现有 `add_cue()`（`_now_frames()` + 默认时长），打开前先暂停，避免播放中时间漂移。
- 测试：`test_w2_current_frame`（起点/默认时长/看帧按钮/当前播放头保留时长/主窗口两个入口）。

### W3 落地（2026-12-05）

- `StyleDialog` 统一为「标题设计器」：窗口标题与用途徽标按 `subtitle / card / nameplate` 显示；
  文档模式仍是「字幕 + 人名条」两个页签，模板模式按模板用途打开。
- 图文卡模板可直接进设计器：卡片元数据（模式/每行字数/页间转场）进左栏；
  `CardDialog` 新增「编辑模板…」；内置模板可直接改，保存为用户覆盖版；模板库新增「新建…」。
- 模板资产分两类：`template.template_asset()` 判断剪辑是否引用 `composition`；
  模板库新增「资产」筛选与「合成」徽标，设计器顶部标注「程序化模板 / 合成引用」。
- `TitleDesigner` 作为统一入口别名，旧 `StyleDialog` 调用保持不变。
- 测试：`test_w3_designer`（标题/卡片元数据/卡片剪辑字段/资产识别/模板库筛选/卡片编辑入口）。

### W3.1 边界补齐（2026-12-05）

- 人名条成为独立模板：内置 `data/nameplate.json` 记为 `default`，用户模板落
  `~/.local/share/titlefx/templates/nameplates/<id>.json`；`Document.nameplate_template`
  随文档保存，发布走 `nameplate_spec_for(document)`。
- 人名条规则（提前/延后/合并间隔）进设计器；文档模式下编辑文档覆盖，模板模式下写模板本体。
- 模板库新增「人名条模板」筛选；「套用人名条」把模板写进当前文档并清空旧覆盖。
- 新增「改为其他用途…」：复制模板并改写 `usage` 与 `copies/bind/track`，
  不原地改原文件；字幕↔图文卡↔人名条都可复制。
- 测试：`test_nameplate_template`（模板读写/文档持久化/设计器规则/模板库套用/跨用途转换）。

## 5. 上游建议清单（2026-12-20 复核 `048dd43b`；原清单状态）

v1.16.1 的 GitHub issue #26 已把原清单的一半落地：

1. `playhead.get`（读当前帧）—— ✅ live `session.info` → `playhead{frame,timecode}`。
2. `title.get` / 读图层参数—— ✅ `title.layer_list params=true`（`keyframes=true` 附关键帧）。
3. `clip.duplicate`（复制整条标题）—— ❌ 仍无。
4. 读选择集 / `preset.apply`—— 读选择集 ✅ `session.info` → `selection{clips,tracks,currentClip}`；
   `preset.apply` ❌ 仍无（插件已无预设/脚本，对 titlefx 不再需要）。
5. 脚本参数 / 对话框—— ❌ 仍无（插件已无脚本，对 titlefx 不再需要）。
6. 批量命令 / 撤销分组—— ✅ `batch.run`（≤200 步 = 1 撤销步，失败回滚）+ `undo.info / undo / redo`。

仍缺且会卡 titlefx 的：`clip.duplicate`、`comp.*`、`transport.*`（走带控制）。
上游 `subtitle.*` 已有，但字幕轨仍是覆盖层、不挂特效，与不变量 3 不兼容，不借用。

**已接入（2026-12-09，阶段 1/2 + 阶段 3 部分；见 `upstream-1.16-assessment.md`）**：
`title.layer_list params/keyframes`（读回/样式核对与显式写回）、live `session.info`（`hostctx.py` 轮询、
状态栏播放头/选中数、定位宿主选中标题、宿主当前帧新建）、`batch.run`（已有 id 的更新/样式/标记批处理，
≤200 步/批）、`undo.info`（发布前后记录撤销位置）。创建与改时间仍单步；`keyframe.delete`/`clip.delete`
批量合并与自动撤销保护仍未做；原生字幕导出是可选阶段 4，未做。

**2026-12-20 再核 1.16.2 ~ 1.17.3（`de761d03..048dd43b`，282 commits）**：命令名仍 83 个、无新增参数、
无插件 API 变化，没有新可借能力；维护现状即可。

## 6. 边界与不变量（不破）

- 画面只由 Kinoklip 渲染；复杂节点图在宿主合成页做，打轴台只引用。
- 时间只由打轴台拥有；宿主剪辑的起止在接管时读回，之后以 sidecar 为准。
- 字幕/图文卡只有 Title 剪辑 + 图层关键帧一种形状。
- 不改 Kinoklip 源码；W4 的能力缺口走“上游建议”，不写工程 JSON 绕过。
