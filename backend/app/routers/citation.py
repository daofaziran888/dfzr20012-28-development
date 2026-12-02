"""可引用候选集接口：条款检索、筛选核认、凭据核验/转交、带引用采纳与审批受理。

这些路径与通用资源路由（/api/{module}）不冲突，并在路由汇总中先于资源路由注册，
使 /api/knowledge/candidates 等固定路径优先于 /api/{module}/{entry_id} 匹配。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, Field

from app.services.citation import (
    PURPOSE_HISTORICAL_REVIEW,
    CitationError,
    citation_orchestrator,
)

router = APIRouter(prefix="/api", tags=["可引用候选集"])


# ---------------------------------------------------------------------------
# 请求模型
# ---------------------------------------------------------------------------

class SearchRequest(BaseModel):
    clause: str = Field(..., description="待修合同条款原文")
    amendment: str | None = Field(default=None, description="当前改法描述")
    purpose: str | None = Field(default=PURPOSE_HISTORICAL_REVIEW, description="当前办理用途")
    reviewer: str | None = None
    contract_type: str | None = None


class ScreenRequest(BaseModel):
    case_ref: str
    stance: str | None = None
    fragment: str | None = None
    reason: str | None = None
    reviewer: str = "张法务"
    purpose: str | None = PURPOSE_HISTORICAL_REVIEW
    query_id: str | None = None
    confirm: bool = False


class VerifySelectionRequest(BaseModel):
    reviewer: str | None = None
    note: str | None = None


class TransferRequest(BaseModel):
    target_type: str = Field(..., description="接收方类型，如 内部内审 / 外部签约方")
    target_name: str
    purpose: str | None = None
    operator: str = "张法务"


class SelectionRef(BaseModel):
    selection_id: int | None = None
    case_ref: str | None = None
    stance: str | None = None
    fragment: str | None = None
    reason: str | None = None


class AdoptWithCitationsRequest(BaseModel):
    selections: list[SelectionRef]
    reviewer: str = "张法务"
    recipient: str | None = None
    recipient_type: str = "内部内审"
    purpose: str = PURPOSE_HISTORICAL_REVIEW
    query_id: str | None = None


class CorrectionNoticeRequest(BaseModel):
    case_ref: str
    notice_code: str | None = None
    notice_text: str | None = None
    operator: str = "张法务"


class PublishCorrectionRequest(BaseModel):
    new_conclusion: str
    new_version: str = "v2.0-更正后"
    issuer: str | None = None
    operator: str = "张法务"


# ---------------------------------------------------------------------------
# 检索
# ---------------------------------------------------------------------------

@router.post("/citation/search")
def search_candidates(body: SearchRequest) -> dict[str, Any]:
    return citation_orchestrator.search_candidates(
        clause=body.clause,
        amendment=body.amendment,
        purpose=body.purpose,
        reviewer=body.reviewer,
        contract_type=body.contract_type,
    )


@router.post("/citation/candidates/search")
@router.post("/knowledge/candidates")
def search_candidates_alias(body: SearchRequest) -> dict[str, Any]:
    """检索路径别名：/api/citation/candidates/search 与 POST /api/knowledge/candidates。"""
    return search_candidates(body)


@router.get("/citation/search")
def search_candidates_get(
    clause: str,
    amendment: str | None = None,
    purpose: str | None = PURPOSE_HISTORICAL_REVIEW,
    reviewer: str | None = None,
) -> dict[str, Any]:
    return citation_orchestrator.search_candidates(
        clause=clause, amendment=amendment, purpose=purpose, reviewer=reviewer
    )


@router.get("/citation/candidates")
def list_citation_candidates_get(
    clause: str,
    amendment: str | None = None,
    purpose: str | None = PURPOSE_HISTORICAL_REVIEW,
) -> dict[str, Any]:
    return citation_orchestrator.search_candidates(
        clause=clause, amendment=amendment, purpose=purpose
    )


@router.post("/knowledge/candidates/search")
def search_knowledge_candidates(body: SearchRequest) -> dict[str, Any]:
    """案例库语义化检索别名：POST /api/knowledge/candidates/search。"""
    return search_candidates(body)


@router.get("/knowledge/candidates")
def list_knowledge_candidates(
    clause: str,
    amendment: str | None = None,
    purpose: str | None = PURPOSE_HISTORICAL_REVIEW,
) -> dict[str, Any]:
    return citation_orchestrator.search_candidates(
        clause=clause, amendment=amendment, purpose=purpose
    )


@router.get("/citation/state")
def citation_state() -> dict[str, Any]:
    return {
        "ok": True,
        "detail_state": citation_orchestrator.detail_state(),
        "active_corrections": [
            citation_orchestrator._correction_brief(c)
            for c in citation_orchestrator._correction_rows()
            if c.get("status") not in ("已更正", "已撤回")
        ],
    }


# ---------------------------------------------------------------------------
# 案例详情（中断时返回结构化 503）
# ---------------------------------------------------------------------------

@router.get("/knowledge/cases/{case_ref}/detail")
def case_detail(case_ref: str) -> dict[str, Any]:
    return citation_orchestrator.get_case_detail(case_ref)


# ---------------------------------------------------------------------------
# 筛选与核认
# ---------------------------------------------------------------------------

@router.post("/citation/screen")
def screen_candidate(body: ScreenRequest) -> dict[str, Any]:
    return citation_orchestrator.screen_candidate(
        case_ref=body.case_ref,
        stance=body.stance,
        fragment=body.fragment,
        reason=body.reason,
        reviewer=body.reviewer,
        purpose=body.purpose,
        query_id=body.query_id,
        confirm=body.confirm,
    )


@router.post("/knowledge/candidates/{case_ref}/screen")
def screen_knowledge_candidate(case_ref: str, body: ScreenRequest) -> dict[str, Any]:
    body.case_ref = case_ref
    return screen_candidate(body)


@router.post("/citation/selections/{selection_id}/verify")
def verify_selection(selection_id: int, body: VerifySelectionRequest | None = None) -> dict[str, Any]:
    body = body or VerifySelectionRequest()
    selection = citation_orchestrator.verify_selection(
        selection_id, reviewer=body.reviewer, note=body.note
    )
    return {"ok": True, "selection": selection, "message": f"筛选记录 {selection_id} 已经法务作者核认"}


# ---------------------------------------------------------------------------
# 凭据核验与转交控制
# ---------------------------------------------------------------------------

@router.get("/citation/credentials/{cred_ref}")
def get_credential(cred_ref: str) -> dict[str, Any]:
    return citation_orchestrator.verify_credential(cred_ref)


@router.post("/citation/credentials/{cred_ref}/transfer")
def transfer_credential(cred_ref: str, body: TransferRequest) -> dict[str, Any]:
    """同一凭据转交：外部签约方被拒绝（200 + ok=false + 拒绝码，便于前端与测试断言）。"""
    return citation_orchestrator.transfer_credential(
        cred_ref,
        target_type=body.target_type,
        target_name=body.target_name,
        purpose=body.purpose,
        operator=body.operator,
    )


@router.post("/citation/credential/{cred_ref}/transfer")
def transfer_credential_singular(cred_ref: str, body: TransferRequest) -> dict[str, Any]:
    return transfer_credential(cred_ref, body)


# ---------------------------------------------------------------------------
# 裁判更正通知 / 详情恢复 / 更正发布
# ---------------------------------------------------------------------------

@router.post("/citation/corrections/notice")
def correction_notice(body: CorrectionNoticeRequest) -> dict[str, Any]:
    return citation_orchestrator.notify_correction(
        body.case_ref,
        notice_code=body.notice_code,
        notice_text=body.notice_text,
        operator=body.operator,
    )


@router.post("/citation/corrections/recover")
def recover_details() -> dict[str, Any]:
    return citation_orchestrator.recover_case_details()


@router.post("/citation/corrections/{case_ref}/publish")
def publish_correction(case_ref: str, body: PublishCorrectionRequest) -> dict[str, Any]:
    return citation_orchestrator.publish_correction(
        case_ref,
        body.new_conclusion,
        new_version=body.new_version,
        issuer=body.issuer,
        operator=body.operator,
    )


# ---------------------------------------------------------------------------
# 带引用采纳修正建议 → 送审批 → 受理核对
# ---------------------------------------------------------------------------

@router.post("/citation/replacements/{replacement_id}/adopt")
def adopt_with_citations(replacement_id: int, body: AdoptWithCitationsRequest) -> dict[str, Any]:
    return citation_orchestrator.adopt_with_citations(
        replacement_id,
        [ref.model_dump(exclude_none=True) for ref in body.selections],
        reviewer=body.reviewer,
        recipient=body.recipient,
        recipient_type=body.recipient_type,
        purpose=body.purpose,
        query_id=body.query_id,
    )


@router.post("/citation/approvals/{approval_id}/intake")
def intake_approval(approval_id: int) -> dict[str, Any]:
    return citation_orchestrator.intake_approval(approval_id)


@router.get("/citation/audit")
def citation_audit(limit: int = 100) -> dict[str, Any]:
    return {"ok": True, "items": citation_orchestrator.list_audit(limit=limit)}
