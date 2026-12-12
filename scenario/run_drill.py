#!/usr/bin/env python3
"""Q11 隔离复查场景实弹演练（只依赖标准库，通过 HTTP 驱动运行中的服务）。

剧情与验收点（对应任务书）：
  1. 播种 Q11：隔离原因/释放条件；原报告「报告7」的可核依据 R4、R7；
     报告12 存在同号 R7 干扰证据；主管规则（R4 可单独有效核证 + 同审核员整案签收）。
  2. 甲班只有 R4 原件：建未提交草稿（证明草稿不替乙签收）→ 打开 R4 → 核对核证 →
     经“丢答复代理”提交确认（客户端收不到答复，但服务端已提交并出原回执）→
     凭原回执恢复，并核验 R4 实际核证记录。
  3. R4-only 阶段检查重试端：重试待办冻结、/api/dispatch/claim 返回 409（不发执行租约）。
  4. 乙接班：能看 R4 核证记录但打不开 R4 原件（403）；甲不能核 R7（403）；
     迟到 R7（报告7 原件）授权后乙核对 R7。
  5. 整案签收分支（Q11-WC）：乙拿甲的 R4 核证放行被 409 拒绝，视图呈现 R4 待再核；
     乙取得 R4 原件并本人核对两份后整案放行成功。
  6. 跨报告同号 R7 防护：用报告12 的 R7 办理 Q11 被 EVIDENCE_REPORT_MISMATCH 拒绝。
  7. 主线（独立核证）：乙用本次选定的 [甲核 R4, 乙核 R7] 实际释放 Q11；
     回执分别展示甲、乙采用的依据；Q11 工作台隔离记录置“已释放”；重试待办同步入投递队列。
  8. 释放后重试端实际领用：claim 取得租约 → ack 完成回执；Q11-WC 同样领用一次。
  9. 落盘证据：drill_report.json / transcript.md / db_snapshot.json / originals/。

用法：
  python3 scenario/run_drill.py                 # 打 http://127.0.0.1:8000（要求干净 runtime）
  python3 scenario/run_drill.py --reset         # 先调 /scenario/reset 清场再演练（可对已跑过的服务重跑）
  DRILL_BASE=http://127.0.0.1:8000 python3 scenario/run_drill.py
"""
from __future__ import annotations

import hashlib
import http.client
import json
import os
import shutil
import sqlite3
import sys
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib import error, parse, request

HERE = Path(__file__).resolve().parent
EVID = HERE / "evidence"
ORIG = EVID / "originals"
EVID.mkdir(parents=True, exist_ok=True)
ORIG.mkdir(parents=True, exist_ok=True)

BASE = os.environ.get("DRILL_BASE", "http://127.0.0.1:8000").rstrip("/")
PROXY_PORT = int(os.environ.get("DRILL_PROXY_PORT", "8011"))
RUNTIME = Path(os.environ.get("BACKEND_RUNTIME", "/workspace/backend/runtime"))
REVIEW_API = "/api/quarantine-review"
DISPATCH_API = "/api/dispatch"


def iso(ts: float | None = None) -> str:
    return datetime.fromtimestamp(ts if ts is not None else time.time()).strftime(
        "%Y-%m-%d %H:%M:%S"
    )


class Recorder:
    def __init__(self) -> None:
        self.t0 = time.time()
        self.steps: list[dict] = []
        self.checks: list[dict] = []
        self.timestamps: dict[str, dict] = {}

    def step(self, name: str, method: str, path: str, body=None,
             status=None, resp=None, client_error=None, extra=None) -> dict:
        rec = {
            "seq": len(self.steps) + 1, "name": name,
            "ts": time.time(), "ts_iso": iso(),
            "request": {"method": method, "path": path, "body": body},
            "response_status": status, "response": resp, "client_error": client_error,
        }
        if extra:
            rec.update(extra)
        self.steps.append(rec)
        print(f"[{rec['seq']:02d}] {name} -> HTTP {status}"
              + (f" client_error={client_error}" if client_error else ""))
        return rec

    def check(self, cid: str, desc: str, ok: bool, detail: str = "") -> bool:
        self.checks.append({"id": cid, "desc": desc, "ok": bool(ok), "detail": detail})
        print(("  PASS " if ok else "  FAIL ") + f"{cid} {desc}"
              + ("" if ok or not detail else f" :: {detail}"))
        return bool(ok)

    def stamp(self, key: str, value) -> None:
        self.timestamps[key] = {"value": value, "ts_iso": iso()}


R = Recorder()


def pace(seconds: float, label: str = "") -> None:
    """拉开剧情阶段的墙上时间，使甲/乙各动作的时间戳可区分。"""
    time.sleep(seconds)
    if label:
        R.stamp("pace_" + label, iso())


# ---------------------------------------------------------------- HTTP helpers
def http_call(name: str, method: str, path: str, body=None, base: str = BASE,
              timeout: int = 30):
    url = base + path
    data = None
    headers = {"Accept": "application/json"}
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = request.Request(url, data=data, headers=headers, method=method)
    try:
        with request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
            status = resp.status
    except error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        status = exc.code
    except Exception as exc:  # 连接级错误也要留痕
        R.step(name, method, path, body, client_error=f"{type(exc).__name__}: {exc}")
        raise
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        parsed = raw
    R.step(name, method, path, body, status=status, resp=parsed)
    return status, parsed


def q(**params) -> str:
    return "?" + parse.urlencode({k: v for k, v in params.items() if v not in (None, "")})


