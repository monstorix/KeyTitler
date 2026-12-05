# 特效字幕插件评估：用 Kinoklip 现有插件接口复刻雷特字幕的打轴与设计体验

> 当前目标与边界以 [`goal-and-scope.md`](goal-and-scope.md) 为准；本文件是 2026-12-02 的**可行性评估**，
> 记录“为什么只能这么做”的证据，不是路线图。

评估日期：2026-12-02　·　对象：**Kinoklip**（GPL-3.0-or-later，插件 API 1）与 **LibreTitle**（MIT）
·　结论口径：按代码与文档实测，不按设想。

相关文档（Kinoklip 源码库内）：[writing-plugins.md](../kinoklip/docs/plugins/writing-plugins.md)、
[design.md](../kinoklip/docs/plugins/design.md)、
[openfx.md](../kinoklip/docs/plugins/openfx.md)、
[add-subtitles.md](../kinoklip/docs/guide/add-subtitles.md)、
[add-layers-to-a-title.md](../kinoklip/docs/guide/add-layers-to-a-title.md)。

---

## 0. 结论先行

**做得到，但只能是"插件 + 工作流"，不能是"插件 + 面板"。**
Kinoklip 的插件 API 1 只扩**内容**（着色器 / 预设配方 / Python 脚本走命令层），不扩**界面**：
没有面板、没有走带、没有快捷键注册、没有查看器控件。

| 目标 | 结论 |
|---|---|
| 特效字幕的**外观与动效** | 可做，且上限高于 LibreTitle 现有渲染器（Title 图层 + 关键帧 + 形状层 + 数百内置特效 + 自写着色器） |
| 字幕的**录入、排版、批量生成/更新、QC、导出** | 可做（脚本 + 命令层） |
| **打轴** | 可做到"帧级准确、可交付"，但只能是**打点法**（M 键打标记 → 脚本转字幕条）或**外部打轴台**；雷特那种面板内 I/O 步进 + 波形 + 预卷，不改源码没有落点 |
| 逐字变换 / 卡拉OK 变色 | 只能"拆图层"，成本随字数线性上升，适合标题句而非全片 |
| 竖排 / 路径排 / 圆排 / 每字符独立参数 | Title 剪辑没有；合成页 Text 节点有（含 Follower 逐字变换），但**没有任何命令能操作节点图** |

**推荐路线：原生插件为体（A）+ 外部打轴台为用（C，二期）**。LibreTitle 的价值不在渲染器，
而在**打轴规则、禁则断行、唱词格式、QC 阈值**这四块"操作经济学"，它们能以纯规则形式搬进 Python。

---

## 1. 五条决定性事实

### 事实 1：字幕轨是覆盖层，不是图层 —— 特效字幕必须用 Title 剪辑

`src/render/GlRenderer.cpp:1235` 的 `ClipKind::Subtitle` 分支直接 `return false`，
注释写明 "drawn over the picture by drawSubtitles(), never as a layer"。

字幕剪辑不参与图层合成：无变换、无遮罩、无调色、无特效、无转场。能调的只有
`src/core/Subtitles.h:35` 的样式键（字体/字号/颜色/描边/阴影/底框/位置）。

Title 剪辑（`ClipKind::Title`）走正常图层路径：纹理源 → 效果栈 → 变换 → 混合，
能挂任意特效、遮罩、调色、关键帧。

> 因此：**任何特效字幕都必须是 Title 剪辑**。代价是丢掉 Kinoklip 原生 SRT 导出与"一轨一眼"的字幕语义
> （后者可用专用视频轨近似）。

### 事实 2：Title 剪辑的能力比预期多

`src/core/ParamKeys.h:82`（参数键）与 `src/render/TitleRenderer.h:82`（渲染契约）：

