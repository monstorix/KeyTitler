# 字幕特效（Title FX）

用 Kinoklip **已有的** Title 剪辑、关键帧、形状图层、特效栈与命令层，做一套"能批量录入、能打轴、
能套动效"的特效字幕。不改 Kinoklip 源码。

设计依据与能力边界见同目录的评估报告：[`docs/subtitle-plugin-evaluation.md`](../../docs/subtitle-plugin-evaluation.md)。

## 为什么是 Title 剪辑，不是字幕轨

Kinoklip 的字幕轨（ST1）是**覆盖层**：`src/render/GlRenderer.cpp` 的 `ClipKind::Subtitle` 分支
直接返回，字幕不参与图层合成，挂不上特效、变换与遮罩。

Title 剪辑走正常图层路径，能挂任意特效与关键帧。所以本插件的字幕 = **一条专用视频轨上的 Title 剪辑**，
每句一条。代价：Kinoklip 的"导出字幕"只认字幕轨，字幕后期的 SRT/VTT 由本插件的脚本写出。

## 安装（AppImage）

以 AppImage 运行时，用户插件目录是 `~/.local/share/Kinoklip/plugins/`（可用环境变量
`KK_PLUGIN_USER_DIR` 改；开发版程序名不同时会换成对应的目录）。三种装法任选：

| 方式 | 做法 |
|---|---|
| **拖放**（最快） | 把 `dev.kinoklip.titlefx.kkplugin` 拖到 Kinoklip 窗口 |
| **Install…** | Preferences > Plugins > **Install…**，选 `.kkplugin` 文件 |
| **Install Folder…** | Preferences > Plugins > **Install Folder…**，选 `dev.kinoklip.titlefx/`（含 `plugin.json` 的那个目录）；或直接拷到 `~/.local/share/Kinoklip/plugins/` 再按 **Reload** |

装好后：

1. 插件带脚本，安装后是**关闭**的：在 Preferences > Plugins 里读一眼权限再打开
   （`project.read` / `project.edit` / `files.read` / `files.write`）。
2. 着色器与预设无需启用即可用（Effects 库的「字幕特效」文件夹）。
3. `titlefx.config.json` 写在**装好的插件目录里**，重新安装会以包内的默认配置为准，要保留配置就先拷出来。
   发布状态（cue ↔ 剪辑 id）改写到 `~/.local/share/titlefx/plugin-state.json`，重装、升级插件都不会丢；
   旧版留在插件目录的 `titlefx.state.json` 仍会被读一次。

## 最省事的用法：两次双击，不用脚本

加“一条”带特效的字幕，全程不碰文件：

1. **建条并打字**：Effects 库 > **Titles** > **Text** 双击（或拖到时间线）。播放头处出现一条 Title，
   **已经选中**，Inspector 停在 Title 页——直接输文字，回车换行。
2. **一步上样式和动效**：Effects 库 > **Toolbox > Presets > 字幕特效**，双击「**套用 · 播控**」。
   字号、颜色、描边、投影、位置、淡入淡出一次到位；「套用 · 综艺」还会加上渐变填充与外发光。
   整个配方是**一个撤销步**。
3. **微调**：换动效（动效 · 上滑 / 打字机…），参数在 Inspector 里改，曲线在 Keyframes 面板；
   想加底板就在 Title 页的 Layers 里加一个 Shape 层。

> 为什么不是“一次双击就建好带特效的条”：预设只能拿 `$clip / $start / $end / $playhead` 引用**已经存在**的剪辑，
> 命令层没有“上一条新建的剪辑”这个占位符（没有 `$last_clip`），所以“新建 + 打关键帧 + 加特效”在同一个预设里做不到。
> 已列为上游建议（评估报告 §7）。

## 批量与打轴：脚本

一句一条地做用上面的两次双击；**整段**字幕才需要脚本。

1. **准备文本**：File > Import > Subtitle 导入 `.srt` / `.vtt`（进媒体池即可，**不要**拖到时间轴），
   或者把唱词文本放到插件目录并在 `titlefx.config.json` 里写 `"source": "text"` 与 `"text": "台词.txt"`。
2. **选样式**：改 `"style"`——`styles/*.json`（`broadcast` / `variety` / `film`）或 `templates/*.json`（如 `newsbar`）。
   脚本按 v2 模型解析：`layout + elements` 折成绝对坐标，字幕剪辑的第一个文本元素作为基础层，
   底板形状层加在最底，`animation` 决定首尾关键帧（`fade` / `slide_up` / `slide_x` / `pop`，
   也可在样式里直接写字典）；`motion` 只作为旧样式（v1）的兼容路径。也可以直接用预设对已有字幕条套外观。
