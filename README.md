# 数据校验规则引擎

接收各数据源提交的校验任务，按规则集分配可过期的校验租约，核对校验报告与异常记录。

运行 `make setup` 安装依赖，`make run` 启动服务。OpenAPI 规范位于 `/openapi.json`，交互式接口文档位于 `/docs`。运行 `make test` 检查服务契约。

```sh
curl http://127.0.0.1:8000/api/health
curl -X POST http://127.0.0.1:8000/api/dispatch/jobs -H 'Content-Type: application/json' -d '{"reference":"RADIO-017","message":"发送排期"}'
curl -X POST http://127.0.0.1:8000/api/dispatch/claim -H 'Content-Type: application/json' -d '{"worker":"node-01"}'
curl http://127.0.0.1:8000/api/dispatch/jobs
```

用领取响应中的 `id` 与 `token` 向 `POST /api/dispatch/jobs/{id}/ack` 发送完成回执。租约有效期为 60 秒。重复投递相同编号及内容会返回原记录，编号冲突或租约失效返回 HTTP 409。数据保存在 `backend/runtime/`。`POST /api/intake/{模块}` 按各模块的字段契约登记资料。

## 隔离复查待审视图（Q11 / 报告 7 / R4、R7）

隔离办件在 `GET /api/quarantine-review/view` 办理：视图展示隔离原因与释放条件，按**原报告**列出每份可核复查依据（编号、原件 sha256、所属报告），逐份显示核证人/核证时间/回执，并按当前班次审核员给出「已核 / 待核 / 待再核」。浏览器单页视图在 `http://127.0.0.1:8000/review`。

- `POST /api/quarantine-review/evidence/{id}/verify`：核对原件（校验班次授权与 sha256）并登记核证；无权打开原件返回 403 `ORIGINAL_ACCESS_DENIED`，跨报告同号证据返回 409 `EVIDENCE_REPORT_MISMATCH`。
- `POST /api/quarantine-review/submit`：从视图提交复查确认，生成持久回执（支持客户端 `receipt_no`/`idempotency_key`）；答复中断后用 `GET /api/quarantine-review/receipts/{receipt_no}` 或 `POST /api/quarantine-review/recover` 凭原回执恢复，重复提交幂等返回原回执。
- `POST /api/quarantine-review/cases/{ref}/release`：按本次选定的 `selections[{evidence_id,certification_id}]` 实际释放。策略 `independent` 允许不同审核员的已办成独立核证分别采纳（Q11 主线：甲核 R4、乙核 R7，回执分项展示）；策略 `whole_case` 要求同一审核员核齐全部依据，否则 409 `WHOLE_CASE_SIGNOFF_INCOMPLETE` 且视图标记缺失依据「待再核」。
- 释放成功后工作台 `quarantine` 记录置「已释放」、写审计，并把处置结果同步到重试待办、向 `/api/dispatch` 投递 `RETRY-{办件号}`；**释放前不投递、`/api/dispatch/claim` 对该重试任务不可领用**。
- 未提交草稿（`/api/quarantine-review/drafts`）永不产生核证，不能替其他审核员签收。

Q11 完整剧情（甲的 R4 核证与丢答复恢复、乙接班的访问边界、迟到 R7、报告 12 同号 R7 干扰、独立核证释放与整案签收分支、释放前后领用实测）已用脚本实跑并留存证据：

```sh
make test                      # 共 10 个用例：原有 2 + 隔离复查领域/路由 8（tests/test_quarantine_review.py）
cd backend && .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000   # 另开终端
/workspace/backend/.venv/bin/python /workspace/scenario/run_drill.py         # 57 项断言，证据在 scenario/evidence/
/workspace/backend/.venv/bin/python /workspace/scenario/run_drill.py --reset # 对已跑过的服务清场重放
```

详见 `scenario/README.md` 与 `scenario/复查演练报告.md`。
