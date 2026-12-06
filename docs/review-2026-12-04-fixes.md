> 历史快照（2026-12-04）：文中插件 id/目录为当时的 `dev.kinoklip.titlefx` / `dev.kinoklip.keytitler`，现为 `io.github.monstorix.keytitler`。

# 2026-12-04 P0 修正记录

对应复盘：`docs/review-2026-12-04.md`。本轮只动 P0（会丢数据/静默失效的路径），
没有改文档格式，也没有做 v1 迁移和 schema 收敛——那两项需要先定口径（见文末）。

## 修了什么

### 1. 模板编辑器：打开就钉死全部样式（P0-1）

- 现象：对话框什么都不改，`override()` 也返回 `layout` + 全部元素字段；`media`/
  `composition`/`effects`/`generator` 不在覆盖里，点“确定”后丢失。
- 改动：
  - `timing/titlefx_timing/template.py:146` 新增 `sparse_diff(base, current)`：
    只输出与样式文件不同的 layout/element/clip 键。
  - `timing/titlefx_timing/styledlg.py:584` `ClipPage` 接收 `baseline`（样式文件本身，
    而非打开时的快照）；`:1028` `values()` 用 `sparse_diff`，只有结构变化
    （增删剪辑/图层、顺序、名称）才退回整份 `{"template": …}`。
  - `:813` 起：表单会把缺省字段物化成控件默认值；模板里原本没有（或为空）的键，
    值没改过就不写回，避免“打开即全量”。
  - 剪辑的 `media`/`composition` 在为空且原本没有该键时不再凭空写空串。
- 效果：没动过 → `{}`；只改字号 → `{"elements": {"sub": {"size": 77}}}`；
  设底板媒体 → `{"clips": {"subtitle": {"media": "…"}}}`。

### 2. 模式切换：旧块剪辑删不干净（P0-2）

- 现象：模板 `copies` 从 `per_block` 切成 `per_cue` 时，`publish()` 先用旧
  `document.mode` 算 `force`，之后才用 `copies` 覆写模式 → `force=False`，
  `doomed` 又只收集 `group[0].clip`，同组其余句子仍指向旧块 → 重影。
- 改动（`timing/titlefx_timing/publish.py:1310` 起）：先解析 `clip_spec.copies`
  并覆写 `document.mode`，再算 `force`；`Report.mode` 跟着更新。
  `publish_blocks` 删除 doomed 剪辑时，按 `by_clip` 清掉**这条剪辑上所有**句子的
  `clip/layer/block/pub`，不再只清当前组。

### 3. 块发布跨组复用取值（P0-3）

- 现象：`plan` 只存 `(index, group, clip, …)`，发布循环重新 `style()` 却复用
  `plan` 循环最后一次算出的 `text/extras/plate`；多块不同样式时底板/额外元素会串。
- 改动：`plan` 携带每组的 `(text, extras, plate)`，发布循环逐组使用。

### 4. 特效/轨道/图形变化走重建（P0-4）

- 现象：`clip.effects` 改了只触发 `refresh`，而 `refresh_block` 不碰剪辑特效；
  改 `track`/`plate_track`/`media`/`composition`/元素结构后同样走增量，旧剪辑不搬家。
- 改动（`publish.py:116` 起）：
  - `effects_hash` = 模板 effects + `clip.effects`；
  - `structure_hash` = 元素 id/kind/role/to/bind/text/enabled + 剪辑
    bind/copies/track/plate_track/media/composition/generator；
  - `mark()` 同时记录 `structure_hash`；`structure_same` 要求它一致，
    `patchable` 要求 `effects_same`；不一致 → 删块重建。
  - 含非底板 extras 的块不适用 `refresh`（refresh 只刷基础层文字与底板）。

### 5. 原地刷新吃掉用户图层（P0-5）

- 现象：`refresh_block` 删除剪辑上**所有非 0 文本层**，包括模板 extras 文本层和
  用户手加的图层；`mark()` 还没传剪辑，下次必重发。
- 改动：只删 `doc.cues` 记录在本组、且 `cue.clip` 指向该剪辑的旧副本；
  `mark(cue, style, clip)` 补上剪辑；`parts(style, clip=clip)` 用正确的剪辑模板。

### 6. 底板腾轨无保护（P0-6）

- 现象：字幕在 V1 时也 `track.add` 再“腾”出一条并不存在的更低的轨，结果把 V1
  当成底板轨；`new_track in tracks` 时静默返回空串。
- 改动：`publish.py:420` 字幕轨号 `< 2` 直接给提示并放弃腾轨（不再建轨）；
  去掉错误的 `new_track in tracks` 短路。

### 7. 逐条模式丢底板/其它元素（P0-7）

- 现象：`publish_clips` 只发主文字，模板里的 shape/人名/固定文本/底板被丢弃；
  `plate_spans` 永远按块切。
- 改动：逐条也按模板顺序补 extras 图层、压底板、打底板出入场；主文字 bind 支持
  元素级；有媒体底板时按句而不是按块铺（`plate_spans` 按 `document.mode` 分支）。

