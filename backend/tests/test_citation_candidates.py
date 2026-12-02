"""可引用候选集业务测试：

覆盖任务场景的完整链路与三项审计结论：
1. 按待修条款检索，同次查询命中两个措辞相近案子（C2/C3），并按实际适用事实
   区分支持（C3）/反对（C4）/无法比较（C2），排名靠前不代替作者核认；
2. C3 可验引文凭据（签发人、有效用途=复核历史赔偿、完整原文、案号、版本）
   可独立核验；裁判更正通知到达后案例详情中断，但已核引文仍可立即采纳，
   引用包送原内审人员，审批可受理且采用“已核引文”，无需等详情恢复；
   更正中的旧结论不得伪造为新结论；
3. 同一凭据转给外部签约方被拒绝并留审计；内部同用途转交放行；用途越界拒绝。
"""
from __future__ import annotations

import pytest

from app.seed import (
    CURRENT_AMENDMENT_TEXT,
    HISTORICAL_REVIEW_PURPOSE,
    PENDING_CLAUSE_TEXT,
)

pytestmark = pytest.mark.usefixtures("clean_db")


# ============================================================
# 1. 条款检索 + 按实际适用事实三分类
# ============================================================

def test_search_finds_two_wording_similar_cases_and_fact_stances():
    from app.services.citation import citation_orchestrator as orch

    result = orch.search_candidates(
        clause=PENDING_CLAUSE_TEXT,
        amendment=CURRENT_AMENDMENT_TEXT,
        purpose=HISTORICAL_REVIEW_PURPOSE,
        reviewer="张法务",
    )
    assert result["ok"] is True
    refs = {c["case_ref"]: c for c in result["candidates"]}

    # 同一次查询命中 C2、C3 两个措辞相近的案子（外加事实相反的 C4）
    assert {"C2", "C3", "C4"} <= set(refs)
    assert set(result["wording_close_pair"]) == {"C2", "C3"}

    # C2 与待修条款措辞完全同模板，相似度排名第一
    assert result["candidates"][0]["case_ref"] == "C2"
    assert result["candidates"][0]["similarity"] >= refs["C3"]["similarity"]

    # 立场由实际适用事实决定，而非排名/措辞
    assert refs["C3"]["stance"] == "支持"
    assert refs["C4"]["stance"] == "反对"
    assert refs["C2"]["stance"] == "无法比较"
    assert result["candidates"][0]["stance"] == "无法比较"  # 榜首不等于支持

    # 理由必须落到具体事实
    assert "设备采购" in refs["C2"]["stance_reason"] or "实质差异" in refs["C2"]["stance_reason"]
    assert "酌减" in refs["C3"]["stance_reason"] or "一致" in refs["C3"]["stance_reason"]
    assert "相反" in refs["C4"]["stance_reason"]

    # 用途资格提示：只有 C3 的凭据覆盖“复核历史赔偿”
    assert refs["C3"]["purpose_eligible"] is True
    assert refs["C4"]["purpose_eligible"] is False
    assert refs["C2"]["credential"] is None

    # C3 自带更正中断标记，新结论为空
    assert refs["C3"]["correction"] is not None
    assert refs["C3"]["correction"]["status"] == "更正提交中"
    assert refs["C3"]["correction"]["new_conclusion"] is None


def test_empty_clause_rejected():
    from app.services.citation import CitationError, citation_orchestrator as orch

    with pytest.raises(CitationError) as exc:
        orch.search_candidates(clause="   ")
    assert exc.value.code == "EMPTY_CLAUSE"


def test_short_clause_still_recalls_wording_twins():
    """短条款查询被长度差稀释相似度时，仍应凭措辞覆盖召回 C2/C3。"""
    from app.services.citation import citation_orchestrator as orch

    result = orch.search_candidates(
        clause="违约金为合同总额50%并赔偿间接损失",
        purpose=HISTORICAL_REVIEW_PURPOSE,
        persist=False,
    )
    refs = {c["case_ref"] for c in result["candidates"]}
    assert {"C2", "C3", "C4"} <= refs