3. **生成**：Workspace > Scripts > 「字幕 · 批量：从 SRT/VTT/唱词生成」。
   它按 42 字/行、两行上限做禁则断行，把句子分配到 2–3 条视频轨（车道），逐条 `title.add`
   并打上入场/退场关键帧与样式里的特效。
   一次最多 `batch`（默认 50）条；没做完会写回 `cursor`，再运行一次接着做。
   时间或句数变了要重排：把 `rebuild` 设成 `true` 再跑，它会先删掉上一次生成的（只删自己记录过的）。
4. **打轴（可选）**：文本先按行备好，播放时按 **M** 在每句入点/出点各打一个标记，然后运行
   「字幕 · 批量：标记转字幕（打轴）」。标记按顺序、交替配对成入点和出点；
   标记只有句数那么多时自动改成"单点推断"（出点 = 下一句入点）。
   人耳普遍偏早/偏晚，用 `offset`（帧）整体推一下。
5. **检查与导出**：「字幕 · 检查（QC）」报字数/行数/时长/间隙/重叠/空格；
   「字幕 · 导出 SRT/VTT/ASS」把字幕写到工程旁边（同名 `.srt` / `.vtt` / `.ass`）。

改文本不必重来：把新文本放进 `text` 指向的文件，运行「字幕 · 批量：只更新文本」，
只改字不改样式与时间（条数必须一致）。

> 用预设手动做的那几条不在状态文件里：QC 与导出会**退回扫描时间轴上的全部 Title**（日志会写明来源），
> 所以随便做几条也能直接检查与导出；“只更新文本”只对批量生成的条生效。

## 自检与样例

不启动 Kinoklip 也能验的纯逻辑（时间码、SRT/VTT、六种唱词格式、禁则断行、车道、标记配对、导出）：

```sh
python3 scripts/titlefx_selftest.py         # 42 项
python3 scripts/titlefx_bridge_selftest.py  # 38 项，假命令层跑完整生成流程
```

`samples/demo.srt` 与 `samples/demo-lines.txt` 是同一段六句的两种形态，拿来点一遍最省事。

## 配置项（titlefx.config.json）

| 键 | 含义 |
|---|---|
| `source` | `media`（媒体池里的字幕文件）/ `text`（唱词文本） |
| `media` / `text` | 指定那一条字幕媒体 / 文本路径（相对插件目录或绝对路径） |
| `text_format` | `auto` 或 `lines` `pairs` `timed_lines` `single_timecode` `numbered_table` `timed_table` |
| `text_pairs` | 打轴时把文本按双行读 |
| `markers_mode` | `auto` / `pair`（入出交替）/ `single`（单点推断） |
| `style` | `styles/*.json` 或 `templates/*.json` 的 id（内置：`broadcast` / `variety` / `film` / `newsbar`） |
| `preset` | `title.add` 用的预设 id（Effects 库 > Titles） |
| `lanes` / `tracks` | 用几条视频轨 / 显式轨道名 |
| `plate_track` | 底板铺到哪条轨（空 = 不铺；轨道必须显式，脚本不猜“字幕轨下面那条”） |
| `offset` / `gap` | 全局位移（帧）/ 同轨最小间隙（帧） |
| `max_lines` / `max_line_chars` / `cps` / `min_seconds` / `max_seconds` | 断行与 QC 阈值 |
| `batch` / `cursor` | 单次生成上限 / 批处理游标（脚本自己维护） |
| `rebuild` | `true` = 先删掉上一次生成的字幕条再重建（重排时间时用） |
| `dry_run` | 只报告不修改（`TITLEFX_DRY_RUN=1` 也可） |
| `export_path` | 导出路径，空 = 工程旁边与工程同名 |

## 预设（Effects 库 > Toolbox > Presets > 字幕特效）

对**选中的**剪辑双击或拖上去，整个配方是**一个撤销步**。

