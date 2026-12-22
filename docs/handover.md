# KeyTitler 键幕 项目交接与记忆（2026-12-03）

[English](handover.en.md) | 简体中文

> 这份文档是"人不在也能接手"的版本：架构、契约、决策、踩坑、待办都在这里。
> 代码仓库：<https://github.com/monstorix/KeyTitler>（项目名 KeyTitler；**SHA-256 对象格式**，需 git ≥ 2.42）。
> 自检：`cd timing && python3 -B tests/selftest.py`（当前 **1199** 项，全绿）。

## 1. 项目是什么

两个东西，一个仓库：

1. **KeyTitler 插件**（`io.github.monstorix.keytitler/`）：面向 Kinoklip 的独立字幕渲染插件（4 个 GLSL：
   扫显、外发光、渐变填充、故障），带 `styles/`、`templates/` 样式与图文卡模板资产，
   供打轴台读取；**不改 Kinoklip 源码**。
2. **KeyTitler 打轴台**（`timing/`）：独立 PySide6 工具，键盘打轴。读粗剪时间轴的音频、对齐稿件、打轴，
   再通过 Local Control 把字幕"发布"成 Kinoklip 的时间线剪辑。

**北极星**：编辑在打轴台里把"文字—时间—样式"一次做完，发布后不再回 Kinoklip 拖位置。KeyTitler 以独立插件身份接入 Kinoklip：插件 id 为 `io.github.monstorix.keytitler`，打轴台是独立程序；两者都不改宿主源码。旧 `dev.kinoklip.keytitler` 的工程特效引用会失效，需要重新挂。
详细目标/边界见 `docs/goal-and-scope.md`。

## 2. 目录地图（接手先看这些）

```
io.github.monstorix.keytitler/        插件：effects/*.glsl、styles/、templates/、plugin.json
timing/
  titlefx_timing/
    ui.py            主窗口（工作模式/工具栏/统一对象表/波形/预览/接管入口）
    doc.py           Document/Cue 数据模型、JSON、样式/字段/语言加载
    publish.py       发布器：块/逐条、自愈、关键帧、底板、特效、语言应用
    rundown.py       节目单派生模型/车道/冲突预检/块切分（P0，无 Qt）
    rundowndlg.py    非模态节目单窗口（P1）
    lanetimeline.py  编排工作台横向车道时间线（标尺/段落带/条目块/选中）
    template.py      模板 v2：elements/clips、resolve、override、clip_elements
    styledlg.py      模板编辑器（左图层 + 中画布 + 右检查器；模板时间条）
    canvas.py        画布（选中/拖动/缩放/对齐/工具/撤销）
    objecttable.py   统一对象表模型（字幕句 + 图文卡 + 外部标题）
    cardui.py        图文卡编辑对话框与卡片控制器
    hostctx.py       session.info 的 live 上下文解析（播放头/选择/撤销）
    timeline_sync.py 时间线同步对话框（声音/波形/接管）
    takeoverdlg.py   从时间线接管标题的勾选对话框
    templatelib.py   统一模板库（字幕+图文卡，缩略图/套用/新建卡/派生/导入导出）
    api.py           稿件系统客户端 + 段落→cue 映射 + 版本对等
    manuscriptdlg.py 「从稿件系统拉取」对话框
    settings.py      本机 UI 偏好（配置目录下的 ui.json）
    paths.py         用户目录：XDG / Windows AppData，TITLEFX_*_DIR 可覆盖
    i18n.py          界面文案目录与运行时翻译（T / translate_widget_tree）
    rules.py         规则加载（按语言一份 JSON，三级合并）
    segmentation.py  断句（DP、行首禁则、words 模式）
    manuscript.py    稿件解析（标签/职务词/说话人/内容类型）
    checkup.py 对帧体检、media.py 媒体、timeline.py 粗剪、audio.py 播放、kino.py 命令层（POSIX 套接字 / Windows 命名管道）
  data/
    languages/zh-Hans.json, en.json   断句 + 稿件 + 内容类型规则
    fields.json                       编辑器字段表（layout/kinds/clip/extras/animation）
    insert_types.json                 主界面「+ 新建」的字幕/图文类型与默认值
    nameplate.json                    人名条默认模板（v2 + clips）
    animations/*.json                 fade / slide_up / pop / slide_x
    i18n/en.json                      界面英文文案（中文原文为键，缺项回落中文）
  tests/selftest.py                   1199 项无界面自检（FakeKino）
  docs/                               所有研判与规范（见第 11 节）
docs/ 与 README.md                    仓库根文档
```

## 3. Kinoklip 命令层契约（最容易踩的地方）

- 连接：Local Control 的 JSON 行协议；握手 `session.info`；只读 `project.info/track.list/
  clip.list/media.list`；写 `title.* / clip.* / effect.* / keyframe.* / track.add /
  marker.* / generator.add / transition.* / project.save`。
- **参数名陷阱**
  - `title.layer_move` 用 **`by`**（正数上移；已在最顶会报 `out_of_range`，先 `layer_list` 再移）；
  - `clip.trim` 用 **`delta`**；
  - `clip.set` 的 `clip` 是**整数单值**（`clip.delete` 才是字符串列表）；传列表会报
    `parameter "clip": a value of type integer is expected`，`titlefx:` 标记写不上；
  - `keyframe.set` 的 `at` 是**时间线帧**（内部换算成剪辑内帧）；范围 `[start, start+duration-1]`，
    在 `end` 帧打键会报 `the time must be inside clip N`；
  - `generator.add generator=<id>`（不是 `type`）；`effect.add` 返回 `{"effect": {...}}`，
    实例 id 用于 `effect.set/keyframe.set effect=`；
  - `clip.add media= track= at= source-in= source-out=`；composition 的媒体 id 也能放。
- **轨道**：`clip.track` 生效：`auto` / `above` 按角色（字幕取最上面，人名条/固定文本用
  `track_above(k)`），`V3` 指定已存在的轨；`clip.plate_track` 指定/共享底板轨，`auto` 时
  字幕首次自动腾轨（`migrate_for_plate`，记住 `doc.plate_track`）。显式轨缺失会在发布前拒绝，
  不会被删完旧剪辑才发现。
- 特效/节点能力边界见 `docs/kk-effects.md`（上游 2026-12-20 再核 `048dd43b`：1.16.1 issue #26 已接入，1.16.2–1.17.3 无新增；仍无 `comp.*`）。

## 4. 发布流程（`publish.py`）

1. `docmod.apply_language(doc.language)` 重绑断句/稿件规则；
2. 解析首个样式模板 → `clip_spec = clip_by_role("subtitle")`；**`copies` 是唯一真源**
   （`per_block` 块模式 / `per_cue` 逐条；顶部"模式"只是写 override 的快捷方式）；
3. 清 `doc.plate_clips`；若字幕剪辑有底板且未分轨 → 先腾轨；
4. 块模式：按 `block_max` 分组 → `plan`（patch / refresh / rebuild）→ 建/改；
   逐条模式：一 cue 一剪辑，增量 patch；
5. 人名条（同期声/现场声合并）、固定文本、非字幕逐条（`copies: per_cue`）、底板
   （媒体/生成器/节点合成）依次补；
   最后 `publish_cards()` 发定时图文卡（M1/M2 做 static/scroll/pages；见 `docs/timed-cards-design.md`）；
6. 自愈：`validate_published()` 用 `clip.list` 校对，宿主里被删的剪辑退回未发布；
   `block_layer_state()` 判断基础层/副本是否还在；
   UI 在发布前调用 `check_host()` 轻对账：比文档记录过的剪辑（存在/标记/时间/文本/
   卡片字段）与文本层样式参数；样式差异只读，可显式“按文档修宿主样式”写回；
   另有宿主上下文轮询（播放头/选择/撤销位置）与“定位选中标题/在宿主当前帧新建”两个动作；
7. 更新批处理：块内改字、逐条改字、样式写回、补标记收集为 `batch.run`（每批 ≤200 步，
   一个撤销步），旧宿主不支持时自动退回逐条；创建、改时间仍单步，不承诺整次发布一步撤销。
   发布报告记录撤销栈起止位置与增量，不提供自动“撤销本次发布”动作。
8. 报告：steps/added/updated/skipped/blocks/nameplates/statics/plates/cards/errors/notes，
   以及 undo_before/undo_after。

**不变量**：
- 画布上底板必须画在文字下面，与发布 `ensure_plate_bottom` 保持一致；
- 一个块共享一条剪辑，块内句子是文本图层 + 透明度关键帧；基础层隐藏；
- 剪辑至少保留一个文本图层（发布靠它绑字幕）；
- 已发布文档禁止"替换导入/增量更新"（避免孤儿剪辑），提示先取消发布。

