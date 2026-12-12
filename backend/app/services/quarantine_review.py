"""隔离复查待审领域服务。

业务背景
--------
隔离办件（如 Q11）在“隔离复查待审视图”中办理：

* 视图按**原报告**（如报告 7）列出每份可核的复查依据（如 R4、R7）；
* 每份依据记录原件指纹、当前班次能否打开原件、由谁核过；
* 审核员先核对原件（verify 登记核证），再从视图提交复查确认（submit 生成回执）；
* 实际释放（release）时使用本次显式选定的复查依据与核证记录，回执逐份展示采用的
  依据及其核证人（甲/乙）；
* 处置结果同步到重试待办，并在释放后才向投递/租约队列放入可领用任务——
  只看到 R4、R7 未核时绝不发执行租约。

两种签收策略（由办件 ``policy_mode`` 决定，视图同时给出另一种策略的评估）：

* ``independent`` 独立核证：每份依据的已办成核证可独立采纳，不同审核员可分别核证；
  主管批准的“R4 单独构成有效核证”保证甲班那份 R4 核证不因答复中断而失效。
* ``whole_case`` 整案签收：同一审核员必须亲自核齐全部依据；接班审核员若只看到
  他人核证记录而打不开原件，缺失依据在视图中呈现为“待再核”，放行被拒绝。

所有复查台账落在独立 sqlite（默认 ``runtime/quarantine_review.sqlite3``），
回执与核证均为持久化记录，复查答复中断后可凭原回执编号恢复。
"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from app.dispatch_feature import Delivery, enqueue, jobs as dispatch_jobs
from app.store import store


def now_ts() -> float:
    return time.time()


def iso(ts: float | None = None) -> str:
    return datetime.fromtimestamp(ts if ts is not None else time.time()).strftime(
        "%Y-%m-%d %H:%M:%S"
    )


class ReviewError(Exception):
    """领域校验错误；路由层转换为带 error_code 的 HTTP 响应。"""

    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        detail: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.detail = detail or {}


SCHEMA = """
CREATE TABLE IF NOT EXISTS review_cases (
    case_ref TEXT PRIMARY KEY,
    quarantine_id INTEGER,
    task_ref TEXT NOT NULL,
    title TEXT NOT NULL,
    reason TEXT NOT NULL,
    release_condition TEXT NOT NULL,
    report_key TEXT NOT NULL,
    report_no TEXT,
    policy_mode TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    supervisor_rules TEXT NOT NULL DEFAULT '[]',
    required_codes TEXT NOT NULL DEFAULT '[]',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    released_at REAL,
    released_by TEXT,
    release_receipt_no TEXT,
    adopted_bases TEXT,
    disposition TEXT
);
CREATE TABLE IF NOT EXISTS source_reports (
    report_key TEXT PRIMARY KEY,
    report_no TEXT,
    title TEXT NOT NULL,
    origin_note TEXT,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS evidence (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    evidence_uid TEXT UNIQUE NOT NULL,
    report_key TEXT NOT NULL,
    code TEXT NOT NULL,
    title TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT '原件',
    storage_ref TEXT,
    content TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    created_at REAL NOT NULL,
    UNIQUE(report_key, code)
);
CREATE TABLE IF NOT EXISTS access_grants (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    evidence_id INTEGER NOT NULL REFERENCES evidence(id),
    reviewer TEXT NOT NULL,
    shift TEXT,
    granted_by TEXT,
    reason TEXT,
    active INTEGER NOT NULL DEFAULT 1,
    granted_at REAL NOT NULL,
    revoked_at REAL,
    UNIQUE(evidence_id, reviewer)
);
CREATE TABLE IF NOT EXISTS certifications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    cert_no TEXT UNIQUE NOT NULL,
    case_ref TEXT NOT NULL,
    evidence_id INTEGER NOT NULL REFERENCES evidence(id),
    report_key TEXT NOT NULL,
    code TEXT NOT NULL,
    reviewer TEXT NOT NULL,
    checksum_expected TEXT,
    checksum_actual TEXT NOT NULL,
    checksum_match INTEGER NOT NULL,
    note TEXT,
    created_at REAL NOT NULL,
    UNIQUE(evidence_id, reviewer)
);
CREATE TABLE IF NOT EXISTS review_drafts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    draft_no TEXT UNIQUE NOT NULL,
    case_ref TEXT NOT NULL,
    reviewer TEXT NOT NULL,
    selections TEXT NOT NULL,
    note TEXT,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS receipts (
    receipt_no TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    case_ref TEXT NOT NULL,
    reviewer TEXT,
    idempotency_key TEXT UNIQUE,
    request_json TEXT,
    result_json TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'committed',
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS review_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    case_ref TEXT,
    event_type TEXT NOT NULL,
    actor TEXT,
    detail TEXT,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS retry_todos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    todo_no TEXT UNIQUE NOT NULL,
    case_ref TEXT UNIQUE NOT NULL,
    task_ref TEXT NOT NULL,
    state TEXT NOT NULL DEFAULT 'waiting_release',
    dispatch_reference TEXT,
    dispatch_job_id INTEGER,
    disposition TEXT,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    released_at REAL
);
"""


class QuarantineReviewService:
    """隔离复查台账与办理动作。线程内短连接；每个写动作一个事务。"""

    def __init__(
        self,
        db_path: str | Path | None = None,
        evidence_dir: str | Path | None = None,
    ) -> None:
        default_db = Path(os.environ.get("QUARANTINE_REVIEW_DB", "runtime/quarantine_review.sqlite3"))
        self.db_path = Path(db_path) if db_path else default_db
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        default_ev = Path(os.environ.get("QUARANTINE_EVIDENCE_DIR", "runtime/evidence"))
        self.evidence_dir = Path(evidence_dir) if evidence_dir else default_ev
        self.evidence_dir.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.executescript(SCHEMA)

    # ------------------------------------------------------------------ db
    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    @staticmethod
    def _rows(conn: sqlite3.Connection, sql: str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
        return [dict(r) for r in conn.execute(sql, params).fetchall()]

    @staticmethod
    def _one(conn: sqlite3.Connection, sql: str, params: tuple[Any, ...] = ()) -> dict[str, Any] | None:
        row = conn.execute(sql, params).fetchone()
        return dict(row) if row else None

    def _event(
        self,
        conn: sqlite3.Connection,
        event_type: str,
        actor: str | None = None,
        detail: dict[str, Any] | None = None,
        case_ref: str | None = None,
    ) -> None:
        conn.execute(
            "INSERT INTO review_events(case_ref, event_type, actor, detail, created_at) VALUES(?,?,?,?,?)",
            (case_ref, event_type, actor, json.dumps(detail or {}, ensure_ascii=False), now_ts()),
        )

    # ------------------------------------------------------------- scenario
    def seed_materials(self) -> dict[str, Any]:
        """幂等播种 Q11 / Q11-WC 场景材料（只写复查台账，不碰工作台模块）。"""
        ts = now_ts()
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            reports = [
                (
                    "报告7",
                    "7",
                    "Q11 隔离案原校验报告（报告 7）",
                    "Q11 重试超限后归档的原报告；Q11 的复查依据只采信本报告名下原件。",
                ),
                (
                    "报告12",
                    "12",
                    "另一校验报告（报告 12，含同号证据 R7）",
                    "其他案件的报告；其 R7 与报告 7 的 R7 仅编号相同，不是同一份材料。",
                ),
            ]
            for key, no, title, note in reports:
                conn.execute(
                    "INSERT INTO source_reports(report_key,report_no,title,origin_note,created_at) "
                    "VALUES(?,?,?,?,?) ON CONFLICT(report_key) DO UPDATE SET title=excluded.title",
                    (key, no, title, note, ts),
                )

            r4_content = (
                "【报告 7 · 原件】\n"
                "证据编号：R4\n"
                "所属报告：报告 7（report_no=7）\n"
                "关联办件：Q11\n"
                "材料类型：复查依据原件 / 差异复核记录\n"
                "正文：第 4 条校验差异经原始凭证逐行复核，差异可归因于源系统字段截断，"
                "复核结论与报告 7 记载一致，可作为 Q11 释放的核证依据。\n"
                "核证要求：核对原件且 sha256 与归档件一致。\n"
            )
            r7_content = (
                "【报告 7 · 原件】\n"
                "证据编号：R7\n"
                "所属报告：报告 7（report_no=7）\n"
                "关联办件：Q11\n"
                "材料类型：迟到补传的复查依据原件 / 重试链路复核记录\n"
                "正文：第 7 条重试失败链路记录显示，超限由退避窗口内重复领取造成；"
                "补传原件与报告 7 归档件同版，逐行核对一致后可作为 Q11 释放依据。\n"
                "补传说明：乙接班班次收到；即使其他报告存在同号 R7，也只使用报告 7 本原件。\n"
            )
            r7_other_content = (
                "【报告 12 · 原件】\n"
                "证据编号：R7（与报告 7 的 R7 同号，但隶属报告 12）\n"
                "所属报告：报告 12（report_no=12）\n"
                "关联办件：其他案件\n"
                "正文：本件编号虽为 R7，却属于报告 12，与报告 7 的 R7 不是同一份材料；"
                "不得用于 Q11 的复查与释放。\n"
            )
            evidence_specs = [
                ("EV-REP7-R4", "报告7", "R4", "R4 · 第 4 条差异复核依据（报告7 原件）", r4_content),
                ("EV-REP7-R7", "报告7", "R7", "R7 · 重试链路复核依据（报告7 迟到补传原件）", r7_content),
                ("EV-REP12-R7", "报告12", "R7", "R7 · 报告12 同号证据（干扰项，非 Q11 依据）", r7_other_content),
            ]
            evidence_ids: dict[str, int] = {}
            for uid, report_key, code, title, content in evidence_specs:
                digest = hashlib.sha256(content.encode("utf-8")).hexdigest()
                storage = self.evidence_dir / f"{uid}.txt"
                storage.write_text(content, encoding="utf-8")
                conn.execute(
                    "INSERT INTO evidence(evidence_uid,report_key,code,title,kind,storage_ref,"
                    "content,sha256,created_at) VALUES(?,?,?,?,?,?,?,?,?) "
                    "ON CONFLICT(evidence_uid) DO UPDATE SET content=excluded.content,"
                    "sha256=excluded.sha256,storage_ref=excluded.storage_ref",
                    (uid, report_key, code, title, "原件", str(storage), content, digest, ts),
                )
                row = self._one(conn, "SELECT id FROM evidence WHERE evidence_uid=?", (uid,))
                evidence_ids[uid] = int(row["id"])

            supervisor_rules_q11 = [
                {
                    "rule_id": "SUP-R4-SOLO",
                    "title": "R4 可单独作出有效核证",
                    "granted_by": "主管",
                    "granted_at": iso(ts),
                    "detail": "甲打开 Q11 时只有报告 7 的 R4 原件，主管允许这份材料单独作出有效核证；"
                    "甲据此完成的 R4 核证为已办成的独立核证，不因复查答复中断而失效。",
                },
                {
                    "rule_id": "SUP-WHOLE-CASE",
                    "title": "同一审核员核齐两份可整案签收",
                    "granted_by": "主管",
                    "granted_at": iso(ts),
                    "detail": "主管认可由同一审核员核齐报告 7 的 R4、R7 两份后作整案签收。",
                },
            ]
            q11_reason = (
                "Q11 校验任务重试 3/3 超限自动隔离；原报告「报告 7」名下 R4、R7 两份复查依据"
                "尚未全部完成人工原件核证，证据链不完整。"
            )
            q11_condition = (
                "1) 按原报告「报告 7」列出全部可核复查依据 R4、R7，逐份核对原件且 sha256 一致；"
                "2) 独立核证模式下各依据可由不同审核员分别核证（主管批准 R4 可单独构成有效核证），"
                "实际释放以本次视图选定的核证依据为准，回执分别列明甲、乙采用的依据；"
                "3) 处置结果同步重试待办后，重试端方可领用执行租约。"
            )
            wc_condition = (
                "整案签收模式：须由同一名审核员亲自取得并核对报告 7 的 R4、R7 两份原件后整案签收；"
                "接班审核员仅有他人核证记录而无法打开 R4 原件时，R4 标记「待再核」，不得放行。"
            )
            cases = [
                (
                    "Q11", "Q11", "Q11 隔离办件（独立核证主线）", q11_reason, q11_condition,
                    "报告7", "7", "independent", json.dumps(supervisor_rules_q11, ensure_ascii=False),
                    json.dumps(["R4", "R7"], ensure_ascii=False),
                ),
                (
                    "Q11-WC", "Q11-WC", "Q11 隔离办件（整案签收分支演练）",
                    q11_reason + "（本办件按整案签收策略办理）", wc_condition,
                    "报告7", "7", "whole_case", json.dumps(supervisor_rules_q11, ensure_ascii=False),
                    json.dumps(["R4", "R7"], ensure_ascii=False),
                ),
            ]
            for ref, task_ref, title, reason, condition, rkey, rno, mode, rules, codes in cases:
                conn.execute(
                    "INSERT INTO review_cases(case_ref,task_ref,title,reason,release_condition,"
                    "report_key,report_no,policy_mode,status,supervisor_rules,required_codes,"
                    "created_at,updated_at) VALUES(?,?,?,?,?,?,?,?, 'pending',?,?,?,?) "
                    "ON CONFLICT(case_ref) DO UPDATE SET reason=excluded.reason,"
                    "release_condition=excluded.release_condition,policy_mode=excluded.policy_mode,"
                    "updated_at=excluded.updated_at",
                    (ref, task_ref, title, reason, condition, rkey, rno, mode, rules, codes, ts, ts),
                )
                conn.execute(
                    "INSERT INTO retry_todos(todo_no,case_ref,task_ref,state,dispatch_reference,"
                    "created_at,updated_at) VALUES(?,?,?, 'waiting_release',?,?,?) "
                    "ON CONFLICT(case_ref) DO UPDATE SET task_ref=excluded.task_ref",
                    (f"TODO-{ref}", ref, task_ref, f"RETRY-{ref}", ts, ts),
                )

            # 甲班一开始持有报告 7 的 R4 原件；R7 尚未补传，任何班次都没有访问授权。
            conn.execute(
                "INSERT INTO access_grants(evidence_id,reviewer,shift,granted_by,reason,active,"
                "granted_at) VALUES(?,?,?,?,?,1,?) ON CONFLICT(evidence_id,reviewer) DO UPDATE "
                "SET active=1, revoked_at=NULL",
                (evidence_ids["EV-REP7-R4"], "甲", "甲班", "主管",
                 "甲打开 Q11 时唯一持有的报告 7 原件；主管批准其单独有效核证。", ts),
            )
            self._event(conn, "scenario_seed", "system",
                        {"cases": ["Q11", "Q11-WC"], "evidence": evidence_ids})
            return {"ok": True, "evidence_ids": evidence_ids, "cases": ["Q11", "Q11-WC"]}

    def seed_scenario(self) -> dict[str, Any]:
        """播种复查材料，并在工作台 quarantine 模块登记两条隔离办件（幂等）。"""
        material = self.seed_materials()
        from app.services.quarantine import QuarantineService

        qsvc = QuarantineService()
        q_ids: dict[str, int] = {}
        with self._connect() as conn:
            cases = self._rows(conn, "SELECT * FROM review_cases ORDER BY case_ref")
        for case in cases:
            existing = [
                q for q in store.rows("quarantine")
                if str(q.get("任务编号")) == case["task_ref"] and q.get("status") == "已确认"
            ]
            if existing:
                qid = int(existing[0]["id"])
            else:
                result = qsvc.isolate_task(
                    case["task_ref"], case["reason"], case["release_condition"]
                )
                qid = int(result["entry"]["id"]) if result.get("ok") else None
            with self._connect() as conn:
                conn.execute("UPDATE review_cases SET quarantine_id=? WHERE case_ref=?", (qid, case["case_ref"]))
            q_ids[case["case_ref"]] = qid
        material["quarantine_ids"] = q_ids
        return material

    def reset_scenario(self) -> dict[str, Any]:
        """清空复查台账与场景产生的工作台/投递记录（仅用于重新演练）。"""
        with self._connect() as conn:
            for table in (
                "retry_todos", "receipts", "certifications", "access_grants",
                "review_drafts", "review_events", "evidence", "source_reports", "review_cases",
            ):
                conn.execute(f"DELETE FROM {table}")
        # 工作台 quarantine / audit 中的场景记录
        with store.edit("quarantine"):
            rows = store.rows("quarantine")
            kept = [
                r for r in rows
                if not (str(r.get("任务编号", "")).startswith("Q11")
                        or str(r.get("登记编号", "")).startswith("QUAR-Q11"))
            ]
            rows[:] = kept
        with store.edit("audit"):
            rows = store.rows("audit")
            kept = [r for r in rows if not str(r.get("影响任务", "")).startswith("Q11")]
            rows[:] = kept
        # 投递队列中的场景重试任务
        try:
            from app.dispatch_feature import database as dispatch_database

            with dispatch_database() as conn:
                conn.execute("DELETE FROM deliveries WHERE reference LIKE 'RETRY-Q11%'")
        except Exception:
            pass
        return {"ok": True, "reset": True}

    # ------------------------------------------------------------- queries
    def _dispatch_state(self, reference: str | None) -> dict[str, Any] | None:
        if not reference:
            return None
        try:
            jobs = dispatch_jobs()
        except Exception:
            return None
        job = next((j for j in jobs if j.get("reference") == reference), None)
        return job

    def _cert_public(self, cert: dict[str, Any]) -> dict[str, Any]:
        return {
            "certification_id": cert["id"],
            "cert_no": cert["cert_no"],
            "case_ref": cert["case_ref"],
            "evidence_id": cert["evidence_id"],
            "report_key": cert["report_key"],
            "code": cert["code"],
            "verified_by": cert["reviewer"],
            "checksum_match": bool(cert["checksum_match"]),
            "note": cert.get("note") or "",
            "verified_at": cert["created_at"],
            "verified_at_iso": iso(cert["created_at"]),
        }

    def _basis_public(
        self, conn: sqlite3.Connection, ev: dict[str, Any], reviewer: str | None
    ) -> dict[str, Any]:
        certs = self._rows(
            conn,
            "SELECT * FROM certifications WHERE evidence_id=? ORDER BY created_at, id",
            (ev["id"],),
        )
        cert_pub = [self._cert_public(c) for c in certs]
        grants = self._rows(
            conn,
            "SELECT * FROM access_grants WHERE evidence_id=? AND active=1 ORDER BY granted_at",
            (ev["id"],),
        )
        my_grant = next((g for g in grants if g["reviewer"] == reviewer), None) if reviewer else None
        if reviewer:
            my_cert = next((c for c in certs if c["reviewer"] == reviewer), None)
            if my_cert is not None:
                current_status = "已核"
            elif certs:
                current_status = "待再核"
            else:
                current_status = "待核"
            original_accessible = my_grant is not None
        else:
            current_status = "已核" if certs else "待核"
            original_accessible = None
        return {
            "evidence_id": ev["id"],
            "evidence_uid": ev["evidence_uid"],
            "code": ev["code"],
            "title": ev["title"],
            "kind": ev["kind"],
            "report_key": ev["report_key"],
            "sha256": ev["sha256"],
            "certifications": cert_pub,
            "verified_by": sorted({c["reviewer"] for c in certs}),
            "certified": bool(certs),
            "current_reviewer_status": current_status,
            "original_accessible_for_reviewer": original_accessible,
            "access": [
                {
                    "reviewer": g["reviewer"],
                    "shift": g["shift"],
                    "granted_by": g["granted_by"],
                    "reason": g["reason"],
                    "granted_at": g["granted_at"],
                    "granted_at_iso": iso(g["granted_at"]),
                }
                for g in grants
            ],
        }

    def _todo_public(self, conn: sqlite3.Connection, case_ref: str) -> dict[str, Any] | None:
        todo = self._one(conn, "SELECT * FROM retry_todos WHERE case_ref=?", (case_ref,))
        if todo is None:
            return None
        dispatch = self._dispatch_state(todo["dispatch_reference"])
        state = todo["state"]
        if dispatch is not None:
            if dispatch.get("state") == "已完成":
                state = "done"
            elif dispatch.get("state") == "执行中":
                state = "claimed"
            elif state == "ready":
                state = "ready"
        elif todo["state"] == "ready":
            state = "ready"
        return {
            "todo_no": todo["todo_no"],
            "case_ref": todo["case_ref"],
            "state": state,
            "state_text": {
                "waiting_release": "释放前冻结：不得领用执行租约",
                "ready": "已同步重试待办：可领用",
                "claimed": "重试端已领用（租约执行中）",
                "done": "重试完成回执",
            }.get(state, state),
            "dispatch_reference": todo["dispatch_reference"],
            "dispatch_job_id": todo["dispatch_job_id"] or (dispatch or {}).get("id"),
            "dispatch_state": (dispatch or {}).get("state"),
            "dispatch_worker": (dispatch or {}).get("worker"),
            "released_at_iso": iso(todo["released_at"]) if todo["released_at"] else None,
            "disposition": json.loads(todo["disposition"] or "{}"),
            "claimable": state in ("ready",),
        }

    def get_case(self, case_ref: str, reviewer: str | None = None) -> dict[str, Any]:
        with self._connect() as conn:
            case = self._one(conn, "SELECT * FROM review_cases WHERE case_ref=?", (case_ref,))
            if case is None:
                raise ReviewError(404, "CASE_NOT_FOUND", f"隔离办件 {case_ref} 不存在")
            return self._case_public(conn, case, reviewer)

    def _case_public(
        self, conn: sqlite3.Connection, case: dict[str, Any], reviewer: str | None
    ) -> dict[str, Any]:
        evidence = self._rows(
            conn,
            "SELECT * FROM evidence WHERE report_key=? ORDER BY id",
            (case["report_key"],),
        )
        bases = [self._basis_public(conn, ev, reviewer) for ev in evidence]
        required = json.loads(case["required_codes"] or "[]")
        by_code = {b["code"]: b for b in bases}

        certifiers: dict[str, list[str]] = {}
        for code in required:
            b = by_code.get(code)
            certifiers[code] = b["verified_by"] if b else []
        ind_missing = [code for code in required if not certifiers.get(code)]

        wc_missing: list[str] | None = None
        wc_ready_for: str | None = None
        if reviewer:
            wc_missing = [
                code for code in required
                if reviewer not in certifiers.get(code, [])
            ]
            wc_ready_for = reviewer if not wc_missing else None
        signers = [
            r for r in sorted({rv for code in required for rv in certifiers.get(code, [])})
            if all(r in certifiers.get(code, []) for code in required)
        ]

        drafts = self._rows(
            conn, "SELECT * FROM review_drafts WHERE case_ref=? ORDER BY id", (case["case_ref"],)
        )
        events = self._rows(
            conn,
            "SELECT * FROM review_events WHERE case_ref=? ORDER BY id DESC LIMIT 12",
            (case["case_ref"],),
        )
        todo = self._todo_public(conn, case["case_ref"])
        report_row = self._one(
            conn, "SELECT title FROM source_reports WHERE report_key=?", (case["report_key"],)
        )
        return {
            "case_ref": case["case_ref"],
            "task_ref": case["task_ref"],
            "title": case["title"],
            "quarantine_id": case["quarantine_id"],
            "隔离原因": case["reason"],
            "释放条件": case["release_condition"],
            "source_report": {
                "report_key": case["report_key"],
                "report_no": case["report_no"],
                "title": report_row["title"] if report_row else case["report_key"],
            },
            "policy_mode": case["policy_mode"],
            "policy_text": "独立核证（各依据可由不同审核员分别核证并采纳）"
            if case["policy_mode"] == "independent"
            else "整案签收（同一审核员核齐全部依据）",
            "status": case["status"],
            "status_text": {"pending": "待审", "released": "已释放", "rejected": "已驳回"}.get(
                case["status"], case["status"]
            ),
            "supervisor_rules": json.loads(case["supervisor_rules"] or "[]"),
            "required_codes": required,
            "bases": bases,
            "progress": {
                "required_total": len(required),
                "required_certified": sum(1 for c in required if certifiers.get(c)),
                "pending_codes": ind_missing,
            },
            "readiness": {
                "independent": {
                    "ready": not ind_missing and case["status"] == "pending",
                    "missing_codes": ind_missing,
                    "certified_by": certifiers,
                },
                "whole_case": {
                    "reviewer": reviewer,
                    "ready_for_reviewer": wc_ready_for,
                    "missing_for_reviewer": wc_missing,
                    "eligible_same_reviewer_signers": signers,
                    "certified_by": certifiers,
                },
            },
            "retry_todo": todo,
            "drafts": [
                {
                    "draft_no": d["draft_no"],
                    "reviewer": d["reviewer"],
                    "selections": json.loads(d["selections"] or "[]"),
                    "note": d["note"],
                    "created_at_iso": iso(d["created_at"]),
                    "counts_as_certification": False,
                }
                for d in drafts
            ],
            "recent_events": [
                {"event_type": e["event_type"], "actor": e["actor"],
                 "detail": json.loads(e["detail"] or "{}"), "at_iso": iso(e["created_at"])}
                for e in reversed(events)
            ],
            "created_at_iso": iso(case["created_at"]),
            "released_at_iso": iso(case["released_at"]) if case["released_at"] else None,
            "released_by": case["released_by"],
            "release_receipt_no": case["release_receipt_no"],
        }

    def list_view(self, reviewer: str | None = None) -> dict[str, Any]:
        with self._connect() as conn:
            cases = self._rows(conn, "SELECT case_ref FROM review_cases ORDER BY case_ref")
            items = [self._case_public(conn, self._one(
                conn, "SELECT * FROM review_cases WHERE case_ref=?", (c["case_ref"],)), reviewer)
                for c in cases]
        return {
            "ok": True,
            "view": "隔离复查待审视图",
            "reviewer": reviewer,
            "generated_at": now_ts(),
            "generated_at_iso": iso(),
            "policy_modes": ["independent", "whole_case"],
            "case_count": len(items),
            "cases": items,
        }

    def list_retry_todos(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            refs = [r["case_ref"] for r in self._rows(
                conn, "SELECT case_ref FROM retry_todos ORDER BY id")]
            return [t for ref in refs if (t := self._todo_public(conn, ref))]

    def list_events(self, case_ref: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        with self._connect() as conn:
            if case_ref:
                rows = self._rows(
                    conn, "SELECT * FROM review_events WHERE case_ref=? ORDER BY id DESC LIMIT ?",
                    (case_ref, limit),
                )
            else:
                rows = self._rows(conn, "SELECT * FROM review_events ORDER BY id DESC LIMIT ?", (limit,))
            return [
                {"id": e["id"], "case_ref": e["case_ref"], "event_type": e["event_type"],
                 "actor": e["actor"], "detail": json.loads(e["detail"] or "{}"),
                 "at": e["created_at"], "at_iso": iso(e["created_at"])}
                for e in rows
            ]

    # ------------------------------------------------------------- access
    def grant_access(
        self, evidence_id: int, reviewer: str, granted_by: str = "主管",
        reason: str = "原件调阅授权", shift: str | None = None,
    ) -> dict[str, Any]:
        with self._connect() as conn:
            ev = self._one(conn, "SELECT * FROM evidence WHERE id=?", (evidence_id,))
            if ev is None:
                raise ReviewError(404, "EVIDENCE_NOT_FOUND", f"复查依据 {evidence_id} 不存在")
            ts = now_ts()
            conn.execute(
                "INSERT INTO access_grants(evidence_id,reviewer,shift,granted_by,reason,active,"
                "granted_at) VALUES(?,?,?,?,?,1,?) ON CONFLICT(evidence_id,reviewer) DO UPDATE "
                "SET active=1, granted_by=excluded.granted_by, reason=excluded.reason, "
                "shift=excluded.shift, granted_at=excluded.granted_at, revoked_at=NULL",
                (evidence_id, reviewer, shift, granted_by, reason, ts),
            )
            self._event(conn, "access_grant", granted_by,
                        {"evidence_id": evidence_id, "code": ev["code"],
                         "report_key": ev["report_key"], "reviewer": reviewer, "reason": reason})
            grant = self._one(
                conn, "SELECT * FROM access_grants WHERE evidence_id=? AND reviewer=?",
                (evidence_id, reviewer),
            )
            return {"ok": True, "grant": dict(grant), "granted_at_iso": iso(ts)}

    def get_original(self, evidence_id: int, reviewer: str) -> dict[str, Any]:
        if not reviewer or not reviewer.strip():
            raise ReviewError(400, "REVIEWER_REQUIRED", "查看原件必须指定当前审核员（班次视角）")
        with self._connect() as conn:
            ev = self._one(conn, "SELECT * FROM evidence WHERE id=?", (evidence_id,))
            if ev is None:
                raise ReviewError(404, "EVIDENCE_NOT_FOUND", f"复查依据 {evidence_id} 不存在")
            grant = self._one(
                conn, "SELECT * FROM access_grants WHERE evidence_id=? AND reviewer=? AND active=1",
                (evidence_id, reviewer),
            )
            if grant is None:
                self._event(conn, "original_access_denied", reviewer,
                            {"evidence_id": evidence_id, "code": ev["code"],
                             "report_key": ev["report_key"]})
                raise ReviewError(
                    403, "ORIGINAL_ACCESS_DENIED",
                    f"审核员 {reviewer} 当前班次无权打开 {ev['report_key']} 的 {ev['code']} 原件；"
                    "可查看该依据的核证记录，但不能代替原件核对。",
                    {"evidence_id": evidence_id, "code": ev["code"],
                     "report_key": ev["report_key"], "reviewer": reviewer},
                )
            content = ev["content"]
            storage = Path(ev["storage_ref"]) if ev.get("storage_ref") else None
            if storage and storage.exists():
                content = storage.read_text(encoding="utf-8")
            digest = hashlib.sha256(content.encode("utf-8")).hexdigest()
            return {
                "ok": True,
                "evidence_id": ev["id"],
                "evidence_uid": ev["evidence_uid"],
                "code": ev["code"],
                "report_key": ev["report_key"],
                "title": ev["title"],
                "reviewer": reviewer,
                "content": content,
                "sha256": digest,
                "granted_by": grant["granted_by"],
                "grant_reason": grant["reason"],
                "opened_at_iso": iso(),
            }

    # ------------------------------------------------------------- verify
    def verify_evidence(
        self, case_ref: str, evidence_id: int, reviewer: str,
        presented_sha256: str | None = None, note: str | None = None,
    ) -> dict[str, Any]:
        with self._connect() as conn:
            case = self._one(conn, "SELECT * FROM review_cases WHERE case_ref=?", (case_ref,))
            if case is None:
                raise ReviewError(404, "CASE_NOT_FOUND", f"隔离办件 {case_ref} 不存在")
            if case["status"] == "released":
                raise ReviewError(409, "CASE_ALREADY_RELEASED", f"{case_ref} 已释放，不能再核证")
            ev = self._one(conn, "SELECT * FROM evidence WHERE id=?", (evidence_id,))
            if ev is None:
                raise ReviewError(404, "EVIDENCE_NOT_FOUND", f"复查依据 {evidence_id} 不存在")
            # 报告归属校验先于访问：同号证据跨报告一律不得用于本案。
            if ev["report_key"] != case["report_key"]:
                raise ReviewError(
                    409, "EVIDENCE_REPORT_MISMATCH",
                    f"依据 {ev['code']} 属于「{ev['report_key']}」，不属于 {case_ref} 原报告"
                    f"「{case['report_key']}」；同号证据不得跨报告使用，只使用原报告原件。",
                    {"case_report": case["report_key"], "evidence_report": ev["report_key"],
                     "code": ev["code"], "evidence_id": evidence_id},
                )
            grant = self._one(
                conn, "SELECT * FROM access_grants WHERE evidence_id=? AND reviewer=? AND active=1",
                (evidence_id, reviewer),
            )
            if grant is None:
                raise ReviewError(
                    403, "ORIGINAL_ACCESS_DENIED",
                    f"{reviewer} 当前打不开 {case['report_key']} 的 {ev['code']} 原件，"
                    "无法完成核对核证（可查看已有核证记录）。",
                    {"evidence_id": evidence_id, "code": ev["code"], "reviewer": reviewer},
                )
            content = Path(ev["storage_ref"]).read_text(encoding="utf-8") if ev.get("storage_ref") and Path(ev["storage_ref"]).exists() else ev["content"]
            actual = hashlib.sha256(content.encode("utf-8")).hexdigest()
            if presented_sha256 and presented_sha256.lower() != actual:
                raise ReviewError(
                    409, "CHECKSUM_MISMATCH",
                    f"{ev['code']} 原件指纹不一致，核对未通过",
                    {"expected": actual, "presented": presented_sha256},
                )
            existing = self._one(
                conn,
                "SELECT * FROM certifications WHERE evidence_id=? AND reviewer=?",
                (evidence_id, reviewer),
            )
            if existing is not None:
                self._event(conn, "verify_replay", reviewer,
                            {"case_ref": case_ref, "evidence_id": evidence_id,
                             "cert_no": existing["cert_no"]}, case_ref=case_ref)
                cert = self._cert_public(existing)
                return {"ok": True, "replayed": True, "certification": cert,
                        "case": self._case_public(conn, case, reviewer)}
            ts = now_ts()
            cert_no = f"CERT-{case_ref}-{ev['code']}-{reviewer}-{uuid.uuid4().hex[:8]}"
            conn.execute(
                "INSERT INTO certifications(cert_no,case_ref,evidence_id,report_key,code,"
                "reviewer,checksum_expected,checksum_actual,checksum_match,note,created_at) "
                "VALUES(?,?,?,?,?,?,?,?,1,?,?)",
                (cert_no, case_ref, evidence_id, ev["report_key"], ev["code"], reviewer,
                 ev["sha256"], actual, note or f"核对{ev['report_key']} {ev['code']} 原件一致", ts),
            )
            self._event(conn, "verify", reviewer,
                        {"case_ref": case_ref, "evidence_id": evidence_id, "code": ev["code"],
                         "report_key": ev["report_key"], "cert_no": cert_no, "sha256": actual},
                        case_ref=case_ref)
            cert_row = self._one(conn, "SELECT * FROM certifications WHERE cert_no=?", (cert_no,))
            # 跨模块审计留痕
            self._write_audit(conn=None, action="复查依据核证", actor=reviewer, task=case_ref,
                              detail=f"{ev['report_key']} {ev['code']} 核对一致；核证回执 {cert_no}")
            return {"ok": True, "replayed": False, "certification": self._cert_public(cert_row),
                    "case": self._case_public(conn, case, reviewer)}

    # ------------------------------------------------------------- drafts
    def save_draft(
        self, case_ref: str, reviewer: str, selections: list[dict[str, Any]], note: str | None
    ) -> dict[str, Any]:
        with self._connect() as conn:
            case = self._one(conn, "SELECT * FROM review_cases WHERE case_ref=?", (case_ref,))
            if case is None:
                raise ReviewError(404, "CASE_NOT_FOUND", f"隔离办件 {case_ref} 不存在")
            normalized = self._normalize_selections(conn, case, selections, allow_uncertified=True)
            draft_no = f"DRAFT-{case_ref}-{reviewer}-{uuid.uuid4().hex[:8]}"
            ts = now_ts()
            conn.execute(
                "INSERT INTO review_drafts(draft_no,case_ref,reviewer,selections,note,created_at) "
                "VALUES(?,?,?,?,?,?)",
                (draft_no, case_ref, reviewer,
                 json.dumps(normalized, ensure_ascii=False), note or "未提交草稿", ts),
            )
            self._event(conn, "draft_saved", reviewer,
                        {"case_ref": case_ref, "draft_no": draft_no,
                         "codes": [s["code"] for s in normalized],
                         "warning": "草稿不构成核证，不能替其他审核员签收"},
                        case_ref=case_ref)
            return {"ok": True, "draft_no": draft_no,
                    "draft": {"draft_no": draft_no, "case_ref": case_ref, "reviewer": reviewer,
                              "selections": normalized, "note": note,
                              "created_at_iso": iso(ts), "counts_as_certification": False}}

    # ------------------------------------------------------------- receipts
    def _store_receipt(
        self, conn: sqlite3.Connection, receipt_no: str, kind: str, case_ref: str,
        reviewer: str | None, idempotency_key: str | None, request: dict[str, Any],
        result: dict[str, Any],
    ) -> dict[str, Any]:
        ts = now_ts()
        conn.execute(
            "INSERT INTO receipts(receipt_no,kind,case_ref,reviewer,idempotency_key,request_json,"
            "result_json,status,created_at) VALUES(?,?,?,?,?,?,?, 'committed',?)",
            (receipt_no, kind, case_ref, reviewer, idempotency_key or receipt_no,
             json.dumps(request, ensure_ascii=False),
             json.dumps(result, ensure_ascii=False), ts),
        )
        return result

    def get_receipt(self, receipt_no: str) -> dict[str, Any]:
        with self._connect() as conn:
            row = self._one(conn, "SELECT * FROM receipts WHERE receipt_no=?", (receipt_no,))
            if row is None:
                raise ReviewError(404, "RECEIPT_NOT_FOUND", f"回执 {receipt_no} 不存在")
            return json.loads(row["result_json"])

    def _find_idempotent(self, conn: sqlite3.Connection, key: str | None,
                         receipt_no: str | None) -> dict[str, Any] | None:
        if key:
            row = self._one(conn, "SELECT * FROM receipts WHERE idempotency_key=?", (key,))
            if row:
                return json.loads(row["result_json"])
        if receipt_no:
            row = self._one(conn, "SELECT * FROM receipts WHERE receipt_no=?", (receipt_no,))
            if row:
                return json.loads(row["result_json"])
        return None

    # ------------------------------------------------------------- submit
    def submit_confirmation(
        self, case_ref: str, reviewer: str, selections: list[dict[str, Any]],
        receipt_no: str | None = None, idempotency_key: str | None = None,
        note: str | None = None,
    ) -> dict[str, Any]:
        """视图「确认」：登记审核员对所选、已亲自核对依据的复查确认，出具回执。

        该动作不释放办件；答复中断后可用回执编号恢复同一份回执。
        """
        if not reviewer or not reviewer.strip():
            raise ReviewError(400, "REVIEWER_REQUIRED", "提交复查必须指定审核员")
        with self._connect() as conn:
            replay = self._find_idempotent(conn, idempotency_key, receipt_no)
            if replay is not None:
                replay["replayed"] = True
                return replay
            case = self._one(conn, "SELECT * FROM review_cases WHERE case_ref=?", (case_ref,))
            if case is None:
                raise ReviewError(404, "CASE_NOT_FOUND", f"隔离办件 {case_ref} 不存在")
            if case["status"] != "pending":
                raise ReviewError(409, "CASE_NOT_PENDING", f"{case_ref} 已{case['status']}，不能重复提交")
            normalized = self._normalize_selections(conn, case, selections, require_reviewer=reviewer)
            ts = now_ts()
            rno = receipt_no or f"RCV-{case_ref}-{reviewer}-{uuid.uuid4().hex[:10]}"
            if self._one(conn, "SELECT 1 FROM receipts WHERE receipt_no=?", (rno,)):
                raise ReviewError(409, "RECEIPT_EXISTS", f"回执编号 {rno} 已存在，请改用恢复查询")
            required = json.loads(case["required_codes"])
            certified_codes = {
                c["code"] for c in self._rows(
                    conn,
                    "SELECT DISTINCT code FROM certifications WHERE evidence_id IN "
                    "(SELECT id FROM evidence WHERE report_key=?)",
                    (case["report_key"],),
                )
            }
            pending = [c for c in required if c not in certified_codes]
            result = {
                "receipt_no": rno,
                "kind": "review_confirmation",
                "case_ref": case_ref,
                "reviewer": reviewer,
                "created_at": ts,
                "created_at_iso": iso(ts),
                "note": note or "",
                "selections": normalized,
                "confirmed_codes": [s["code"] for s in normalized],
                "case_status": "pending_review",
                "pending_codes": pending,
                "message": (
                    f"{reviewer} 的复查确认已登记（回执 {rno}）："
                    + "、".join(f"{s['report_key']} {s['code']}（{s['verified_by']}核证）"
                                for s in normalized)
                    + (f"；仍待核：{'、'.join(pending)}。" if pending else "；全部依据已核，可办理释放。")
                ),
                "recovery": "复查答复中断时，凭本回执编号调用 GET /api/quarantine-review/receipts/{receipt_no} 恢复。",
            }
            self._store_receipt(
                conn, rno, "review_confirmation", case_ref, reviewer,
                idempotency_key or rno,
                {"case_ref": case_ref, "reviewer": reviewer, "selections": selections, "note": note},
                result,
            )
            self._event(conn, "submit_confirmation", reviewer,
                        {"case_ref": case_ref, "receipt_no": rno,
                         "codes": [s["code"] for s in normalized], "pending_codes": pending},
                        case_ref=case_ref)
            self._write_audit(conn=None, action="隔离复查确认", actor=reviewer, task=case_ref,
                              detail=f"视图确认回执 {rno}；采用依据："
                                     + "、".join(f"{s['report_key']}/{s['code']}" for s in normalized))
            return dict(result)

    # ------------------------------------------------------------- release
    def _normalize_selections(
        self, conn: sqlite3.Connection, case: dict[str, Any],
        selections: list[dict[str, Any]], *, allow_uncertified: bool = False,
        require_reviewer: str | None = None,
    ) -> list[dict[str, Any]]:
        if not selections:
            raise ReviewError(400, "SELECTION_EMPTY", "请至少选择一份本次采用的复查依据")
        out: list[dict[str, Any]] = []
        seen: set[int] = set()
        for raw in selections:
            ev_id = raw.get("evidence_id")
            if ev_id is None:
                raise ReviewError(400, "EVIDENCE_ID_REQUIRED", "每条选择必须包含 evidence_id")
            ev = self._one(conn, "SELECT * FROM evidence WHERE id=?", (int(ev_id),))
            if ev is None:
                raise ReviewError(404, "EVIDENCE_NOT_FOUND", f"复查依据 {ev_id} 不存在")
            if ev["report_key"] != case["report_key"]:
                raise ReviewError(
                    409, "EVIDENCE_REPORT_MISMATCH",
                    f"不得选用「{ev['report_key']}」的 {ev['code']} 作为 {case['case_ref']} 依据；"
                    f"本案原报告为「{case['report_key']}」，同号证据只使用原报告原件。",
                    {"case_report": case["report_key"], "evidence_report": ev["report_key"],
                     "code": ev["code"]},
                )
            if ev["id"] in seen:
                continue
            seen.add(ev["id"])
            cert = None
            cert_id = raw.get("certification_id")
            if cert_id is not None:
                cert = self._one(conn, "SELECT * FROM certifications WHERE id=?", (int(cert_id),))
                if cert is None or cert["evidence_id"] != ev["id"]:
                    raise ReviewError(409, "CERTIFICATION_NOT_FOUND",
                                      f"核证记录 {cert_id} 不属于依据 {ev['code']}")
            elif not allow_uncertified:
                sql = "SELECT * FROM certifications WHERE evidence_id=?"
                params: tuple[Any, ...] = (ev["id"],)
                if require_reviewer:
                    sql += " AND reviewer=?"
                    params = (ev["id"], require_reviewer)
                sql += " ORDER BY created_at DESC LIMIT 1"
                cert = self._one(conn, sql, params)
            if cert is None and not allow_uncertified:
                raise ReviewError(409, "BASIS_NOT_VERIFIED",
                                  f"{case['report_key']} {ev['code']} 尚无有效核证记录，不能作为释放依据")
            item: dict[str, Any] = {
                "evidence_id": ev["id"],
                "evidence_uid": ev["evidence_uid"],
                "code": ev["code"],
                "report_key": ev["report_key"],
                "title": ev["title"],
                "sha256": ev["sha256"],
            }
            if cert is not None:
                item.update({
                    "certification_id": cert["id"],
                    "cert_no": cert["cert_no"],
                    "verified_by": cert["reviewer"],
                    "verified_at": cert["created_at"],
                    "verified_at_iso": iso(cert["created_at"]),
                    "checksum_match": bool(cert["checksum_match"]),
                })
            out.append(item)
        return out

    def release_case(
        self, case_ref: str, reviewer: str, selections: list[dict[str, Any]],
        receipt_no: str | None = None, idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        """实际释放：按本次选定依据与策略校验，通过后释放并同步重试待办/投递租约。"""
        if not reviewer or not reviewer.strip():
            raise ReviewError(400, "REVIEWER_REQUIRED", "释放必须指定办理审核员")
        with self._connect() as conn:
            replay = self._find_idempotent(conn, idempotency_key, receipt_no)
            if replay is not None and replay.get("kind") == "release":
                replay["replayed"] = True
                return replay
            case = self._one(conn, "SELECT * FROM review_cases WHERE case_ref=?", (case_ref,))
            if case is None:
                raise ReviewError(404, "CASE_NOT_FOUND", f"隔离办件 {case_ref} 不存在")
            if case["status"] == "released":
                old = self.get_receipt(case["release_receipt_no"]) if case["release_receipt_no"] else None
                if old:
                    old["replayed"] = True
                    return old
                raise ReviewError(409, "CASE_ALREADY_RELEASED", f"{case_ref} 已释放")

            adopted = self._normalize_selections(conn, case, selections)
            required = json.loads(case["required_codes"] or "[]")
            adopted_codes = {a["code"] for a in adopted}
            missing_selection = [c for c in required if c not in adopted_codes]
            if missing_selection:
                raise ReviewError(
                    409, "RELEASE_BASIS_INCOMPLETE",
                    f"本次释放选定的依据缺少原报告要求的：{'、'.join(missing_selection)}",
                    {"missing_codes": missing_selection, "required_codes": required},
                )
            for a in adopted:
                if not a.get("checksum_match"):
                    raise ReviewError(409, "CHECKSUM_NOT_MATCHED",
                                      f"{a['report_key']} {a['code']} 核证指纹不一致")

            mode = case["policy_mode"]
            if mode == "whole_case":
                mismatches = [
                    {
                        "code": a["code"],
                        "status": "待再核" if a["verified_by"] != reviewer else "已核",
                        "certified_by": [a["verified_by"]],
                        "required_reviewer": reviewer,
                        "reason": "整案签收要求同一审核员亲自核对该依据",
                    }
                    for a in adopted if a["verified_by"] != reviewer
                ]
                if mismatches:
                    self._event(conn, "release_blocked", reviewer,
                                {"case_ref": case_ref, "policy_mode": mode,
                                 "missing": mismatches}, case_ref=case_ref)
                    self._write_audit(conn=None, action="整案签收驳回", actor=reviewer,
                                      task=case_ref,
                                      detail="R4 等依据需 " + reviewer + " 本人再核；视图呈现待再核")
                    raise ReviewError(
                        409, "WHOLE_CASE_SIGNOFF_INCOMPLETE",
                        f"整案签收要求 {reviewer} 本人核齐全部依据；"
                        + "、".join(m["code"] for m in mismatches)
                        + f" 当前由其他审核员核证，视图标记为「待再核」；"
                        f"待 {reviewer} 取得原件并核对两份后再放行。",
                        {"policy_mode": mode, "missing": mismatches},
                    )

            ts = now_ts()
            rno = receipt_no or f"RCV-REL-{case_ref}-{reviewer}-{uuid.uuid4().hex[:10]}"
            if self._one(conn, "SELECT 1 FROM receipts WHERE receipt_no=?", (rno,)):
                raise ReviewError(409, "RECEIPT_EXISTS", f"回执编号 {rno} 已存在")

            # 1) 复查台账：办件释放 + 回执 + 事件
            disposition = {
                "action": "release",
                "policy_mode": mode,
                "adopted_codes": [a["code"] for a in adopted],
                "adopted_by_reviewer": {a["code"]: a["verified_by"] for a in adopted},
                "synced_to": "retry_todo",
            }
            conn.execute(
                "UPDATE review_cases SET status='released', released_at=?, released_by=?, "
                "release_receipt_no=?, adopted_bases=?, disposition=?, updated_at=? WHERE case_ref=?",
                (ts, reviewer, rno, json.dumps(adopted, ensure_ascii=False),
                 json.dumps(disposition, ensure_ascii=False), ts, case_ref),
            )
            todo = self._one(conn, "SELECT * FROM retry_todos WHERE case_ref=?", (case_ref,))
            dispatch_ref = todo["dispatch_reference"] if todo else f"RETRY-{case_ref}"
            conn.execute(
                "UPDATE retry_todos SET state='ready', disposition=?, released_at=?, updated_at=? "
                "WHERE case_ref=?",
                (json.dumps(disposition, ensure_ascii=False), ts, ts, case_ref),
            )
            self._event(conn, "release", reviewer,
                        {"case_ref": case_ref, "receipt_no": rno, "policy_mode": mode,
                         "adopted": [{k: a[k] for k in ("code", "report_key", "verified_by", "cert_no")}
                                     for a in adopted]}, case_ref=case_ref)

            # 2) 工作台 quarantine 行置为已释放（跨库事务，失败不影响复查台账结论）
            q_sync = self.sync_quarantine_release(case, rno, reviewer, ts, adopted)

            # 3) 同步重试待办 → 投递/租约队列（释放后才入队，重试端此后才可领用）
            dispatch_info = self.enqueue_retry(case_ref, dispatch_ref, reviewer, adopted, rno)
            job_id = dispatch_info.get("id") if dispatch_info else None
            conn.execute(
                "UPDATE retry_todos SET dispatch_job_id=?, updated_at=? WHERE case_ref=?",
                (job_id, now_ts(), case_ref),
            )
            self._write_audit(conn=None, action="隔离释放", actor=reviewer, task=case_ref,
                              detail=f"释放回执 {rno}；策略 {mode}；采用依据 "
                                     + "、".join(f"{a['report_key']}/{a['code']}←{a['verified_by']}"
                                                 for a in adopted)
                                     + f"；重试待办 {dispatch_ref} 已同步")

            result = {
                "ok": True,
                "receipt_no": rno,
                "kind": "release",
                "case_ref": case_ref,
                "policy_mode": mode,
                "released_by": reviewer,
                "released_at": ts,
                "released_at_iso": iso(ts),
                "disposition": "已释放：处置结果同步重试待办，重试端可领用执行租约",
                "adopted_bases": adopted,
                "supervisor_authorizations": json.loads(case["supervisor_rules"] or "[]"),
                "quarantine_entry": q_sync,
                "retry_todo": {
                    "todo_no": todo["todo_no"] if todo else f"TODO-{case_ref}",
                    "state": "ready",
                    "dispatch_reference": dispatch_ref,
                    "dispatch_job_id": job_id,
                    "dispatch": dispatch_info,
                },
                "recovery": "凭本回执编号可在 GET /api/quarantine-review/receipts/{receipt_no} 恢复释放回执。",
            }
            self._store_receipt(
                conn, rno, "release", case_ref, reviewer, idempotency_key or rno,
                {"case_ref": case_ref, "reviewer": reviewer, "selections": selections}, result,
            )
            return result

    # ------------------------------------------------- cross-module sync hooks
    def sync_quarantine_release(
        self, case: dict[str, Any], receipt_no: str, reviewer: str, ts: float,
        adopted: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """把释放结论回写工作台 quarantine 模块（可在测试中替换）。"""
        task_ref = case["task_ref"]
        with store.edit("quarantine"):
            rows = store.rows("quarantine")
            entry = next(
                (r for r in rows
                 if (case.get("quarantine_id") and int(r.get("id", -1)) == int(case["quarantine_id"]))
                 or str(r.get("任务编号")) == str(task_ref)),
                None,
            )
            if entry is None:
                return {"synced": False, "reason": "quarantine 记录未找到"}
            entry["status"] = "已释放"
            entry["pending"] = False
            entry["abnormal"] = False
            entry["释放时间"] = iso(ts)
            entry["释放审核员"] = reviewer
            entry["释放回执"] = receipt_no
            entry["采用复查依据"] = json.dumps(
                [{"报告": a["report_key"], "依据": a["code"], "核证人": a["verified_by"],
                  "核证时间": a["verified_at_iso"], "核证回执": a["cert_no"]}
                 for a in adopted], ensure_ascii=False
            )
            entry["处置结果"] = "复查通过已释放，同步重试待办"
            entry["附注"] = (str(entry.get("附注", "")) + f"；隔离复查释放 {receipt_no}").strip("；")
            return {"synced": True, "id": entry["id"], "status": "已释放"}

    def enqueue_retry(
        self, case_ref: str, reference: str, reviewer: str,
        adopted: list[dict[str, Any]], receipt_no: str,
    ) -> dict[str, Any]:
        """释放后把重试待办投入投递队列；引用固定保证幂等。"""
        message = (
            f"隔离办件 {case_ref} 经复查释放（释放回执 {receipt_no}，办理人 {reviewer}）。"
            "本次采用复查依据："
            + "；".join(f"{a['report_key']} {a['code']} 由 {a['verified_by']} 核证" for a in adopted)
            + "。处置结果已同步重试待办，请重试端领用并执行。"
        )
        return enqueue(Delivery(reference=reference, message=message))

    def _write_audit(self, conn: sqlite3.Connection | None, action: str, actor: str,
                      task: str, detail: str) -> None:
        """向工作台 audit 模块追加一条审计记录；失败不阻断主流程。"""
        try:
            with store.edit("audit"):
                rows = store.rows("audit")
                entry = {
                    "id": max((int(r.get("id", 0)) for r in rows), default=0) + 1,
                    "操作时间": iso(),
                    "操作类型": action,
                    "操作人员": actor,
                    "影响任务": task,
                    "登记编号": f"AUDI-REV-{uuid.uuid4().hex[:8]}",
                    "负责人": actor,
                    "生效版本": "1.0",
                    "附注": detail[:500],
                    "status": "已确认",
                    "pending": False,
                    "abnormal": False,
                }
                rows.append(entry)
        except Exception:
            # 审计是旁路留痕，不应让已提交的复查结论回滚
            pass


review_service = QuarantineReviewService()