# ------------------------------------------------------- dropping reply proxy
class ProxyCapture:
    latest: dict | None = None


class DropReplyHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length)
        u = parse.urlparse(BASE)
        upstream = http.client.HTTPConnection(u.hostname or "127.0.0.1", u.port or 8000, timeout=20)
        fwd = {k: v for k, v in self.headers.items() if k.lower() in ("content-type", "accept")}
        fwd["Content-Length"] = str(len(raw))
        try:
            upstream.request("POST", self.path, body=raw, headers=fwd)
            resp = upstream.getresponse()
            body = resp.read()
            ProxyCapture.latest = {
                "path": self.path, "status": resp.status,
                "body": body.decode("utf-8", "replace"), "ts": time.time(),
            }
        except Exception as exc:  # noqa: BLE001
            ProxyCapture.latest = {"error": repr(exc), "ts": time.time()}
        finally:
            upstream.close()
        # 关键：服务端已处理并持久化，但代理不向客户端回写任何答复，直接断连。
        self.close_connection = True
        try:
            self.connection.shutdown(2)  # SHUT_RDWR
        except OSError:
            pass
        self.connection.close()

    def log_message(self, *args):  # 静默
        pass


def run_proxy() -> ThreadingHTTPServer:
    server = ThreadingHTTPServer(("127.0.0.1", PROXY_PORT), DropReplyHandler)
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    return server


def lost_reply_submit(name: str, path: str, body: dict, receipt_no: str):
    proxy_base = f"http://127.0.0.1:{PROXY_PORT}"
    data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = request.Request(proxy_base + path, data=data,
                          headers={"Content-Type": "application/json"}, method="POST")
    client_error = None
    try:
        with request.urlopen(req, timeout=15) as resp:
            resp.read()
    except Exception as exc:  # noqa: BLE001
        client_error = f"{type(exc).__name__}: {exc}"
    cap = None
    for _ in range(60):
        if ProxyCapture.latest is not None:
            cap = ProxyCapture.latest
            break
        time.sleep(0.1)
    cap_body = None
    if cap and cap.get("body"):
        try:
            cap_body = json.loads(cap["body"])
        except json.JSONDecodeError:
            cap_body = cap["body"]
    R.step(name, "POST", path, body, status=(cap or {}).get("status"), resp=cap_body,
           client_error=client_error, extra={"proxy_capture": cap})
    R.stamp("jia_lost_submit_client_error", client_error)
    return client_error, cap_body