## 验证

```bash
cd timing
QT_QPA_PLATFORM=offscreen HOME=/tmp/tfx-home python3 -B tests/selftest.py
# 全部通过（488 项）
python3 -B ../dev.kinoklip.keytitler/scripts/titlefx_selftest.py       # 42 项
python3 -B ../dev.kinoklip.keytitler/scripts/titlefx_bridge_selftest.py # 34 项
```

新增回归：`timing/tests/selftest.py:626` `test_p0_regressions` 覆盖 copies 切模式、
剪辑特效重建、刷新保留用户图层、V1 不腾轨、逐条带底板；`test_dialog` 增加
“没动过不写覆盖”“只改值不写其它元素”“底板媒体写进覆盖”。

兼容性：旧文档的 `cue.pub` 没有 `structure_hash`，升级后首次发布会对已发布块做一次
整块重建（幂等，不会重复建剪辑）。文档格式未变，仍是 `titlefx-cues/1`。

## 还没做（P1/P2，建议按此顺序）

1. 人名条/固定文本仍全删重建、无占用检查；`is_published` 未纳入 `shown`。
2. 主文本元素级 bind 只在新建时生效，增量 `title.set`/`patchable` 仍用剪辑 bind。
3. marker 关闭后旧标记不删；发布异常时 `Report` 丢失、UI 只弹一句。
4. 撤销后右栏表单不刷新；快捷键在 QComboBox/QPushButton 上仍会误触发。
5. `cue_max_chars` 硬编码 18、不随语言；稿件 `content`/`index_map` 增量链路。
6. 插件侧：v1 退场关键帧落在 end 帧、空 animation 导致无动画、state 写插件目录、
   车道溢出仍生成、缺 LICENSE。
7. 规范收敛：以扁平 schema 重写 `element-model.md`（删嵌套 `pos/size`、`canvas`、
   v1 自动迁移承诺）；统一 effects 为一种形状；frame 原点、用户目录、nameplate 键名；
   更新 goal/visual/evaluation 的过期段落。

## 口径决定（本轮未改，待确认）

- v1 → v2 迁移：文档承诺、代码没有。要么补迁移并加用例，要么删承诺并明确“只读 v2”；
  不建议继续两套并存。
- `frame` 锚点：代码按 `(0.5, 0.5)`，文档写原点。以代码为准改文档更省，但要确认
  “画布中心”就是产品语义。

## P1 修复记录（2026-12-04）

按批提交，每批自带自检：

| 提交 | 内容 |
|---|---|
| `7ce6a37` | 人名条/固定文本按签名跳过重建；发布前占用检查；底板按非空句分块 |
| `ed72bee` | 撤销/重做刷新右栏表单；修方向键纵向步长；脏文档关闭确认；快捷键不再被按钮/下拉抢走 |
| `3b93af5` | `cue_max_chars` 随语言派生（中 18 / 英 6），切语言与新建文档同步 |
| `c65cd27` | 稿件段落号进文档；增量按段落还原；整理短句不跨类型/署名合并 |
| `5853e60` | 插件：退场键不落 end 帧；状态移到用户目录；帧号按工程 fps；车道溢出报错；失败剪辑回滚 |
| `37166dd` | 增量 `title.set` 用元素级 bind；关闭标记后清旧标记；失败发布带部分报告；补 GPL LICENSE |
| `475805b` | 画布底板显示来源示意 |
| `0155672` | `is_published` 纳入 shown；关掉底板元素不再发布底板；QC 有问题退出非 0；批量脚本消费 clip.effects |
| `2e72f39` | 模板库缩略图底板先画（与画布/发布层序一致） |
| `6b641cc` | P2 文档收敛（扁平模型、两栏编辑器、目录/参数/自检数） |
| `5e32fac` | 未标类型稿件回退正文（不再误判成导语） |
| `7c24cd9` | 插件 v1 `motion.in=pop/typewriter` 引用未定义变量的崩溃 |
| `24192e9` | 发布失败只恢复一次等待光标 |

测试：timing 562 项、插件 50 项、桥接 38 项，全部通过（562 为 M1 图文卡之后的数）。

## P2 文档收敛（本轮）

- `element-model.md` 按扁平 schema 重写：删 `pos/font/outline/text/size` 嵌套、`canvas`、
  `clips[].text/when/merge/repeat`、v1 自动迁移承诺；明确 frame=画面中心、copies 只支持
  两种、底板元素 disabled 生效。
- `template-editor-ux.md` 改为“两栏（属性｜画布）+ 输出剪辑下拉”的现状；`when`/`lead`/`lag`/
  `merged`/`none` 标为未实现。
- `visual-editor.md`：三栏→两栏、176×99 缩略图、安全框吸附未接入、不做多剪辑同屏。
- `goal-and-scope.md`：模板描述改 v2、两页签改两页、人名条不自动拆两行。
- `handover.md`/`rules.md`：用户规则目录统一为 `~/.local/share/titlefx/data/languages/`；
  effects 示例改 `params`；自检数 529。
