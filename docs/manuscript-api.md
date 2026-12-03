# 稿件 API 对接研判（2026-12-03）

> 目标：从台内稿件系统（`http://192.168.1.89/api`）拉取已审稿件，变成打轴台的 cue 列表。
> 结论：**协议干净、字段够用，不需要上游配合**；先做"按日期拉列表 → 选一篇 → 段落导入"，
> 时间码/录机/回写全部留在本地。
> **进度（2026-12-03）**：A/B/C 已完成。A：`api.py`（token 读取与错误映射）；
> B：`manuscriptdlg.py` + `文件 → 从稿件系统拉取…`；C：`ver/etag` 对账与
> 「已是最新」拦截、`doc.api.index_map`（段落 → cue）。
> 测试库已验证（`127.0.0.1:8402`）：列表 3 篇、首篇 9 段 → 99 句，同版本会被拦住。

## 1. 现有接口（已读 `http://192.168.1.89/api`）

| 接口 | scope | 用途 |
|---|---|---|
| `GET /api/v1/docs` | `docs.read` | 稿件列表：`gjdata_from/gjdata_to`（闭区间，YYYY-MM-DD）、`status=1`（已审）、`page/page_size`（≤100）、`updated_since`（增量） |
| `GET /api/v1/docs/{id}` | `docs.read` | 单篇元数据（含 `etag`），缓存比对用 |
| `GET /api/v1/docs/{id}/content?format=paragraphs` | `docs.text` | **主用**：按块返回 `paragraphs[]` |
| `GET /api/v1/rundowns/{id}` | `rundowns.read` | 按节目进入时用；**v1.2 没有串联单列表端点**，id 需站内取得 |

认证：每请求 `Authorization: Bearer oa_…`；建议签发 `docs.read,docs.text`。
统一信封 `{ok, data, meta?}` / `{ok:false, error:{code,message}}`；时间为 Asia/Shanghai 墙上时间。

### 列表项（节选）

```json
{ "id": 10231, "title": "…", "gjdata": "2026-12-02", "status": 1, "ver": 3,
  "reporter": {"id": 12, "name": "张三"},
  "updated_at": "2026-12-02 09:12:00", "deleted_at": null,
  "paragraphs_url": "/api/v1/docs/10231/content?format=paragraphs" }
```

### 段落（节选）

```json
{ "index": 1, "text": "【导语】今天上午……", "kind": "normal", "role": "lead",  "marker": "【导语】" }
{ "index": 2, "text": "【同期声】现场施工画面……", "kind": "sync",  "role": "sync",  "marker": "【同期声】" }
{ "index": 3, "text": "【现场声】机器轰鸣……",     "kind": "scene", "role": "scene", "marker": "【现场声】" }
{ "index": 4, "text": "记者/张三",               "kind": "normal","role": "signature","marker": "" }
```

另有：正文开头与标题重复的行**已由 API 去掉**；`【同期声 职务 姓名：内容】` 这类写法
`marker` 返回标签前缀，内容仍在 `text`；`sync=0` 可让 kind 全变 normal。

## 2. 映射到本地模型

| API | 本地 | 处理 |
|---|---|---|
| `kind: normal` | `cue.kind = "vo"` | 走本地断句（`segmentation.split_cue`） |
| `kind: sync` | `"sync"`（同期声） | 先剥 `marker`，再用 `manuscript.speaker_segments` 拆说话人 |
| `kind: scene` | `"live"`（现场声） | 同上；多人对白也走同一函数 |
| `role: signature` | **跳过** | 优先于 kind 判断（署名即便 normal 也不上屏） |
| `role: lead / body` | `vo` | 导语与正文断句规则相同 |
| `marker` | 从 `text` 开头剥掉 | 不能把"【导语】"当字幕内容 |
| `index / ver / etag` | `doc.api = {id, ver, etag, index_map}` | 用来判断"要不要重新分析" |

### 复用的本地能力

- `manuscript.parse(text)`：标签归类、`说话人：` 拆分、职务词判定——API 的 `kind` 只是**预分类**，
  仍以本地规则为准（可被用户语言配置覆盖）；