# ---------------------------------------------------------------- DB snapshot
def db_snapshot() -> dict:
    snap: dict[str, Any] = {}
    for name, rel in [
        ("quarantine_review", "quarantine_review.sqlite3"),
        ("workbench", "workbench.sqlite3"),
        ("dispatch", "dispatch.sqlite3"),
    ]:
        path = RUNTIME / rel
        if not path.exists():
            snap[name] = {"exists": False, "path": str(path)}
            continue
        con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        con.row_factory = sqlite3.Row
        tables = [r[0] for r in con.execute(
            "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
        dump: dict[str, Any] = {"exists": True, "path": str(path), "tables": {}}
        for table in tables:
            try:
                cols = [c[1] for c in con.execute(f"PRAGMA table_info({table})")]
                rows = [dict(r) for r in con.execute(f"SELECT * FROM {table}")]
                # 大字段截断，避免证据报告过大
                for row in rows:
                    for k, v in list(row.items()):
                        if isinstance(v, str) and len(v) > 1200:
                            row[k] = v[:1200] + "…<truncated>"
                dump["tables"][table] = {"columns": cols, "count": len(rows), "rows": rows}
            except sqlite3.Error as exc:
                dump["tables"][table] = {"error": str(exc)}
        snap[name] = dump
        con.close()
    (EVID / "db_snapshot.json").write_text(
        json.dumps(snap, ensure_ascii=False, indent=2), encoding="utf-8")
    return snap


# ---------------------------------------------------------------- main drill
def main() -> int:
    reset_first = "--reset" in sys.argv
    print(f"== Q11 隔离复查演练开始 {iso()} base={BASE} proxy=127.0.0.1:{PROXY_PORT} "
          f"reset={reset_first} ==")
    server = run_proxy()
    failures = 0

    # 0. 健康检查 + 视图页面
    status, health = http_call("健康检查", "GET", "/api/health")
    R.check("health", "服务健康", status == 200 and health.get("ok") is True, str(health))
    if reset_first:
        status, reset = http_call("调用场景重置（清空复查台账/场景隔离记录/RETRY-Q11 投递）",
                                  "POST", REVIEW_API + "/scenario/reset", body={})
        R.check("reset", "场景重置成功", status == 200 and reset.get("ok") is True, str(reset)[:200])
    try:
        with request.urlopen(BASE + "/review", timeout=10) as resp:
            page = resp.read().decode("utf-8")
        R.step("待审视图页面 /review", "GET", "/review", status=resp.status,
               resp={"html_chars": len(page), "has_title": "隔离复查待审视图" in page})
        R.check("ui_page", "/review 返回待审视图页面", resp.status == 200 and "隔离复查待审视图" in page)
    except Exception as exc:  # noqa: BLE001
        R.check("ui_page", "/review 返回待审视图页面", False, repr(exc))

    # 1. 播种场景
    status, seed = http_call("幂等播种 Q11/报告7/R4/R7/同号干扰", "POST",
                             REVIEW_API + "/scenario/seed", body={})
    R.check("seed", "场景播种成功", status == 200 and seed.get("ok") is True, str(seed)[:300])
    ev_ids = seed.get("evidence_ids", {})
    q_ids = seed.get("quarantine_ids", {})
    R.stamp("seed_at", iso())
    R.stamp("evidence_ids", ev_ids)
    R.stamp("quarantine_ids", q_ids)
    r4 = ev_ids["EV-REP7-R4"]; r7 = ev_ids["EV-REP7-R7"]; r7other = ev_ids["EV-REP12-R7"]
    for uid in ("EV-REP7-R4", "EV-REP7-R7", "EV-REP12-R7"):
        src = RUNTIME / "evidence" / f"{uid}.txt"
        if src.exists():
            shutil.copy2(src, ORIG / f"{uid}.txt")

    # 2. 甲打开 Q11 视图（甲班视角）
    status, view_jia = http_call("甲打开 Q11 待审视图", "GET",
                                 REVIEW_API + "/view" + q(reviewer="甲"))
    q11 = next((c for c in view_jia.get("cases", []) if c["case_ref"] == "Q11"), None)
    R.check("view_q11", "视图含 Q11 且展示隔离原因/释放条件",
            bool(q11 and q11.get("隔离原因") and q11.get("释放条件")),
            json.dumps(q11 or {}, ensure_ascii=False)[:300])
    R.check("view_report7", "Q11 绑定原报告 报告7",
            q11 and q11["source_report"]["report_key"] == "报告7", str(q11 and q11["source_report"]))
    rep7_codes = [b["code"] for b in q11["bases"] if b["report_key"] == "报告7"]
    R.check("view_bases", "按原报告列出可核依据 R4、R7", rep7_codes == ["R4", "R7"], str(rep7_codes))
    r4_view = next(b for b in q11["bases"] if b["evidence_id"] == r4)
    r7_view = next(b for b in q11["bases"] if b["evidence_id"] == r7)
    R.check("jia_r4_access", "甲班可打开 R4 原件", r4_view["original_accessible_for_reviewer"] is True)
    R.check("jia_r7_noaccess", "甲班尚未取得 R7（迟到未到）",
            r7_view["original_accessible_for_reviewer"] is False)
    R.check("supervisor_rules", "展示主管两条规则（R4 单独有效核证/整案签收）",
            len(q11["supervisor_rules"]) == 2)

    # 3. 甲的未提交草稿（陷阱：草稿不得替乙签收）
    status, draft = http_call("甲保存未提交草稿（R4）", "POST", REVIEW_API + "/drafts", body={
        "case_ref": "Q11", "reviewer": "甲",
        "selections": [{"evidence_id": r4}],
        "note": "甲班暂存草稿：R7 未到，先存 R4 确认，尚未点最终提交"})
    draft_no = draft.get("draft_no")
    R.check("draft_saved", "甲的草稿已保存且标记不计核证",
            status == 200 and draft.get("draft", {}).get("counts_as_certification") is False,
            str(draft)[:200])
    R.stamp("jia_draft_no", draft_no)

    # 4. 甲打开并核对 R4 原件
    pace(1.2, "jia_opens_r4")
    status, orig_r4 = http_call("甲打开报告7 R4 原件", "GET",
                                f"{REVIEW_API}/evidence/{r4}/original" + q(reviewer="甲"))
    R.check("jia_open_r4", "甲取得 R4 原件内容与指纹",
            status == 200 and "R4" in orig_r4.get("content", "") and orig_r4.get("sha256"),
            str(orig_r4)[:200])
    digest_r4 = hashlib.sha256(orig_r4["content"].encode("utf-8")).hexdigest()
    R.check("r4_fingerprint", "客户端复算 sha256 与归档一致", digest_r4 == orig_r4["sha256"])
    status, cert_r4 = http_call("甲核对 R4 并登记核证", "POST",
                                f"{REVIEW_API}/evidence/{r4}/verify", body={
        "case_ref": "Q11", "reviewer": "甲", "presented_sha256": orig_r4["sha256"],
        "note": "甲核对报告7 R4 原件，内容指纹一致"})
    jia_r4_cert = cert_r4.get("certification", {})
    R.check("jia_verify_r4", "R4 实际核证登记成功（甲）",
            status == 200 and jia_r4_cert.get("verified_by") == "甲"
            and jia_r4_cert.get("checksum_match") is True, str(cert_r4)[:300])
    jia_r4_cert_id = jia_r4_cert.get("certification_id")
    jia_r4_cert_no = jia_r4_cert.get("cert_no")
    R.stamp("jia_r4_cert", {"cert_id": jia_r4_cert_id, "cert_no": jia_r4_cert_no,
                            "verified_at_iso": jia_r4_cert.get("verified_at_iso")})

    # 5. 甲不能核 R7（原件未到/无授权）
    status, denied_r7 = http_call("甲尝试打开 R7（应 403）", "GET",
                                  f"{REVIEW_API}/evidence/{r7}/original" + q(reviewer="甲"))
    R.check("jia_r7_denied_open", "甲打不开尚未补传的 R7 原件",
            status == 403 and denied_r7["detail"]["error_code"] == "ORIGINAL_ACCESS_DENIED",
            str(denied_r7)[:200])
    status, denied_r7v = http_call("甲尝试核对 R7（应 403）", "POST",
                                   f"{REVIEW_API}/evidence/{r7}/verify", body={
        "case_ref": "Q11", "reviewer": "甲", "presented_sha256": "x"})
    R.check("jia_r7_not_verified", "R7 不计为甲已核对（verify 被拒）",
            status == 403 and denied_r7v["detail"]["error_code"] == "ORIGINAL_ACCESS_DENIED")

    # 6. 甲在视图点确认 —— 答复经丢答复代理中断，凭原回执恢复
    pace(1.2, "jia_clicks_confirm")
    jia_receipt_no = f"RCV-JIA-Q11-LOST-{int(R.t0)}"
    R.stamp("jia_original_receipt_no", jia_receipt_no)
    lost_err, proxy_result = lost_reply_submit(
        "甲视图确认提交（代理丢弃答复，模拟中断）",
        REVIEW_API + "/submit",
        {"case_ref": "Q11", "reviewer": "甲",
         "selections": [{"evidence_id": r4}],
         "receipt_no": jia_receipt_no, "idempotency_key": jia_receipt_no,
         "note": "甲核对 R4 后在视图点确认；网络中断，答复没有返回"},
        jia_receipt_no)
    R.check("reply_lost", "客户端未收到复查答复（连接被代理中断）",
             bool(lost_err), lost_err or "")
    R.check("server_committed_despite_loss", "代理抓到服务端 200 且回执编号一致",
             bool(proxy_result) and proxy_result.get("receipt_no") == jia_receipt_no
             and proxy_result.get("kind") == "review_confirmation",
             json.dumps(proxy_result, ensure_ascii=False)[:300])
    R.stamp("jia_submit_server_result", proxy_result)

    status, recovered = http_call("凭原回执恢复甲的复查答复", "GET",
                                  f"{REVIEW_API}/receipts/{parse.quote(jia_receipt_no)}")
    R.check("recover_receipt", "凭原回执恢复到甲的确认回执",
             status == 200 and recovered.get("receipt_no") == jia_receipt_no
             and recovered["selections"][0]["verified_by"] == "甲", str(recovered)[:300])
    status, recovered_post = http_call("POST /recover 同回执恢复", "POST",
                                       REVIEW_API + "/recover",
                                       body={"receipt_no": jia_receipt_no})
    R.check("recover_post", "POST 恢复端点返回同一回执",
            status == 200 and recovered_post.get("receipt_no") == jia_receipt_no)
    status, replay = http_call("同回执重复提交（幂等，不重复核证/回执）", "POST",
                               REVIEW_API + "/submit", body={
        "case_ref": "Q11", "reviewer": "甲", "selections": [{"evidence_id": r4}],
        "receipt_no": jia_receipt_no, "idempotency_key": jia_receipt_no})
    R.check("submit_idempotent", "重复提交幂等返回原回执并标记 replayed",
            status == 200 and replay.get("replayed") is True
            and replay.get("receipt_no") == jia_receipt_no)

    # 7. 直接核验 R4 的实际核证（视图 + 事件）
    status, view_handover = http_call("乙接班查看 Q11 视图（R4 核证记录可见）", "GET",
                                      REVIEW_API + "/cases/Q11" + q(reviewer="乙"))
    q11_yi = view_handover.get("case", {})
    r4_yi = next(b for b in q11_yi["bases"] if b["evidence_id"] == r4)
    R.check("r4_cert_visible_to_yi", "乙可查看 R4 的核证记录（甲/时间/回执号）",
            any(c["verified_by"] == "甲" and c["cert_no"] == jia_r4_cert_no
                for c in r4_yi["certifications"]), str(r4_yi["certifications"])[:300])
    R.check("r4_recheck_for_yi", "整案视角下 R4 对乙呈现「待再核」",
            r4_yi["current_reviewer_status"] == "待再核"
            and q11_yi["readiness"]["whole_case"]["missing_for_reviewer"] == ["R4", "R7"],
            str(r4_yi["current_reviewer_status"]))
    status, events_q11 = http_call("Q11 台账事件流", "GET",
                                    REVIEW_API + "/events" + q(case_ref="Q11"))
    etypes = [e["event_type"] for e in events_q11.get("events", [])]
    R.check("events_ledger", "事件流含 verify/submit/draft",
            {"verify", "submit_confirmation", "draft_saved"}.issubset(set(etypes)), str(etypes))

    # 8. R4-only（R7 未核）阶段：重试端不得领用
    status, todos_before = http_call("释放前查看重试待办", "GET", REVIEW_API + "/retry-todos")
    todo_q11_before = next(t for t in todos_before["todos"] if t["case_ref"] == "Q11")
    R.check("todo_frozen_before_release", "Q11 重试待办处于冻结状态且无可领用任务",
            todo_q11_before["state"] == "waiting_release" and todo_q11_before["claimable"] is False
            and not todo_q11_before.get("dispatch_job_id"), str(todo_q11_before))
    status, jobs_before = http_call("释放前列举投递任务（应无 RETRY-Q11）", "GET", DISPATCH_API + "/jobs")
    jobs_before_list = jobs_before if isinstance(jobs_before, list) else jobs_before.get("items", [])
    has_q11_job_before = any(j.get("reference") == "RETRY-Q11" for j in jobs_before_list)
    R.check("no_dispatch_job_before", "释放前投递队列没有 RETRY-Q11 执行任务", not has_q11_job_before)
    claim_t0 = time.time()
    status, claim_before = http_call("释放前重试端尝试领用（应 409，不发租约）", "POST",
                                     DISPATCH_API + "/claim", body={"worker": "retry-probe-before-release"})
    R.stamp("pre_release_claim", {"status": status, "response": claim_before, "ts_iso": iso(claim_t0)})
    R.check("claim_blocked_before_release", "只看到 R4、R7 未核时不得发执行租约（409）",
            status == 409 and ("没有可领取" in json.dumps(claim_before, ensure_ascii=False)),
            f"status={status} body={json.dumps(claim_before, ensure_ascii=False)[:200]}")

    # 9. 乙班收到迟到的报告7 R7 原件并授权
    pace(1.6, "handover_yi_shift")
    status, grant_r7 = http_call("登记迟到 R7 原件对乙授权", "POST",
                                 REVIEW_API + "/scenario/access-grants", body={
        "evidence_id": r7, "reviewer": "乙", "shift": "乙班",
        "granted_by": "主管（夜班交接）", "reason": "迟到的报告7 R7 原件补传至乙班"})
    R.check("grant_r7_yi", "R7 原件授权乙", status == 200 and grant_r7.get("ok") is True)
    status, orig_r4_yi = http_call("乙尝试打开 R4 原件（本班应 403）", "GET",
                                   f"{REVIEW_API}/evidence/{r4}/original" + q(reviewer="乙"))
    R.check("yi_cannot_open_r4", "乙该班打不开 R4 原件（仅可见核证记录）",
            status == 403 and orig_r4_yi["detail"]["error_code"] == "ORIGINAL_ACCESS_DENIED")
    status, verify_r4_yi_denied = http_call("乙尝试核 R4（无原件，应 403）", "POST",
                                            f"{REVIEW_API}/evidence/{r4}/verify", body={
        "case_ref": "Q11", "reviewer": "乙", "presented_sha256": orig_r4["sha256"]})
    R.check("yi_cannot_verify_r4", "乙在未取得 R4 原件前不能核 R4",
            status == 403 and verify_r4_yi_denied["detail"]["error_code"] == "ORIGINAL_ACCESS_DENIED")

    # 10. 乙核对迟到的报告7 R7
    status, orig_r7 = http_call("乙打开报告7 R7 原件", "GET",
                                f"{REVIEW_API}/evidence/{r7}/original" + q(reviewer="乙"))
    digest_r7 = hashlib.sha256(orig_r7["content"].encode("utf-8")).hexdigest()
    R.check("yi_open_r7", "乙取得报告7 R7 原件且指纹一致",
            status == 200 and digest_r7 == orig_r7["sha256"] and "报告 7" in orig_r7["content"])
    status, cert_r7 = http_call("乙核对 R7 并登记核证", "POST",
                                f"{REVIEW_API}/evidence/{r7}/verify", body={
        "case_ref": "Q11", "reviewer": "乙", "presented_sha256": orig_r7["sha256"],
        "note": "乙核对迟到补传的报告7 R7 原件"})
    yi_r7_cert = cert_r7.get("certification", {})
    yi_r7_cert_id = yi_r7_cert.get("certification_id")
    R.check("yi_verify_r7", "R7 实际核证登记成功（乙）",
            status == 200 and yi_r7_cert.get("verified_by") == "乙"
            and yi_r7_cert.get("checksum_match") is True, str(cert_r7)[:300])
    R.stamp("yi_r7_cert", {"cert_id": yi_r7_cert_id, "cert_no": yi_r7_cert.get("cert_no"),
                           "verified_at_iso": yi_r7_cert.get("verified_at_iso")})
    q11_yi2 = http_call("乙再看 Q11 视图", "GET",
                        REVIEW_API + "/cases/Q11" + q(reviewer="乙"))[1]["case"]
    r7_yi = next(b for b in q11_yi2["bases"] if b["evidence_id"] == r7)
    R.check("r7_only_yi", "R7 核证人只有乙（甲未核对 R7）", r7_yi["verified_by"] == ["乙"],
            str(r7_yi["verified_by"]))

    # 11. 跨报告同号 R7 防护：报告12 的 R7 不得用于 Q11
    status, mismatch_verify = http_call("用报告12 同号 R7 核 Q11（应 409 归属不符）", "POST",
                                         f"{REVIEW_API}/evidence/{r7other}/verify", body={
        "case_ref": "Q11", "reviewer": "乙",
        "presented_sha256": None})
    R.check("same_code_guard_verify", "同号跨报告证据在核证环节被拒",
            status == 409 and mismatch_verify["detail"]["error_code"] == "EVIDENCE_REPORT_MISMATCH",
            str(mismatch_verify)[:250])
    other_original_file = ORIG / "EV-REP12-R7.txt"
    other_sha = hashlib.sha256(other_original_file.read_bytes()).hexdigest() if other_original_file.exists() else ""
    R.check("same_code_distinct_origin", "报告7 R7 与报告12 R7 指纹不同、来源不同",
            bool(other_sha) and orig_r7["sha256"] != other_sha, other_sha)

    # 12. 整案签收分支 Q11-WC：乙持甲的 R4 核证 + 自己的 R7 尝试放行 → 阻断 + R4 待再核
    pace(1.0, "yi_prepares_wc_attempt")
    wc_view = http_call("整案分支 Q11-WC 乙视角（阻断前）", "GET",
                        REVIEW_API + "/cases/Q11-WC" + q(reviewer="乙"))[1]["case"]
    wc_r4 = next(b for b in wc_view["bases"] if b["evidence_id"] == r4)
    wc_r7 = next(b for b in wc_view["bases"] if b["evidence_id"] == r7)
    jia_r4_cert_id_wc = wc_r4["certifications"][0]["certification_id"]
    yi_r7_cert_id_wc = next(c["certification_id"] for c in wc_r7["certifications"]
                            if c["verified_by"] == "乙")
    R.check("wc_view_r4_recheck", "整案视图呈现 R4 待再核（甲已核但乙未亲核）",
            wc_r4["current_reviewer_status"] == "待再核"
            and wc_view["readiness"]["whole_case"]["missing_for_reviewer"] == ["R4"],
            str(wc_view["readiness"]["whole_case"]))
    wc_block_t0 = time.time()
    status, wc_blocked = http_call("Q11-WC 乙按整案签收放行（应 409 阻断）", "POST",
                                   REVIEW_API + "/cases/Q11-WC/release", body={
        "reviewer": "乙",
        "selections": [{"evidence_id": r4, "certification_id": jia_r4_cert_id_wc},
                       {"evidence_id": r7, "certification_id": yi_r7_cert_id_wc}]})
    R.stamp("wc_blocked_at", iso(wc_block_t0))
    R.check("wc_release_blocked", "整案签收缺乙本人 R4 核证 → 409 WHOLE_CASE_SIGNOFF_INCOMPLETE",
            status == 409 and wc_blocked["detail"]["error_code"] == "WHOLE_CASE_SIGNOFF_INCOMPLETE"
            and any(m["code"] == "R4" and m["status"] == "待再核"
                    for m in wc_blocked["detail"]["missing"]),
            json.dumps(wc_blocked, ensure_ascii=False)[:350])

    # 13. 主线：独立核证模式，乙用本次选定的 [甲-R4, 乙-R7] 实际释放 Q11
    pace(1.4, "yi_releases_q11")
    release_t0 = time.time()
    q11_release_no = f"RCV-REL-Q11-YI-{int(release_t0)}"
    status, release = http_call("乙提交 Q11 释放（采用甲 R4 + 乙 R7 本次选定依据）", "POST",
                                REVIEW_API + "/cases/Q11/release", body={
        "reviewer": "乙",
        "receipt_no": q11_release_no, "idempotency_key": q11_release_no,
        "selections": [{"evidence_id": r4, "certification_id": jia_r4_cert_id},
                       {"evidence_id": r7, "certification_id": yi_r7_cert_id}]})
    R.stamp("q11_release_request_at", iso(release_t0))
    adopted = {a["code"]: a for a in release.get("adopted_bases", [])}
    R.check("q11_released", "Q11 实际释放成功（200，receipt kind=release）",
            status == 200 and release.get("ok") is True and release.get("kind") == "release",
            str(release)[:400])
    R.check("receipt_split_jia_yi", "释放回执分别展示甲采用 R4、乙采用 R7 的依据",
            adopted.get("R4", {}).get("verified_by") == "甲"
            and adopted.get("R7", {}).get("verified_by") == "乙"
            and adopted["R4"]["cert_no"] == jia_r4_cert_no
            and adopted["R7"]["certification_id"] == yi_r7_cert_id,
            json.dumps({k: {"by": v.get("verified_by"), "cert": v.get("cert_no"),
                            "at": v.get("verified_at_iso"), "report": v.get("report_key")}
                        for k, v in adopted.items()}, ensure_ascii=False))
    R.check("receipt_report7_only", "回执采用的两份依据均来自报告7（非报告12 同号件）",
            all(a["report_key"] == "报告7" for a in release.get("adopted_bases", [])))
    R.stamp("q11_release_server_time", release.get("released_at_iso"))
    R.stamp("q11_release_receipt", q11_release_no)

    # 14. 工作台隔离记录与重试待办同步核验
    qid_q11 = q_ids.get("Q11")
    status, qrow = http_call("查询工作台 quarantine Q11 记录", "GET", f"/api/quarantine/{qid_q11}")
    R.check("workbench_released", "工作台隔离记录状态=已释放并回写释放回执/依据",
            status == 200 and qrow.get("status") == "已释放"
            and qrow.get("释放回执") == q11_release_no
            and "甲" in qrow.get("采用复查依据", "") and "乙" in qrow.get("采用复查依据", ""),
            json.dumps({k: qrow.get(k) for k in ("status", "释放时间", "释放审核员", "释放回执", "采用复查依据", "处置结果")}, ensure_ascii=False)[:400])
    status, todos_after = http_call("释放后查看重试待办", "GET", REVIEW_API + "/retry-todos")
    todo_q11_after = next(t for t in todos_after["todos"] if t["case_ref"] == "Q11")
    R.check("todo_synced_ready", "处置结果同步重试待办：Q11 待办 ready 且关联投递任务",
            todo_q11_after["state"] == "ready" and todo_q11_after["claimable"] is True
            and todo_q11_after["dispatch_reference"] == "RETRY-Q11"
            and todo_q11_after.get("dispatch_job_id"), str(todo_q11_after)[:300])

    # 15. 释放后重试端实际领用 + 完成回执
    claim_after_t0 = time.time()
    status, lease = http_call("释放后重试端领用 RETRY-Q11（应 200 发租约）", "POST",
                              DISPATCH_API + "/claim", body={"worker": "retry-node-乙班"})
    R.stamp("post_release_claim", {"status": status, "lease": lease, "ts_iso": iso(claim_after_t0)})
    R.check("claim_after_release", "释放后重试端可实际领用并取得 token/租约",
            status == 200 and bool(lease.get("token")) and lease.get("id") == todo_q11_after["dispatch_job_id"],
            str(lease)[:250])
    ack_t0 = time.time()
    status, ack = http_call("重试端发送完成回执", "POST",
                             f"{DISPATCH_API}/jobs/{lease['id']}/ack", body={"token": lease["token"]})
    R.stamp("q11_retry_ack_at", iso(ack_t0))
    R.check("ack_completed", "租约回执确认后投递任务已完成",
            status == 200 and ack.get("state") == "已完成", str(ack))
    status, jobs_after = http_call("释放后列举投递任务", "GET", DISPATCH_API + "/jobs")
    job_q11 = next(j for j in jobs_after if j["reference"] == "RETRY-Q11")
    R.check("job_done_state", "RETRY-Q11 投递状态=已完成，worker=重试端",
            job_q11["state"] == "已完成" and job_q11.get("worker") == "retry-node-乙班", str(job_q11))
    # 旧/错误令牌回执应被拒（token 不匹配 → 409；正确令牌对已完成任务的重复回执是幂等 200）
    status, ack_stale = http_call("错误租约令牌回执（应 409）", "POST",
                                  f"{DISPATCH_API}/jobs/{lease['id']}/ack",
                                  body={"token": "wrong-token-stale"})
    R.check("stale_ack_rejected", "错误令牌回执被拒（409）", status == 409,
            f"status={status} body={json.dumps(ack_stale, ensure_ascii=False)[:160]}")

    # 16. 整案分支收尾：乙取得 R4 原件 → 本人核对两份 → 整案放行 → 重试领用
    pace(1.0, "yi_obtains_r4_original")
    status, grant_r4_yi = http_call("主管授权乙取得 R4 原件", "POST",
                                    REVIEW_API + "/scenario/access-grants", body={
        "evidence_id": r4, "reviewer": "乙", "shift": "乙班",
        "granted_by": "主管", "reason": "乙为整案签收取得报告7 R4 原件调阅授权"})
    R.check("grant_r4_yi_later", "乙取得 R4 原件授权", status == 200)
    status, orig_r4_yi2 = http_call("乙再次打开 R4 原件（应 200）", "GET",
                                    f"{REVIEW_API}/evidence/{r4}/original" + q(reviewer="乙"))
    R.check("yi_open_r4_after_grant", "乙取得授权后可打开 R4 原件", status == 200)
    status, cert_r4_yi = http_call("乙本人核对 R4 并登记核证", "POST",
                                   f"{REVIEW_API}/evidence/{r4}/verify", body={
        "case_ref": "Q11-WC", "reviewer": "乙",
        "presented_sha256": orig_r4_yi2["sha256"], "note": "乙取得原件后本人核对 R4"})
    yi_r4_cert = cert_r4_yi.get("certification", {})
    R.check("yi_verify_r4_self", "乙本人 R4 核证登记",
            status == 200 and yi_r4_cert.get("verified_by") == "乙", str(cert_r4_yi)[:250])
    wc_release_t0 = time.time()
    status, wc_release = http_call("Q11-WC 乙核齐两份后整案签收释放", "POST",
                                   REVIEW_API + "/cases/Q11-WC/release", body={
        "reviewer": "乙",
        "selections": [{"evidence_id": r4, "certification_id": yi_r4_cert["certification_id"]},
                       {"evidence_id": r7, "certification_id": yi_r7_cert_id}]})
    R.stamp("wc_release_at", wc_release.get("released_at_iso") or iso(wc_release_t0))
    wc_adopted = {a["code"]: a["verified_by"] for a in wc_release.get("adopted_bases", [])}
    R.check("wc_released_same_reviewer", "整案签收成功且两份依据均由乙本人核证",
            status == 200 and wc_adopted == {"R4": "乙", "R7": "乙"}, str(wc_adopted))
    status, wc_claim = http_call("Q11-WC 重试端领用", "POST", DISPATCH_API + "/claim",
                                 body={"worker": "retry-node-wc"})
    R.check("wc_retry_claim", "整案分支释放后重试端同样可领用",
            status == 200 and bool(wc_claim.get("token")), str(wc_claim)[:200])
    http_call("Q11-WC 重试完成回执", "POST",
              f"{DISPATCH_API}/jobs/{wc_claim['id']}/ack", body={"token": wc_claim["token"]})

    # 17. 终态核验：草稿仍在且未被任何回执采用；甲回执恢复不变
    status, drafts = http_call("草稿列表终态", "GET", REVIEW_API + "/drafts" + q(case_ref="Q11"))
    R.check("draft_not_used", "甲的未提交草稿仍只是草稿，未进入任何释放依据",
            len(drafts.get("drafts", [])) == 1 and drafts["drafts"][0]["draft_no"] == draft_no
            and drafts["drafts"][0]["counts_as_certification"] is False)
    final_recovery = http_call("终态再次凭甲原回执恢复", "GET",
                               f"{REVIEW_API}/receipts/{parse.quote(jia_receipt_no)}")[1]
    R.check("jia_receipt_immutable", "甲的原回执内容保持不变（R4←甲，待核 R7 记录）",
            final_recovery.get("receipt_no") == jia_receipt_no
            and final_recovery["selections"][0]["verified_by"] == "甲"
            and final_recovery.get("pending_codes") == ["R7"])
    status, final_view = http_call("终态全量视图", "GET", REVIEW_API + "/view")
    refs = {c["case_ref"]: c["status"] for c in final_view["cases"]}
    R.check("final_states", "Q11 与 Q11-WC 终态均为 released",
            refs.get("Q11") == "released" and refs.get("Q11-WC") == "released", str(refs))

    # 18. 数据库快照落盘
    snap = db_snapshot()
    rr = snap.get("quarantine_review", {}).get("tables", {})
    cert_rows = rr.get("certifications", {}).get("rows", [])
    R.check("db_cert_ledger", "复查库 certifications 含甲 R4、乙 R7、乙 R4(WC) 三条",
            len(cert_rows) >= 3, json.dumps([(c["reviewer"], c["code"], c["case_ref"]) for c in cert_rows], ensure_ascii=False))
    receipt_rows = rr.get("receipts", {}).get("rows", [])
    kinds = sorted(r["kind"] for r in receipt_rows)
    R.check("db_receipts", "回执表含确认与两份释放回执",
            kinds.count("review_confirmation") >= 1 and kinds.count("release") == 2, str(kinds))
    disp_rows = snap.get("dispatch", {}).get("tables", {}).get("deliveries", {}).get("rows", [])
    retry_jobs = [d for d in disp_rows if str(d["reference"]).startswith("RETRY-Q11")]
    R.check("db_dispatch_jobs", "投递库存在 RETRY-Q11 / RETRY-Q11-WC 且均完成",
            {d["reference"]: d["done"] for d in retry_jobs} ==
            {"RETRY-Q11": 1, "RETRY-Q11-WC": 1},
            json.dumps([{k: d.get(k) for k in ("reference", "worker", "done")} for d in retry_jobs], ensure_ascii=False))

    server.shutdown()

    # 19. 写报告
    elapsed = time.time() - R.t0
    report = {
        "started_at_iso": iso(R.t0), "finished_at_iso": iso(), "elapsed_seconds": round(elapsed, 2),
        "base": BASE, "proxy_port": PROXY_PORT,
        "all_checks_passed": all(c["ok"] for c in R.checks),
        "checks": R.checks, "key_timestamps": R.timestamps, "steps": R.steps,
    }
    (EVID / "drill_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    write_markdown(report)
    passed = sum(1 for c in R.checks if c["ok"])
    failed = len(R.checks) - passed
    print(f"\n== 演练结束：{passed}/{len(R.checks)} 检查通过，失败 {failed}，用时 {elapsed:.1f}s ==")
    print(f"证据目录：{EVID}")
    return 0 if failed == 0 else 1


def write_markdown(report: dict) -> None:
    lines: list[str] = []
    lines.append("# Q11 隔离复查场景演练记录\n")
    lines.append(f"- 开始：{report['started_at_iso']}　结束：{report['finished_at_iso']}　用时：{report['elapsed_seconds']}s")
    lines.append(f"- 服务：`{report['base']}`；丢答复代理：`127.0.0.1:{report['proxy_port']}`")
    lines.append(f"- 结论：**{'全部检查通过 ✅' if report['all_checks_passed'] else '存在失败检查 ❌'}**"
                 f"（{sum(c['ok'] for c in report['checks'])}/{len(report['checks'])}）\n")
    lines.append("## 关键时间点\n")
    lines.append("| 环节 | 时间/值 |")
    lines.append("|---|---|")
    for key, item in report["key_timestamps"].items():
        val = item["value"]
        if isinstance(val, (dict, list)):
            val = json.dumps(val, ensure_ascii=False)
        lines.append(f"| `{key}` | {item['ts_iso']} {str(val)[:220]} |")
    lines.append("\n## 检查清单\n")
    lines.append("| 结果 | 编号 | 检查项 | 细节 |")
    lines.append("|---|---|---|---|")
    for c in report["checks"]:
        detail = (c.get("detail") or "").replace("\n", " ").replace("|", "／")[:300]
        lines.append(f"| {'PASS' if c['ok'] else 'FAIL'} | `{c['id']}` | {c['desc']} | {detail} |")
    lines.append("\n## 逐步请求台账\n")
    lines.append("| # | 时间 | 步骤 | 请求 | 状态 | 客户端错误 |")
    lines.append("|---|---|---|---|---|---|")
    for s in report["steps"]:
        req = f"{s['request']['method']} `{s['request']['path']}`"
        lines.append(f"| {s['seq']} | {s['ts_iso']} | {s['name']} | {req} | {s['response_status']} "
                     f"| {s.get('client_error') or ''} |")
    lines.append("\n## 甲、乙采用依据（Q11 释放回执摘要）\n")
    for s in report["steps"]:
        if s["name"].startswith("乙提交 Q11 释放") and isinstance(s.get("response"), dict):
            r = s["response"]
            lines.append(f"- 释放回执 `{r.get('receipt_no')}`，办理人 **{r.get('released_by')}**，"
                         f"释放时间 **{r.get('released_at_iso')}**，策略 `{r.get('policy_mode')}`")
            for a in r.get("adopted_bases", []):
                lines.append(f"  - {a['report_key']} / **{a['code']}** ← 核证人 **{a['verified_by']}**"
                             f"（{a['verified_at_iso']}，`{a['cert_no']}`，指纹 `{a['sha256'][:16]}…`）")
    (EVID / "transcript.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    import sys
    try:
        sys.exit(main())
    except Exception as exc:  # noqa: BLE001
        R.check("drill_fatal", "演练脚本未发生未捕获异常", False, repr(exc))
        (EVID / "drill_report.json").write_text(
            json.dumps({"all_checks_passed": False, "fatal": repr(exc),
                        "checks": R.checks, "steps": R.steps}, ensure_ascii=False, indent=2),
            encoding="utf-8")
        raise