- `animated-elements.md`：人名条默认一行、轨道取最大 V+1。
- `fields.json` 的 note 改为“只覆盖元素级字段，剪辑级仍有专用面板”。

## P2 真机能力（2026-12-04）

按“先清死代码、再补真机功能”的顺序推进：

| 提交 | 内容 |
|---|---|
| `fd58697` | 删 `PreviewCanvas`、`extra_form`、旧预览刷新钩子；测试改查“页里没有 preview” |
| `a97f6aa` | `clip.add` 返回的是 `{"clips": [...]}`（不是 `{"clip": ...}`）；合成/节点的真实 kind 是 `compound/timeline/fusion`，两处都按宿主修正 |
| `ecebb80` | 批量脚本按 `clip.media/composition/generator` 逐句铺底板到显式 `plate_track`：时长截断、占用检查、失败回滚、id 进状态；`plate` 随 rebuild 一起删 |
| `8798b2b` | 批量脚本发额外文本层：`fixed:` 常量或 `cue.text`，位置/动画参数与字幕层一致 |
| `c5886a7` | ASS 导出用剪辑自己的 `textPosX/Y`（`\an5\pos`），不再固定底边距；v2 布局先解析绝对坐标 |
| `ac9ede0` | 底板轨不能与字幕轨相同；模板里 `role=plate` 且 `enabled:false` 时批量脚本也不铺底板 |
| 本轮 | 发布前识别记录的字幕轨被删除/改号：记录轨缺失，或发过但记录轨上已找不到自己的剪辑（哪怕轨上没别人），都清空 `doc.tracks`（连同人名条/底板轨）重新选轨；上方轨被占就自动加轨；旧剪辑还活着也整批删掉重建，不再只报 `track_busy`，也不留在旧位置 ||
| 本轮 | 发布自动模式不再直接占最上面一条轨：没有轨道记录时，顶轨被占就自动加轨；若旧剪辑还在，先认领它所在的轨，避免重复叠一层字幕。另加 `0.2.0` 版本号与构建戳，窗口标题和 `--version` 都能看到，用来确认实际运行的是哪份代码 ||
| 本轮 | 旧文档迁移：加载时丢掉被误记成字幕轨/人名条轨/底板轨的 `V1`；如果原来只记了画面轨，就清掉 cue 上的发布引用（**不删宿主剪辑**，避免伤到画面）。发布时再兜底洗一次，旧文档打开即可自动选到画面轨上面 |

对应 `dev.kinoklip.keytitler/docs/readme.md` 配置项补 `plate_track` 与底板行为说明；
桥接假命令从 27 项增到 38 项，插件规则自检 50 项。

## M1 定时图文卡（2026-12-04）

按 `docs/timed-cards-design.md` 开始实施，M1 只做模型与 static/scroll 发布：

- `timing/titlefx_timing/doc.py`：新增 `Card`（`id/kind/start/end/template/fields/track/
  transition/clip_ids/sig`）；`Document` 增 `cards`、`card_lanes`、`card_clips`，JSON
  往返、`timed_cards()`、`next_card_id()`、`card_by_id()`；新增 `card_dirs()`、
  `card_template_ids()`、`load_card_template()`（模板在 `templates/cards/*.json`，
  用户模板同样可覆盖）。
- `timing/titlefx_timing/publish.py`：新增 `publish_cards()`，排在字幕/人名条/固定文本/
  底板之后；`static` 一张剪辑多图层（按模板顺序重排层序、空字段不建层、整卡淡入淡出），
  `scroll` 一条长标题 + `scroll=true`（按 `card.wrap` 折行、列表字段按行拼）；独立图文轨
  （`card_tracks` 只向上加轨，绝不落 V1），按 `card_lanes` 分道，显式 `track` 校验；
  发布前用旧 `card_clips` 做占用检查（`track_busy` 只报错，不拖垮字幕）；签名相同且剪辑
  还在就整卡跳过，否则删旧重建；卡从文档移除后清掉遗留剪辑；卡片异常只进
  `Report.errors/notes`。
- 模板：`dev.kinoklip.keytitler/templates/cards/lower_third.json`（人名条）、
  `credits.json`（片尾滚动）。
- 测试：`test_cards()` 覆盖静态卡起点/时长/层序/字段隐藏、二次发布跳过、滚动折行与
  `scroll=true`、删卡清理、占用只报错；M1 后 timing 547 项全过；插件 50、桥接 38 不变。
- 未做（按计划留给 M2/M3）：`pages` 翻页与 `transition.add`、UI 编辑、四模板齐备、
  真机滚动缓存验证。

## M2 图文卡翻页（2026-12-04）

