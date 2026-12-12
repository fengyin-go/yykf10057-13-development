"""隔离复查待审视图路由。

端点约定（全部为 JSON，中文业务字段）：

* GET  /api/quarantine-review/view                      待审视图（可按 reviewer 切换班次视角）
* GET  /api/quarantine-review/cases/{case_ref}           单个隔离办件详情
* GET  /api/quarantine-review/evidence/{id}/original     打开原报告原件（受班次授权控制）
* POST /api/quarantine-review/evidence/{id}/verify       核对原件并登记核证
* POST /api/quarantine-review/drafts                     保存未提交草稿（永不参与签收）
* GET  /api/quarantine-review/drafts                     草稿列表
* POST /api/quarantine-review/submit                     视图确认提交（出具可恢复回执）
* GET  /api/quarantine-review/receipts/{receipt_no}      凭原回执恢复复查答复
* POST /api/quarantine-review/recover                    凭回执编号恢复（POST 形态）
* POST /api/quarantine-review/cases/{case_ref}/release   按本次选定依据实际释放
* GET  /api/quarantine-review/retry-todos                重试待办与投递领用状态
* GET  /api/quarantine-review/events                     复查台账事件流
* POST /api/quarantine-review/scenario/seed              幂等播种 Q11/报告7 场景材料
* POST /api/quarantine-review/scenario/access-grants     原件调阅授权（迟到补传/再取得）
* POST /api/quarantine-review/scenario/reset             清空场景重练
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.services.quarantine_review import ReviewError, review_service

router = APIRouter(prefix="/api/quarantine-review", tags=["隔离复查待审"])


class SelectionIn(BaseModel):
    evidence_id: int
    certification_id: int | None = None


class VerifyIn(BaseModel):
    case_ref: str = Field(min_length=1, max_length=64)
    reviewer: str = Field(min_length=1, max_length=64)
    presented_sha256: str | None = None
    note: str | None = None


class DraftIn(BaseModel):
    case_ref: str = Field(min_length=1, max_length=64)
    reviewer: str = Field(min_length=1, max_length=64)
    selections: list[SelectionIn] = Field(min_length=1)
    note: str | None = None


class SubmitIn(BaseModel):
    case_ref: str = Field(min_length=1, max_length=64)
    reviewer: str = Field(min_length=1, max_length=64)
    selections: list[SelectionIn] = Field(min_length=1)
    receipt_no: str | None = None
    idempotency_key: str | None = None
    note: str | None = None


class ReleaseIn(BaseModel):
    reviewer: str = Field(min_length=1, max_length=64)
    selections: list[SelectionIn] = Field(min_length=1)
    receipt_no: str | None = None
    idempotency_key: str | None = None


class RecoverIn(BaseModel):
    receipt_no: str = Field(min_length=1, max_length=128)


class AccessGrantIn(BaseModel):
    evidence_id: int
    reviewer: str = Field(min_length=1, max_length=64)
    shift: str | None = None
    granted_by: str = "主管"
    reason: str = "原件调阅授权"


def _raise(error: ReviewError) -> None:
    raise HTTPException(
        status_code=error.status_code,
        detail={"error_code": error.code, "message": error.message, **error.detail},
    )


@router.get("/view", summary="隔离复查待审视图：隔离原因、释放条件、逐份依据核证状态")
def review_view(reviewer: str | None = None) -> dict[str, Any]:
    return review_service.list_view(reviewer=reviewer.strip() if reviewer else None)


@router.get("/cases/{case_ref}", summary="单个隔离办件的复查视图详情")
def case_detail(case_ref: str, reviewer: str | None = None) -> dict[str, Any]:
    try:
        return {"ok": True, "case": review_service.get_case(
            case_ref, reviewer=reviewer.strip() if reviewer else None)}
    except ReviewError as exc:
        _raise(exc)


@router.get("/evidence/{evidence_id}/original", summary="打开复查依据原件（校验班次授权与指纹）")
def original(evidence_id: int, reviewer: str) -> dict[str, Any]:
    try:
        return review_service.get_original(evidence_id, reviewer.strip())
    except ReviewError as exc:
        _raise(exc)


@router.post("/evidence/{evidence_id}/verify", summary="审核员核对原件并登记核证")
def verify(evidence_id: int, payload: VerifyIn) -> dict[str, Any]:
    try:
        return review_service.verify_evidence(
            payload.case_ref, evidence_id, payload.reviewer.strip(),
            presented_sha256=payload.presented_sha256, note=payload.note,
        )
    except ReviewError as exc:
        _raise(exc)


@router.post("/drafts", summary="保存审核员未提交草稿（不产生核证、不能替他人签收）")
def save_draft(payload: DraftIn) -> dict[str, Any]:
    try:
        return review_service.save_draft(
            payload.case_ref, payload.reviewer.strip(),
            [s.model_dump() for s in payload.selections], payload.note,
        )
    except ReviewError as exc:
        _raise(exc)


@router.get("/drafts", summary="草稿列表")
def list_drafts(case_ref: str | None = None) -> dict[str, Any]:
    view = review_service.list_view()
    drafts = [d for c in view["cases"] for d in c["drafts"]
              if case_ref is None or c["case_ref"] == case_ref]
    return {"ok": True, "drafts": drafts}


@router.post("/submit", summary="从待审视图提交复查确认，出具可凭以恢复的回执")
def submit(payload: SubmitIn) -> dict[str, Any]:
    try:
        return review_service.submit_confirmation(
            payload.case_ref, payload.reviewer.strip(),
            [s.model_dump() for s in payload.selections],
            receipt_no=payload.receipt_no, idempotency_key=payload.idempotency_key,
            note=payload.note,
        )
    except ReviewError as exc:
        _raise(exc)


@router.get("/receipts/{receipt_no}", summary="凭原回执恢复中断的复查答复")
def get_receipt(receipt_no: str) -> dict[str, Any]:
    try:
        return review_service.get_receipt(receipt_no)
    except ReviewError as exc:
        _raise(exc)


@router.post("/recover", summary="凭回执编号恢复中断的复查答复（POST 形态）")
def recover(payload: RecoverIn) -> dict[str, Any]:
    try:
        return review_service.get_receipt(payload.receipt_no.strip())
    except ReviewError as exc:
        _raise(exc)


@router.post("/cases/{case_ref}/release", summary="按本次选定的复查依据实际释放并同步重试待办")
def release(case_ref: str, payload: ReleaseIn) -> dict[str, Any]:
    try:
        return review_service.release_case(
            case_ref, payload.reviewer.strip(),
            [s.model_dump() for s in payload.selections],
            receipt_no=payload.receipt_no, idempotency_key=payload.idempotency_key,
        )
    except ReviewError as exc:
        _raise(exc)


@router.get("/retry-todos", summary="重试待办及投递队列领用状态（释放前不可领用）")
def retry_todos() -> dict[str, Any]:
    return {"ok": True, "todos": review_service.list_retry_todos()}


@router.get("/events", summary="隔离复查台账事件流")
def events(case_ref: str | None = None, limit: int = 100) -> dict[str, Any]:
    return {"ok": True, "events": review_service.list_events(case_ref, limit)}


@router.post("/scenario/seed", summary="【演练】幂等播种 Q11、报告7、R4/R7 与同号干扰证据")
def scenario_seed() -> dict[str, Any]:
    return review_service.seed_scenario()


@router.post("/scenario/access-grants", summary="【演练】登记原件调阅授权（迟到补传/重新取得）")
def access_grant(payload: AccessGrantIn) -> dict[str, Any]:
    try:
        return review_service.grant_access(
            payload.evidence_id, payload.reviewer.strip(),
            granted_by=payload.granted_by, reason=payload.reason, shift=payload.shift,
        )
    except ReviewError as exc:
        _raise(exc)


@router.post("/scenario/reset", summary="【演练】清空隔离复查场景数据")
def scenario_reset() -> dict[str, Any]:
    return review_service.reset_scenario()