## 5. 模板 v2 与编辑器

数据（`template.py`）：

> 2026-12-06 新增：`driver`（`sequence`/`single`/`merged`，可多选，缺省按 `usage` 推断）、
> `presentation`（`static`/`scroll`/`pages`，仅 `single` 使用）、元素 `slot`
> （`{source,fallback,prefix}`，优先于 `bind`）。旧模板不写这些键时行为不变。

```json
{
  "layout": {"x": 0.5, "y": 0.11},
  "elements": [
    {"id":"sub","kind":"text","role":"subtitle","to":"group","size":52,"bind":"cue.text"},
    {"id":"plate","kind":"shape","role":"plate","to":"sub","shape":"rounded","w":1500,"h":150}
  ],
  "clips": [
    {"id":"subtitle","name":"字幕","role":"subtitle","elements":["sub","plate"],
     "bind":"cue.text","copies":"per_block","track":"auto",
     "media":"", "composition":"", "generator":{},
     "effects":[{"type":"plugin:io.github.monstorix.keytitler/glow","params":{"radius":20},
                 "keys":[{"param":"radius","at":0,"value":"8"}]}]}
  ],
  "animation": "fade", "effects": []
}
```

- 元素定位：`to: frame | group | <元素 id>` + `dx/dy`；`resolve()` 算绝对坐标；
- **元素级 bind > 剪辑 bind**；支持 `cue.text / cue.speaker / cue.speaker.name /
  cue.speaker.title / fixed:…`；人名条不再强制换行；
- 覆盖：`doc.style_override` 稀疏 `{layout,elements{id:{}},animation,clips{id:{}}}`，
  结构改动写全量 `{"template":…}`；`doc.nameplate_override` 同构；
- 对话框：**三栏（图层 | 画布 | 检查器）**，输出剪辑用下拉切换；图层列表在左栏，
  随输出剪辑切换；右栏只放当前剪辑/选中元素的上下文属性；
- 画布（`canvas.py`）：选中/拖动写 `dx/dy`、方向键、吸附（0.5/其它元素中心，±0.4%）、
  形状 8 控制点缩放、双击改字、对齐菜单（左中右/上中下/画面居中）、参考线、Ctrl+Z/Y；
  抓取半径 7px、控制点顺序对齐 Kinoklip `TransformGesture`；
- 属性栏：剪辑行两列 + 「选择底板素材…」「节点合成」下拉 + 可折叠
  「组位置 / 动效 / 选中元素属性」+ **程序化底板**（类型/颜色/角度/长度/半径/关键帧表）+
  **特效表**（id / `k=v;…` / `param@帧=值;…`）；高级项折叠；
- 图标：`QIcon.fromTheme` → `QStyle` 标准图标兜底（不另造资源）；按钮尽量纯图标 + tooltip。

## 6. 动画底板（三种来源，优先级 generator > composition > media）

- `media`：带 Alpha 的 MOV/PNG 序列，`media.import` 后按块/组/整段 `clip.add`；
- `generator`：`solid_color / linear_gradient / radial_gradient / four_color_gradient /
  composition_clip`，参数可打关键帧（`clip.generator.keys`）；
- `composition`：填媒体池里合成 id 或名称（kind=composition），按块 `clip.add`；
- 字幕底板：腾轨后放字幕下一条；人名条/固定文本：底板在下、文字在上的一对新轨；
- 素材比块短会截断并 note；关掉后下次发布清 `doc.plate_clips`。

## 7. 规则外置（`docs/rules.md`）

`data/languages/<lang>.json`：`segmentation`（句末/分句、禁则、连词、标点、no_line_start、
`mode: chars|words`）+ `manuscript`（tags、titles、not_speakers、speaker 长度、tag 括号、
colons、**content_types**）。用户覆盖放 `~/.local/share/titlefx/data/languages/<lang>.json`（递归合并）。

- 行首禁则是**软禁则**（代价 40，比硬切更差、比不可断轻）；
- 内容类型：**role 优先、kind 次之**；`cue` 决定上屏归类（导语/正文都是 vo）。
  新增标签只改 JSON，导入勾选、预览计数、过滤、增量守卫全部跟随；
- `doc.language` 随文档保存；「字幕 → 语言」切换；发布前再次 apply。

## 8. 稿件系统（`docs/manuscript-api.md`）

- 客户端 `api.Client`（稿件系统 v1.5，2026-12-20 适配）：`docs_page/docs(date,status="",**filters) /
  content(id) / meta(id)`；v1.5 新增 `rundowns(date,…) / rundown(id) / rundown_cols() / tags(kind)`；
  自动翻页读**顶层** `meta.pages`（此前误读 `data.meta`，超过一页会丢页——已修）；
  错误映射 401/403/404（403 带服务端 scope 提示）、5xx 重试一次；token 打码；
- token 读取顺序：`TITLEFX_API_TOKEN` → 仓库根 `.env`/`dotenv`（`KEY=值` 或**只放一行 token**）
  → `~/.config/titlefx/api.json`；**`.env`/`dotenv` 均被 .gitignore**；测试库当前
  `127.0.0.1:8402/api`（换库就改 dotenv）；当前测试 token 只有 docs 权限（`rundowns.*` 返回 403，缺 `rundowns.read`）；
- 列表字段（v1.5 新增）：`platform{code,name,doctype_label}`、`tags[]`、`review_stage/review_outdated`；
  `DocSummary` 与 `platform_label()/tag_label()/review_note()` 已接；列表 tooltip 带平台/标签/审核，
  版本列与预览标「改稿待复审」；
- 段落映射：跳过 `role=signature`、纯标签行、与标题重复行；剥段首标签（marker 或 `【…】`）；
  `kind/role → content_types`；再走本地断句/说话人拆分；
- 对话框：日期+状态列表（"全部"不再错传 `status=1`）、懒加载正文、按内容类型勾选
  （导语/正文/同期声/现场声，来自规则）、追加/替换/增量；「✓已是最新」标记；过滤或仅部分类型时禁用增量；
- 增量：按段落 `index` 重建 cue；未变段落与"改动但句数相同"的段落**保留已打时间**，
  新增段落时间 0，删除段落消失；`doc.api = {id,ver,etag,fetched_at,index_map,paragraphs}`；
- 对账：`文件 → 对账当前稿件`；打开带 `doc.api` 的文档会静默比对 ver/etag；
- 串联单 `/v1/rundowns`、`/v1/rundowns/{id}`、`/v1/rundown-cols` 客户端已就绪（phase D 前置），界面暂未加；
  标签字典 `/v1/tags` 可读；全部以 `docs/manuscript-api.md` v1.5 为准。

## 9. 本机配置与数据

目录统一由 `timing/titlefx_timing/paths.py` 算：Linux 走 XDG，Windows 走 `%APPDATA%` / `%LOCALAPPDATA%`；
`TITLEFX_CONFIG_DIR` / `TITLEFX_DATA_DIR` / `TITLEFX_CACHE_DIR` 可整体覆盖（旧 POSIX 路径不变）。

- 配置 `config_dir()`：Linux `~/.config/titlefx`，Windows `%APPDATA%\titlefx`；
  `ui.json` 存导入内容勾选（`contents`）等界面偏好，合并写、0600；`api.json` 存可选 token（不推荐，优先环境变量/dotenv）；
- 数据 `data_dir()`：Linux `~/.local/share/titlefx`，Windows `%LOCALAPPDATA%\titlefx`；
  `templates/`（用户模板）、`data/`（规则覆盖，语言在 `data/languages/`）、`audio/`（拼出来的粗剪音轨）；
- 缓存 `cache_dir()`：Linux `~/.cache/titlefx`，Windows `%LOCALAPPDATA%\titlefx\cache`；
  对帧体检的 `check.txt`、`tools/probe.py` 的出图/出音都写这里；
- 文档文件：`<工程名>.titlefx.json`，与 Kinoklip 工程并列。

## 10. 构建、测试、发布

```bash
cd timing
rm -rf __pycache__ tests/__pycache__ titlefx_timing/__pycache__
python3 -B tests/selftest.py           # 1199 项，全绿才提交
cd .. && python3 pack.py               # dist/：插件 .kkplugin + keytitler-timing{,-linux,-windows}.zip
```

- **离屏测试**：`QT_QPA_PLATFORM=offscreen`；FakeKino 记录命令、剪辑、图层、marker、特效、生成器；
- **坑**：旧字节码会导致假通过/假失败 → 每次先删 `__pycache__` 并 `sleep 1`；
  沙箱里偶尔 `bwrap` 失败（写 `~/.ssh`）→ 用 `required_permissions=all`；