- `publish.py` 新增 `_build_pages_card()`：`fields.pages` 列表拆 N 页，时长
  `duration//N`、余数给最后一页；每页按键覆盖卡片字段，自动注入
  `page_label`（`"2 / 5"`）、`page_index`、`page_count`；正文按模板 `card.wrap` 折行；
  页间在第 2..N 页 `edge=head` 调 `transition.add`，类型取 `card.transition.type`
  或模板 `card.transition`（缺省 wipe），帧数取 `card.transition.frames`（缺省 12，
  截到 `页长-1`）；`edit_refused` 等失败只进 `notes`，该页仍发布。
- `doc.Card.transition` 由字符串改为 `{"type": ..., "frames": ...}`，旧字符串仍可读入。
- 模板：`dev.kinoklip.keytitler/templates/cards/announcement.json`（满屏 `bg` + `title`
  + `body` + `page_label`，`card.mode=pages`、`wrap=22`、默认 wipe）。
- 测试：`test_card_pages()` 覆盖三页均分、页码注入、正文折行、两条 head 转场、
  幂等跳过、改页数重建并删旧页、转场失败不阻断；`Card.transition` JSON 往返。
  timing 562 项全过；插件 50、桥接 38 不变。
- 未做：滚动时长估算（等 M3 UI 一起做）、真机转场边缘/滚动缓存验证。

## M3 图文卡界面（2026-12-04）

- 新增 `timing/titlefx_timing/cardui.py`：
  - `CardPanel`：主区的“图文卡”页签，列出 `开始 | 结束 | 模板 | 模式 | 内容`，
    按钮“新建卡/编辑/删除”，双击编辑；编辑后清 `card.sig`，下次发布重建。
  - `CardDialog`：模板下拉、开始/结束、轨道、转场类型/帧数（仅 pages 可编辑）；
    静态/滚动卡的字段按模板文字元素 id 自动生成，`credits` 用多行文本（一行一条）；
    pages 用表格一行一页、一列一个字段，支持加页/删页，页码由发布器注入；
    右侧只读 `CanvasEditor` 预览（字段写进模板文本层），scroll 卡显示建议时长。
- `ui.py` 主区由裸表格改为 `QTabWidget`（台词 / 图文卡），`_refresh_all` 同步刷新
  卡片列表；卡片编辑把文档标脏并更新窗口标题。
- 新增 `dev.kinoklip.keytitler/templates/cards/news_bar.json`：标题 + 记者署名，
  `reporter` 带 `prefix: "记者："`，署名为空时该层不建。
- 测试：`test_card_ui()` 覆盖模板可选、字段齐全/取值、画布预览跟随字段、翻页表
  读写、面板列卡、新闻条前缀；timing 572 项全过；插件 50、桥接 38 不变。
- 未做（M4）：时间线拖拽、卡片模板另存、卡片绑定 cue、真机滚动/转场验证。

## M4 图文卡绑定与模板另存（2026-12-04）

- `doc.Card` 新增 `cue`（`document.cues` 的下标，`-1` = 不绑定），JSON 往返。
- `publish._card_text()` 支持元素级 `bind: "cue.text" / "cue.speaker" /
  "cue.speaker.name" / "cue.speaker.title"`：字段仍优先；没有绑定时回落到元素
  自带文本。`_build_static_card/_build_scroll_card/_build_pages_card` 都接收绑定 cue。
- `cardui.CardDialog` 新增“绑定台词”下拉（默认“不绑定”），预览按绑定 cue 解析
  `cue.*`；`values()` 带 `cue`。`lower_third` 的姓名/职务、`news_bar` 的标题/记者
  分别预置 `cue.speaker.name`、`cue.speaker.title`、`cue.text`、`cue.speaker.name`。
- `CardDialog` 新增“存为模板…”：`doc.save_card_template()` 写入
  `~/.local/share/titlefx/templates/cards/<id>.json`（`unique_card_template_id`
  防重名），保存后下拉立即可选；模板里的 `text` 取当前字段值作为默认示例。
- 滚动卡改用宿主的 `title_scroll` 预设（`title.add preset="title_scroll"`），
  Inspector 能识别为 Scroll，`scroll=true` 仍显式写入。
- 宿主能力再比对（kinoklip `13a3361e`）：新增 `title_lower_third_*`、`title_scroll`、
  `title_typewriter`、`title_text_box` 预设；标题支持下划线/删除线、Write On、
  多图层；转场目录扩充（iris/motion/shape）。本实现不依赖新字段，只复用
  `title_scroll` 预设，故不需要改 Kinoklip 源码。
- 测试：`test_cards()` 增加 cue 绑定（姓名/职务）与 `title_scroll` 预设断言；
  `test_card_ui()` 增加绑定下拉、预览解析、`cue` 取值、模板另存；timing **579** 项
  全过；插件 50、桥接 38 不变。
- 未做：卡片时间线拖拽、A/B 轨真翻页、真机滚动/转场验证。

## M4.1 卡片位置覆盖（2026-12-04）

- 之前卡片对话框的画布是只读的，而且直接把未解析的模板交给 `CanvasEditor`：
  元素只有 `to/dx/dy`、没有 `x/y`，预览不按模板位置显示，也无法拖动。
