# 稿件 API 对接（稿件系统 v1.5，2026-12-20 适配）

> 目标：从台内稿件系统（`http://<host>/api`）拉取已审稿件，变成打轴台的 cue 列表。
> 结论：协议干净、字段够用；v1.5 增加串联单/栏目/标签端点与平台、审核、标签字段，
> 主流程仍是"按日期拉列表 → 选一篇 → 段落导入"。
>
> **进度**：A/B/C（2026-12-03）已完成；**v1.5 适配（2026-12-20）**已完成：顶层 `meta` 翻页、
> 新过滤参数、`rundowns/rundown/rundown_cols/tags` 客户端方法、`DocSummary` 新字段、
> 对话框显示平台/标签/「改稿待复审」。
>
> 复核基线：`http://127.0.0.1:8402/api`（站点 v2.4.3 / 开放 API `1.5.0`；公开说明 `/api/`、
> `/api/openapi.json`）。认证：每请求 `Authorization: Bearer oa_…`；信封 `{ok, data, meta?}`
> （**`meta` 在顶层**，不在 `data` 里）。

## 1. scope

| scope | 用途 |
|---|---|
| `docs.read` | 稿件列表、详情、标签字典（`tags`） |
| `docs.text` | 稿件正文（`format=html/plain/paragraphs`） |
| `docs.deleted.read` | `include_deleted=1` 读回收站 |
| `rundowns.read` | 串联单列表/详情、栏目字典（`rundown-cols`） |

字幕制作客户端建议至少 `docs.read,docs.text`；要按节目进入再加 `rundowns.read`。
`data_scope` 还会限定可见范围：超出范围列表不返回，详情返回 404。

## 2. 接口（v1.5）

| 接口 | 说明 |
|---|---|
| `GET /api/v1/docs` | 稿件列表：`page/page_size`（≤100）、`gjdata_from/gjdata_to`（闭区间 YYYY-MM-DD）、`status`（0 未审 / 1 已通过 / 2 未通过；不传=全部）、`platform`（平台编码，如 `standard`）、`reporter`（用户 id）、`tag`（标签 id）、`updated_since`、`include_deleted=1` |
| `GET /api/v1/docs/{id}` | 单篇元数据；详情带 `etag`（缓存比对），可 `include_deleted=1` |
| `GET /api/v1/docs/{id}/content` | 正文：`format=html|plain|paragraphs`（字幕用 `paragraphs`）、`sync=1|0`（0 = kind 全 normal，role 仍保留）、`include_deleted` |
| `GET /api/v1/rundowns` | 串联单列表（`rundowns.read`）：`rdate_from/rdate_to`、`col`（栏目名精确）、`status`、`kw`（标题/栏目名包含，≤50 字）、分页 |
| `GET /api/v1/rundowns/{id}` | 串联单详情：`items[]`（`sortno/item_type/doc_id/colname/title/reporter/duration/source`） |
| `GET /api/v1/rundown-cols` | 栏目字典（`rundowns.read`）：`items[] {id, name, sortno}` |
| `GET /api/v1/tags` | 标签字典（`docs.read`）：`items[] {id, name, kind}`；`kind` 1 平台 / 2 类型 / 3 专栏；可按 `kind` 过滤 |

列表信封：`{"ok": true, "data": {"items": [...]}, "meta": {"page": 1, "page_size": 100, "total": 1, "pages": 1}}`；
`meta` 是**顶层**字段（旧客户端把它读成 `data.meta`，超过一页会静默丢页，2026-12-20 已修）。
`include_deleted=1` 时列表项带 `deleted_at`。

### 列表项 Doc（节选）

```json
{ "id": 10231, "title": "…", "gjdata": "2026-12-02", "status": 1,
  "review_stage": "终审", "review_stage_order": 2, "review_round": 1,
  "review_outdated": false,
  "platform": {"code": "standard", "name": "标准", "doctype_label": "标准稿件"},
  "reporter": {"id": 12, "name": "张三"},
  "tags": [{"id": 7, "name": "专栏A", "kind": 3}],
  "ver": 3, "updated_at": "2026-12-02 09:12:00", "deleted_at": null,
  "content_url": "/api/v1/docs/10231/content",
  "paragraphs_url": "/api/v1/docs/10231/content?format=paragraphs" }
```

`review_outdated=true` 表示"通过后正文又改过，等待复审确认"（`status` 仍是 1）——
对话框在列表版本列和预览里标「改稿待复审」。

### 段落（`format=paragraphs`，语义未变）

```json
{ "index": 1, "text": "【导语】今天上午……", "kind": "normal", "role": "lead", "marker": "【导语】" }
{ "index": 2, "text": "【同期声】现场施工画面……", "kind": "sync", "role": "sync", "marker": "【同期声】" }
{ "index": 3, "text": "【现场声】机器轰鸣……", "kind": "scene", "role": "scene", "marker": "【现场声】" }
{ "index": 4, "text": "记者/张三", "kind": "normal", "role": "signature", "marker": "" }
```

正文开头与标题重复的行已由 API 去掉；`【同期声 职务 姓名：内容】` 这类写法 `marker` 返回标签前缀，
内容仍在 `text`。`role`：lead/body/sync/scene/signature；`kind`：normal/sync/scene。

### 错误与重试

| HTTP | code | 客户端提示 |
|---|---|---|
| 400 | invalid_param | 直接显示服务端 `message`（日期/页码/range） |
| 401 | unauthorized | `token 无效或已被吊销（oa_…x4）` |
| 403 | forbidden | `token 权限不足：<服务端 message>`（如缺少 `rundowns.read`） |
| 404 | not_found | 稿件/串联单不存在、已进回收站或超出令牌可见范围 |
| 500 | internal_error | 重试 1 次，仍失败再报错 |