- 提交：`git add -A`（**不要**提交 `dotenv`/`.env`/`dist`）；仓库是 SHA-256，旧 git 会报
  "接收端不支持这个哈希算法"。
- 打轴台两种安装方式：`install/install.sh`（Linux，装到 `$PREFIX/share/titlefx`）与
  `install/install.ps1` + `install.cmd`（Windows，venv 在 `%LOCALAPPDATA%\KeyTitler`）；
  `pack.py` 把对应脚本塞进平台 zip，Windows 快捷方式图标用 `install/keytitler.ico`；
  `install.sh` 在仓库里是 0755，zip 解压丢了执行位时用 `chmod +x` 或 `bash install/install.sh`；
- Windows 分支（`paths._windows`、命名管道）只能在自检里模拟，真机仍需跑一遍安装与连接。

## 11. 文档索引

| 文件 | 内容 |
|---|---|
| `docs/goal-and-scope.md` | 目标、北极星、三个不变量、围栏 |
| `docs/element-model.md` | 元素数组 + 相对定位的由来与三步计划 |
| `docs/template-editor-ux.md` | 双栏编辑器的 A/B/C/D 分期与验收 |
| `docs/visual-editor.md` | 画布 V1–V3、属性窗格、模板库 |
| `docs/plate-media.md` | 动画底板：命令、约束、P1 |
| `docs/kk-effects.md` | 剪辑特效链/OFX/DCTL/节点合成能力与边界（含上游复核） |
| `docs/animated-elements.md` | 入场/人名条/每句底板的研判 |
| `docs/rules.md` | 语言规则、content_types、用户覆盖 |
| `docs/manuscript-api.md` | 稿件 API 对接、映射、增量与对账 |
| `docs/timed-cards-design.md` | 定时图文卡（Card 模型 + static/scroll/pages）设计与 M1–M6 进度 |
| `docs/rundown-p0-p1-design.md` | 节目单 P0/P1：段落、车道、冲突预检、块切分与 P1 窗口原型 |
| `docs/timeline-sync-review.md` | 时间线已有标题的读取/接管/轻对账（M5.1–M5.4） |
| `docs/workflow-migration-review.md` | 模板融合（usage）+ 工作流研判（模式化/统一列表/宿主联动） |
| `docs/performance-review.md` | 性能排查与上限（波形缓存、ffplay 退出、插件采样） |
| `docs/cueing-gaps-review.md` | 连续打轴的末句空位、句间停顿与波形精确编辑研判 |
| `docs/workflow-ideal.md` | 宿主快捷建片段 → 打轴台联动拉取/编辑/打轴/发布的目标工作流与分期（W1–W4） |
| `docs/cue-reuse-assessment.md` | 字幕片段复用（cue snippets）：现状、方案比较、片段格式、架构评估与落地记录 |
| `docs/ui-usability-audit.md` | 加入片段库后的界面易用性审计（菜单/工具栏/快捷键实测与处置） |
| `docs/toolbar-menu-balance.md` | 工具栏/菜单栏平衡研判：现状、候选逐项判定与 P0/P1 落点（2026-12-20） |
| `docs/ui-copy-style.md` | 界面文案规范：原则、术语表、禁用口语与守卫测试（2026-12-21） |
| `docs/new-subtitle-document-assessment.md` | 新建字幕项目与宿主切换接入研判：入口、绑定元数据、命名、守卫与验收（2026-12-21） |
| `docs/main-ui-review.md` | 主界面“打轴列表混插图文卡”的评估与 A/B/C/D 方案（A/B/C/D 已实施） |
| `docs/timeline-audio-takeover-review.md` | 取声音/波形与接管标题是否合并为“从时间线同步”的研判（推荐单入口、两段可选） |
| `docs/review-2026-12-04.md` | 前一 IDE 的只读复盘（缺口 + 规范偏差 + 修正顺序） |
| `docs/review-2026-12-04-fixes.md` | P0/P1/P2 修正记录与 M1–M6 落地记录 |

## 12. 关键工程决策（为什么这么做）

- **界面语言与文档语言分离**：`ui_language` 只影响菜单/提示，`doc.language` 决定断句与稿件规则；英文文案以中文原文为键，集中放在 `data/i18n/en.json`，动态控件在创建点取词，持久化字段（模板名、列键、规则标签）不翻译。

1. **不推上游，最大化本地**：上游迭代快且无法等待；命令层与上游 dev 一致，节点图无 `comp.*`，
   所以走"生成器 + 剪辑特效 + 关键帧 + 放置 composition"。
2. **模板是数据，不是代码**：v2 的 elements/clips/字段表/语言规则全部 JSON；
   旧模板无包袱，直接换新模型。
3. **剪辑是一等公民**：copies/bind/media/generator/composition/effects 都在 clip 上；
   块内共享一条剪辑，逐条模式一 cue 一条。
4. **UI 只留高频**：菜单栏分类，工具栏三组（进→文档属性→出）；状态栏连接徽标可点重连；
   不给独立对话框加版本号。
5. **危险操作加护栏**：已发布禁替换/增量；删除最后一个文本层被拦；关键帧不越界；
   替换/删除都会先删上一轮生成的剪辑。
6. **画布与发布同源**：同一份 `resolve()`/绘制函数，底板压底必须两边一致。
7. **图标不造资源**：主题优先、标准图标兜底。
8. **token 不进日志/仓库**：只读环境或本地文件，错误信息打码。
9. **上游能力（2026-12-20 再核 `048dd43b`）**：v1.16.1 的 issue #26 已落地并**已于 2026-12-09 接入**
   （`title.layer_list params/keyframes` 读回/样式核对/写回、live `session.info` 的 `hostctx` 轮询与
   “定位宿主选中/当前帧新建”、`batch.run` 已有 id 更新批量、`undo.info` 发布前后记录；见 `upstream-1.16-assessment.md`）。
   1.16.2–1.17.3（`de761d03..048dd43b`，282 commits）无新增命令/参数/插件 API，**没有新可借能力**；
   仍无 `clip.duplicate` / `comp.*` / `transport.*` / change feed / `track.delete|move` / 插件 API 2
   （`behavior-spec` 235.7 仍列未做）。插件已无预设/脚本，`preset.apply`/脚本参数不再相关；
   原生 `subtitle.*` 不接入（与不变量 3 不兼容）。剩余缺口继续暂缓、不在本地模拟。

## 13. 踩坑清单（按出现过的问题）

| 现象 | 根因 | 修法 |
|---|---|---|
| 窗口最大化后内容挤在下方 1/3 | `QSplitter.maximumHeight` 被预览最小高度限制，布局垂直居中 | 删掉 QSplitter，改 QHBoxLayout/QGridLayout + 行拉伸；`resizeEvent` 里 `layout().activate()` |
| 切"人名条"右栏不动 | 栈里放的是容器 QWidget，切的是内部 ClipPage（`not contained in stack`） | 记录 `np_container`，`setCurrentWidget` 用容器 |
| 画布新建形状不进图层列表 | `ClipPage.add_element_dict` 误调宿主对话框的 `_warn_clip`，异常吞掉 `_rebuild` | 改调页面自己的 `_warn` |
| 画布底板盖住文字 | 画布按数组顺序画，发布却把底板压底 | 绘制与命中都按 `role=plate` 先画；反转命中顺序 |
| 发布报 `The time must be inside clip` | 在 `end` 帧打关键帧 | 全部改 `end-1`，并加守护测试 |
| `title.layer_move` 报未知参数 delta | 参数名是 `by`，且已到底会 `out_of_range` | 改 `by`，先 `layer_list` 判断 |
| 发布后剪辑没有 `titlefx:` 标记 | `clip.set` 的 `clip` 传了列表；1.16.1 只接受整数 | `mark_clip`/`remark_titles`/逐条改字统一传 `int`；FakeKino 拒绝列表 |
| 删除宿主剪辑后重发 no clip | 没有对账/自愈 | `validate_published` 校对；基础层删了整块重建、副本删了就地刷新 |
| 改样式不生效 | cue 创建时写死 style | `Document.insert` 不回填；导入/粘贴传 `""`；切样式把旧 cue 清回 `""` |
| 模式切换不生效 | 没有整批重建 | `_representation_mismatch` + `reset_representation(force)` |
| 测试假通过/假失败 | `__pycache__` 旧字节码 | 每次删缓存 + `sleep 1` |
| 中文断句句首出现"的/地/和" | 没有行首禁则 | `no_line_start` 软禁则（40 代价） |
| 稿件正文里出现"【新媒用稿】/标题行" | API 只去了部分标题，标签行是独立段落 | 纯标签行跳过、剥段首 `【…】`、与（剥过标签的）标题比对跳过 |
| 导语在类型列显示为"正文" | 只有 kind，没有 content | `Cue.content` + 表格/下拉/过滤同源 |
| 批量脚本生成的字幕没有字号/位置/动效 | 样式已升 v2（`elements/clips/animation`），脚本仍读 v1 的 `title/motion` | `titlefx_lib` 按 v2 解析 `layout+elements+clips`、`animation` 与底板层；ASS 导出同源（已修：v2 路径与 clip.effects） |
| 仓库里出现 `dotenv.bak`（含 API token） | `.gitignore` 只挡 `.env` 与 `dotenv` | 加 `dotenv.*` / `*.bak`；已 amend 该提交并从历史移除、force-push；token 需轮换 |
| 模板里填了轨道却不生效 | `clip.track` 只是显示，发布器按角色硬选 | A3：`track`/`plate_track` 在发布前解析并校验；缺轨直接拒绝，底板可共享一条轨 |