def test_state_endpoint_serializes_correction_briefs():
    from app.services.citation import citation_orchestrator as orch

    state = orch.detail_state()
    assert state["详情服务可用"] is False
    briefs = [
        orch._correction_brief(c)
        for c in orch._correction_rows()
        if c.get("status") not in ("已更正", "已撤回")
    ]
    assert briefs and briefs[0]["notice_code"] == "CORR-20261202-C3-01"
    assert briefs[0]["new_conclusion"] is None


# ============================================================
# 2. C3 可验引文凭据核验
# ============================================================

def test_c3_credential_is_verifiable_with_issuer_purpose_and_full_text():
    from app.services.citation import citation_orchestrator as orch

    report = orch.verify_credential("CRED-C3-2026-001")
    assert report["verifiable"] is True, report["checks"]
    cred = report["credential"]
    assert cred["签发人"] and "沈砚之" in cred["签发人"]
    assert cred["有效用途"] == "复核历史赔偿"
    assert "复核历史赔偿" in cred["允许用途"]
    assert cred["案号"] == "（2024）京0108民初C3号"
    assert cred["裁判版本"] == "v1.0-原裁判"
    assert len(cred["完整原文"]) > 200
    # 完整原文与案例库 C3 逐字一致，哈希可复验
    case = orch.find_case("C3")
    assert cred["完整原文"] == case["裁判原文"]
    assert report["checks"]["原文与案例库一致"] is True
    assert report["checks"]["原文哈希一致"] is True
    assert report["text_digest"].startswith("sha256:")


# ============================================================
# 3. 详情中断：详情接口不可读，但凭据仍可用
# ============================================================

def test_case_detail_outage_but_credential_still_available():
    from app.services.citation import CaseDetailUnavailable, citation_orchestrator as orch

    state = orch.detail_state()
    assert state["详情服务可用"] is False

    with pytest.raises(CaseDetailUnavailable) as exc:
        orch.get_case_detail("C3")
    assert exc.value.code == "CASE_DETAIL_UNAVAILABLE"
    assert "详情暂时读不到" in exc.value.message

    # 凭据核验不依赖详情服务
    report = orch.verify_credential("CRED-C3-2026-001")
    assert report["verifiable"] is True


# ============================================================
# 4. 筛选必须经法务作者核认，排名/系统分类不能代替核认
# ============================================================

def test_screen_then_verify_required_before_adoption():
    from app.services.citation import CitationError, citation_orchestrator as orch

    screened = orch.screen_candidate(
        "C3",
        stance="支持",
        fragment="法院酌定违约金调整为合同总额的20%，且以不超过实际损失的1.3倍为限；间接损失不予支持。",
        reason="C3 为历史赔偿复核同类事实，裁判方向与本次改法一致。",
        reviewer="张法务",
        purpose=HISTORICAL_REVIEW_PURPOSE,
        confirm=False,
    )
    sel = screened["selection"]
    assert sel["核认状态"] == "待核认"
    assert sel["status"] == "待核认"

    # 未核认直接采纳 → 拒绝
    with pytest.raises(CitationError) as exc:
        orch.adopt_with_citations(
            4, [{"selection_id": sel["id"]}], reviewer="张法务"
        )
    assert exc.value.code == "SELECTION_NOT_VERIFIED"

    verified = orch.verify_selection(sel["id"], reviewer="张法务")
    assert verified["核认状态"] == "已核认"
    assert verified["核认人"] == "张法务"


# ============================================================
# 5. 高潮场景：详情中断时立即采纳带 C3 已审引文的 REPL-0004
#    → 收件人=原内审人员 → 审批可受理 → 采用已核引文
# ============================================================