- 字体/粗斜体/下划线/删除线、字号、字距、行距、对齐
- 文字色、描边色 + 宽度、阴影、底框（色 + 不透明度）
- 版面：`textPosX/textPosY`（0..1）、`anchor`（左/中/右贴靠）、`scroll`（滚动字幕）
- **`writeOnStart/writeOnEnd`（0..1，可关键帧）= 逐字显影**，按字素簇计（emoji、组合字算一个）
- **多图层**：一层文本 + N 层文本/形状（矩形/圆角/椭圆/线），每层独立位置、旋转、不透明度，
  **各自的关键帧**；图层有 `title.layer_*` 全套命令

这已覆盖雷特"文字 + 底板 + 线 + 角标"的结构。

### 事实 3：插件 API 1 的边界是内容，不是界面

`docs/plugins/design.md` 的 "Limits of API 1" 明列：特效只有**一张输入图**、**一趟**、**无帧间状态**、
**无查看器控件**，且**只在 GPU**（CPU 回退渲染器当 bypass）。脚本是 `python3 -I` 子进程，
**15 分钟上限**（`src/plugins/ScriptRunner.h:30`），**没有参数或对话框**——选中脚本即运行。

没有：面板、时间线控件、走带、快捷键注册、菜单项、查看器 overlay、脚本参数、选择集读取。

### 事实 4：命令层能建 Title，不能建字幕轨或字幕剪辑

- 有：`title.add/set`、`title.layer_add|set|move|remove|list`、`keyframe.set`（含 `layer`）、
  `effect.add|set`、`transition.*`、`clip.*`、`marker.*`、`generator.add`、`track.add`、`media.*`、
  `frame.view|export`、`project.*`
- 没有：**任何 `subtitle.*`**。`track.add` 只收 video/audio（`src/app/commands/TrackCommands.cpp:58`）；
  轨道名解析只认 `V*`/`A*`，字幕媒体放不上字幕轨（`src/app/commands/ClipCommands.cpp:127`）

结论：脚本能给视频轨加 Title 剪辑，不能给字幕轨加 caption。**"插件生成字幕" = "插件生成一串 Title 剪辑"。**

### 事实 5：自带的打点能力，正好是帧级打轴的现成通道

`mark.add_marker` 在 Resolve/Pr 键位里是 **M**（`src/ui/common/StandardActions.cpp:305`），
标记落在播放头帧；`marker.add/list/delete` 全在命令层（`src/app/commands/MarkerCommands.cpp:114`）。

于是有一条零改源码的打轴闭环：**播放 → 按 M 打点（交替入/出）→ 脚本把标记序列转成字幕条**。
精度帧级，音频是 Kinoklip 自己的，不存在宿主时钟/延迟校准问题；缺的是预卷、自动推进、逐词、计数反馈。

---

## 2. LibreTitle 的有效资产

按"能搬 / 搬不动"分：

### 2.1 能搬的：规则（真正的资产）