## 14. 待办 / Backlog

- **D：串联单入口**（`GET /v1/rundowns/{id}`；v1.2 无列表端点、当前无数据，暂缓）。
- 画布多选、旋转柄、更多吸附目标。
- "仅导语 0 句"的显式提示；过滤状态在列表版本列标注。
- 英文缩写（Mr.）断句、词级行首禁则。
- OFX/DCTL 路径可移植（绝对路径 → 工程相对）。
- 每个块一份 composition 会重复建节点图，考虑共享方案。
- 节目单 P0/P1（2026-12-09）：Segment / Card 车道字段 / 冲突预检 / 块切分已落地（910 项全绿）；P1 节目单窗口、冲突面板就地「改时间/换车道/确认覆盖」、过滤与折叠保持、段落重叠发布阻断已落地。见 `docs/rundown-p0-p1-design.md`。
- 节目单 P2-A1（2026-12-09）：行级改时间（字幕段整体平移、卡片改起止）、段落行句/卡/冲突/未发布统计、
  工具栏与右键入口已落地；`set_entry_time` 统一时间修改与快照时机。
- 节目单 P2-A2（2026-12-09）：按段落发布已落地（`publish(..., segment=id)`、节目单「发布本段」）；
  只更新本段字幕与图文卡；模式/锚点/轨道变化时拒绝并提示整体发布；人名条、固定文本、辅助逐条、
  动画底板与已删除卡片的孤儿剪辑不处理。真机已验证两段互不影响。
- 节目单 P2-A3（2026-12-09）：节目单支持拖拽改时间；勾选「移动后顺延」时同段后续条目一起平移，
  任何条目会被推出段落范围就整体放弃。
- 节目单 P2-A4（2026-12-09）：图文卡车道参与宿主轨道顺序（aux 底、overlay 中、fullscreen 顶），
  同车道按 priority 叠放；固定车道→轨道池与 suppress 仍未做。
- 节目单 P2-A5（2026-12-09）：节目单可导出 CSV（每行重复段落信息，空段落也导出），
  可从 CSV 导入段落定义；导入只替换段落，不移动字幕或图文卡。
- 新架构 Phase 1（2026-12-09）：`data/insert_types.json` + 主界面「+ 新建」类型菜单。
  字幕类型建 0 帧待打轴锚点；图文类型立即打开 `CardDialog`，按模板/车道/默认时长；
  段落外插入归“未归属”。节目单把空/0 时长句显示为“待打轴”。
- 新架构 Phase 2（2026-12-09）：主界面显示当前段落（随播放头更新）、段落跳转下拉、
  「发布本段」按钮；统一对象表增加「段落」列。剩余：真正的段落分组表与节目单 dock/页签。
- 定时图文卡：M1（模型 + static/scroll）、M2（pages 翻页 + 转场）、M3（“图文卡”页签、
  编辑对话框、四套模板）、M4（卡片绑定 cue、模板另存、`title_scroll` 预设、卡片级
  位置覆盖）已完成；剩时间线拖拽、A/B 真翻页。模板融合与工作流研判见
  `docs/workflow-migration-review.md`（见 `docs/timed-cards-design.md`）。
- M5 融合：M5.1（台词/图文卡统一列表）、M5.2（模板 `usage` + 用户目录优先）、
  M5.3（发布写 `titlefx:` 剪辑名、扫描外部标题、只读行、接管为字幕/卡片）、
  M5.4（轻对账：发布前/菜单检查可读字段与样式，差异先提示，可写回）已完成；
  剩 M5.5 工程 JSON 深度读取（可选，默认关闭）。边界见
  `docs/timeline-sync-review.md`。
- **W1 批量接管**（2026-12-05 已完成）：`文件 → 从时间线接管…` 扫描 V2+ 未记录标题
  （含未标记的宿主新建 Title），勾选后批量接管为字幕/图文卡，时间自动回填；
  无关键帧的单条 Title 按整条一句处理。见 `docs/workflow-ideal.md`。
- **W2 当前帧半联动**（2026-12-05 已完成）：`字幕 → 在当前帧新建字幕句 / 在当前帧新建图文卡…`；
  卡片对话框以当前播放头为起点，并可用 `frame.view` 看开始帧。见 `docs/workflow-ideal.md`。
- **W3 统一标题设计器**（2026-12-05 已完成）：`StyleDialog` 统一为「标题设计器」，字幕/图文卡共用；
  图文卡模板可直接编辑卡片元数据（模式/字数/转场）；模板库按「程序化/合成引用」筛选与标注；
  `CardDialog` 新增「编辑模板…」；宿主 Inspector 只作预览。见 `docs/workflow-ideal.md`。
- **W3.1 边界补齐**（2026-12-05）：人名条独立模板（`templates/nameplates/`，`default` 为内置），
  `Document.nameplate_template` 随文档保存，规则进设计器；模板库「改为其他用途…」支持
  字幕/图文卡/人名条跨用途复制。见 `docs/workflow-ideal.md`。
- **插件瘦身为纯渲染资产包**（2026-12-05）：删除插件全部 13 个 clip 预设、6 个批量脚本、
  配置与样例（`titlefx.config.json`、`samples/`），插件只保留 4 个着色器 + `styles/` +
  `templates/`；`plugin.json` 清空权限；2026-12-06 更名为 KeyTitler 后升 0.4.0。编辑/打轴/发布一律在打轴台完成。
  内置模板可直接改，保存为用户覆盖版；模板库新增「新建…」。见 `docs/goal-and-scope.md`。
- **主界面 A/B**（2026-12-05）：列表加“视图：全部/字幕/图文卡”（只过滤显示，不改发布范围），
  选中/新建自动切视图；波形下部画卡片区间带，点带选中卡片。
- **主界面 C/D1**（2026-12-05）：工具栏「打轴 / 图文」模式与按类型发布
  （`publish.publish(..., scope=subtitle|card|all)`）；左栏统一 inspector：字幕改句属性，
  卡片改模板/时间/轨道/绑定/转场/字段；翻页与高级项仍走 `CardDialog`。
- **D2 统一对象表**（2026-12-05）：`objecttable.py` 的 `ObjectTableModel` + `QTableView`
  替换 `QTableWidget`；行构造/显示/颜色/可编辑标志/setData 都在模型，UI 只做选中/右键/恢复选中；
  表格内联编辑仍通过 `before_edit` 注入 `_snapshot`，可撤销。未做自定义 delegate。
- **从时间线同步**（2026-12-05）：工具栏主入口改为「从时间线同步」split button；
  对话框一次预读 `timeline.read()`（音频段 + V2+ 标题候选），默认只同步声音，
  接管标题显式勾选；下拉保留「只同步声音 / 只接管标题」。`take_timeline(cut=…)`
  复用预读结果，`scan_titles(candidates=…)` 不再重复读 track/clip。
  见 `docs/timeline-audio-takeover-review.md`。
- **工具栏重排**（2026-12-05）：输入（同步按钮 / 拉稿件）→ 打轴/图文任务 → 当前上下文
  （打轴一个「字幕模板」菜单；图文一个「新建卡片」split button）→ 发布 → 更多；
  同步按钮显示未记录标题数，字幕专用工具在图文模式隐藏。见 `docs/main-ui-review.md` §10。
- 模板融合（T1/T3）：模板库已统一列出字幕与图文卡，支持用途筛选、图文卡缩略图、
  “新建卡片”入口，以及从字幕样式“派生为图文卡”（继承版式/配色/底板）；
  用户卡片模板在 `~/.local/share/titlefx/templates/cards/`。
- 模板直接编辑：库内“编辑…”用同一个 `StyleDialog`（`template_mode`）打开模板文件，
  不写文档覆盖；内置模板也可直接改，保存为同名用户覆盖版（删除即回退内置）；
  库内「新建…」从内置默认模板复制一份再编辑，字幕/图文卡/人名条分别写回
  `templates/`、`templates/cards/`、`templates/nameplates/`。套件/group 未做。
