# Q11 隔离复查场景演练（可复跑）

本目录是「隔离复查待审视图」需求的**实弹演练与验收证据**，不是下载的外部材料。
后端实现位于 `/workspace/backend/app/services/quarantine_review.py` 与
`/workspace/backend/app/routers/quarantine_review.py`，浏览器视图位于
`/workspace/backend/app/static/quarantine-review.html`（服务启动后访问 <http://127.0.0.1:8000/review>）。

## 一、复跑方式

```sh
# 1) 启动后端（与 `make run` 等价；数据落在 /workspace/backend/runtime/）
cd /workspace/backend && .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000

# 2) 另开终端运行演练（标准库，无需安装依赖）
/workspace/backend/.venv/bin/python /workspace/scenario/run_drill.py
#   干净环境首次运行即可；若要对已跑过的服务重跑：
/workspace/backend/.venv/bin/python /workspace/scenario/run_drill.py --reset
```

`--reset` 会调用 `POST /api/quarantine-review/scenario/reset` 清空复查台账、
工作台中 Q11/Q11-WC 隔离记录与 `RETRY-Q11*` 投递任务，再完整重放剧情。

演练内置一个只用于制造「答复中断」的丢答复代理（`127.0.0.1:8011`）：
甲的确认提交经代理转发到服务端并**正常提交落账**，但代理不回写任何响应、直接断连，
客户端收到 `RemoteDisconnected`；随后脚本用甲持有的**原回执编号**调用恢复接口取回同一份回执。

## 二、剧情与检查覆盖（最近一次：57/57 全部通过）

| 剧情节点 | 脚本步骤 | 关键断言 |
|---|---|---|
| 播种 Q11、Q11-WC、报告7 的 R4/R7、报告12 同号 R7、主管两条规则 | `scenario/seed` | 视图含隔离原因/释放条件，依据按原报告列出 |
| 甲班只有 R4 原件 | 视图 `reviewer=甲` | R4 可打开、R7 无权；主管规则可见 |
| 甲保存未提交草稿 | `POST /drafts` | 草稿 `counts_as_certification=false`，终态未被任何回执采用 |
| 甲核对 R4 | `GET evidence/1/original` → 复算 sha256 → `verify` | R4 实际核证落账（核证人甲、指纹一致、回执号） |
| 甲碰 R7 | 打开/核对均 403 `ORIGINAL_ACCESS_DENIED` | R7 不算甲已核对 |
| 甲视图确认，答复丢失 | 丢答复代理 `POST /submit` | 客户端断连；代理抓到服务端 200 且回执号一致 |
| 凭原回执恢复 | `GET /receipts/{no}`、`POST /recover`、同键重提 | 恢复出同一回执；重提 `replayed=true`，核证/回执不重复 |
| 乙接班 | 视图 `reviewer=乙` | 可见甲的 R4 核证记录；R4 对乙为「待再核」；打开 R4 原件 403、代核 403 |
| R4-only 阶段重试端 | `GET /retry-todos`、`GET /dispatch/jobs`、`POST /dispatch/claim` | 待办 `waiting_release`、无 `RETRY-Q11` 任务、领用 409（不发执行租约） |
| 迟到 R7（报告7 原件） | `scenario/access-grants` → 打开 → `verify` | 乙完成 R7 核证；R7 核证人只有乙 |
| 同号证据陷阱 | 对报告12 的 R7 核 Q11 / 选入释放 | 409 `EVIDENCE_REPORT_MISMATCH`；两份 R7 指纹不同 |
| 整案签收分支（Q11-WC） | 乙用「甲 R4 + 乙 R7」放行 | 409 `WHOLE_CASE_SIGNOFF_INCOMPLETE`，明细含 `R4 待再核` |
| 整案分支收尾 | 授权乙取得 R4 → 乙本人核 R4 → 放行 | 回执两份依据均为乙；`RETRY-Q11-WC` 领用+完成回执 |
| 主线独立核证释放 Q11 | `POST /cases/Q11/release`，本次选定 `[甲核 R4(cert#4), 乙核 R7(cert#5)]` | 200；回执逐份展示甲/乙依据；均来自报告7 |
| 处置同步 | 工作台 `GET /api/quarantine/4`、`/retry-todos` | 隔离记录 `已释放` 并回写回执/依据；待办 ready 关联 job#1 |
| 释放后重试领用 | `/dispatch/claim` → `/jobs/1/ack` → 错误令牌再 ack | 200 发 60s 租约；回执 `已完成`；错误令牌 409 |
| 终态与库快照 | 全量视图、回执再恢复、sqlite 只读快照 | Q11/Q11-WC 均 released；cert/receipt/delivery 表状态正确 |