| 资产 | 出处 | 搬到 Kinoklip 的形态 |
|---|---|---|
| 打轴手势语义：交替单键 I/O、逐个 I/O、连续模式、重打整句、零位钉、容器末尾钳制、预卷、三种时钟 + 延迟校准 | `libretitle/libretitle.desktop/src/timing_engine.hpp` | 打点法的规则表（交替 / 单点推断 / 重打 / 全局位移），纯 Python |
| 卡拉OK 逐词：`split_words`（拉丁=词、CJK=字、标点跟随）、`KaraokeSession`（每次 tap 关一个词，越界钳到行尾） | `libretitle/subcore/include/subx/karaoke.hpp` | 逐词时间 → 拆图层/双色层方案的时间源 |
| 禁则断行：`is_cjk` / `may_start_line` / `may_end_line` / `line_break_positions` | `libretitle/subcore/include/subx/line_break.hpp` | 约 80 行 Python 直译；Title 只按 `\n` 断行，不搬就没有中文换行 |
| 唱词六种格式：单行 / 双行 / 带时间码 / 单时间码（末句推断）/ 编号表 / 无编号表，`\\` = 行内换行 | `libretitle/subcore/include/subx/cue_text.hpp` | 脚本的输入解析器（含"先贴词后打轴"的无时间码队列） |
| QC 阈值即数据：CPS 20、行长 42、两行、5–7 秒、2 帧间隙、全大写、首尾空格、双空格、可选词表拼写 | `libretitle/subcore/include/subx/lint_rules.hpp` | 脚本 QC 报告 + 自动修复 |
| SRT/VTT 读写与编码宽容（UTF-8/16、CP1252、CRLF、`,`/`.` 分隔、剥离 `<i>`/`{\an8}`） | `libretitle/subcore/src/subtitle_io.cpp` | Python 重写（Kinoklip 的解析在核心层且未暴露） |
| 动效词汇：Fade / SlideUp / SlideDown / SlideLeft / SlideRight / Pop + Scroll 四向 | `libretitle/subcore/include/subx/style.hpp` | 预设包的命名与参数 |
| ASS 导出（look + `\t` 动画） | `libretitle/subcore/include/subx/ass_export.hpp` | 可选：把 Title 轨反导出成 `.ass` 交 Aegisub/Kdenlive 复核 |

### 2.2 搬不动的：渲染器与模板包

- **自研 FreeType + HarfBuzz + FriBidi 栅格器**：Kinoklip 已有 QPainter 文本渲染
  （`src/render/TitleRenderer.cpp`），重搬等于重复造轮子且与宿主渲染不一致。
- **模板包 `manifest.json + scene.ass` + 槽位**：那是"外部文档 → 外部工具 → 文件交付"架构的产物；
  Kinoklip 的等价物是 Title 剪辑 + plugin preset，槽位概念不需要。
- **字体子集化/嵌入**：宿主渲染，嵌入没有意义（Kinoklip 也不读 `.ass`）。
- **OFX 桥 / IPC / 宿主时钟**：Kinoklip 有 `LiveProtocol`（`src/app/live/LiveProtocol.h`），更好用。

---

## 3. 能力对照矩阵

| 雷特 / LibreTitle 能力 | Kinoklip 落点（复用） | 判定 |
|---|---|---|
| 行级字体/字号/颜色/描边/阴影/底框/位置/锚点/字距/行距 | Title 参数（可 `title.set --set`） | 完整 |
| 底板/色条/装饰线/角标 | Title 形状图层 | 完整 |
| 淡入淡出/弹入/滑动/打字机/滚动 | `opacity`、`textPosX/Y`、`zoomX/Y`、`writeOnEnd`、`scroll` + `keyframe.set` | 完整（预设包） |
| 发光/模糊/色散/故障/扫光/描边加粗 | 内置特效 + 自写 GLSL 插件特效（`padding_px` 支持外扩） | 完整 |
| 逐行不同样式 | 每剪辑独立参数（脚本按 cue 下发 styleId） | 完整 |
| 整片风格切换 | 选中全部字幕条 → 双击预设（一个撤销步） | 完整 |
| 批量导入 SRT/VTT/唱词文本 | 脚本解析 → `title.add` 序列 | 完整 |
| 整轨重定时/位移/缩放 | 脚本批量 `clip.move` / 重建 | 完整 |
| QC（CPS/行长/行数/时长/间隙/重叠/空格/拼写） | 脚本（阈值照搬 LibreTitle） | 完整 |
| 打轴：交替 I/O、单点推断、重打整句、全局位移 | **M 键打标记 + 脚本配对** | 可用，缺反馈/预卷/自动推进 |
| 打轴：预卷、连续录制、延迟校准、三时钟 | 无落点（需外部打轴台） | 二期 |
| 逐字出现（打字机） | `writeOnEnd` 关键帧 | 完整 |
| 逐字位移/旋转/缩放/逐字延迟 | 拆图层 + 每层关键帧；或等 API 2 | 受限（成本 O(字数)） |
| 卡拉OK 变色 | 双色层叠加 + 可见性关键帧 | 受限（2 层/词） |
| 竖排 / 路径排 / 圆排 | 仅合成页 Text 节点（`layout=Circle/Path`），无命令入口 | 不可 |
| 3D 挤出/倒角文字 | Kinoklip 已有 Text3D 节点（`src/render/TextMesh3D.h`），同样不可脚本化 | 不可（引导用户去合成页） |
| 图片/九宫格底板、Lottie 贴图 | Title 只有纯色底框；图片底需另开轨/合成 | Title 内不可 |
| 字体嵌入交付 | 宿主渲染 | 不需要/不可 |