- 同显避轨：人名条、固定文本、图文卡都从“空轨优先、最上面补轨”分配；
  先字幕→人名条→图文卡时卡片自动避让，先卡片→后加人名条时人名条向上让，
  三类对象可同帧并存。显示区域是否重叠仍由模板坐标决定。

## 15. 接手第一步

1. `git clone https://github.com/monstorix/KeyTitler`（git ≥ 2.42）；
2. `cd timing && python3 -B tests/selftest.py` 确认 1196 全绿；
3. 起打轴台：`python3 -m titlefx_timing`（需要 PySide6/numpy/ffmpeg；宿主要开 Local Control）；
4. 改任何发布逻辑之前先读 `publish.py` 顶部的约定与本文件第 4 节；
5. 改 UI 之前先读 `docs/visual-editor.md`，并保持"图标主题优先"和"图层在左栏"两条；
6. 改规则只动 `data/languages/*.json`，不要往代码里写词表；
7. 提交前：删缓存跑自检 → `pack.py` → 确认 `dotenv`/`.env`/`dist` 没进暂存区。

## 16. 最近一次会话交接（2026-12-10 · Phase 5/6/7 单壳、时间线画布与底部浮层）

- 状态：节目单 P1/P2、按类型新建 Phase 1、主界面当前段落 Phase 2、节目单停靠区 Phase 3、Phase 3.5 减负与车道池/suppress 地基、Phase 4b 编排工作台骨架、Phase 4c 真实车道时间线、Phase 4d 拖拽与落点插入、Phase 4e 吸附与边界、Phase 5a 单壳四镜头、Phase 5b 波形同轴与专注模式、Phase 5c 发布检查与容量汇总、Phase 6a 时间线画布、Phase 6b 内联改字、Phase 6c 面板打磨、Phase 7a 底部面板浮层、Phase 7b 可伸缩抽屉、宿主兼容预检（1.16.8）、U1 三任务收敛、U2 状态可见性、U3 发布审阅工作区、U4 编辑一致性、U5 视觉与快捷键收口、车道槽位设置、UI 规范复盘、Qt 控件规范重构、连续打轴入口、新句默认时长与时间线拖动、连续打轴列表高度、明暗主题与图标适配完成；`cd timing && python3 -B tests/selftest.py` 1199 项全绿；已在 Kinoklip 1.16.1 真机验证发布主链路。
- 本次改动（HEAD 提交《节目单：补齐 P1 冲突面板与过滤》）：
  - 冲突面板就地「改时间 / 换车道 / 确认覆盖」，每次写回前 `_snapshot`，写回后原地重新预检；冲突清零自动关窗；
  - 节目单过滤器（全部 / 只看冲突 / 只看未发布），段落折叠状态在刷新后保持；插入菜单补「角标」；
  - 段落范围重叠在节目单标红，并在 `do_publish` 发布字幕/全部时阻断；保存不阻断，避免旧档无法落盘；
  - 插入卡片后立即弹出相关冲突摘要；
  - `en.json` 补齐新文案；自检 +10 项，文档计数 857→867。
- 同日后续（本轮）：修复重叠 cue 被合并导致 `preflight` 漏检；`preflight` 增加 `scope` 过滤
  （同车道 error 要求双方都在发布范围，跨层 warning 一方在范围即可），`do_publish` 与发布报告
  按范围检查；新增 `test_rundown_scope`，自检 867→878。
- 同日真机验证（Kinoklip 1.16.1 dev `b0edba9`，空白工程）：
  - 字幕块发布、逐句改字批量（`batch.run`，1 个撤销步）、图文卡发布、全屏覆盖确认后发布、
    `inspect_host` 轻对账均通过；`title.layer_list --params` 能读回文本/字号等参数，对账 0 差异；
  - 发现并修复 `clip.set` 的 `clip` 必须为整数（原传列表，1.16.1 拒绝，导致 `titlefx:` 标记写不上）；
    FakeKino 同步拒绝列表，自检 878→879；
  - 所有测试剪辑已用 `undo.undo` 回滚，轨道与剪辑数恢复；测试工程未保存。
- 同日 P2-A1（可操作节目单）：新增行级「改时间」（字幕段整体平移、图文卡改起止）、
  段落行句/卡/冲突/未发布统计、工具栏与右键入口；`set_entry_time` 统一时间修改与快照时机，
  自检 879→884。
- 同日 P2-A2（按段落发布）：`publish(..., segment=id)` 只处理本段字幕与图文卡；`preflight`
  增加 `segment_id`；节目单工具栏/右键「发布本段」；模式/锚点/轨道变化时拒绝并提示整体发布。
  真机（1.16.1 空白工程）验证两段发布互不影响并撤销恢复，自检 884→894。
- 同日 P2-A3（拖拽/顺延）：`RundownTree` 接管内部拖放，`move_entry_with_ripple` 平移到目标
  条目起点/终点并可顺延同段后续；越界整体放弃；自检 894→897。
- 同日 P2-A4（车道轨道）：早期 `_card_lane_index` 按 lane_class 与 priority 分配图文卡轨道，
  取代纯时间着色（现已由 `lane_track_plan` 的车道池取代）；自检 897→899。
- 同日 P2-A5（节目单 CSV）：`rundown_csv_rows` 导出段落/条目，`segments_from_csv` 导入
  段落定义并去重、拒绝重叠；自检 899→902。
- 同日新架构 Phase 1（按类型新建）：`docmod.insert_types()` 读 `insert_types.json`；
  `MainWindow.insert_type` 建 0 帧空 Cue 或打开 CardDialog；`CardPanel.add_card`
  支持车道/默认时长/插入前快照；节目单显示“待打轴”；自检 902→907。
- 同日新架构 Phase 2（当前段落）：`MainWindow._update_segment_bar / publish_current_segment`；
  对象表增加 `COL_SEGMENT`；段落栏随播放头更新并可跳转；自检 907→910。
- 同日新架构 Phase 3（常驻节目单与真分组）：`RundownPanel` 与 `RundownDialog` 拆分，
  节目单作为 `QDockWidget` 常驻主界面底部，视图菜单可切换，独立窗口保留；
  对象表先按段落排序（未归属在后），同一段落的连续行合并“段落”列；
  自检 910→915。
- 同日 Phase 3.5（减负 + 后端地基）：节目单 dock 改为默认收起，仍可从视图菜单按需展开；
  `Document.lane_slots` + `rundown.lane_slots / lane_pool_tracks / lane_track_plan` 把图文卡
  按 aux→overlay→fullscreen 固定车道池分轨；`rundown.suppression_map` + 发布器实现
  suppress v1（被完整覆盖的字幕整句透明、图文卡整卡跳过），冲突面板新增「改为抑制」；
  自检 915→930。
- 同日 Phase 4b（编排工作台骨架）：工具栏改为「打轴 / 编排」，图文入口并入编排筛选；
  中央改为 `QStackedWidget`（打轴表格页 / 编排页），编排页含「时间线 / 列表」页签，
  时间线暂为四车道占位，列表复用同一 `ObjectTableModel`；自检 930→934。
- 同日 Phase 4c（真实车道时间线）：新增 `lanetimeline.py`，绘制段落带、时间标尺、
  四车道条目块与播放头；单击选中同步对象表，双击字幕回打轴、双击卡片打开编辑；
  滚轮缩放、Shift+滚轮平移；自检 934→940。
- 同日 Phase 4d（时间线交互）：条目拖拽整体改时间（可勾选顺延）、卡片拖边缘改时长、
  卡片跨 overlay/fullscreen/aux 车道拖动；左侧类型面板可拖到落点新建，
  字幕类建 0 帧锚点、图文类按落点打开卡片对话框；自检 940→946。
- 同日 Phase 4e（吸附与边界）：拖拽吸附到句子/卡片边界、段落边界、播放头与语音起点，
  显示吸附虚线；单句字幕可拖边缘改时长，多句 run 仍整体平移；自检 946→949。
- 同日 suppress 边界修正：`preflight` 只跳过**完整覆盖**的覆盖提示；部分重叠即使
  标了 suppress 仍提示，冲突面板也不允许「改为抑制」，避免“提示消失但没隐藏”；自检 949→951。
- 同日 Phase 5a（单壳四镜头）：主界面改为一个常驻工作台——四镜头「打轴 / 图文 / 条 / 发布」
  作为呈现滤镜，时间线常驻中央，`列表 / 节目单 / 冲突` 收进可折叠底部页签；
  删除 `QStackedWidget` 与第二份 `arrange_table`，对象表只保留 `self.table`；
  镜头切换保留播放头/缩放/选中，`set_workspace_mode` 保留为兼容别名；
  `LaneTimeline.set_emphasis` 淡化非当前车道，`InsertPalette.set_filter` 按镜头过滤类型；
  自检 951→955。