## 三、证据文件（`evidence/`）

- `drill_report.json` — 完整机器证据：57 项检查、每步请求/响应/时间戳、关键时间点、丢答复代理抓取内容。
- `transcript.md` — 人读版时间线、检查清单与逐步台账、Q11 释放回执的甲/乙依据摘要。
- `independent_check.txt` — 演练后用 curl 对**运行中的服务与持久库**做的独立复查输出。
- `error_contract_check.txt` — 收尾修复后重启服务的错误契约/终态复核（未知办件 404、Q11 终态仍在）。
- `db_snapshot.json` — `quarantine_review.sqlite3` / `workbench.sqlite3` / `dispatch.sqlite3` 的只读快照（表结构、行数、关键行）。
- `originals/` — 演练使用的三份原件文本（报告7 R4、报告7 R7、报告12 同号 R7）及其 sha256。
- `server.log` — 服务访问日志（含两次演练与收尾探测；演练流量无 Traceback/5xx，日志中保留了收尾发现并修复的一次未知办件 500 及其后的 404 验证）。
- `unit_tests.log` — `make test`（10 个用例）通过记录。
- `drill_console.log` — 演练控制台输出（57/57）。

## 四、主要 HTTP 接口

| 方法与路径 | 作用 |
|---|---|
| `GET /api/quarantine-review/view?reviewer=甲|乙` | 待审视图：隔离原因、释放条件、原报告逐份依据、核证人、待核/待再核、双策略就绪度、重试待办、草稿、事件 |
| `GET /api/quarantine-review/cases/{ref}?reviewer=` | 单个办件详情 |
| `GET /api/quarantine-review/evidence/{id}/original?reviewer=` | 打开原件（班次授权 + sha256），无权 403 |
| `POST /api/quarantine-review/evidence/{id}/verify` | 核对原件并登记核证（幂等） |
| `POST /api/quarantine-review/drafts`、`GET /api/quarantine-review/drafts` | 未提交草稿（永不参与签收） |
| `POST /api/quarantine-review/submit` | 视图确认提交，生成可恢复回执（支持 `receipt_no`/`idempotency_key`） |
| `GET /api/quarantine-review/receipts/{no}`、`POST /api/quarantine-review/recover` | 凭原回执恢复中断答复 |
| `POST /api/quarantine-review/cases/{ref}/release` | 按本次选定的核证依据实际释放；策略校验；同步工作台与重试待办 |
| `GET /api/quarantine-review/retry-todos` | 重试待办与投递领用状态（释放前 `claimable=false`） |
| `POST /api/quarantine-review/scenario/seed`、`/scenario/access-grants`、`/scenario/reset` | 演练播种/授权/清场 |
| `GET /review` | 单页待审视图（中文界面，含核对、提交、回执恢复、释放、重试领用） |

领域单元测试：`/workspace/backend/tests/test_quarantine_review.py`（8 个用例：6 个领域用例覆盖
台账、恢复幂等、跨报告同号防护、独立核证拆分回执、整案签收阻断→补齐、草稿无效；
2 个路由契约用例覆盖未知资源的结构化 404）。连同 `tests/test_api.py`，`make test` 共 10 个用例。