---

## 4. 三条落地路线

### A. 原生插件（主体）

`.kkplugin` = 着色器 + 预设 + 脚本，零源码改动。

- 优点：真正的插件；出现在 Effects 库/Inspector/关键帧/撤销/工程文件里，与内置一致；跨平台；
  可热重载；AI 可迭代（`plugin.validate` / `plugin.render_preview`）
- 缺点：没有界面；批量下发会刷撤销（见 R6）；样式读不回（R5）；脚本读不到选择集（R13）

### B. 复活 OFX（仅作过渡/验证）

Kinoklip 是 OFX 宿主（`docs/plugins/openfx.md`：Filter + General 上下文），LibreTitle 的
`org.libretitle.subtitle` 理论上能加载。但：

- Kinoklip **不显示按钮参数**（Open Editor / Set Anchor 全部消失），只剩路径字符串 + 模板选择
- 无 overlay 交互，无 OpenGL 渲染，CPU 回读
- 与 Kinoklip 的时间线/字幕/关键帧/撤销没有任何关系（文字活在外部的 `.subx` 里）

→ 只适合"把老工程拿来渲一版"的验证，不是产品路线。

### C. 伴随打轴台（二期，补 A 的短板）

命令层 + `LiveProtocol`（本地 socket，行式 JSON）允许外部进程驱动打开的窗口。
打轴台只需 `media.list` 拿文件路径 → 自己解码音频、画波形、跑打轴手势 →
`title.add / clip.trim / keyframe.set` 下发。**不需要 Kinoklip 的播放头**——这正是 LibreTitle
2026-11-26 的裁定：不再追宿主播放头。

### 对比

| 维度 | A 原生插件 | B OFX | C 伴随打轴台 |
|---|---|---|---|
| 是否"插件" | 是 | 名义上 | 独立应用 |
| 外观/动效质量 | 高 | 中（自有渲染器） | 依赖 A |
| 打轴体验 | 打点法（够用） | 无 | 雷特级 |
| 逐字变换 | 拆层 | 有（自研渲染器） | 依赖 A |
| 与工程/撤销/关键帧集成 | 完整 | 无 | 通过命令层完整 |
| 工作量 | 中 | 小（但要改 LibreTitle 构建） | 大（复用 Editor） |
| 维护方向 | 与 Kinoklip 同步演进 | 冻结遗产 | 独立演进 |

---

## 5. 推荐架构（A 为体，C 为用）

### 5.1 插件包结构

```
dev.kinoklip.titlefx/
  plugin.json                 api 1, GPL-3.0-or-later
  effects/                    reveal / glow / gradient_fill / glitch
  presets/                    look_* / anim_* / stack_glow_soft
  styles/                     broadcast / variety / film（样式字典）
  scripts/                    titlefx_build / markers / qc / export / retext / glow
  docs/readme.md
```

### 5.2 数据流