- 同日 Phase 5b（波形同轴 + 专注模式）：波形从右栏移到时间线上方，左留 56px 车道头、
  右留 6px 绘制边距，与四车道共用同一水平时间轴；`Waveform.viewChanged` 与
  `LaneTimeline.viewChanged` 双向同步视窗，播放头自动滚动也同步；`set_media_duration`
  让时间线覆盖整段媒体，避免波形与车道总长不一致；新增「专注」模式
  （`Ctrl+Shift+F`）隐藏左右栏，底部页签按镜头记忆上次选择；自检 955→960。
- 同日 Phase 5c（发布检查与容量汇总）：底部「冲突」页升级为「发布」页，显示
  字幕/图文发布概览、段落汇总（字幕/图文/冲突/提示/未发布）、图文车道并发峰值与
  槽位、冲突明细；新增 `rundown.published_map / segment_summary / lane_capacity`
  纯函数；发布页增加「发布全部」，镜头补 `Alt+1..4`、底部页签补 `Ctrl+1..3`；
  空文档显示空状态；自检 960→968。
- 同日 Phase 6a（时间线画布）：主界面从三栏改为「56px 工具轨 + 时间线画布 +
  右侧检查器抽屉 + 悬浮预览 + 底部抽屉」；镜头按钮移入工具轨，检查器默认收起、
  选中对象自动滑出；取消右栏，时间码/播放并入传输条，参数移到底部「参数」页；
  类型面板默认收起；专注模式改为收起检查器与底部抽屉；时间线默认宽度约 96%，
  打开检查器约 72%；自检 968→980。
- 同日 Phase 6b（时间线内联改字）：双击单句字幕块浮出 `QLineEdit`，回车提交快照、
  Esc 取消、失焦提交；多句 run 仍回到底部列表，卡片仍打开卡片对话框；切换对象时
  先提交旧编辑；自检 980→985。
- 同日 Phase 6c（面板打磨）：悬浮预览可拖动/缩放/边缘吸附/重置位置；检查器增加
  「固定」与关闭按钮，未固定时清空选中或 Esc 自动收起；类型面板改为浮层，展开时
  不再挤压时间线；空时间线显示「还没有内容」提示；`Ctrl+Shift+L` 切换类型面板；
  自检 985→988。
- 同日 Phase 7a（底部面板浮层）：底部面板默认收起；镜头切换与内联改字不再自动展开；
  列表/节目单/发布/参数改为时间线页内的浮层，打开时不改变时间线高度，只覆盖下方
  空区；右上角补 × 收起；多句 run 双击仍显式打开列表；自检 988→992。
- 同日 Phase 7b（可伸缩底部抽屉）：顶部加拖拽条，高度在约 200px 到“时间线页高度 −
  140px”之间拖动，松手吸附到 1/3、1/2、4/5 三档；显式打开默认半屏；双击拖拽条或
  角上「展开 / 还原」按钮在紧凑/大屏间切换；抽屉高过半屏时悬浮预览自动上移，放不下则暂时隐藏，
  收起或回到紧凑档后恢复；自检 992→999。
- 同日 Phase 7c（宿主兼容预检，Kinoklip 1.16.8）：识别 Single File（`.kinoklip`）工程与
  离线媒体，「获取时间轴声音」前阻断并提示改存 Linked / 重链素材；`session.info` 的
  `unsaved` 进入宿主上下文，未保存工程发布前二次确认；同步对话框在声音不可用时禁用
  声音选项；自检 999→1005。
- 2026-12-11 U1（三任务收敛）：工具轨从「打轴/图文/条/发布」四按钮收敛为
  「打轴/卡片/发布」三任务，卡片按钮下拉保留「全屏图文/叠加条」子镜头；底部抽屉
  从「列表/节目单/发布/参数」收敛为「节目单（对象/段落）」与「发布」；参数页移入
  「文档设置」对话框（`Ctrl+4`）；发布页新增显式范围（字幕/卡片/全部），镜头切换只给
  默认值，发布动作以范围控件为准；文件菜单只留一个「从时间线同步…」入口。自检 1005→1007。
- 2026-12-11 U2（状态可见性）：时间线上方新增上下文条，常驻显示任务、文档/未保存、
  宿主 Live/文件模式/未保存、时间线/fps、段落、选中、视图与发布范围；镜头切换在抽屉
  收起时只记「下次默认页」，不再静默改隐藏页签，展开时落到该页。自检 1007→1009。
- 2026-12-13 U3（发布审阅工作区）：发布页从只读文本改为可展开的审阅树，
  分「概览 / 段落 / 轨道容量 / 段落问题 / 冲突明细」；段落与冲突行带定位数据，
  单击跳到时间线并选中对象，双击打开节目单或卡片高级编辑；预检按发布范围计算，
  切换字幕/卡片/全部时审阅树同步刷新。自检 1009→1011。
- 2026-12-13 U4（编辑一致性）：工具栏只保留「+ 新建」一个可见创建入口，
  卡片模板并入其「卡片模板」子菜单；隐藏旧的「新建卡片」按钮；字幕菜单移除
  重复的「新建图文卡」；检查器保留高频属性，「高级编辑（翻页/字段）…」固定为
  完整卡片编辑器入口，编辑已有卡片时窗口标题改为「卡片高级编辑」。自检 1011→1012。
- 2026-12-13 U5（视觉与快捷键收口）：帮助菜单新增「快捷键…」（`Ctrl+/`），
  打开非模态快捷键表，合并手动键位与现有 QAction 快捷键；程序单「对象/段落」
  切换按钮与上下文条补了轻量强调样式；文档为空时对象列表中央显示下一步提示，
  有内容后自动隐藏。自检 1012→1015。命令面板暂未加入，留作可选。
- 2026-12-13 车道槽位设置：文档设置新增「图文车道槽位」，可分别配置辅助/叠加/全屏
  占用的宿主图文轨数，并显示各车道并发峰值、槽位与溢出提示；槽位写入 `lane_slots`
  随文档保存，「恢复默认」清空显式值、回到按车道数推导。自检 1015→1020。
- 2026-12-13 UI 规范复盘：补齐全部未翻译文案（含英文回退与节目单合并句提示）；
  快捷键表改为与其他对话框一致的浅色标准样式、只读不可选；文档设置与快捷键表
  统一使用标准关闭按钮；图文卡对话框主按钮改为「保存」，时间线同步/接管改为
  「开始同步 / 接管」；列表「当前帧卡」改为「当前帧图文卡」；空状态统一为
  「还没有内容：…」，并修正空列表提示里的快捷键（N → Ctrl+N）。自检 1020→1022。
- 2026-12-13 Qt 控件规范重构：定位到「菜单栏参数控件叠加」的根因——文档设置参数页
  创建后未隐藏，作为主窗口直接子控件浮在 (0,0)；现在参数页默认隐藏，首次打开
  文档设置时移入对话框并显式显示。左侧工具轨补深色底、分隔线与菜单按钮样式；
  菜单栏、工具栏、状态栏、走带条、检查器、节目单/发布页与对象表统一到
  `DARK_CHROME_QSS / DARK_PAGE_QSS`，右键菜单走 `DARK_MENU_QSS`，
  对话框继续保持系统浅色。新增 3 项布局回归检查。自检 1022→1025。
- 2026-12-13 连续打轴入口：双击字幕行/时间线字幕块不再直接改字，而是选中并定位该句、
  把「节目单 · 对象」按需展开到 1/3 高度、焦点交给对象表，直接进入 I/O/回车连续打轴；
  文字编辑改为 `F2` 或右键「改文字…」。对象表移除双击单元格编辑，避免误触；
  双击卡片与外部行行为不变。自检 1025→1029。
- 2026-12-13 新句默认时长与时间线拖动：新建/回车步进的空句默认从 1 秒级改为 3 秒
  （`Document.cue_default_seconds`，随文档保存）；文档设置新增「新句时长」
  （0.5–10 秒，按当前 fps 换算帧），检查器新增开始/结束帧可直接改时值；时间线块
  命中区左右外扩、选中项优先，窄于 18px 的块按左右半区分别改入/出点，
  `Alt+拖动`整体移动，选中/悬停时两端绘制缩放手柄并提示操作；
  按 `F` 把时间线缩放到当前块，长视频里放大后再拖更准。
  自检 1029→1045。
- 2026-12-13 连续打轴列表高度：双击进入连续打轴时底部「节目单 · 对象」默认展开到
  45% 或至少 320px；已展开但过矮也会补高。自检 1044→1045。