def test_adopt_c3_verified_citation_during_outage_approval_accepted():
    from app.services.approval import ApprovalService
    from app.services.citation import citation_orchestrator as orch
    from app.store import store

    # 法务先筛选并核认 C3 支持片段
    screened = orch.screen_candidate(
        "C3",
        stance="支持",
        fragment="酌定违约金调整为合同总额20%，且以实际损失1.3倍为限；间接损失及预期利益不予支持。",
        reason="C3 适用事实与本次历史赔偿复核改法同构：同条款（50%+间接/预期利益）、"
               "同用途（历史赔偿台账核对），法院酌减并排除间接损失，支持当前改法。",
        reviewer="张法务",
        purpose=HISTORICAL_REVIEW_PURPOSE,
        confirm=True,
    )
    sel_id = screened["selection"]["id"]

    # 案例详情仍中断；法务立即采纳已准备好的 REPL-0004，收件人沿用原内审人员
    outcome = orch.adopt_with_citations(
        4,
        [{"selection_id": sel_id}],
        reviewer="张法务",
        recipient="张法务",
        recipient_type="内部内审",
        purpose=HISTORICAL_REVIEW_PURPOSE,
    )
    assert outcome["ok"] is True, outcome
    package = outcome["package"]
    intake = outcome["intake"]

    # 引用包把案号、裁判原文、适用理由送给审批
    assert package["证据用途"] == "复核历史赔偿"
    assert package["收件人"] == "张法务"  # REPL-0004 的原内审人员
    assert package["引用条数"] == 1
    cite = package["citations"][0]
    assert cite["case_ref"] == "C3"
    assert cite["case_number"] == "（2024）京0108民初C3号"
    assert cite["judgment_version"] == "v1.0-原裁判"
    assert cite["issuer"] and "沈砚之" in cite["issuer"]
    assert len(cite["original_text"]) > 200  # 完整原文
    assert "适用事实与本次历史赔偿复核改法同构" in cite["application_reason"]
    assert cite["citation_basis"] == "已核引文"
    assert cite["purpose"] == "复核历史赔偿"
    # 更正提示随引用范围保留：引用的是原裁判版本，不是伪造的新结论
    assert cite["correction"]["status"] == "更正提交中"
    assert "原裁判版本" in cite["version_nature"]
    assert cite["correction"]["new_conclusion"] is None

    # 审批节点生成，收件人是原内审人员
    approval = outcome["approval"]
    assert approval["_replacement_id"] == 4
    assert approval["审批人"] == "张法务"
    assert approval["收件人"] == "张法务"
    assert approval["_citation_package_id"] == package["id"]

    # 受理核对结论：可以受理，依据是已核引文，无需等详情恢复
    assert intake["can_accept"] is True
    assert intake["decision"] == "受理"
    assert intake["citation_basis"] == "已核引文"
    assert intake["detail_service_available"] is False
    failed = [c for c in intake["checks"] if c["blocking"] and not c["passed"]]
    assert failed == []
    check_codes = {c["code"] for c in intake["checks"]}
    assert {
        "case_number_version_checkable",
        "credential_verified",
        "purpose_within_scope",
        "recipient_is_internal_reviewer",
        "correction_no_forgery",
        "scope_snapshot_complete",
    } <= check_codes

    # 审批行落了受理状态与报告
    saved_approval = store.find("approval", approval["id"])
    assert saved_approval["受理状态"] == "已受理"
    assert saved_approval["受理报告"]["decision"] == "受理"
    assert "已核引文" in saved_approval["受理结论"]

    # 走通用审批动作“受理”同样成立（幂等核对）
    entry, message = ApprovalService().run_action(approval["id"], "受理")
    assert entry is not None
    assert "受理" in message

    # 审批通过后仍触发签章，且签章备注保留引用包范围
    entry2, msg2 = ApprovalService().run_action(approval["id"], "审批通过")
    assert entry2 is not None, msg2
    stamps = [s for s in store.rows("stamp") if s.get("_approval_id") == approval["id"]]
    assert len(stamps) == 1
    assert stamps[0]["签章类型"] == "合同专用章"


# ============================================================
# 6. 用途范围：C4 反对片段可筛选，但不能用于“复核历史赔偿”送审
# ============================================================