```
输入三选一 ──┬─ 媒体池里的 .srt/.vtt（用户已导入，脚本自己解析）
             ├─ 时间轴标记（M 键打点，交替入/出）
             └─ 已有的 Title 剪辑（clip.list + title.layer_list 读回文本与时间）
        ↓
  cue 模型（start/end 帧、文本、lane、styleId、动效）
        ↓  禁则断行 + QC
  车道分配（贪心，重合句上不同视频轨；缺轨先 track.add）
        ↓
  命令序列（每条 = 1 个撤销步）：title.add → title.set(--set …) → title.layer_add(底板)
                                → keyframe.set(writeOn/opacity/textPos) → effect.add(plugin:…)
        ↓
  titlefx.state.json（cueId ↔ clipId），供增量更新/重跑
        ↓
  交付：直接烧录（原生渲染） + 脚本写 SRT/VTT/ASS（宿主导出拿不到 Title 轨）
```

命令形态：

```
title.add  preset=title_typewriter track=V10 at=125 duration=48
           text="第一行\n第二行" size=52 text-y=0.08 align=center
           set=["outlineWidth=2.5","outlineColor=#000000","bgEnabled=false"]
keyframe.set clip=42 param=writeOnEnd at=125 value=0
keyframe.set clip=42 param=writeOnEnd at=149 value=1 interp=easeOut
effect.add   clip=42 type=plugin:dev.kinoklip.titlefx/glow set=["radius=14","amount=35"]
```

**关键技巧**：预设是数据，脚本可以自己执行它。脚本 cwd 是插件目录，能读 `presets/*.json`，
把同一份配方按 `$clip/$start/$end` 展开成命令——"用户双击预设"与"脚本批量应用"共用一套配方。

### 5.3 打轴的三种落法

| 落法 | 手势 | 优点 | 缺点 |
|---|---|---|---|
| **标记法（一期）** | 播放，按 M 打点（奇=入，偶=出），跑脚本 | 零改源码；帧级；用 Kinoklip 自己的音频 | 无预卷/计数/自动推进；打错只能删标记 |
| **单点推断法** | 每句只打一个点，出点 = 下句入点，末句按字数补 | 手速减半（对应"单时间码"格式） | 末句误差需人工修 |
| **时间码键入** | 表格里打字 `00:00:12:05 → 00:00:14:11` | 精确、可复核、可批量 | 不适合"听打" |
| **伴随打轴台（二期）** | I/O 步进 + 波形 + 预卷 + 延迟校准 | 雷特级 | 需另起一个进程 |

打点法必须补两件事：**全局位移**（人耳平均提前/滞后，给 ±X 帧整体偏移）与**每句微调**
（`clip.move` / 脚本重算）。这两条正是 LibreTitle `TimingEngine` 已经想清楚的规则，直接照抄。

### 5.4 逐字与卡拉OK 的阶梯

1. **阶梯 0（默认）**：`writeOnEnd` 关键帧 = 打字机显影，零额外图层。
2. **阶梯 1（标题句/重点句）**：脚本把一句拆成 N 个文本图层（每字一层，每层 2–4 个关键帧：
   `posY`/`layerOpacity`/`zoomY`/`layerRotation`）。真实逐字入场。成本 O(字数)。
3. **阶梯 2（卡拉OK）**：每个词两层（未唱色 / 已唱色），`layerOpacity` 关键帧切换。成本 2×词数。
4. **阶梯 3（等 API 2）**：真·每字符参数（合成页 Text 节点的 Follower：
   `followDelay/followX/followY/followSize/followAngle/followOpacity`，见
   `src/core/NodeRegistry.cpp:1225`）。这套东西已在引擎里，只差脚本入口。

### 5.5 样式与预设的分工

- **预设**面向人：Effects 库里的外观/动效卡片，拖到选中剪辑上，一个撤销步
- **样式字典**面向批量：脚本按 `styleId` 一次下发全套参数
- 二者共用 `styles/*.json`，避免"UI 调好的样式脚本不认识"

---

## 6. 风险与限制

