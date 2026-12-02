"""案例库领域服务：字段、状态和动作来自业务配置，数据处理骨架由基类复用。

可引用候选集能力（按待修条款检索、事实立场分类、凭据核验、筛选核认、
带引用采纳与审批受理）的用例编排位于 ``app.services.citation``，
这里以薄委托方式挂到案例库服务上，使 ``KnowledgeService`` 同时是
“案例库 + 可引用候选集”的统一入口。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService


class KnowledgeService(BaseModuleService):
    MODULE = "knowledge"
    ENTITY = "案例"
    OPERATION_TERM = "收录案例"
    ACTION_HOLD = None
    LIST_FIELDS = ["案例名称", "案由分类", "裁判结果", "收录日期", "登记编号", "负责人", "生效版本", "备注说明"]
    REQUIRED_FIELDS = ["案例名称", "案由分类", "裁判结果"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"收录案例": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    # ----- 可引用候选集委托（实现见 app.services.citation） -----

    @staticmethod
    def _citation():
        from app.services.citation import citation_orchestrator

        return citation_orchestrator

    def search_candidates(self, **kwargs: Any) -> dict[str, Any]:
        """按待修合同条款检索可引用候选集（支持 clause/amendment/purpose 等参数）。"""
        return self._citation().search_candidates(**kwargs)

    def search_citation_candidates(self, clause: str, **kwargs: Any) -> dict[str, Any]:
        """``search_candidates`` 的语义化别名。"""
        return self._citation().search_candidates(clause=clause, **kwargs)

    def get_case_detail(self, case_ref: str | int) -> dict[str, Any]:
        """读取案例详情；裁判更正中断期间抛出 CaseDetailUnavailable。"""
        return self._citation().get_case_detail(case_ref)

    def verify_citation_credential(self, cred_ref: str | int) -> dict[str, Any]:
        return self._citation().verify_credential(cred_ref)

    def screen_candidate(self, case_ref: str, **kwargs: Any) -> dict[str, Any]:
        return self._citation().screen_candidate(case_ref, **kwargs)

    def verify_citation_selection(self, selection_id: int, **kwargs: Any) -> dict[str, Any]:
        return self._citation().verify_selection(selection_id, **kwargs)

    def transfer_citation_credential(self, cred_ref: str | int, **kwargs: Any) -> dict[str, Any]:
        return self._citation().transfer_credential(cred_ref, **kwargs)

    def adopt_with_citations(self, replacement_id: int, selection_refs: list[dict[str, Any]], **kwargs: Any) -> dict[str, Any]:
        return self._citation().adopt_with_citations(replacement_id, selection_refs, **kwargs)

    def intake_citation_approval(self, approval_id: int) -> dict[str, Any]:
        return self._citation().intake_approval(approval_id)