- `CardDialog` 改为把模板解析后再预览，画布恢复鼠标/键盘交互；拖动与缩放通过
  `moveRequested`/`resizeRequested` 写进卡片自己的 `Card.positions`
  （元素 id → `{x, y, w, h}`），不修改共享模板文件。
- `publish._apply_card_positions()` 把覆盖写进模板副本：`to="frame"`，
  `dx=x-0.5`、`dy=y-0.5`，形状再覆盖 `w/h`；位置也计入发布签名。
- 测试：预览坐标已解析、拖动改变 `positions` 与预览、发布后 `textPosX` 跟随；
  timing **587** 项全过。

## M5.1 统一对象列表（2026-12-04）

- 主表不再分“台词/图文卡”两个页签：字幕句与 `document.cards` 合并成一张按
  `start` 排序的表（同起点时字幕在前）；字幕行序号仍是句号，卡片行显示“卡N”。
- 选中卡片行时，左侧属性区切换为卡片只读摘要（模板/模式/时间），
  字幕属性控件禁用；双击卡片行打开 `CardDialog`，Delete 删除当前卡片。
- 表头上方保留“+ 图文卡 / 编辑图文卡 / 删除图文卡”入口；`CardPanel`
  退为后台控制器（不再显示自己的表），通过 `set_selected()` 与主表同步选中。
- 编辑字幕行、撤销/重做、粘贴、跳句、打点后的选中都改用 `select_cue(index)`，
  不再假设“表格行号 == cue 下标”。
- 测试：统一列表按时间合并、选中卡片切换属性区、选中字幕恢复属性区、
  新建卡片入口；timing **587** 项全过。
- 未做（M5.3/M5.4）：扫描时间线已有标题、外部只读行、接管、轻对账；
  卡片行目前不能在表格内直接改时间，需双击进对话框。

## M5.2 模板用途与统一加载（2026-12-04）

- 模板多了一个 `usage`：`subtitle`（字幕样式）、`card`（图文卡）、
  `nameplate`（人名条数据）。缺省按 `card` 元数据/剪辑名推断，
  旧模板不用改也能被正确归类。
- `doc.load_template(id, usage)` 成为唯一加载器：字幕样式查
  `~/…/templates` → 插件 `styles` → 插件 `templates`；图文卡查
  `…/templates/cards` → 插件 `templates/cards`。**用户目录在前**，
  另存的同名模板会覆盖插件自带模板。
- `style_ids()` 只列 `usage=subtitle` 的模板，`nameplate` 与其他用途
  不再混进样式下拉；`load_style()`/`load_card_template()` 都走统一加载器。
- 自带 styles/templates/cards 与 `data/nameplate.json` 补了 `usage`；
  “另存为”写入时也会打标。
- 测试：用户同名模板覆盖插件、来源判定、nameplate 不进样式列表、
  图文卡用途、另存打标；timing **593** 项全过。

## M5.3 外部标题读取与接管（2026-12-04）

- 发布时给本工具创建的剪辑写宿主剪辑名：字幕 `titlefx:cues`、人名条
  `titlefx:nameplate`、固定文本 `titlefx:static`、底板 `titlefx:plate`、
  图文卡 `titlefx:card:<id>`；写失败只进 `Report.notes`，不影响发布。
- `publish.scan_tool_titles()` 扫所有视频轨，列出名字带 `titlefx:`、
  但当前文档没有记录的剪辑；`title_cue_specs()` 用可见文本层 +
  `layerOpacity` 关键帧还原每句起止（块模式一块多句），
  `title_card_fields()` 把可见文本层按模板顺序填成卡片字段。
- 统一列表新增只读的“外部”行（深色底、斜体）；选中时左侧显示轨道/时间/
  名称，右键或双击可“接管为字幕/图文卡”。接管会先确认，再删除宿主原剪辑、
  写入文档记录；卡片接管按 `lower_third` 模板重绘字段。
- 测试：扫描去重、关键帧拆句、时间还原、文档记录后不再算外部、
  文本层填卡片字段、`clip.set` 标记、发布打标记；timing **601** 项全过。
- 边界：接管不可撤销（宿主剪辑已删除）；没有关键帧的标题层不当作句子；
  轻对账仍未实现（M5.4）。

## M5.4 轻对账（2026-12-04）

- `publish.inspect_host()` 只核对文档里**记录过、已发布**的对象，比较可读字段：
  剪辑是否存在、剪辑名是否还是 `titlefx:`、起止时间、主文本层文字、
  图文卡字段；读不到的样式/字号/颜色不参与，约定以文档模板为准。
- 块模式用 `title_cue_specs()` 按 `layerOpacity` 关键帧认句：找得到同文句就比时间，
  找不到只记“块内找不到这句”。
- `publish.apply_host()` 把差异改回文档：缺失记录清空（下次重建）、时间、
  逐条文本、卡片时间/字段；**块模式的文本差异不套用**（避免拿块里一句话
  覆盖整份稿件）。