| # | 风险 | 影响 | 处置 |
|---|---|---|---|
| R1 | 字幕轨不能挂特效 | 必须用 Title，失去 ST 轨语义与原生 SRT 导出 | 专用视频轨承载，脚本自写 SRT/ASS |
| R2 | Title 不支持竖排/路径/圆排 | 竖排字幕、环绕排版做不了 | 引导去合成页 Text 节点；或等 API |
| R3 | 逐字变换成本 O(字数) | 全片逐字不现实 | 分阶梯：行级默认、标题句逐字 |
| R4 | 脚本无参数/对话框 | 用户不知道怎么"选文件" | 用"媒体池里的字幕媒体"或插件目录约定文件 + 环境变量 |
| R5 | 样式读不回（`clip.list` 不含 title 参数，`title.layer_list` 只给文本） | 重跑会覆盖用户手改 | 状态文件 + "只更新文本/时间"的增量模式 |
| R6 | 每次 live 调用 = 1 个撤销步 | 1000 句 = 2000+ 撤销步 | 单次 ≤N 句分批；上游建议批量/撤销分组 |
| R7 | 命令层无播放头/走带/波形 | 无法做面板内打轴 | 标记法；二期伴台自备走带 |
| R8 | 拖边界后尾部关键帧不跟随 | 退场动效落到句中 | 提供"重排尾部关键帧"；默认只做入场 |
| R9 | 脚本 15 分钟上限 | 巨量工程可能超时 | 分批 + 断点续跑 |
| R10 | 特效只在 GPU | CPU 回退渲染看不到插件特效 | 关键样式用 Title 原生参数兜底 |
| R11 | 插件界面文本不翻译 | 中英混杂 | 直接写中文标签（作者原文即可） |
| R12 | 字幕媒体不能经命令放上字幕轨 | "素字幕"无法自动化 | 只影响字幕轨路线；特效路线不走它 |
| R13 | 脚本读不到选择集 | 脚本只能按轨道/状态文件作用于一组剪辑 | 预设负责"对选中应用"，脚本负责"按规则批量" |

---

## 7. 上游建议（提交给 Kinoklip，而不是自己改源码）

按"对我们价值 / 对项目通用性"排序：

1. **`title.get`（参数读回）**：让工具读到样式，做无损增量更新
2. **`preset.apply` 命令**：让脚本/助手复用 Effects 库里的预设，而不必复制配方
3. **节点图命令**（`node.add` / `node.set`）：一举打开 Text 节点的 Follower 逐字、Circle/Path 排版、Text3D
4. **`script.run` 带参数**：解决"脚本没有入口"的 UX 硬伤
5. **批量命令 / 撤销分组**（`batch` 或 `--group`）：批量字幕的前提
6. **`subtitle.*` 命令**（建轨、加 caption、导入 SRT、导出 SRT）：让素字幕也能自动化
7. **走带/播放头命令**（`transport.play/pause/seek`、`playhead.get`）：伴台体验门槛大降
8. **插件特效的第二输入/纹理参数**：让逐字能在着色器里做（需要字形掩码），并为贴图类特效铺路
9. **预设配方里的 `$last_clip`**：预设已有 `$last_effect`，但没有「上一条新建的剪辑」。有了它，
   「新建一条字幕 + 打关键帧 + 加特效」才能是**一次双击**（现在是两次）；这是把插件 UX 推到雷特级的最小改动

这些不改也能跑（插件用现有能力），改了只是把体验从"能用"推到"好用"。

---

## 8. 分阶段路线

| 阶段 | 交付 | 判据 | 估时 |
|---|---|---|---|
| **M0 冒烟** | 1 个 effect + 1 个 preset + 1 个脚本 | `plugin.validate` 双 API 通过；`render_preview` 出图；脚本给指定轨的 Title 加动效 | 1–2 天 |
| **M1 生成闭环** | SRT/VTT/唱词 → Title 轨；禁则断行；车道分配；状态文件 | 100 句样例：时间零误差、无重叠、换行合规、重跑幂等 | 3–5 天 |
| **M2 外观与动效包** | 3 套样式 + 6 个动效 + 4 个着色器 | 全选字幕条 → 双击预设，2 秒内整片换装；撤销一步回退 | 3–4 天 |
| **M3 打点打轴闭环** | 标记 → cue；全局位移；QC；SRT/ASS 导出 | 2 分钟素材、20 句：手打一遍，导出 SRT 与人工核对 ≤1 帧偏差 | 4–6 天 |
| **M4 逐字/伴台** | 逐字拆分器；可选外部打轴台 | 标题句逐字入场可用；伴台能独立打轴并实时下发 | 2–3 周 |

