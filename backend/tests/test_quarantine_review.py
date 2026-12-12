"""隔离复查待审领域的契约测试：核证台账、回执恢复、两种签收策略与跨报告同号防护。"""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.services.quarantine_review import QuarantineReviewService, ReviewError


class QuarantineReviewTests(unittest.TestCase):
    def setUp(self):
        self.temp = self.enterContext(tempfile.TemporaryDirectory())
        root = Path(self.temp)
        # 投递/租约库也隔离到临时目录，避免读到演练 runtime 中的 RETRY-Q11 任务
        self.enterContext(patch.dict(
            os.environ, {"DISPATCH_DB": str(root / "dispatch-test.sqlite3")}))
        self.svc = QuarantineReviewService(
            db_path=root / "review.sqlite3", evidence_dir=root / "evidence"
        )
        # 隔离跨库副作用：释放测试只验证复查台账与同步入参；审计旁路也不写默认 runtime
        self.svc._write_audit = lambda *a, **k: None
        self.seed = self.svc.seed_materials()
        self.ids = self.seed["evidence_ids"]
        # 隔离跨库副作用：释放测试只验证复查台账与同步入参
        self.svc.sync_quarantine_release = lambda *a, **k: {"synced": True, "id": 9001, "status": "已释放"}
        self.enqueued = []

        def fake_enqueue(case_ref, reference, reviewer, adopted, receipt_no):
            self.enqueued.append({"reference": reference, "reviewer": reviewer})
            return {"id": 7000 + len(self.enqueued), "reference": reference, "state": "待领取"}

        self.svc.enqueue_retry = fake_enqueue

    def sha(self, evidence_id):
        original = self.svc.get_original  # noqa: F841（确保方法存在）
        with self.svc._connect() as conn:
            ev = self.svc._one(conn, "SELECT * FROM evidence WHERE id=?", (evidence_id,))
        return ev["sha256"]

    def grant(self, uid, reviewer, **kw):
        return self.svc.grant_access(self.ids[uid], reviewer, **kw)

    def verify(self, case, uid, reviewer):
        eid = self.ids[uid]
        return self.svc.verify_evidence(
            case, eid, reviewer, presented_sha256=self.sha(eid)
        )

    def test_view_lists_report_bases_and_cross_shift_status(self):
        view = self.svc.list_view(reviewer="甲")
        q11 = next(c for c in view["cases"] if c["case_ref"] == "Q11")
        self.assertEqual(q11["source_report"]["report_key"], "报告7")
        self.assertEqual([b["code"] for b in q11["bases"] if b["report_key"] == "报告7"], ["R4", "R7"])
        r4 = next(b for b in q11["bases"] if b["evidence_uid"] == "EV-REP7-R4")
        r7 = next(b for b in q11["bases"] if b["evidence_uid"] == "EV-REP7-R7")
        self.assertTrue(r4["original_accessible_for_reviewer"])
        self.assertFalse(r7["original_accessible_for_reviewer"])
        self.assertEqual(r4["current_reviewer_status"], "待核")

        self.verify("Q11", "EV-REP7-R4", "甲")
        # 乙接班：能看到甲的核证记录，但本班打不开 R4 原件
        yi_view = self.svc.get_case("Q11", reviewer="乙")
        r4y = next(b for b in yi_view["bases"] if b["evidence_uid"] == "EV-REP7-R4")
        self.assertEqual(r4y["verified_by"], ["甲"])
        self.assertEqual(r4y["current_reviewer_status"], "待再核")
        self.assertFalse(r4y["original_accessible_for_reviewer"])
        with self.assertRaises(ReviewError) as cm:
            self.svc.get_original(self.ids["EV-REP7-R4"], "乙")
        self.assertEqual(cm.exception.status_code, 403)
        self.assertEqual(cm.exception.code, "ORIGINAL_ACCESS_DENIED")

    def test_lost_confirmation_receipt_recovers_and_is_idempotent(self):
        self.verify("Q11", "EV-REP7-R4", "甲")
        rno = "RCV-JIA-Q11-TEST-0001"
        result = self.svc.submit_confirmation(
            "Q11", "甲", [{"evidence_id": self.ids["EV-REP7-R4"]}],
            receipt_no=rno, idempotency_key=rno, note="甲核对 R4 后点确认，答复中断",
        )
        self.assertEqual(result["receipt_no"], rno)
        self.assertEqual(result["pending_codes"], ["R7"])
        # 凭原回执恢复
        recovered = self.svc.get_receipt(rno)
        self.assertEqual(recovered["selections"][0]["verified_by"], "甲")
        # 同一回执/幂等键重复提交：返回原回执，不产生新核证或重复回执
        again = self.svc.submit_confirmation(
            "Q11", "甲", [{"evidence_id": self.ids["EV-REP7-R4"]}],
            receipt_no=rno, idempotency_key=rno,
        )
        self.assertTrue(again["replayed"])
        with self.svc._connect() as conn:
            cert_count = conn.execute(
                "SELECT COUNT(*) n FROM certifications WHERE evidence_id=? AND reviewer='甲'",
                (self.ids["EV-REP7-R4"],),
            ).fetchone()["n"]
            receipt_count = conn.execute("SELECT COUNT(*) n FROM receipts").fetchone()["n"]
        self.assertEqual(cert_count, 1)
        self.assertEqual(receipt_count, 1)
        # R4-only 阶段办件仍待审，没有释放
        self.assertEqual(self.svc.get_case("Q11")["status"], "pending")

    def test_r7_is_not_jia_and_same_code_other_report_rejected(self):
        # 甲班没有 R7 授权：不能核对 R7
        with self.assertRaises(ReviewError) as cm:
            self.verify("Q11", "EV-REP7-R7", "甲")
        self.assertEqual(cm.exception.code, "ORIGINAL_ACCESS_DENIED")
        # 报告12 的同号 R7 即使存在，也不能用于 Q11（报告归属先于访问）
        with self.assertRaises(ReviewError) as cm2:
            self.svc.verify_evidence(
                "Q11", self.ids["EV-REP12-R7"], "乙",
                presented_sha256=self.sha(self.ids["EV-REP12-R7"]),
            )
        self.assertEqual(cm2.exception.code, "EVIDENCE_REPORT_MISMATCH")
        # 释放选择跨报告证据同样被拒
        self.grant("EV-REP7-R7", "乙")
        r7cert = self.verify("Q11", "EV-REP7-R7", "乙")["certification"]
        self.verify("Q11", "EV-REP7-R4", "甲")
        jia_r4 = next(c for c in self.svc.get_case("Q11")["bases"]
                      if c["evidence_uid"] == "EV-REP7-R4")["certifications"][0]
        with self.assertRaises(ReviewError) as cm3:
            self.svc.release_case("Q11", "乙", [
                {"evidence_id": self.ids["EV-REP12-R7"],
                 "certification_id": r7cert["certification_id"]},
                {"evidence_id": self.ids["EV-REP7-R4"],
                 "certification_id": jia_r4["certification_id"]},
            ])
        self.assertEqual(cm3.exception.code, "EVIDENCE_REPORT_MISMATCH")

    def test_independent_release_receipt_shows_jia_and_yi_bases(self):
        self.verify("Q11", "EV-REP7-R4", "甲")
        self.grant("EV-REP7-R7", "乙", reason="迟到 R7 补传")
        yi_r7 = self.verify("Q11", "EV-REP7-R7", "乙")["certification"]
        jia_r4 = next(c for c in self.svc.get_case("Q11")["bases"]
                      if c["evidence_uid"] == "EV-REP7-R4")["certifications"][0]
        receipt = self.svc.release_case("Q11", "乙", [
            {"evidence_id": self.ids["EV-REP7-R4"],
             "certification_id": jia_r4["certification_id"]},
            {"evidence_id": self.ids["EV-REP7-R7"],
             "certification_id": yi_r7["certification_id"]},
        ])
        adopted = {a["code"]: a["verified_by"] for a in receipt["adopted_bases"]}
        self.assertEqual(adopted, {"R4": "甲", "R7": "乙"})
        self.assertEqual(receipt["policy_mode"], "independent")
        self.assertEqual(receipt["released_by"], "乙")
        self.assertEqual(self.svc.get_case("Q11")["status"], "released")
        self.assertEqual(self.enqueued[0]["reference"], "RETRY-Q11")
        todo = next(t for t in self.svc.list_retry_todos() if t["case_ref"] == "Q11")
        self.assertEqual(todo["state"], "ready")
        # 已释放办件重复释放：凭原回执幂等返回，不重复入队
        again = self.svc.release_case("Q11", "乙", [
            {"evidence_id": self.ids["EV-REP7-R4"],
             "certification_id": jia_r4["certification_id"]},
            {"evidence_id": self.ids["EV-REP7-R7"],
             "certification_id": yi_r7["certification_id"]},
        ], receipt_no=receipt["receipt_no"], idempotency_key=receipt["receipt_no"])
        self.assertTrue(again["replayed"])
        self.assertEqual(len(self.enqueued), 1)
        # 缺少原报告要求的 R7 选择 → 拒绝释放（用仍待审的 Q11-WC 验证）
        with self.assertRaises(ReviewError) as cm:
            self.svc.release_case("Q11-WC", "乙", [
                {"evidence_id": self.ids["EV-REP7-R4"],
                 "certification_id": jia_r4["certification_id"]},
            ])
        self.assertEqual(cm.exception.code, "RELEASE_BASIS_INCOMPLETE")

    def test_whole_case_blocks_then_accepts_same_reviewer(self):
        # Q11-WC 为整案签收策略；台账证据共享：甲已核 R4、乙已核 R7
        self.verify("Q11-WC", "EV-REP7-R4", "甲")
        self.grant("EV-REP7-R7", "乙")
        yi_r7 = self.verify("Q11-WC", "EV-REP7-R7", "乙")["certification"]
        jia_r4 = next(b for b in self.svc.get_case("Q11-WC", "乙")["bases"]
                      if b["evidence_uid"] == "EV-REP7-R4")
        self.assertEqual(jia_r4["current_reviewer_status"], "待再核")
        wc_view = self.svc.get_case("Q11-WC", reviewer="乙")
        self.assertEqual(wc_view["readiness"]["whole_case"]["missing_for_reviewer"], ["R4"])
        # 乙拿甲的 R4 核证 + 自己的 R7 尝试整案放行 → 拒绝
        with self.assertRaises(ReviewError) as cm:
            self.svc.release_case("Q11-WC", "乙", [
                {"evidence_id": self.ids["EV-REP7-R4"],
                 "certification_id": jia_r4["certifications"][0]["certification_id"]},
                {"evidence_id": self.ids["EV-REP7-R7"],
                 "certification_id": yi_r7["certification_id"]},
            ])
        self.assertEqual(cm.exception.code, "WHOLE_CASE_SIGNOFF_INCOMPLETE")
        self.assertIn("R4", cm.exception.message)
        # 乙取得 R4 原件授权并亲自核对两份
        self.grant("EV-REP7-R4", "乙", granted_by="主管", reason="乙取得 R4 原件")
        yi_r4 = self.verify("Q11-WC", "EV-REP7-R4", "乙")["certification"]
        receipt = self.svc.release_case("Q11-WC", "乙", [
            {"evidence_id": self.ids["EV-REP7-R4"],
             "certification_id": yi_r4["certification_id"]},
            {"evidence_id": self.ids["EV-REP7-R7"],
             "certification_id": yi_r7["certification_id"]},
        ])
        self.assertTrue(all(a["verified_by"] == "乙" for a in receipt["adopted_bases"]))
        self.assertEqual(self.svc.get_case("Q11-WC")["status"], "released")
        self.assertEqual(self.enqueued[0]["reference"], "RETRY-Q11-WC")

    def test_unsent_draft_never_certifies_or_signs(self):
        draft = self.svc.save_draft(
            "Q11", "甲", [{"evidence_id": self.ids["EV-REP7-R4"]}],
            note="甲未提交的草稿",
        )
        self.assertFalse(draft["draft"]["counts_as_certification"])
        q11 = self.svc.get_case("Q11")
        self.assertEqual(len(q11["drafts"]), 1)
        self.assertEqual(q11["bases"][0]["certifications"], [])
        # 草稿选择不能作为释放核证
        with self.assertRaises(ReviewError) as cm:
            self.svc.release_case("Q11", "甲", [{"evidence_id": self.ids["EV-REP7-R4"]}])
        self.assertEqual(cm.exception.code, "BASIS_NOT_VERIFIED")


class QuarantineRouterContractTests(unittest.TestCase):
    """路由层必须把领域 ReviewError 转成结构化 HTTP 错误，而不是 500。"""

    def test_unknown_case_detail_returns_404(self):
        from fastapi import HTTPException

        from app.routers.quarantine_review import case_detail

        with self.assertRaises(HTTPException) as cm:
            case_detail("NO-SUCH-CASE")
        self.assertEqual(cm.exception.status_code, 404)
        self.assertEqual(cm.exception.detail["error_code"], "CASE_NOT_FOUND")

    def test_unknown_receipt_route_returns_404(self):
        from fastapi import HTTPException

        from app.routers.quarantine_review import get_receipt

        with self.assertRaises(HTTPException) as cm:
            get_receipt("NO-SUCH-RECEIPT")
        self.assertEqual(cm.exception.status_code, 404)
        self.assertEqual(cm.exception.detail["error_code"], "RECEIPT_NOT_FOUND")


if __name__ == "__main__":
    unittest.main()