- `publish.remark_titles()` 按文档补写剪辑标记（只改名字）。
- UI：发布菜单新增“检查宿主改动…”，发布前也会自动检查；有差异时列出前 20 条，
  可选“以文档为准 / 以宿主为准 / 取消”。以宿主为准会改文档并重建派生状态；
  以文档为准会补标记，继续发布覆盖。
- 测试：改名/时间/文本三类差异、按宿主应用、缺失剪辑清记录后重建、
  块模式文本不套用、卡片字段差异与应用、以文档为准补标记；
  timing **624** 项全过。
- 边界：只对账字幕与图文卡，不含人名条/固定文本/底板；卡片只比首/末剪辑的
  时间与可见文本字段；样式不检测；轻对账依赖宿主仍保留 `titlefx:` 名称。

## M5.4.1 卡片拖动跳远（2026-12-04）

- 现象：在图文卡对话框里拖动元素，元素会瞬间跳到画面另一侧。
- 根因：`CanvasEditor.moveRequested` 发的是**相对锚点的 dx/dy**，而
  `CardDialog._canvas_moved()` 把它当成**画面绝对坐标**写进 `Card.positions`；
  下一次预览按绝对坐标应用时又叠加了一次锚点偏移，拖 30px 会变成几十个百分点。
- 修复：`_canvas_moved()` / `_canvas_resized()` 先用当前元素的
  `x - dx`、`y - dy` 还原锚点，再加相对位移，得到绝对坐标再存 `positions`。
- 测试：用相对位移模拟拖动，断言存下来的绝对坐标与画布坐标都只移动相应的
  0.1/0.05，不再跳变；离屏真实鼠标事件冒烟：拖 30px 只移动 0.0502。
- timing **624** 项全过（原拖动断言按新语义改写，数量不变）。

## T1/T3 统一模板库与派生（2026-12-05）

- `doc.template_entries(usage=None)` 一次返回字幕样式与图文卡模板的
  `{id, usage, name, source, builtin}`；`TemplateLibrary` 改为统一网格，
  顶部按“全部/字幕/图文卡”筛选，条目带用途徽标。
- 库内动作按用途分流：字幕“套用/另存/重命名/删除/导出/导入”，图文卡
  “新建卡片/另存/重命名/删除/导出”；图文卡缩略图用示例字段渲染，翻页卡只画第一页。
- 新增 `doc.derive_card_template(style_id, new_id, name)`：从字幕样式继承版式、
  元素、配色、底板与特效，把第一个文本元素映射为 `title`，清掉绑定与示例文本；
  底板/背景排到文字前面，避免派生卡底板压字。派生结果写入用户
  `templates/cards/<id>.json`，可直接在“新建图文卡”里选用。
- 修正内置卡片模板 `news_bar.json` / `announcement.json`：原来用绝对 `x/y`
  而 `resolve()` 只认 `dx/dy`，导致元素全部叠在画面中心；改成 `dx=x-0.5`、
  `dy=y-0.5`，预览与发布位置一致。
- `CardPanel.add_card(template_id="")` 支持指定模板；主界面模板库接受图文卡条目后
  直接打开“新建图文卡”，默认模板即所选项。
- 测试：统一清单含两种用途、卡片缩略图、用途筛选、派生卡继承底板、
  删除用户卡片模板、新闻条绝对坐标、从模板库指定卡片模板；timing **624** 项全过。
- 边界：卡片模板的 `group/套件` 未做；库内直接编辑在 M5.6 补上。

## M5.6 模板直接编辑与同显避轨（2026-12-05）

- 模板库新增“编辑…”：`StyleDialog` 增加 `template_mode`，直接载入模板文件，
  不套用文档覆盖、不出现人名条页与下拉项，保存按钮变“保存模板”，
  `full_template()` 保存全部剪辑页的改动。
- 内置模板先弹名字另存为用户模板，用户模板原地保存；字幕写
  `templates/<id>.json`，图文卡写 `templates/cards/<id>.json`。
  编辑当前文档正在用的字幕模板时，保存后立即刷新文档样式。
- 发布轨道改为“先找空轨、最上面补轨”：
  * 人名条底板在字幕轨之上找空轨，文字在底板之上；文字轨被显式锁定时，
    底板只在字幕轨与文字轨之间找缝隙，没有就不加底板并提示。
  * 固定文本逐条向上占轨，底板与文字成对时文字在底板之上。
  * 图文卡只取非 V1 的空轨，旧卡优先认领原轨；被占用时在更上面补轨。
- 修复顺序问题：先发布字幕、再人名条、最后图文卡时，卡片原先会直接拿
  V2/V3 并报 `track_busy`；现在卡片自动避让人名条。
  先有卡片、后加人名条时，人名条按卡片所在轨继续向上，不把卡片顶掉。
