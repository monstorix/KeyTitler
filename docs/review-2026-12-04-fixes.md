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
python3 -B ../dev.kinoklip.titlefx/scripts/titlefx_selftest.py       # 42 项
python3 -B ../dev.kinoklip.titlefx/scripts/titlefx_bridge_selftest.py # 27 项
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