def test_opposing_c4_screenable_but_purpose_scope_blocks_adoption():
    from app.services.citation import CitationError, citation_orchestrator as orch

    screened = orch.screen_candidate(
        "C4",
        stance="反对",
        fragment="法院对调减违约金请求不予支持，判决按合同总金额50%支付并赔偿约定范围内损失。",
        reason="C4 事实相近但裁判方向相反，可作为反对当前改法的风险片段。",
        reviewer="张法务",
        purpose="一般条款审查参考",
        confirm=True,
    )
    assert screened["selection"]["立场"] == "反对"

    # 把 C4 放进“复核历史赔偿”引用包 → 用途越界，采纳被拒
    with pytest.raises(CitationError) as exc:
        orch.adopt_with_citations(
            4, [{"selection_id": screened["selection"]["id"]}],
            reviewer="张法务", purpose=HISTORICAL_REVIEW_PURPOSE,
        )
    assert exc.value.code == "PURPOSE_NOT_ALLOWED"


# ============================================================
# 7. 更正旧结论不得伪造为新结论；恢复+发布后才更新版本
# ============================================================

def test_correction_guard_and_recovery_publish_flow():
    from app.services.citation import CitationError, citation_orchestrator as orch

    # 中断期间不能发布“更正后新结论”
    with pytest.raises(CitationError) as exc:
        orch.publish_correction("C3", "更正后：违约金酌减至合同总额18%。")
    assert exc.value.code == "DETAIL_STILL_UNAVAILABLE"

    # 空新结论也不允许
    orch.recover_case_details()
    with pytest.raises(CitationError) as exc2:
        orch.publish_correction("C3", "   ")
    assert exc2.value.code == "NEW_CONCLUSION_REQUIRED"

    # 恢复后发布更正：旧结论留痕，当前版本切换为新版本
    published = orch.publish_correction(
        "C3",
        "更正后结论：违约金调整为合同总额18%，并以实际损失1.3倍为限；其余判项维持。",
        new_version="v2.0-更正后",
        issuer="沈砚之",
    )
    assert published["ok"] is True
    case = orch.find_case("C3")
    assert case["裁判版本"] == "v2.0-更正后"
    assert "18%" in case["裁判结果"]
    assert "酌减违约金至合同总额20%" in case["旧裁判结论留痕"]  # 旧结论保留，未被覆盖销毁
    correction = orch.active_correction("C3")
    assert correction is None  # 已更正，不再是活动更正
    detail = orch.get_case_detail("C3")
    assert detail["detail_readable"] is True


def test_tampered_corrected_version_citation_fails_intake_guard():
    """构造一条把更正中旧结论标成“新结论版本”的引用包，受理必须拦截。"""
    from app.services.citation import citation_orchestrator as orch
    from app.store import store

    outcome = orch.adopt_with_citations(
        4,
        [{"case_ref": "C3", "stance": "支持",
          "fragment": "C3 原裁判支持酌减改法。",
          "reason": "事实一致。"}],
        reviewer="张法务",
        recipient="张法务",
    )
    package_id = outcome["package_id"]
    approval_id = outcome["approval"]["id"]

    # 篡改引用包：把 C3 引用版本伪造成更正后版本并塞入“新结论”
    with store.edit("citation_package"):
        for pkg in store.rows("citation_package"):
            if pkg["id"] == package_id:
                pkg["citations"][0]["judgment_version"] = "v2.0-更正后"
                pkg["citations"][0]["version_nature"] = "更正后新结论"
                pkg["citations"][0]["correction"]["new_conclusion"] = "伪造的新结论"
    report = orch.intake_approval(approval_id)
    assert report["can_accept"] is False
    assert report["decision"] == "不予受理"
    codes = {b["code"] for b in report["blockers"]}
    assert "correction_no_forgery" in codes


# ============================================================
# 8. 同一凭据转给外部签约方必须拒绝；内部同用途放行；用途越界拒绝
# ============================================================