- 测试：三类对象同显各占 V2/V3/V4、卡片不落人名条轨、后加人名条时卡片
  不被重建、人名条让到卡片上方；模板模式无人名条、`full_template()` 带回
  改动、保存按钮文案、模板库编辑回调；人名条与固定文本同显不抢轨；timing **636** 项全过。
- 边界：同帧叠层仍由宿主合成决定，工具只保证“不抢同一轨”；
  卡片与人名条的显示区域是否重叠由模板坐标决定，不做自动避让。

## 性能排查（2026-12-06）

- 波形背景缓存 + HiDPI 判定修复；走带 tick 从整段重画降到 0.118 ms。
- `ffplay` 停止不再同步等 1 秒，实测 15 ms；播完不再跳回 0。
- 峰值改用 `reduceat`；外部标题扫描加 1.5 s TTL；时间线音频缓存持久化并限量；WAV 分块写；预览按面板宽度要图。
- 详见 `docs/performance-review.md`；自检 802。

## 重构审计补正（2026-12-05）

另一 IDE 在 `b74b525..595a2da` 做了统一对象表、时间线接管、工作区模式和模板资产收敛。
按“宿主源码为真值、只读审计先行”复核后，补了以下问题；自检 736 → **749** 项。

- **底板按属主分账**（P0）：原先每次发布开头把 `document.plate_clips` 全删，
  人名条/固定文本/辅助逐条的签名没变又会跳过重建，底板就永久消失。现在
  `Document.plate_owners` 记录每块底板属于 `subtitle/nameplate/static/aux`，
  各发布器只删自己那批；跳过分支用 `clips_exist(old + old_plates)` 兜底。
- **腾轨不再算术猜轨名**（P0）：`track.add` 把新轨加在同类轨最上方，旧代码按
  `base+1` 猜名字，V2→实际 V5 却认成 V3，把字幕挪进别人的轨。现在用
  `track.add` 前后的 `video_tracks()` 差分取新轨，校验在字幕轨上方且为空后才移动。
- **接管末句不再丢**（P0）：`title_cue_specs` 原先只收“100→0”成对关键帧，
  块末句没有淡出键就被丢弃；现在把剪辑结束当作隐式闭合点。
- **底板放置查占用**（P0）：字幕底板落点前先 `check_occupancy`，不再让
  `clip.add` 的覆盖写删掉底板轨上的台标/素材。
- **发布锚点变化会整批重建**（P1）：`Document.anchor_published` 记录上次锚点，
  改名后强制重置字幕，人名条/固定文本/辅助签名也纳入 anchor。
- **失败不再静默**：`title.add` 返回 id 0 时写 `Report.errors` 且清对应签名，
  下次会重试；不再“少一条但永不补”。
- **块/逐条的额外文本层按 bind 取字**：`bind: cue.speaker` 不再生成空文本层。
- **撤销覆盖图文卡**：`ui._snapshot/_restore_state` 同时保存/恢复 cues 与 cards。
- **对象表健壮性**：卡片模板按卡缓存；`document=None` 不再崩；改入点越过出点时
  保留原时长，不再固定补 40 帧。
- **接管/编辑细节**：卡片 `cue=0` 不再被读成 -1，新增 `cue_uid` 绑定、
  `ensure_cue_uids()` 迁移旧下标；改名/删除登记 `retired`；视图过滤后清空当前选中；
  应用级快捷键只在主表/画布有焦点时生效，编辑框和对话框不再被抢键。
- **界面文案**：删掉“这里是做什么”的整段说明与长 tooltip，空状态改为留白，
  仅保留快捷键与必要状态提示。
- 未做（下一轮）：接管“先删宿主再写文档”的事务化、FakeKino 的覆盖写/关键帧保真、
  `anchor` 对已发布卡片的整体平移（当前靠签名重建）。

## 标题设计器 P1：模板驱动与元素槽位（2026-12-06）

- 模板新增 `driver`（`sequence` / `single` / `merged`，可多选）与 `presentation`
  （`static` / `scroll` / `pages`，仅 `single` 使用）；`normalize` 负责推断/写回，旧模板
  没有这两个键时按 `usage`/`card` 元数据推断，行为不变。
- 元素新增 `slot: {source, fallback, prefix}`，作为 `bind` 的显式版本；发布器按
  `source → fallback → 元素 text → 空` 解析，支持 `cue.*`、`field:*`、`fixed:*`。
- `publish._Session.element_text()` 统一主文本层与额外文本层取字；字幕块/逐条/人名条/
  辅助逐条/底板额外层的 `bind` 调用全部改走它，旧 `bind` 模板保持原行为。
- `_card_text()` 优先走 `slot`，卡片静态/滚动/翻页共用；`publish_cards` 按
  `presentation_of()` 分派，并检查模板 `driver` 是否支持 `single`。
- 9 份内置模板显式写 `driver`；测试新增 13 项（驱动推断、槽位解析、卡片字段/绑定回退、
  不支持驱动的卡不硬发、字幕额外层槽位），自检 762 项全过。