- 2026-12-14 明暗主题与图标适配：新增 `theme.py`，默认跟随系统明暗（Qt `colorScheme`，
  读不到时按系统调色板亮度），文档设置可手选「跟随系统 / 深色 / 浅色」。主窗口、底部面板、
  检查器、时间线、波形与全部 Qt 对话框共用同一套 QSS + QPalette；文件选择仍保留系统原生。
  单色主题图标按当前前景提亮/压暗，缺图标时自动补 `-symbolic` 与标准图标；补全
  `/usr/share/icons` 搜索路径并选用 Adwaita/breeze/Papirus/Mint-Y 兜底，GTK 平台风格
  自动切 Fusion。工具栏下拉按钮改为独立箭头 + 右侧留白，不再压住图标或文字。
  自检 1045→1062。
- 同日播放引擎试改已回退：曾把试听切到 PySide6 QtMultimedia，但本机播放无声，
  已恢复 `ffplay` + `monotonic` 秒表；`ffplay/ffmpeg` 启动失败属于系统依赖问题
  （用户自行修复），不要据此再改播放引擎。
- 同日 UI 研判结论：主界面从「打轴 / 编排」两页切换收敛为「一个时间线 + 三任务」；
  图文与条仍是 Card（按 lane/template 分组），不新增数据模型。
- 2026-12-15 Windows 兼容与双端安装：Kinoklip 兼容版发布后，打轴台开始同时照顾两端。
  新增 `timing/titlefx_timing/paths.py`（配置/数据/缓存目录：Linux 走 XDG 原路径不变，
  Windows 走 `%APPDATA%\titlefx` 与 `%LOCALAPPDATA%\titlefx`，三个 `TITLEFX_*_DIR` 可覆盖），
  `settings/api/doc/rules/ui/tools/probe` 里写死的用户目录与 `/tmp` 全部改走它；
  `kino.py` 去掉 `os.getuid()` 依赖（Windows 用 0，与 LiveProtocol 一致），Windows 分支改用
  命名管道 + 自带行缓冲（`_PipeFile`），按 `KK_CONTROL_SOCKET` → temp 全路径 → 裸名字的顺序
  探测 `\\.\pipe\` 候选，失败时把试过的地址全列出来；
  新增 `install/install.ps1`（UTF-8 BOM，PowerShell 5.1 可读）与 `install/install.cmd`：
  找 Python 3.10+、在 `%LOCALAPPDATA%\KeyTitler\venv` 装 PySide6/numpy、复制程序与插件、
  写启动脚本、建开始菜单快捷方式（图标 `install/keytitler.ico`）、复制插件到
  `%APPDATA%\kinoklip\Kinoklip\plugins`、FFmpeg 缺失时给 winget 命令、`-Uninstall` 只删程序；
  `pack.py` 增加 `keytitler-timing-linux.zip` / `keytitler-timing-windows.zip`（通用包两端脚本都带）；
  README 补双端安装、Windows 插件目录与用户目录说明。自检 1062→1105。
- 2026-12-16 Linux Mint 实测修正：README 的 Linux 安装补 `chmod +x install/install.sh`
  （从压缩包解压常丢执行位，直接 `./install/install.sh` 会 Permission Denied），卸载改用
  `bash install/install.sh --uninstall`；`install.sh` 的仓库模式改为 0755。
  打轴动线：新增 `_cue_running`（连续打轴进行中）与 `_inspector_auto`（用户用 ×/Esc 关掉检查器
  后不再被选中或回车弹开，重新打开才恢复自动）；专注模式在打轴期间只收检查器、「对象」列表
  保留并提示退出键；列表跟随改为把当前句钉在中部、下一句提前露出；列表被收起时回车仍在状态栏
  提示 `Ctrl+Shift+B` 调回；切到非打轴镜头自动结束打轴态。自检 1105→1116。
- 2026-12-20 稿件系统 API v1.5 适配：按 `http://127.0.0.1:8402/api`（开放 API 1.5.0）复核并适配：
  列表信封 `meta` 在顶层（修掉多页丢页，`docs_page` 返回 `(items, meta)`）；新增过滤参数
  `platform/reporter/tag/updated_since/include_deleted` 与空参数省略（"全部"不再错传 `status=1`）；
  新增客户端 `rundowns / rundown / rundown_cols / tags`（串联单需 `rundowns.read`，当前 token 403）；
  `DocSummary` 与对话框接入 `platform` / `tags` / `review_stage` / `review_outdated`（列表与预览标「改稿待复审」）；
  403/404 错误带服务端 scope/不可见提示。`docs/manuscript-api.md` 更新到 v1.5；自检 1116→1133。
- 2026-12-20 字幕复用研判（`docs/cue-reuse-assessment.md`）：随工程生成的 sidecar 只解决单工程真源，
  固定问候语等跨工程复用需独立**片段库**（用户级 `<data_dir>/snippets/*.json` + 可选只读内置示例），
  片段 = 文本 + 相对时值（`offset/duration` + `fps`），不存 `pub/clip/uid/paragraph`；
  第一版做「保存为片段…（当前句起 N 句 / 当前段落 / 整篇）」与「插入片段…（搜索弹窗、
  插入当前帧或替换当前句起 N 句、跨 fps 按秒换算、一次撤销）」，二期再做多选/只套时值/按总时长适配。
  复杂度评估（§8）：薄片段库 `ui → snippet → doc` 单向依赖，sidecar/发布/模板零改动（≈+500 行）；
  若求零新概念，可先做「从文档导入句段」。
- 2026-12-20 薄片段库落地（`snippet.py` / `snippetdlg.py` + 编辑菜单两项，`Ctrl+Shift+P`）：
  `from_cues` 首句归零/可选保留间隔，`cues_for` 跨 fps 按秒换算、锚定当前帧；不存 style/motion/pub/clip，
  插入 `style=""` / `motion="fade"`、一次 `_snapshot()` 撤销；替换按 `delete_cue` 规则 retired（共享剪辑不误伤）；
  选择器带搜索/预览/重命名/删除/导入导出；空文档禁用「保存为片段…」。自检 1133→1186（+53）。
  界面审计 `docs/ui-usability-audit.md`：仅编辑菜单 +2，工具栏/顶层菜单/其它菜单零变化，`Ctrl+Shift+P` 无冲突；
  快捷键表补齐粘贴台词/合并/重断/吸附/整理/按宿主样式重建/R。
- 2026-12-20 工具栏/菜单栏平衡研判（`docs/toolbar-menu-balance.md`，仅文档）：实测工具栏 `sizeHint`
  中文 770 / 英文 936 px（1024 英文仅余 ~88px）；建议“少加按钮、改下拉/中枢”：发布按钮带下拉
  （全部发布/导出 SRT/检查宿主改动）、`新建▾` 补粘贴台词/从片段插入/当前帧新建句、恢复模板库 icon、
  仅「对帧体检」作为独立按钮（在发布左侧，打轴/发布镜头可见，文字 vs 图标待拍板）；
  吸附/断句/整理/重建/撤销/打开保存/语言/设置等留菜单。
- 2026-12-20 工具栏/菜单平衡落地（`docs/toolbar-menu-balance.md §8`）：发布按钮改带下拉（全部发布/导出 SRT/检查宿主改动）；
  `新建▾` 补当前帧新建字幕句/粘贴台词/插入片段；恢复「模板库」icon；`对帧体检` 以 icon 上右侧工具栏
  （打轴/发布镜头）；`更多▾` 移到左侧并去导出、分组；编辑菜单分三组。
  实测工具栏 sizeHint 中文 842 / 英文 1008 px，1280/1024 均不溢出；新增 `test_toolbar_balance`；自检 1186→1196。
- 2026-12-21 界面文案清理（`docs/ui-copy-style.md`）：按中性专业软件描述重写 18 个界面模块的 **261 条唯一源文案**
  （约 280 处字面量）：去口语/提示词腔（“靠耳朵听吧”“腾轨/腾给底板”“没有建上”“换个轨道”“不用重断/整理”
  “看看位置对不对”等），统一术语（台词→字幕句/文本、话音→语音、拼声音→合成时间线音频、孤儿剪辑→残留旧剪辑、
  粘贴台词→粘贴文本、绑定台词→绑定字幕句、其它→其他）；错误统一“无法/未/无”，操作统一“单击/双击/拖动”。
  `en.json` 同步迁移键 258 处、润色英文 164 处、清理过时键；新增 `test_copy_style`（中文/英文黑名单 + 中文规模守卫）；
  自检 1196→**1199** 全绿。