- `segmentation.split_cue()`：字数/行首禁则；
- 时间码：全部本地生成（与现有 `cue.start/end` 一致），**不回写 API**。

## 3. 客户端设计

新模块 `titlefx_timing/api.py`（纯逻辑，可测）：

```python
class Client:
    def __init__(self, base="http://192.168.1.89/api", token="", timeout=8.0): ...
    def docs(self, date, status=1, page_size=100) -> list      # 列表（自动翻页）
    def content(self, doc_id) -> dict                          # paragraphs
    def pieces(self, content) -> list[(text, kind, role, marker)]
```

- 错误映射：`401` → "token 无效/被吊销"；`403` → "scope 不足"；`404` → "稿件已删除"；
  `5xx` → 允许重试 1 次并记录路径；**不**把 token 写进日志；
- 网络：内网 HTTP；请求头只带 `Authorization` 与 `Accept`；超时默认 8s；
- 凭据：环境变量 `TITLEFX_API_TOKEN` 优先，其次 `~/.config/titlefx/api.json`（`chmod 600`）；
  界面只显示"已配置/未配置"，不回显 token。

## 4. 界面流程（最小闭环）

`文件 → 从稿件系统拉取…`：

1. 日期（默认今天）+ 状态（默认已审）+「刷新」→ 列表（标题 / 记者 / 时间 / ver）；
2. 选中 → 预览段落数与"同期声/现场声/署名"计数；
3. 「导入」→ 选择 **替换当前文档**、**追加** 或 **增量更新**；
   导入前按内容类型勾选：**导语 / 正文 / 同期声 / 现场声**（默认全选，列表来自
   `manuscript.content_types` 规则；新增标签只需改规则）；选择记住在 `~/.config/titlefx/ui.json`；
   过滤时不允许增量更新；
4. 导入结果写进 cue，`doc.api` 记 `{id, ver, etag}`；同一篇 `ver/etag` 未变时提示"已是最新"。

## 5. 同步与一致性

- **软删除不改变 modtime**，`updated_since` 发现不了删除 → 启动/换日时按日期全量对账一次；
- 缓存键：`(doc_id, ver, etag)`；命中则跳过重新分析，保留本地已改的时间；
- 段落 `index` 在同一 `ver` 内稳定 → 可在本地保存"段落 → cue"映射，便于增量更新；
- 不做时间码回写（API 文档明确）。

## 6. 风险与边界

| 风险 | 对策 |
|---|---|
| token 泄露 | 只存本地配置文件/环境变量；界面不回显；日志脱敏 |
| 内网明文 HTTP | 仅限内网；文档提示用专用 token、可随时吊销 |
| 段落语义变化 | 以 `role` 优先、`kind` 次之；marker 只剥前缀；本地规则兜底 |
| 召回/误标 | 报告里显示"同期声/现场声/署名"计数，让用户一眼看出异常 |
| 串联单入口 | v1.2 无列表端点；先按日期，等站内提供 rundown id 再接 |
| 时区 | 一律 Asia/Shanghai；本地帧时间不跨时区 |

## 7. 分期

| 期 | 内容 | 说明 |
|---|---|---|
| **A** | `api.Client` + 段落映射 + 单测（录制的 JSON，无网络） | ✅ 已完成 |
| **B** | 「从稿件系统拉取…」对话框（日期/列表/预览/导入替换或追加） | ✅ 已完成（已发布文档禁用替换） |
| **C** | ver/etag 缓存与全量对账 | ✅ 已完成：列表标“✓已是最新”，追加会被拦；菜单「对账当前稿件」 |
| **D** | 串联单入口（需要站内给 rundown id） | 可选 |

## 8. 验收（A + B）

- 用录制的列表/段落样本，映射出：导语 1 句 vo、同期声 1 句 sync（说话人拆出）、
  现场声 1 句 live、署名 0 句；
- 断句后每句 ≤ 设置字数，且首字不是禁则字；
- 同一 `ver` 再导入 → 提示"已是最新"，不重复建 cue；
- token 缺失 → 明确提示配置位置，不崩溃；
- 网络失败 → 状态栏提示，不产生半截文档。
