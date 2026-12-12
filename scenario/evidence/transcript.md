# Q11 隔离复查场景演练记录

- 开始：2026-12-12 07:14:24　结束：2026-12-12 07:14:32　用时：8.1s
- 服务：`http://127.0.0.1:8000`；丢答复代理：`127.0.0.1:8011`
- 结论：**全部检查通过 ✅**（57/57）

## 关键时间点

| 环节 | 时间/值 |
|---|---|
| `seed_at` | 2026-12-12 07:14:24 2026-12-12 07:14:24 |
| `evidence_ids` | 2026-12-12 07:14:24 {"EV-REP7-R4": 4, "EV-REP7-R7": 5, "EV-REP12-R7": 6} |
| `quarantine_ids` | 2026-12-12 07:14:24 {"Q11": 4, "Q11-WC": 5} |
| `jia_draft_no` | 2026-12-12 07:14:24 DRAFT-Q11-甲-33bf4c28 |
| `pace_jia_opens_r4` | 2026-12-12 07:14:26 2026-12-12 07:14:26 |
| `jia_r4_cert` | 2026-12-12 07:14:26 {"cert_id": 4, "cert_no": "CERT-Q11-R4-甲-cc327723", "verified_at_iso": "2026-12-12 07:14:26"} |
| `pace_jia_clicks_confirm` | 2026-12-12 07:14:27 2026-12-12 07:14:27 |
| `jia_original_receipt_no` | 2026-12-12 07:14:27 RCV-JIA-Q11-LOST-1797059664 |
| `jia_lost_submit_client_error` | 2026-12-12 07:14:27 RemoteDisconnected: Remote end closed connection without response |
| `jia_submit_server_result` | 2026-12-12 07:14:27 {"receipt_no": "RCV-JIA-Q11-LOST-1797059664", "kind": "review_confirmation", "case_ref": "Q11", "reviewer": "甲", "created_at": 1797059667.246217, "created_at_iso": "2026-12-12 07:14:27", "note": "甲核对 R4 后在视图点确认；网络中断，答复没有 |
| `pre_release_claim` | 2026-12-12 07:14:27 {"status": 409, "response": {"detail": "暂时没有可领取的投递"}, "ts_iso": "2026-12-12 07:14:27"} |
| `pace_handover_yi_shift` | 2026-12-12 07:14:28 2026-12-12 07:14:28 |
| `yi_r7_cert` | 2026-12-12 07:14:28 {"cert_id": 5, "cert_no": "CERT-Q11-R7-乙-d4a913f7", "verified_at_iso": "2026-12-12 07:14:28"} |
| `pace_yi_prepares_wc_attempt` | 2026-12-12 07:14:29 2026-12-12 07:14:29 |
| `wc_blocked_at` | 2026-12-12 07:14:29 2026-12-12 07:14:29 |
| `pace_yi_releases_q11` | 2026-12-12 07:14:31 2026-12-12 07:14:31 |
| `q11_release_request_at` | 2026-12-12 07:14:31 2026-12-12 07:14:31 |
| `q11_release_server_time` | 2026-12-12 07:14:31 2026-12-12 07:14:31 |
| `q11_release_receipt` | 2026-12-12 07:14:31 RCV-REL-Q11-YI-1797059671 |
| `post_release_claim` | 2026-12-12 07:14:31 {"status": 200, "lease": {"id": 1, "token": "4cca9dd9dae149929ce0bc3c93a4d31c", "expires": 1797059731.3428342}, "ts_iso": "2026-12-12 07:14:31"} |
| `q11_retry_ack_at` | 2026-12-12 07:14:31 2026-12-12 07:14:31 |
| `pace_yi_obtains_r4_original` | 2026-12-12 07:14:32 2026-12-12 07:14:32 |
| `wc_release_at` | 2026-12-12 07:14:32 2026-12-12 07:14:32 |

## 检查清单

| 结果 | 编号 | 检查项 | 细节 |
|---|---|---|---|
| PASS | `health` | 服务健康 | {'ok': True, 'app': '数据校验规则引擎', 'modules': 20} |
| PASS | `reset` | 场景重置成功 | {'ok': True, 'reset': True} |
| PASS | `ui_page` | /review 返回待审视图页面 |  |
| PASS | `seed` | 场景播种成功 | {'ok': True, 'evidence_ids': {'EV-REP7-R4': 4, 'EV-REP7-R7': 5, 'EV-REP12-R7': 6}, 'cases': ['Q11', 'Q11-WC'], 'quarantine_ids': {'Q11': 4, 'Q11-WC': 5}} |
| PASS | `view_q11` | 视图含 Q11 且展示隔离原因/释放条件 | {"case_ref": "Q11", "task_ref": "Q11", "title": "Q11 隔离办件（独立核证主线）", "quarantine_id": 4, "隔离原因": "Q11 校验任务重试 3/3 超限自动隔离；原报告「报告 7」名下 R4、R7 两份复查依据尚未全部完成人工原件核证，证据链不完整。", "释放条件": "1) 按原报告「报告 7」列出全部可核复查依据 R4、R7，逐份核对原件且 sha256 一致；2) 独立核证模式下各依据可由不同审核员分别核证（主管批准 R4 可单独构成有效核证），实际释放以本次视图选定的核证依据为准，回执分别列明甲、乙采用的依据 |
| PASS | `view_report7` | Q11 绑定原报告 报告7 | {'report_key': '报告7', 'report_no': '7', 'title': 'Q11 隔离案原校验报告（报告 7）'} |
| PASS | `view_bases` | 按原报告列出可核依据 R4、R7 | ['R4', 'R7'] |
| PASS | `jia_r4_access` | 甲班可打开 R4 原件 |  |
| PASS | `jia_r7_noaccess` | 甲班尚未取得 R7（迟到未到） |  |
| PASS | `supervisor_rules` | 展示主管两条规则（R4 单独有效核证/整案签收） |  |
| PASS | `draft_saved` | 甲的草稿已保存且标记不计核证 | {'ok': True, 'draft_no': 'DRAFT-Q11-甲-33bf4c28', 'draft': {'draft_no': 'DRAFT-Q11-甲-33bf4c28', 'case_ref': 'Q11', 'reviewer': '甲', 'selections': [{'evidence_id': 4, 'evidence_uid': 'EV-REP7-R4', 'code |
| PASS | `jia_open_r4` | 甲取得 R4 原件内容与指纹 | {'ok': True, 'evidence_id': 4, 'evidence_uid': 'EV-REP7-R4', 'code': 'R4', 'report_key': '报告7', 'title': 'R4 · 第 4 条差异复核依据（报告7 原件）', 'reviewer': '甲', 'content': '【报告 7 · 原件】\n证据编号：R4\n所属报告：报告 7（report |
| PASS | `r4_fingerprint` | 客户端复算 sha256 与归档一致 |  |
| PASS | `jia_verify_r4` | R4 实际核证登记成功（甲） | {'ok': True, 'replayed': False, 'certification': {'certification_id': 4, 'cert_no': 'CERT-Q11-R4-甲-cc327723', 'case_ref': 'Q11', 'evidence_id': 4, 'report_key': '报告7', 'code': 'R4', 'verified_by': '甲', 'checksum_match': True, 'note': '甲核对报告7 R4 原件，内容指纹一致', 'verified_at': 1797059666.018952, 'verified |
| PASS | `jia_r7_denied_open` | 甲打不开尚未补传的 R7 原件 | {'detail': {'error_code': 'ORIGINAL_ACCESS_DENIED', 'message': '审核员 甲 当前班次无权打开 报告7 的 R7 原件；可查看该依据的核证记录，但不能代替原件核对。', 'evidence_id': 5, 'code': 'R7', 'report_key': '报告7', 'reviewer': '甲'}} |
| PASS | `jia_r7_not_verified` | R7 不计为甲已核对（verify 被拒） |  |
| PASS | `reply_lost` | 客户端未收到复查答复（连接被代理中断） | RemoteDisconnected: Remote end closed connection without response |
| PASS | `server_committed_despite_loss` | 代理抓到服务端 200 且回执编号一致 | {"receipt_no": "RCV-JIA-Q11-LOST-1797059664", "kind": "review_confirmation", "case_ref": "Q11", "reviewer": "甲", "created_at": 1797059667.246217, "created_at_iso": "2026-12-12 07:14:27", "note": "甲核对 R4 后在视图点确认；网络中断，答复没有返回", "selections": [{"evidence_id": 4, "evidence_uid": "EV-REP7-R4", "code": "R4 |
| PASS | `recover_receipt` | 凭原回执恢复到甲的确认回执 | {'receipt_no': 'RCV-JIA-Q11-LOST-1797059664', 'kind': 'review_confirmation', 'case_ref': 'Q11', 'reviewer': '甲', 'created_at': 1797059667.246217, 'created_at_iso': '2026-12-12 07:14:27', 'note': '甲核对 R4 后在视图点确认；网络中断，答复没有返回', 'selections': [{'evidence_id': 4, 'evidence_uid': 'EV-REP7-R4', 'code': 'R4 |
| PASS | `recover_post` | POST 恢复端点返回同一回执 |  |
| PASS | `submit_idempotent` | 重复提交幂等返回原回执并标记 replayed |  |
| PASS | `r4_cert_visible_to_yi` | 乙可查看 R4 的核证记录（甲/时间/回执号） | [{'certification_id': 4, 'cert_no': 'CERT-Q11-R4-甲-cc327723', 'case_ref': 'Q11', 'evidence_id': 4, 'report_key': '报告7', 'code': 'R4', 'verified_by': '甲', 'checksum_match': True, 'note': '甲核对报告7 R4 原件，内容指纹一致', 'verified_at': 1797059666.018952, 'verified_at_iso': '2026-12-12 07:14:26'}] |
| PASS | `r4_recheck_for_yi` | 整案视角下 R4 对乙呈现「待再核」 | 待再核 |
| PASS | `events_ledger` | 事件流含 verify/submit/draft | ['submit_confirmation', 'verify', 'draft_saved'] |
| PASS | `todo_frozen_before_release` | Q11 重试待办处于冻结状态且无可领用任务 | {'todo_no': 'TODO-Q11', 'case_ref': 'Q11', 'state': 'waiting_release', 'state_text': '释放前冻结：不得领用执行租约', 'dispatch_reference': 'RETRY-Q11', 'dispatch_job_id': None, 'dispatch_state': None, 'dispatch_worker': None, 'released_at_iso': None, 'disposition': {}, 'claimable': False} |
| PASS | `no_dispatch_job_before` | 释放前投递队列没有 RETRY-Q11 执行任务 |  |
| PASS | `claim_blocked_before_release` | 只看到 R4、R7 未核时不得发执行租约（409） | status=409 body={"detail": "暂时没有可领取的投递"} |
| PASS | `grant_r7_yi` | R7 原件授权乙 |  |
| PASS | `yi_cannot_open_r4` | 乙该班打不开 R4 原件（仅可见核证记录） |  |
| PASS | `yi_cannot_verify_r4` | 乙在未取得 R4 原件前不能核 R4 |  |
| PASS | `yi_open_r7` | 乙取得报告7 R7 原件且指纹一致 |  |
| PASS | `yi_verify_r7` | R7 实际核证登记成功（乙） | {'ok': True, 'replayed': False, 'certification': {'certification_id': 5, 'cert_no': 'CERT-Q11-R7-乙-d4a913f7', 'case_ref': 'Q11', 'evidence_id': 5, 'report_key': '报告7', 'code': 'R7', 'verified_by': '乙', 'checksum_match': True, 'note': '乙核对迟到补传的报告7 R7 原件', 'verified_at': 1797059668.8897128, 'verified_ |
| PASS | `r7_only_yi` | R7 核证人只有乙（甲未核对 R7） | ['乙'] |
| PASS | `same_code_guard_verify` | 同号跨报告证据在核证环节被拒 | {'detail': {'error_code': 'EVIDENCE_REPORT_MISMATCH', 'message': '依据 R7 属于「报告12」，不属于 Q11 原报告「报告7」；同号证据不得跨报告使用，只使用原报告原件。', 'case_report': '报告7', 'evidence_report': '报告12', 'code': 'R7', 'evidence_id': 6}} |
| PASS | `same_code_distinct_origin` | 报告7 R7 与报告12 R7 指纹不同、来源不同 | a7d3294e248f02dd31bdef43f7e69eee5d6ac179e73133d133d4ba739496d860 |
| PASS | `wc_view_r4_recheck` | 整案视图呈现 R4 待再核（甲已核但乙未亲核） | {'reviewer': '乙', 'ready_for_reviewer': None, 'missing_for_reviewer': ['R4'], 'eligible_same_reviewer_signers': [], 'certified_by': {'R4': ['甲'], 'R7': ['乙']}} |
| PASS | `wc_release_blocked` | 整案签收缺乙本人 R4 核证 → 409 WHOLE_CASE_SIGNOFF_INCOMPLETE | {"detail": {"error_code": "WHOLE_CASE_SIGNOFF_INCOMPLETE", "message": "整案签收要求 乙 本人核齐全部依据；R4 当前由其他审核员核证，视图标记为「待再核」；待 乙 取得原件并核对两份后再放行。", "policy_mode": "whole_case", "missing": [{"code": "R4", "status": "待再核", "certified_by": ["甲"], "required_reviewer": "乙", "reason": "整案签收要求同一审核员亲自核对该依据"}]}} |
| PASS | `q11_released` | Q11 实际释放成功（200，receipt kind=release） | {'ok': True, 'receipt_no': 'RCV-REL-Q11-YI-1797059671', 'kind': 'release', 'case_ref': 'Q11', 'policy_mode': 'independent', 'released_by': '乙', 'released_at': 1797059671.3219583, 'released_at_iso': '2026-12-12 07:14:31', 'disposition': '已释放：处置结果同步重试待办，重试端可领用执行租约', 'adopted_bases': [{'evidence_id': 4 |
| PASS | `receipt_split_jia_yi` | 释放回执分别展示甲采用 R4、乙采用 R7 的依据 | {"R4": {"by": "甲", "cert": "CERT-Q11-R4-甲-cc327723", "at": "2026-12-12 07:14:26", "report": "报告7"}, "R7": {"by": "乙", "cert": "CERT-Q11-R7-乙-d4a913f7", "at": "2026-12-12 07:14:28", "report": "报告7"}} |
| PASS | `receipt_report7_only` | 回执采用的两份依据均来自报告7（非报告12 同号件） |  |
| PASS | `workbench_released` | 工作台隔离记录状态=已释放并回写释放回执/依据 | {"status": "已释放", "释放时间": "2026-12-12 07:14:31", "释放审核员": "乙", "释放回执": "RCV-REL-Q11-YI-1797059671", "采用复查依据": "[{\"报告\": \"报告7\", \"依据\": \"R4\", \"核证人\": \"甲\", \"核证时间\": \"2026-12-12 07:14:26\", \"核证回执\": \"CERT-Q11-R4-甲-cc327723\"}, {\"报告\": \"报告7\", \"依据\": \"R7\", \"核证人\": \"乙\", \"核证时间\": \"20 |
| PASS | `todo_synced_ready` | 处置结果同步重试待办：Q11 待办 ready 且关联投递任务 | {'todo_no': 'TODO-Q11', 'case_ref': 'Q11', 'state': 'ready', 'state_text': '已同步重试待办：可领用', 'dispatch_reference': 'RETRY-Q11', 'dispatch_job_id': 1, 'dispatch_state': '待领取', 'dispatch_worker': None, 'released_at_iso': '2026-12-12 07:14:31', 'disposition': {'action': 'release', 'policy_mode': 'independ |
| PASS | `claim_after_release` | 释放后重试端可实际领用并取得 token/租约 | {'id': 1, 'token': '4cca9dd9dae149929ce0bc3c93a4d31c', 'expires': 1797059731.3428342} |
| PASS | `ack_completed` | 租约回执确认后投递任务已完成 | {'id': 1, 'state': '已完成'} |
| PASS | `job_done_state` | RETRY-Q11 投递状态=已完成，worker=重试端 | {'id': 1, 'reference': 'RETRY-Q11', 'message': '隔离办件 Q11 经复查释放（释放回执 RCV-REL-Q11-YI-1797059671，办理人 乙）。本次采用复查依据：报告7 R4 由 甲 核证；报告7 R7 由 乙 核证。处置结果已同步重试待办，请重试端领用并执行。', 'state': '已完成', 'worker': 'retry-node-乙班'} |
| PASS | `stale_ack_rejected` | 错误令牌回执被拒（409） | status=409 body={"detail": "租约已失效，重新领取后确认"} |
| PASS | `grant_r4_yi_later` | 乙取得 R4 原件授权 |  |
| PASS | `yi_open_r4_after_grant` | 乙取得授权后可打开 R4 原件 |  |
| PASS | `yi_verify_r4_self` | 乙本人 R4 核证登记 | {'ok': True, 'replayed': False, 'certification': {'certification_id': 6, 'cert_no': 'CERT-Q11-WC-R4-乙-79b2a825', 'case_ref': 'Q11-WC', 'evidence_id': 4, 'report_key': '报告7', 'code': 'R4', 'verified_by': '乙', 'checksum_match': True, 'note': '乙取得原件后本人核 |
| PASS | `wc_released_same_reviewer` | 整案签收成功且两份依据均由乙本人核证 | {'R4': '乙', 'R7': '乙'} |
| PASS | `wc_retry_claim` | 整案分支释放后重试端同样可领用 | {'id': 2, 'token': '15da7093684344ecaaf86f495f41b787', 'expires': 1797059732.3986871} |
| PASS | `draft_not_used` | 甲的未提交草稿仍只是草稿，未进入任何释放依据 |  |
| PASS | `jia_receipt_immutable` | 甲的原回执内容保持不变（R4←甲，待核 R7 记录） |  |
| PASS | `final_states` | Q11 与 Q11-WC 终态均为 released | {'Q11': 'released', 'Q11-WC': 'released'} |
| PASS | `db_cert_ledger` | 复查库 certifications 含甲 R4、乙 R7、乙 R4(WC) 三条 | [["甲", "R4", "Q11"], ["乙", "R7", "Q11"], ["乙", "R4", "Q11-WC"]] |
| PASS | `db_receipts` | 回执表含确认与两份释放回执 | ['release', 'release', 'review_confirmation'] |
| PASS | `db_dispatch_jobs` | 投递库存在 RETRY-Q11 / RETRY-Q11-WC 且均完成 | [{"reference": "RETRY-Q11", "worker": "retry-node-乙班", "done": 1}, {"reference": "RETRY-Q11-WC", "worker": "retry-node-wc", "done": 1}] |

## 逐步请求台账

| # | 时间 | 步骤 | 请求 | 状态 | 客户端错误 |
|---|---|---|---|---|---|
| 1 | 2026-12-12 07:14:24 | 健康检查 | GET `/api/health` | 200 |  |
| 2 | 2026-12-12 07:14:24 | 调用场景重置（清空复查台账/场景隔离记录/RETRY-Q11 投递） | POST `/api/quarantine-review/scenario/reset` | 200 |  |
| 3 | 2026-12-12 07:14:24 | 待审视图页面 /review | GET `/review` | 200 |  |
| 4 | 2026-12-12 07:14:24 | 幂等播种 Q11/报告7/R4/R7/同号干扰 | POST `/api/quarantine-review/scenario/seed` | 200 |  |
| 5 | 2026-12-12 07:14:24 | 甲打开 Q11 待审视图 | GET `/api/quarantine-review/view?reviewer=%E7%94%B2` | 200 |  |
| 6 | 2026-12-12 07:14:24 | 甲保存未提交草稿（R4） | POST `/api/quarantine-review/drafts` | 200 |  |
| 7 | 2026-12-12 07:14:26 | 甲打开报告7 R4 原件 | GET `/api/quarantine-review/evidence/4/original?reviewer=%E7%94%B2` | 200 |  |
| 8 | 2026-12-12 07:14:26 | 甲核对 R4 并登记核证 | POST `/api/quarantine-review/evidence/4/verify` | 200 |  |
| 9 | 2026-12-12 07:14:26 | 甲尝试打开 R7（应 403） | GET `/api/quarantine-review/evidence/5/original?reviewer=%E7%94%B2` | 403 |  |
| 10 | 2026-12-12 07:14:26 | 甲尝试核对 R7（应 403） | POST `/api/quarantine-review/evidence/5/verify` | 403 |  |
| 11 | 2026-12-12 07:14:27 | 甲视图确认提交（代理丢弃答复，模拟中断） | POST `/api/quarantine-review/submit` | 200 | RemoteDisconnected: Remote end closed connection without response |
| 12 | 2026-12-12 07:14:27 | 凭原回执恢复甲的复查答复 | GET `/api/quarantine-review/receipts/RCV-JIA-Q11-LOST-1797059664` | 200 |  |
| 13 | 2026-12-12 07:14:27 | POST /recover 同回执恢复 | POST `/api/quarantine-review/recover` | 200 |  |
| 14 | 2026-12-12 07:14:27 | 同回执重复提交（幂等，不重复核证/回执） | POST `/api/quarantine-review/submit` | 200 |  |
| 15 | 2026-12-12 07:14:27 | 乙接班查看 Q11 视图（R4 核证记录可见） | GET `/api/quarantine-review/cases/Q11?reviewer=%E4%B9%99` | 200 |  |
| 16 | 2026-12-12 07:14:27 | Q11 台账事件流 | GET `/api/quarantine-review/events?case_ref=Q11` | 200 |  |
| 17 | 2026-12-12 07:14:27 | 释放前查看重试待办 | GET `/api/quarantine-review/retry-todos` | 200 |  |
| 18 | 2026-12-12 07:14:27 | 释放前列举投递任务（应无 RETRY-Q11） | GET `/api/dispatch/jobs` | 200 |  |
| 19 | 2026-12-12 07:14:27 | 释放前重试端尝试领用（应 409，不发租约） | POST `/api/dispatch/claim` | 409 |  |
| 20 | 2026-12-12 07:14:28 | 登记迟到 R7 原件对乙授权 | POST `/api/quarantine-review/scenario/access-grants` | 200 |  |
| 21 | 2026-12-12 07:14:28 | 乙尝试打开 R4 原件（本班应 403） | GET `/api/quarantine-review/evidence/4/original?reviewer=%E4%B9%99` | 403 |  |
| 22 | 2026-12-12 07:14:28 | 乙尝试核 R4（无原件，应 403） | POST `/api/quarantine-review/evidence/4/verify` | 403 |  |
| 23 | 2026-12-12 07:14:28 | 乙打开报告7 R7 原件 | GET `/api/quarantine-review/evidence/5/original?reviewer=%E4%B9%99` | 200 |  |
| 24 | 2026-12-12 07:14:28 | 乙核对 R7 并登记核证 | POST `/api/quarantine-review/evidence/5/verify` | 200 |  |
| 25 | 2026-12-12 07:14:28 | 乙再看 Q11 视图 | GET `/api/quarantine-review/cases/Q11?reviewer=%E4%B9%99` | 200 |  |
| 26 | 2026-12-12 07:14:28 | 用报告12 同号 R7 核 Q11（应 409 归属不符） | POST `/api/quarantine-review/evidence/6/verify` | 409 |  |
| 27 | 2026-12-12 07:14:29 | 整案分支 Q11-WC 乙视角（阻断前） | GET `/api/quarantine-review/cases/Q11-WC?reviewer=%E4%B9%99` | 200 |  |
| 28 | 2026-12-12 07:14:29 | Q11-WC 乙按整案签收放行（应 409 阻断） | POST `/api/quarantine-review/cases/Q11-WC/release` | 409 |  |
| 29 | 2026-12-12 07:14:31 | 乙提交 Q11 释放（采用甲 R4 + 乙 R7 本次选定依据） | POST `/api/quarantine-review/cases/Q11/release` | 200 |  |
| 30 | 2026-12-12 07:14:31 | 查询工作台 quarantine Q11 记录 | GET `/api/quarantine/4` | 200 |  |
| 31 | 2026-12-12 07:14:31 | 释放后查看重试待办 | GET `/api/quarantine-review/retry-todos` | 200 |  |
| 32 | 2026-12-12 07:14:31 | 释放后重试端领用 RETRY-Q11（应 200 发租约） | POST `/api/dispatch/claim` | 200 |  |
| 33 | 2026-12-12 07:14:31 | 重试端发送完成回执 | POST `/api/dispatch/jobs/1/ack` | 200 |  |
| 34 | 2026-12-12 07:14:31 | 释放后列举投递任务 | GET `/api/dispatch/jobs` | 200 |  |
| 35 | 2026-12-12 07:14:31 | 错误租约令牌回执（应 409） | POST `/api/dispatch/jobs/1/ack` | 409 |  |
| 36 | 2026-12-12 07:14:32 | 主管授权乙取得 R4 原件 | POST `/api/quarantine-review/scenario/access-grants` | 200 |  |
| 37 | 2026-12-12 07:14:32 | 乙再次打开 R4 原件（应 200） | GET `/api/quarantine-review/evidence/4/original?reviewer=%E4%B9%99` | 200 |  |
| 38 | 2026-12-12 07:14:32 | 乙本人核对 R4 并登记核证 | POST `/api/quarantine-review/evidence/4/verify` | 200 |  |
| 39 | 2026-12-12 07:14:32 | Q11-WC 乙核齐两份后整案签收释放 | POST `/api/quarantine-review/cases/Q11-WC/release` | 200 |  |
| 40 | 2026-12-12 07:14:32 | Q11-WC 重试端领用 | POST `/api/dispatch/claim` | 200 |  |
| 41 | 2026-12-12 07:14:32 | Q11-WC 重试完成回执 | POST `/api/dispatch/jobs/2/ack` | 200 |  |
| 42 | 2026-12-12 07:14:32 | 草稿列表终态 | GET `/api/quarantine-review/drafts?case_ref=Q11` | 200 |  |
| 43 | 2026-12-12 07:14:32 | 终态再次凭甲原回执恢复 | GET `/api/quarantine-review/receipts/RCV-JIA-Q11-LOST-1797059664` | 200 |  |
| 44 | 2026-12-12 07:14:32 | 终态全量视图 | GET `/api/quarantine-review/view` | 200 |  |

## 甲、乙采用依据（Q11 释放回执摘要）

- 释放回执 `RCV-REL-Q11-YI-1797059671`，办理人 **乙**，释放时间 **2026-12-12 07:14:31**，策略 `independent`
  - 报告7 / **R4** ← 核证人 **甲**（2026-12-12 07:14:26，`CERT-Q11-R4-甲-cc327723`，指纹 `8a72b4d25fdb95e6…`）
  - 报告7 / **R7** ← 核证人 **乙**（2026-12-12 07:14:28，`CERT-Q11-R7-乙-d4a913f7`，指纹 `928256d21a824d1b…`）