- 尚未做（P2）：把块/逐条/人名条/卡片的构建过程抽成统一 `render()`；设计器改为
  画布主区+图层列表+上下文检查器+底部时间条；文本区域框宽与折行。

## P2.1 设计器重排与槽位编辑（2026-12-06）

- 设计器改为三列：左栏输出剪辑 + 图层列表（含增删/排序），中间画布，右栏上下文
  检查器；图层列表随输出剪辑切换挂载，不再挤在属性页底部。
- 选中元素新增“内容绑定”面板：`slot.source`、`fallback`、`prefix`；空 source
  时从元素移除 `slot`，回到旧 `bind` 行为。
- 节点合成/底板/特效仍为折叠分区，不占首屏。
- 测试：图层列表挂到左栏、切换剪辑跟随、槽位写入/清空；自检 762 → **766**。
- 尚未做（P2.2）：统一 `render()`。

## P2.2 模板时间条与折行（2026-12-06）

- 画布下方新增模板时间条（`styledlg.TemplateTimeline`）：拖两端手柄改模板动效的
  `in_frames/out_frames`，发布仍按剪辑时长取关键帧；切换剪辑时按模板动效回填。
- 文本元素新增“每行字数”（`fields.json` 的 `wrap`）：发布时按字符折行（优先在
  中文标点后断），画布用同一字数预览；`0` 表示不折行，旧模板行为不变。
- 修复：`shown()` 统一走 `element_text()`，块模式的 `add_cue_layer()` 把元素传入，
  否则元素的 `wrap` 永远不生效。
- 测试：时间条写入模板/覆盖、按字数折行；自检 **769** 项全过。

## P2.3 统一单条标题构建（2026-12-06）

- `publish._render_title()` 收拢“建 Title → 加层 → 可见 → 底板压底/出入场 →
  整体淡入淡出 → 效果 → 标记”。
- 已迁移：逐条字幕（`publish_clips`）、静态图文卡（`_build_static_card`）、
  滚动图文卡（`_build_scroll_card`）。块模式（一条剪辑多句）与人名条/固定文本
  仍有各自的逐层逻辑，因为它们的动画落在不同层上。
- 顺带修正逐条字幕底板的出入场基准：之前把句子起点又加了一次，现在按剪辑内
  偏移 0 计算。
- 自检仍 **769** 项全过。

## P3.1 模板库按驱动筛选（2026-12-06）

- `doc.template_entries()` 为每条模板补 `driver`/`presentation`（由
  `template.infer_driver()` 推断，旧模板没有 `driver` 时按 usage/card 元数据映射）。
- 模板库新增“驱动”筛选（连续 / 单条 / 合并），条目徽标加上驱动；用途筛选保留，
  因为套用、新建卡、派生仍按资产归属走。
- 测试覆盖两种驱动筛选；自检 **771** 项全过。

## P3.2 模板库入口收敛（2026-12-06）

- “新建…”改为一个入口选来源：内置默认 / 复制当前模板 / 从当前字幕派生图文卡；
  删掉单独的“另存为…”与“派生为图文卡…”按钮，`_save_as()` 统一写用户模板。
- “改为其他用途…”复用同一保存入口；内置模板的“复制”等价于旧“另存为”。
- 测试覆盖统一另存入口与默认模板；自检 **773** 项全过。

## P3.3 人名条模板独立预览（2026-12-06）

- 新增 `NameplatePreviewDialog`：只读画布按 16:9 渲染人名条模板，填入示例「张三」，
  确认「套用」后才写回文档；模板库新增「预览…」按钮，双击人名条模板也走预览。
- 测试覆盖预览示例文字、预览按钮仅对人名条启用、套用记录；自检 **778** 项全过。

## P3.4 设计器尺寸收口（2026-12-06）

- 图层操作改为两行：第一行「文字 / 形状」带图标，第二行「删除 / 上移 / 下移」纯文字，
  窄栏不再互相挤压；单行按钮改用 `QToolButton` 扩展填充。
- 字体下拉允许收缩（`Ignored` + 最小内容长度），检查器窄宽下不再撑出水平滚动条。
- 对话框最小尺寸调到 1240×740，保证三栏在最小宽度下仍完整。
- 自检 **778** 项全过。

## P3.5 时间条作用域提示（2026-12-06）

- 时间条顶部改为「剪辑动画 | 作用于 …」两段，作用域按模板用途与驱动显示：
  - 字幕：`基础文字层（底板按块）`（琥珀色）
  - 人名条：`文字层 + 底板`（琥珀色）
  - 静态/滚动卡片：`全部图层（文字 + 形状）`（蓝色）
  - 翻页卡：`翻页卡页间转场`，时间条禁用并置灰
- 修复时间条写入页错位：原 `_timeline_changed` 固定写 `sub_page`，在人名条页拖动会改字幕页；现记录 `_timeline_page` 并写当前页。
- 修复 `_sync_timeline` 在人名条页仍按字幕样式判定作用域的问题。
- 测试新增字幕/人名条/卡片/翻页卡四种作用域断言；自检 **802** 项全过。