| 预设 | 作用 |
|---|---|
| 套用 · 播控 | 白字黑边 + 投影、贴底居中、淡入淡出 |
| 套用 · 综艺 | 大字粗描边、渐变填充、外发光、弹入 |
| 套用 · 影片 | 细字、无描边、宽字距、长淡入淡出 |
| 动效 · 淡入 / 淡出 / 弹入 / 上滑 / 下滑 / 打字机 | 只加动效，可与任一「套用」叠加 |
| 特效栈 · 柔光 | 轻微模糊 + 外发光，不动文字与时间 |

**打轴台同步**（同一 Presets 树下的独立分组）：

| 预设 | 作用 |
|---|---|
| 打轴台 · 字幕 | 把选中的 Title 命名为 `titlefx:subtitle`，套播控样式；打轴台会把它当已标记候选 |
| 打轴台 · 图文卡 | 命名 `titlefx:card`，加底板/姓名/职务三层，用于静态人名条或图文卡 |
| 打轴台 · 人名条 | 命名 `titlefx:nameplate`，加姓名底板 |

工作流：

1. 先把宿主自带的一条 Title（Effects > Titles > Text）拖入时间线；
2. 再双击或把「打轴台 · …」预设拖到这条 Title 上；
3. 打开打轴台的「从时间线同步」，已标记候选默认勾选，接管后按打轴台模板重绘。

> 这些配方用的是 `title.set` / `effect.add`：**选中的必须是 Title 剪辑**，否则整条配方会被拒绝（不会改一半）。
> 预设只能引用已经存在的剪辑；没有 `$last_clip`，所以不能在一个预设里“新建 Title + 打多句关键帧”。
> 打轴台接管只恢复文本/时间，样式仍以打轴台模板为准；两边需要按同一套规格维护。

## 着色器

| 特效 | 用途 |
|---|---|
| 字幕扫显 | `position` 0→1 关键帧 = 擦除/开合，可带边缘亮边 |
| 字幕外发光 | 按 alpha 扩散的可着色光晕（带 80 px 透明边） |
| 字幕渐变填充 | 两色渐变替换文字颜色，原色可按比例保留 |
| 字幕故障 | 条带错位 + 红蓝分离，随机种子只依赖帧号，导出可复现 |

`uTime` 是"剪辑开始后多少秒"，拿不到剪辑长度，所以**退场一律用关键帧**，不要用 `uTime` 硬算。

## 局限（都是 Kinoklip 插件 API 1 的边界，不是实现取巧）

- **没有面板**：不提供波形/预卷/自动推进的打轴台；打轴靠 M 键标记或外部工具。
- **逐字变换要拆图层**：Title 只有 `writeOnEnd`（逐字显影）。逐字位移/旋转/缩放需要每字一层 +
  每层关键帧（脚本可以做，成本随字数上升，适合标题句）。卡拉OK 变色还要每词两层。
- **脚本读不到选择集**：脚本只能按状态文件/轨道批量作用；"对选中应用"由预设负责。
- **样式读不回**：`clip.list` 不含 Title 参数，`title.layer_list` 只给文本。所以重跑会以配置为准，
  手改的样式会被覆盖；要保住手改就用「只更新文本」。
- **撤销按调用计**：每生成一条字幕是一个撤销步，所以有 `batch` 上限。
- **CPU 回退渲染下插件特效不显示**（Kinoklip 的既有行为），此时字幕仍然靠 Title 原生参数显示。
- **拖剪辑边界后**尾部关键帧不会跟着挪：重新跑一次生成，或只用入场动效。
- **批量只发字幕剪辑**：按 `clips[role=subtitle]` 的 `elements` 发文本、额外文本层与形状（含底板）；
  额外文本层按元素 `bind` 取字（`fixed:直播中` 或 `cue.text`），不处理人名条的职务/姓名自动拆分。
- **底板素材/合成/生成器**：字幕剪辑里的 `media`、`composition`、`generator` 会按句铺到
  `plate_track`（优先级 generator > composition > media），素材短于句子时截断；轨道被别的剪辑
  占用、或素材不在媒体池会直接报错并回滚这一条，不会留半截。

## 许可与出处

- 本插件：GPL-3.0-or-later（与 Kinoklip 的捆绑要求一致）。
- 规则移植自 LibreTitle（同工作区的 `libretitle/` 仓库，MIT，Copyright (c) 2026 libretitle contributors）：
  禁则断行（`line_break.hpp`）、唱词六种格式（`cue_text.hpp`）、QC 阈值（`lint_rules.hpp`）、
  打轴配对与全局位移（`timing_engine.hpp` 的语义）。着色器为本插件原创。