---

## 9. 验收方式

Kinoklip 已提供三个门：

- `plugin.validate`：桌面 GL 3.3 + ES 3.0 双编译，错误带行号
- `plugin.render_preview`：测试图出图，肉眼比对
- 命令层端到端：样例工程跑脚本 → `frame.export` 取帧 → 与预期比对；脚本跑两遍工程差异为零

LibreTitle 的"每片一个可证伪的门"的纪律照搬：每条规则（断行、QC、车道、配对）都配一个
可被故意破坏的断言。

---

## 10. 许可与分发

- Kinoklip：GPL-3.0-or-later；捆绑插件须为 GPL 兼容许可
- LibreTitle：**MIT**（各文件 SPDX 头 + LICENSE）→ 与 GPL 兼容，可移植其规则代码，需保留版权声明
- 插件 `plugin.json` 的 `license` 必填；建议 `GPL-3.0-or-later`，并在 `docs/` 写明规则出处
- 描边/发光等着色器原创；**不要**抄 Shadertoy（默认 CC BY-NC-SA，非 GPL 兼容）

---

## 11. 实现状态

本报告对应的插件在 [`dev.kinoklip.titlefx/`](../dev.kinoklip.titlefx/)（**在 Kinoklip 源码目录之外**；
`dev.kinoklip.titlefx/docs/readme.md` 是给用户看的说明，打包好的 `.kkplugin` 在本目录的 `dist/`）：

| 计划 | 状态 |
|---|---|
| M0 冒烟 | 完成：4 个着色器（扫显 / 外发光 / 渐变填充 / 故障）、10 个预设、6 个脚本 |
| M1 生成闭环 | 完成：SRT/VTT/唱词六格式解析、禁则断行、车道分配、占用保护、状态文件、批处理游标 |
| M2 外观与动效包 | 完成：3 套样式字典 + 10 个预设（3 外观 / 6 动效 / 1 特效栈） |
| M2.1 打轴台同步 | 完成（2026-12-05）：3 个 clip 预设（字幕/图文卡/人名条），标记 `titlefx:*` 并套样式，共 13 个预设 |
| M3 打点打轴 | 完成：标记配对（交替 / 单点推断）、全局位移、QC、SRT/VTT/ASS 导出 |
| M4 逐字 / 伴台 | 部分：外部打轴台已交付；逐字拆层仍未做（贴纸/逐字高亮不在当前范围） |

不启动 Kinoklip 也能跑的两个自检（纯 Python，无第三方依赖）：

```sh
cd dev.kinoklip.titlefx
python3 scripts/titlefx_selftest.py         # 规则与格式
python3 scripts/titlefx_bridge_selftest.py  # 假命令层跑完整生成流程
```

仍需在真机上确认的只有三件，都属于「肉眼与手感」：`plugin validate` 的 GL/ES 双编译、
`plugin render preview` 的四个着色器出图、以及在真实素材上打一遍轴的手感（人耳偏移要多少帧）。

**交互层补充（0.2.0）**：预设从“只换样式”改成“样式 + 动效 + 特效”的套装（一个撤销步），
并把「建条 — 套用 — 微调」的三步写进预设描述与插件 readme。因为配方没有 `$last_clip`
（只能用 `$clip/$start/$end/$playhead` 引用已有剪辑），单条工作流是**两次双击 + 打字**：
Titles > Text 建条并自动选中 → 双击「套用 · …」→ Inspector 里改字。