## 3. 映射到本地模型（未变）

| API | 本地 | 处理 |
|---|---|---|
| `kind: normal` | `cue.kind = "vo"` | 走本地断句（`segmentation.split_cue`） |
| `kind: sync` | `"sync"`（同期声） | 先剥 `marker`，再用 `manuscript.speaker_segments` 拆说话人 |
| `kind: scene` | `"live"`（现场声） | 同上；多人对白也走同一函数 |
| `role: signature` | **跳过** | 优先于 kind 判断（署名即便 normal 也不上屏） |
| `role: lead / body` | `vo` | 导语与正文断句规则相同 |
| `marker` | 从 `text` 开头剥掉 | 不能把"【导语】"当字幕内容 |
| `index / ver / etag` | `doc.api = {id, ver, etag, index_map}` | 判断"要不要重新分析" |

复用本地能力：`manuscript.parse`（标签/说话人/职务词）、`segmentation.split_cue`（字数/禁则）；
时间码全部本地生成（与 `cue.start/end` 一致），**不回写 API**。

## 4. 客户端设计（`timing/titlefx_timing/api.py`）

```python
class Client:
    def __init__(self, base="http://192.168.1.89/api", token="", timeout=8.0, transport=None): ...
    def docs_page(date="", status=1, page_size=100, date_to="", platform="", reporter=None,
                  tag=None, updated_since="", include_deleted=False) -> (items, meta)
    def docs(date="", status=1, page_size=100, **filters) -> list      # 自动按顶层 meta 翻页
    def content(doc_id, include_deleted=False) -> dict
    def meta(doc_id, include_deleted=False) -> dict
    def rundowns(date="", date_to="", col="", status=None, kw="", page_size=100) -> list
    def rundown(rundown_id) -> dict
    def rundown_cols() -> list
    def tags(kind=None) -> list
```

- 请求参数为空（`""`/`None`）时不拼进 URL；`status=""` 表示"全部"（不传 `status`）；
- 翻页读顶层 `meta.pages`（兼容旧宿主把 `meta` 放进 `data` 的返回；无 meta 时按"不满页"判断）；
- 错误映射：401 → 失效；403 → scope 不足（用服务端 message）；404 → 不存在/回收站/不可见；5xx 重试 1 次；
- 凭据：`TITLEFX_API_TOKEN` → 仓库根 `.env`/`dotenv`（`KEY=值` 或单行 token）→ `~/.config/titlefx/api.json`；
  **不打印 token**；
- 新摘要/展示助手：`DocSummary`（带 `platform/platform_code/doctype/tags/review_stage/review_outdated/status/gjdata`）、
  `platform_label()`、`tag_label()`、`review_note()`；
- 串联单与字典：`rundowns/rundown/rundown_cols` 需 `rundowns.read`；当前测试 token 无此 scope
  （调用会得到 403 并带 scope 名）。字段级之前先只提供客户端能力，未加串联单浏览界面。

## 5. 界面（`manuscriptdlg.py`）

- 日期 + 状态（已通过 / 未审 / 未通过 / 全部）；"全部"不再被错传成 `status=1`；
- 列表：标题 / 记者 / 更新时间 / 版本；版本列附加 `✓已是最新`、`· 改稿待复审`；
  标题 tooltip 带 `平台 / 标签 / 审核`；
- 预览首部显示 `平台 / 标签` 与 `审核`（`review_outdated` 显示"通过后改稿，待复审"）；
- 导入/替换/增量/对账流程不变：`ver`/`etag` 判最新、段落 `index` 建 cue、未变段落保时间。

## 6. 同步与一致性（未变）

- 软删除不改变 modtime，`updated_since` 发现不了删除 → 启动/换日按日期全量对账一次；
- 缓存键 `(doc_id, ver, etag)`；段落 `index` 同一 `ver` 内稳定；
- 不做时间码回写。

## 7. 风险与边界

| 风险 | 对策 |
|---|---|
| token 泄露 | 只存本地配置/环境变量；界面不回显；日志脱敏 |
| 内网明文 HTTP | 仅限内网；文档提示用专用 token、可随时吊销 |
| 段落语义变化 | 以 `role` 优先、`kind` 次之；marker 只剥前缀；本地规则兜底 |
| 召回/误标 | 报告里显示"同期声/现场声/署名"计数，让用户一眼看出异常 |
| 审核过期 | `review_outdated=true` 时列表与预览标「改稿待复审」，不自动阻止（由人判断） |
| 串联单入口 | v1.5 已有列表/详情与栏目字典；当前 token 无 `rundowns.read`，暂未做界面 |
| 时区 | 一律 Asia/Shanghai；本地帧时间不跨时区 |

## 8. 验证（2026-12-20）

- 假宿主单元测试：顶层 `meta` 翻页、新过滤参数（`platform/reporter/tag/updated_since/include_deleted`）、
  "全部"不传 `status`、`rundowns/rundown/rundown_cols/tags`、403/404 映射、`DocSummary` 新字段；
- 对话框：平台/标签/待复审显示、"全部"传空状态；
- 实测 `127.0.0.1:8402/api`（1.5.0）：`docs_page` 返回顶层 `meta{page,page_size,total,pages}`；
  `content`/`meta` 带 `platform`/`etag`/审核字段；`tags()` 返回 3 条字典；
  `rundowns()` 返回 403 `token 缺少所需 scope：rundowns.read`（当前 token 未授权串联单）。