- 2026-12-21 新建字幕项目与宿主切换接入研判（`docs/new-subtitle-document-assessment.md`，仅文档）：
  现状无“新建字幕文档”入口（`_new_document` 为未接线旧代码），文档无宿主绑定字段；`_poll_host` 只刷新标签，
  宿主切工程/时间线后 `take_timeline` / `open_document` / `do_publish` 无绑定守卫，会把新宿主音频写入旧文档并
  保存回旧 sidecar，缓存音频按 `path or "untitled"` 共用。建议：文档绑定 `(宿主工程路径, 活动时间线)`（sidecar 加
  可选 `host` 字段，单时间线仍 `<工程>.titlefx.json`，多时间线 `<工程>.<时间线>.titlefx.json`）；文件菜单顶部
  `新建字幕文档…`（`Ctrl+Shift+N`）统一走 `_adopt_document` 重置工作区；在线时新文档自动仅同步音频、不接管标题；
  切换条`打开已有/新建/暂不切换`+ 同步/打开/发布/保存守卫 + `projectbind.py` 纯逻辑模块（约 +500 行增量，发布/模板/片段 0 改）。
- 2026-12-22 新建字幕文档与宿主切换落地（`docs/new-subtitle-document-assessment.md §7`，P0+P1）：
  新增 `projectbind.py`（绑定归一化/单多时间线命名/清洗/唯一后缀/搬目录同目录回退/同目录候选）；`Document.host`
  可选块（空不写、旧文档未绑定）；`timeline.Timeline.name / active_timeline`。文件菜单顶部「新建字幕文档…」
  （`Ctrl+Shift+N`，快捷键表同步，不占工具栏），统一 `_adopt_document` 重置文档/撤销/选中/内联编辑/预览/视图，
  偏好按白名单沿用；在线自动绑定当前宿主、只同步音频并落盘（不接管标题），已有文档提示打开/副本/取消。
  `_poll_host` 双次确认工程/时间线切换，非模态切换条「打开已有/新建副本/暂不切换」；`take_timeline` /
  `sync_timeline` / `open_document` / `do_publish` 加绑定与过期 cut 守卫，`_audio_cache_path` 按文档/绑定唯一化；
  多时间线旧文档提示绑定/另存时间线文档/保持未绑定。发布/模板/片段/插件零契约改动；新增
  `test_projectbind / test_new_subtitle_document / test_host_switch_guards`（+46 断言），自检 1199→**1245** 全绿；
  `en.json` 增补 39 条新文案（保留原键顺序，新键追加）。
- 2026-12-22 崩溃修复 + P2（文档管理与迁移）：修复两个均有数据的时间线切换时崩溃——`Waveform.set_media`
  换文档/换音频把 `playhead_s / cursor_s` 清零并规范时长，`_s_to_x` 对 0 时长/非法值返回 0，
  `paintEvent` 只画落在画布内的播放头/光标并用 `finally` 结束 painter（旧走带位置在 0 时长下放大成天文坐标，
  `libshiboken Overflow` → SIGSEGV）。P2：文件菜单加「最近字幕文档 / 同工程字幕文档」动态子菜单
  （settings 记最近 10 条、缺失置灰，同工程按当前宿主工程列出 sidecar、当前项 `●`）、
  「复制当前字幕为新项目…」（深拷贝内容、清空发布/宿主状态、绑定当前宿主自动仅同步音频或离线另存）、
  工程/时间线改名切换条加「迁移当前文档」（保守判定单时间线或同目录+旧工程文件已不存在，改绑/搬 sidecar）。
  新增 `test_p2_document_management`、扩 `test_projectbind / test_waveform_view / test_new_subtitle_document`；
  自检 1245→**1264** 全绿（+19），`en.json` 再补 20 条新文案。
- 关键入口：
  - `timing/titlefx_timing/timeline.py`：`Timeline.single_file / offline`、`compat_problem`；
  - `timing/titlefx_timing/ui.py`：`TASK_ORDER / task_buttons / card_task_button`、
    `DARK_PAGE_QSS / DARK_CHROME_QSS / DARK_MENU_QSS`、`rail / inspector_panel / timeline_page`、
    `params_page`（默认隐藏，随文档设置显示）、
    `program_page / program_stack / _set_program_mode / _program_view_changed`、
    `publish_scope_box / _set_publish_scope / _publish_scope_all`、
    `context_label / _update_context_strip / _pending_bottom`、
    `review_tree / _refresh_conflict_tab / _review_section / _review_child / _review_focus`、
    `insert_type_menu / _fill_card_template_menu / card_fields_button`、
    `show_shortcuts / _fill_shortcuts / empty_hint / _sync_empty_hint`、
    `begin_cue_run / _show_cue_list_compact / edit_current_text`、
    `cue_len_spin / _cue_len_changed / cue_start_spin / cue_end_spin / _meta_changed`、
    `zoom_to_selection`、
    `_assign_icon / _refresh_icons / _refresh_theme / _theme_changed / theme_box`、
    `_inspector_toggled / _hide_inspector_by_user / _inspector_auto / _cue_running`、
    `slot_aux_spin / slot_overlay_spin / slot_fullscreen_spin / _slot_changed /
    _reset_slot_defaults / _update_slot_summary`、
    `open_document_settings / act_document_settings`；
  - `timing/titlefx_timing/hostctx.py`：`parse` 的 `unsaved`；
  - `timing/titlefx_timing/theme.py`：`apply / ensure / resolve / qss / icon / adapt_icon`、
    `_ensure_icon_theme / _ensure_style`；
  - `timing/titlefx_timing/paths.py`：`config_dir / data_dir / cache_dir / ensure`；
  - `timing/titlefx_timing/kino.py`：`socket_path / socket_candidates / _PipeFile`；
  - `install/install.sh`（Linux）与 `install/install.ps1 / install.cmd`（Windows）；
  - `timing/titlefx_timing/timeline_sync.py`：`_update_summary` 的声音可用性门禁；
  - `timing/titlefx_timing/rundowndlg.py`：`FramesDialog`、`set_entry_time`、
    `RundownPanel.apply_time / edit_time / publish_segment / _context_menu`、
    `RundownDialog`（独立窗口外壳）、`ConflictDialog.move_entry / change_lane /
    confirm_override / _reload`、`RundownPanel._apply_filter / _expanded_changed`；
  - `timing/titlefx_timing/publish.py`：`publish(..., segment=)`、`_resolve_segment`、
    `_Session.cue_selected / card_selected`；
  - `timing/titlefx_timing/rundown.py`：`preflight(..., segment_id=)`、
    `lane_slots / lane_pool_tracks / lane_track_plan`、`suppression_map`、
    `published_map / segment_summary / lane_capacity`；
  - `timing/titlefx_timing/lanetimeline.py`：`LaneTimeline.selected / activated / seeked`、
    `refresh / set_playhead / set_selected / set_view / set_media_duration`、`set_emphasis`、
    `zoom_to / _item_at / _drag_mode / _can_trim / _paint_handles`；
  - `timing/titlefx_timing/ui.py`：`MainWindow.set_lens / set_workspace_mode`、
    `bottom_tabs / _show_bottom_tab / _refresh_conflict_tab`、
    `_wave_view_changed / _timeline_view_changed / _set_focus_mode`、
    `_build_rail / _set_inspector_visible / _set_palette_visible`、
    `_set_preview_pip_visible / _place_preview_pip / FloatingPreview`、
    `_timeline_inline_edit / _commit_inline_cue / _close_inline_edit / InlineCueEdit`、
    `_place_palette / _reset_preview_pip / FloatingPreview`、
    `BottomDrawer / DrawerHandle`、`_bottom_limits / _bottom_drag_to /
    _bottom_drag_finished / _toggle_bottom_height`、
    `_select_bottom_tab / _place_bottom_panel / _set_bottom_visible`、`tab_actions`、
    `_update_segment_spans`、`_timeline_selected / _timeline_activated`、
    `do_publish` 中的 `rundown.segment_issues` 门禁；
  - `timing/tests/selftest.py::test_rundown_dialog / test_rundown_tab`。
- 接手下一步建议：
  1. UI 手动复验：在节目单冲突面板实际点「改时间/换车道/确认覆盖」后发布，确认宿主剪辑、
     轨道占用与撤销步数；本轮已用等价文档动作 + 真机发布覆盖主链路；
  2. 可选：冲突面板补 ID/车道列、保存前提示段落重叠（当前只阻断发布）；
  3. U5 与车道槽位设置已完成（快捷键表、空态提示、轻量视觉收口、图文车道槽位）；
     下一步：真机复验卡片高级编辑、统一新建与槽位分配，再按需补命令面板或
     冲突面板 ID/车道列。
- 注意：不要凭本文件认定提交状态，接续前先看 `git status` 与 `git log`。