def test_credential_transfer_to_external_party_refused_and_audited():
    from app.services.citation import citation_orchestrator as orch
    from app.store import store

    # 8.1 同一 C3 凭据转给外部签约方（深圳数据通信息技术有限公司是种子签约方）
    denied = orch.transfer_credential(
        "CRED-C3-2026-001",
        target_type="外部签约方",
        target_name="深圳数据通信息技术有限公司",
        purpose=HISTORICAL_REVIEW_PURPOSE,
        operator="张法务",
    )
    assert denied["ok"] is False
    assert denied["allowed"] is False
    assert denied["code"] == "CREDENTIAL_EXTERNAL_TRANSFER_DENIED"
    assert "复核历史赔偿" in denied["message"]
    assert "外部签约方" in denied["message"]
    assert "深圳数据通信息技术有限公司" in denied["message"]
    assert denied["audit"]["决策"] == "拒绝"

    # 拒绝后凭据仍为有效、未被复制/停用
    cred = orch.find_credential("CRED-C3-2026-001")
    assert cred["凭据状态"] == "有效"

    # 审计日志留有拒绝记录
    audits = orch.list_audit()
    assert any(a["决策"] == "拒绝" and a["凭据编号"] == "CRED-C3-2026-001"
               and "外部签约方" in a["接收方类型"] for a in audits)

    # 8.2 同一凭据、同一用途转给原内审人员（内部）→ 放行并留允许审计
    allowed = orch.transfer_credential(
        "CRED-C3-2026-001",
        target_type="内部内审",
        target_name="张法务",
        purpose=HISTORICAL_REVIEW_PURPOSE,
        operator="张法务",
    )
    assert allowed["ok"] is True
    assert allowed["allowed"] is True
    assert allowed["code"] == "TRANSFER_ALLOWED"
    assert allowed["audit"]["决策"] == "允许"

    # 8.3 内部接收方但用途超出凭据范围 → 拒绝
    out_of_scope = orch.transfer_credential(
        "CRED-C3-2026-001",
        target_type="内部法务",
        target_name="张法务",
        purpose="对外举证",
        operator="张法务",
    )
    assert out_of_scope["ok"] is False
    assert out_of_scope["code"] == "CREDENTIAL_PURPOSE_OUT_OF_SCOPE"

    # 8.4 通用审计模块可查到记录
    audit_rows = store.rows("citation_audit")
    assert len(audit_rows) >= 3


# ============================================================
# 9. 通用资源路由服务注册完整（模块可被统一资源接口分派）
# ============================================================

def test_new_modules_registered_in_service_registry():
    from app.services import SERVICES

    for key in ("citation_selection", "citation_credential", "case_correction",
                "citation_package", "citation_audit", "citation_query"):
        assert key in SERVICES, f"缺少注册模块 {key}"
        rows, total = SERVICES[key].list_entries(page=1, size=10)
        assert total >= 0


def test_knowledge_service_exposes_candidate_workflow():
    """案例库服务本身即候选集入口：检索→核认→采纳→受理，全程走 KnowledgeService。"""
    from app.services.knowledge import KnowledgeService

    ks = KnowledgeService()
    result = ks.search_candidates(
        clause=PENDING_CLAUSE_TEXT,
        amendment=CURRENT_AMENDMENT_TEXT,
        purpose=HISTORICAL_REVIEW_PURPOSE,
        reviewer="张法务",
    )
    assert {c["case_ref"]: c["stance"] for c in result["candidates"]}["C3"] == "支持"

    screened = ks.screen_candidate(
        "C3", stance="支持", reviewer="张法务",
        fragment="酌减至合同总额20%，排除间接损失。",
        reason="事实同构、方向一致。", purpose=HISTORICAL_REVIEW_PURPOSE, confirm=True,
    )
    outcome = ks.adopt_with_citations(
        4, [{"selection_id": screened["selection"]["id"]}],
        reviewer="张法务", recipient="张法务", purpose=HISTORICAL_REVIEW_PURPOSE,
    )
    assert outcome["intake"]["decision"] == "受理"
    assert outcome["intake"]["citation_basis"] == "已核引文"

    denied = ks.transfer_citation_credential(
        "CRED-C3-2026-001",
        target_type="外部签约方", target_name="外部签约方-某公司",
        purpose=HISTORICAL_REVIEW_PURPOSE,
    )
    assert denied["ok"] is False and denied["code"] == "CREDENTIAL_EXTERNAL_TRANSFER_DENIED"
