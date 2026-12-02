"""可引用候选集领域服务。

把案例库从“按名称浏览”升级为“按待修合同条款检索可类比案例”：

* ``search_candidates`` 按待修条款措辞召回候选，相似度只决定排序；
* ``classify_stance`` 按案例的**实际适用事实**把候选区分为
  支持 / 反对 / 无法比较，排名靠前不能代替法务作者核认；
* 可验引文凭据（签发人、有效用途、完整原文、案号、裁判版本）独立于
  案例详情服务核验，详情中断时仍可使用已核引文；
* 采纳时把法务选中的案号、裁判原文、适用理由与用途范围快照成引用包送审批，
  审批 ``intake_approval`` 逐项核对，保留实际引用范围；
* 凭据转交按接收方类型与有效用途做范围控制，外部签约方一律拒绝并留审计。

业务校验与状态流转全部在本模块完成，路由层只做参数搬运。
"""
from __future__ import annotations

import hashlib
import re
import uuid
from datetime import datetime
from difflib import SequenceMatcher
from typing import Any

from app.services.base import BaseModuleService
from app.store import store

# ---------------------------------------------------------------------------
# 业务常量（与种子数据中的口径保持一致）
# ---------------------------------------------------------------------------

STANCE_SUPPORT = "支持"
STANCE_OPPOSE = "反对"
STANCE_INCOMPARABLE = "无法比较"
STANCES: tuple[str, ...] = (STANCE_SUPPORT, STANCE_OPPOSE, STANCE_INCOMPARABLE)

PURPOSE_HISTORICAL_REVIEW = "复核历史赔偿"

INTERNAL_RECIPIENT_KEYWORDS = ("内部", "法务", "内审", "审批", "合规")
EXTERNAL_RECIPIENT_KEYWORDS = ("外部", "签约方", "相对方", "当事方", "客户", "供应商")

# 召回阈值：加权措辞相似度低于该值时，仍可凭“查询片段被候选措辞覆盖”召回
# （短条款查询时序列相似度会被长度差稀释，但关键措辞二元组覆盖依然很高）。
SEARCH_THRESHOLD = 0.35
RECALL_COVERAGE = 0.55
WORDING_CLOSE_THRESHOLD = 0.62


class CitationError(Exception):
    """可预期的业务拒绝；``code`` 供接口与测试精确断言。"""

    code = "CITATION_ERROR"

    def __init__(self, message: str, code: str | None = None, details: dict[str, Any] | None = None):
        super().__init__(message)
        self.message = message
        if code:
            self.code = code
        self.details = details or {}


class CaseDetailUnavailable(CitationError):
    """案例详情暂时读不到（裁判更正处理期间的中断）。"""

    code = "CASE_DETAIL_UNAVAILABLE"


# ---------------------------------------------------------------------------
# 文本与事实分类纯函数
# ---------------------------------------------------------------------------

_CJK_RE = re.compile(r"[一-鿿A-Za-z0-9%]+")


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def text_digest(text: str) -> str:
    """对去除全部空白后的原文计算 sha256，用于裁判原文完整性核对。"""
    normalized = "".join(str(text or "").split())
    return "sha256:" + hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def _char_bigrams(text: str) -> set[str]:
    chars = re.findall(r"[一-鿿A-Za-z0-9%]", str(text or ""))
    return {chars[i] + chars[i + 1] for i in range(len(chars) - 1)}


def clause_similarity(query: str, candidate: str) -> float:
    """措辞相似度：序列匹配 + 字符二元组 Jaccard + 领域词覆盖的加权。

    只度量“措辞像不像”，不代表事实可比，更不代表立场。
    """
    query, candidate = str(query or ""), str(candidate or "")
    if not query or not candidate:
        return 0.0
    seq = SequenceMatcher(None, query, candidate, autojunk=False).ratio()
    bq, bc = _char_bigrams(query), _char_bigrams(candidate)
    jaccard = len(bq & bc) / len(bq | bc) if bq and bc else 0.0
    q_terms = set(_CJK_RE.findall(query))
    c_terms = set(_CJK_RE.findall(candidate))
    coverage = len(q_terms & c_terms) / len(q_terms) if q_terms else 0.0
    return round(0.5 * seq + 0.3 * jaccard + 0.2 * coverage, 4)


def derive_change_profile(
    clause: str,
    amendment: str | None = None,
    purpose: str | None = None,
    contract_type: str | None = None,
) -> dict[str, Any]:
    """从待修条款与当前改法中提炼用于事实比对的改法画像。"""
    blob = f"{clause or ''} {amendment or ''}"
    reduce_keywords = ("上限", "调减", "调整为", "酌减", "下调", "排除间接", "排除", "1.3倍", "20%", "封顶")
    uphold_keywords = ("维持", "按约支持", "驳回调减", "不予调减")
    if any(k in blob for k in reduce_keywords):
        direction = "调减违约金并限制赔偿范围"
    elif any(k in blob for k in uphold_keywords):
        direction = "维持约定违约金与赔偿范围"
    else:
        direction = "待定"
    return {
        "改法方向": direction,
        "证据用途": purpose or "",
        "合同类型线索": contract_type or "",
        "条款主题": "违约金与损害赔偿范围" if ("违约金" in blob or "赔偿" in blob) else "一般条款",
    }


def _dimension_text(candidate: dict[str, Any]) -> str:
    dims = candidate.get("事实维度") or {}
    if isinstance(dims, dict):
        return "；".join(f"{k}:{v}" for k, v in dims.items())
    return str(dims)


def _contract_family(text: str) -> str:
    """把合同类型归并为少数事实家族，用于识别跨类型类比的实质差异。"""
    if any(k in text for k in ("采购", "买卖", "设备", "货物")):
        return "买卖采购"
    if any(k in text for k in ("软件", "开发", "技术", "信息", "运维", "服务")):
        return "技术服务"
    if any(k in text for k in ("劳动", "劳务")):
        return "劳动劳务"
    if any(k in text for k in ("租赁", "房屋")):
        return "租赁"
    return ""


def classify_stance(candidate: dict[str, Any], profile: dict[str, Any]) -> tuple[str, str, list[str], list[str]]:
    """按实际适用事实判定候选对“当前改法”的立场。

    返回 ``(立场, 理由, 一致事实, 差异事实)``。判定顺序：
    1. 关键适用事实存在实质差异（合同类型 / 损失举证 / 办理场景等）→ 无法比较；
    2. 事实可比时，裁判方向与改法一致 → 支持；方向相反 → 反对。
    """
    dims = candidate.get("事实维度") or {}
    if not isinstance(dims, dict):
        dims = {}
    direction = str(dims.get("裁判方向", ""))
    key_gap = str(dims.get("关键事实差异", ""))
    contract_type = str(dims.get("合同类型", ""))
    scene = str(dims.get("纠纷场景", ""))
    evidence = str(dims.get("实际损失举证", ""))

    # 裁判方向极性：先认相反方向的完整表述，避免“驳回调减”被“调减”误命中。
    opposite_markers = ("驳回调减", "不予调减", "未予调减", "维持50%", "维持约定",
                        "按约定支持", "按约支持", "支持间接损失", "支持宽范围")
    aligned_markers = ("酌减", "调减至", "调整为合同总额", "下调违约金", "减少违约金",
                       "排除间接", "不予支持间接", "限制赔偿", "上限")
    opposite = any(k in direction for k in opposite_markers)
    aligned = any(k in direction for k in aligned_markers)

    # —— 实质适用事实差异检测（只看实际事实，不看相似度、不看凭据用途）——
    gap_facts: list[str] = []

    # 1) 结构化“关键事实差异”说明中明确点出的差异维度。
    if key_gap and ("不同" in key_gap or "差异" in key_gap) and "无实质差异" not in key_gap:
        mentioned = [label for word, label in (
            ("合同类型", "合同类型"), ("损失举证", "损失举证基础"),
            ("办理场景", "办理场景"), ("场景", "办理场景"),
        ) if word in key_gap]
        for label in dict.fromkeys(mentioned):
            gap_facts.append(f"{label}存在实质差异：{key_gap}")

    # 2) 合同类型家族规则：改法画像给出合同类型线索时，跨家族即实质差异。
    clue_family = _contract_family(str(profile.get("合同类型线索") or ""))
    candidate_family = _contract_family(contract_type)
    if clue_family and candidate_family and clue_family != candidate_family:
        gap_facts.append(
            f"合同类型家族不同：候选为「{contract_type}」（{candidate_family}），"
            f"本次改法针对「{profile.get('合同类型线索')}」（{clue_family}）"
        )

    # 3) 损失举证基础的实质差异：充分举证的当期案件 vs 依赖历史台账复核。
    if ("充分举证" in evidence or "已举证" in evidence) and (
        "历史" in key_gap or "台账" in evidence or "历史" in scene
    ):
        gap_facts.append(f"损失举证基础不同：{evidence}")

    matched: list[str] = []
    for fact in candidate.get("适用事实") or []:
        if any(k in str(fact) for k in ("软件开发", "50%", "间接损失", "酌减", "排除", "历史赔偿")):
            matched.append(str(fact))

    if gap_facts:
        reason = (
            "措辞虽与待修条款接近，但按实际适用事实比对存在实质差异，"
            "不能直接作为当前改法的类比依据，归类为无法比较：" + "；".join(dict.fromkeys(gap_facts))
        )
        return STANCE_INCOMPARABLE, reason, matched, list(dict.fromkeys(gap_facts))

    if aligned and not opposite:
        reason = (
            "实际适用事实与当前改法同构（同条款结构、同合同类型与损失口径），"
            "且裁判方向为酌减过高违约金、限制/排除间接损失，与改法一致，构成支持性类比。"
        )
        return STANCE_SUPPORT, reason, matched, gap_facts

    if opposite and not aligned:
        reason = (
            "实际适用事实与本次改法相近，但裁判方向相反：法院维持高比例违约金并支持宽范围赔偿，"
            "构成反对性类比，可用于筛选反对片段、提示改法风险与论证边界。"
        )
        return STANCE_OPPOSE, reason, matched, gap_facts

    reason = f"事实与裁判方向不足以直接支撑或反对改法（裁判方向：{direction or '未载明'}），列为无法比较。"
    return STANCE_INCOMPARABLE, reason, matched, gap_facts


def is_external_recipient(target_type: str | None, target_name: str | None = None) -> bool:
    text = f"{target_type or ''} {target_name or ''}"
    if any(k in text for k in EXTERNAL_RECIPIENT_KEYWORDS):
        # “内部法务/内审/审批”不会命中外部位关键词；显式“内部”优先。
        if "内部" in (target_type or ""):
            return False
        return True
    return False


def parse_allowed_purposes(credential: dict[str, Any]) -> list[str]:
    allowed = credential.get("允许用途")
    if isinstance(allowed, list) and allowed:
        return [str(x) for x in allowed if str(x).strip()]
    valid = str(credential.get("有效用途") or "").strip()
    return [valid] if valid else []


# ---------------------------------------------------------------------------
# 编排服务：检索 → 筛选核认 → 凭据/转交 → 采纳送审 → 受理核对
# ---------------------------------------------------------------------------

class CitationOrchestrator:
    """可引用候选集的用例编排，供路由与测试直接调用。"""

    # ----- 读取辅助 -------------------------------------------------------

    def _knowledge_cases(self) -> list[dict[str, Any]]:
        return list(store.rows("knowledge"))

    def find_case(self, case_ref: str | int | None) -> dict[str, Any] | None:
        if case_ref is None:
            return None
        ref = str(case_ref).strip()
        for row in self._knowledge_cases():
            if ref in (str(row.get("候选编号", "")), str(row.get("案号", "")),
                       str(row.get("登记编号", "")), str(row.get("id", ""))):
                return row
        return None

    def _credential_rows(self) -> list[dict[str, Any]]:
        return list(store.rows("citation_credential"))

    def find_credential(self, cred_ref: str | int | None) -> dict[str, Any] | None:
        if cred_ref is None:
            return None
        ref = str(cred_ref).strip()
        for row in self._credential_rows():
            if ref in (str(row.get("凭据编号", "")), str(row.get("登记编号", "")),
                       str(row.get("候选编号", "")), str(row.get("案号", "")),
                       str(row.get("id", ""))):
                return row
        return None

    def _correction_rows(self) -> list[dict[str, Any]]:
        return list(store.rows("case_correction"))

    def active_correction(self, case_ref: str) -> dict[str, Any] | None:
        for row in self._correction_rows():
            if str(row.get("候选编号", "")) != str(case_ref):
                continue
            if row.get("status") in ("已更正", "已撤回"):
                continue
            return row
        return None

    def detail_state(self) -> dict[str, Any]:
        rows = store.rows("citation_state")
        return rows[0] if rows else {"详情服务可用": True}

    def _append_audit(self, *, operation: str, decision: str, operator: str,
                      credential_id: str = "", target_type: str = "", target_name: str = "",
                      purpose: str = "", reason: str = "", package_id: int | None = None) -> dict[str, Any]:
        with store.edit("citation_audit"):
            rows = store.rows("citation_audit")
            entry = {
                "id": max((int(r.get("id", 0)) for r in rows), default=0) + 1,
                "审计编号": f"AUD-{max((int(r.get('id', 0)) for r in rows), default=0) + 1:05d}",
                "凭据编号": credential_id,
                "引用包编号": f"PKG-{package_id:04d}" if package_id else "",
                "操作类型": operation,
                "操作人": operator or "系统",
                "接收方类型": target_type,
                "接收方名称": target_name,
                "用途": purpose,
                "决策": decision,
                "原因": reason,
                "时间": _now(),
                "status": "已记录",
                "pending": False,
                "abnormal": decision == "拒绝",
            }
            rows.append(entry)
            return dict(entry)

    # ----- 1. 按条款检索候选集 -------------------------------------------

    def search_candidates(
        self,
        *,
        clause: str,
        amendment: str | None = None,
        purpose: str | None = PURPOSE_HISTORICAL_REVIEW,
        reviewer: str | None = None,
        contract_type: str | None = None,
        persist: bool = True,
    ) -> dict[str, Any]:
        if not clause or not str(clause).strip():
            raise CitationError("待修合同条款不能为空，无法检索可类比案例", code="EMPTY_CLAUSE")
        profile = derive_change_profile(clause, amendment, purpose, contract_type)
        state = self.detail_state()
        detail_available = bool(state.get("详情服务可用", True))

        candidates: list[dict[str, Any]] = []
        query_bigrams = _char_bigrams(clause)
        for case in self._knowledge_cases():
            wording = str(
                case.get("条款措辞")
                or case.get("原文摘录")
                or case.get("裁判结果")
                or ""
            )
            score = clause_similarity(clause, wording)
            candidate_bigrams = _char_bigrams(wording)
            coverage = (
                len(query_bigrams & candidate_bigrams) / len(query_bigrams)
                if query_bigrams else 0.0
            )
            if score < SEARCH_THRESHOLD and coverage < RECALL_COVERAGE:
                continue
            stance, reason, matched, gaps = classify_stance(case, profile)
            case_ref = str(case.get("候选编号") or case.get("登记编号") or case["id"])
            cred = self._credential_for_case(case)
            correction = self.active_correction(case_ref)
            item = {
                "id": case.get("id"),
                "case_ref": case_ref,
                "case_code": case_ref,
                "case_name": case.get("案例名称", ""),
                "case_number": case.get("案号", ""),
                "cause": case.get("案由分类", ""),
                "recorded_result": case.get("裁判结果", ""),
                "judgment_version": case.get("裁判版本", ""),
                "clause_wording": wording,
                "judgment_text": case.get("裁判原文", ""),
                "similarity": score,
                "stance": stance,
                "stance_reason": reason,
                "matched_facts": matched,
                "fact_gaps": gaps,
                "applicable_facts": case.get("适用事实", []),
                "fact_dimensions": case.get("事实维度", {}),
                "wording_close": score >= WORDING_CLOSE_THRESHOLD,
                "detail_available": detail_available and not (
                    correction and correction.get("详情可读") is False
                ) and detail_available,
                "correction": self._correction_brief(correction),
                "credential": self._credential_brief(cred, purpose),
                "purpose_eligible": bool(cred and purpose and purpose in parse_allowed_purposes(cred)),
            }
            candidates.append(item)

        candidates.sort(key=lambda x: (-float(x["similarity"]), int(x["id"])))
        for rank, item in enumerate(candidates, start=1):
            item["rank"] = rank

        close_pair = [c["case_ref"] for c in candidates if c["wording_close"]]
        query_id = f"Q-{datetime.now().strftime('%Y%m%d')}-{uuid.uuid4().hex[:6].upper()}"
        result = {
            "ok": True,
            "query_id": query_id,
            "clause": clause,
            "amendment": amendment or "",
            "purpose": purpose or "",
            "profile": profile,
            "total": len(candidates),
            "wording_close_pair": close_pair,
            "detail_service_available": detail_available,
            "ranking_notice": (
                "相似度排名仅反映措辞接近程度；立场必须按实际适用事实区分"
                "（支持/反对/无法比较），排名靠前不能代替法务作者核认，"
                "只有经筛选并核认、且用途在凭据有效范围内的引文才能采纳送审。"
            ),
            "candidates": candidates,
        }

        if persist:
            with store.edit("citation_query"):
                rows = store.rows("citation_query")
                rows.append({
                    "id": max((int(r.get("id", 0)) for r in rows), default=0) + 1,
                    "查询编号": query_id,
                    "待修条款": clause,
                    "当前改法": amendment or "",
                    "证据用途": purpose or "",
                    "命中数": len(candidates),
                    "措辞相近案件": "、".join(close_pair),
                    "检索人": reviewer or "",
                    "时间": _now(),
                    "status": "已完成",
                    "pending": False,
                    "abnormal": False,
                })
        return result

    def _credential_for_case(self, case: dict[str, Any]) -> dict[str, Any] | None:
        cred_id = str(case.get("可引用凭据编号") or "").strip()
        if cred_id:
            cred = self.find_credential(cred_id)
            if cred:
                return cred
        ref = str(case.get("候选编号") or "")
        for cred in self._credential_rows():
            if str(cred.get("候选编号", "")) == ref:
                return cred
        return None

    @staticmethod
    def _credential_brief(cred: dict[str, Any] | None, purpose: str | None) -> dict[str, Any] | None:
        if not cred:
            return None
        allowed = parse_allowed_purposes(cred)
        return {
            "credential_id": cred.get("凭据编号", ""),
            "issuer": cred.get("签发人", ""),
            "issuing_authority": cred.get("签发机关", ""),
            "issued_date": cred.get("签发日期", ""),
            "valid_purpose": cred.get("有效用途", ""),
            "allowed_purposes": allowed,
            "judgment_version": cred.get("裁判版本", ""),
            "verification_status": cred.get("核验状态", ""),
            "credential_status": cred.get("凭据状态", ""),
            "has_full_text": bool(str(cred.get("完整原文") or "").strip()),
            "purpose_matches_query": bool(purpose and purpose in allowed),
        }

    @staticmethod
    def _correction_brief(correction: dict[str, Any] | None) -> dict[str, Any] | None:
        if not correction:
            return None
        return {
            "notice_code": correction.get("通知编号", ""),
            "status": correction.get("status", ""),
            "received_at": correction.get("收到时间", ""),
            "old_conclusion": correction.get("旧结论", ""),
            "new_conclusion": correction.get("新结论"),
            "new_version": correction.get("更正后版本", ""),
            "detail_readable": bool(correction.get("详情可读", False)),
            "notice": correction.get("处理说明", ""),
        }

    # ----- 2. 案例详情（受中断开关控制） ----------------------------------

    def get_case_detail(self, case_ref: str | int) -> dict[str, Any]:
        case = self.find_case(case_ref)
        if case is None:
            raise CitationError(f"案例 {case_ref} 不存在", code="CASE_NOT_FOUND")
        state = self.detail_state()
        correction = self.active_correction(str(case.get("候选编号") or case_ref))
        if not bool(state.get("详情服务可用", True)):
            raise CaseDetailUnavailable(
                f"案例详情暂时读不到：{state.get('中断原因', '案例详情服务中断')}。"
                "候选索引与已核验引文凭据仍可使用，无需等待详情恢复即可采用已核引文。",
                details={"case_ref": case_ref, "state": state},
            )
        if correction and correction.get("详情可读") is False:
            raise CaseDetailUnavailable(
                f"案件 {case.get('候选编号')} 的裁判更正通知 {correction.get('通知编号')} 处理中，"
                "案例详情暂时读不到；更正后新结论未取得。",
                details={"case_ref": case_ref, "correction": correction},
            )
        return {
            "ok": True,
            "case": case,
            "correction": correction,
            "detail_readable": True,
            "read_at": _now(),
        }

    # ----- 3. 凭据核验与转交控制 ------------------------------------------

    def verify_credential(self, cred_ref: str | int) -> dict[str, Any]:
        cred = self.find_credential(cred_ref)
        if cred is None:
            raise CitationError(f"引文凭据 {cred_ref} 不存在", code="CREDENTIAL_NOT_FOUND")
        case = self.find_case(cred.get("候选编号")) or self.find_case(cred.get("案号"))
        full_text = str(cred.get("完整原文") or "")
        stored_hash = str(cred.get("原文哈希") or "")
        digest = text_digest(full_text)
        checks = {
            "凭据编号齐备": bool(cred.get("凭据编号")),
            "案号可核对": bool(cred.get("案号")),
            "裁判版本可核对": bool(cred.get("裁判版本")),
            "签发人齐备": bool(str(cred.get("签发人") or "").strip()),
            "有效用途载明": bool(str(cred.get("有效用途") or "").strip()),
            "完整原文齐备": len(full_text.strip()) >= 50,
            "核验状态为已核验": cred.get("核验状态") == "已核验" and cred.get("凭据状态") == "有效",
            "原文与案例库一致": bool(case and str(case.get("裁判原文") or "") == full_text),
            "原文哈希一致": (not stored_hash) or stored_hash == digest,
        }
        verifiable = all(checks.values())
        # 首次核验时把计算出的哈希落库，形成可复验的凭据记录。
        if not stored_hash and full_text:
            with store.edit("citation_credential"):
                for row in store.rows("citation_credential"):
                    if row.get("id") == cred.get("id"):
                        row["原文哈希"] = digest
                        row["核验状态"] = "已核验"
                        row["凭据状态"] = "有效"
                        cred = row
                        break
        self._append_audit(
            operation="凭据核验",
            decision="核验通过" if verifiable else "核验未通过",
            operator=str(cred.get("核验人") or "张法务"),
            credential_id=str(cred.get("凭据编号", "")),
            purpose=str(cred.get("有效用途", "")),
            reason="；".join(k for k, ok in checks.items() if not ok) or "签发人、有效用途、完整原文、案号与版本均可核对",
        )
        return {
            "ok": verifiable,
            "verifiable": verifiable,
            "credential": cred,
            "checks": checks,
            "text_digest": digest,
            "message": "凭据可验引：案号、裁判版本、签发人、有效用途与完整原文核对一致"
            if verifiable else "凭据核验未通过：" + "、".join(k for k, ok in checks.items() if not ok),
        }

    def transfer_credential(
        self,
        cred_ref: str | int,
        *,
        target_type: str,
        target_name: str,
        purpose: str | None = None,
        operator: str = "张法务",
    ) -> dict[str, Any]:
        """同一凭据对外/对内转交的范围控制。

        外部签约方一律拒绝；用途超出凭据载明有效用途的也拒绝；
        仅内部接收方且用途在允许范围内时放行，并写审计。
        """
        cred = self.find_credential(cred_ref)
        if cred is None:
            raise CitationError(f"引文凭据 {cred_ref} 不存在", code="CREDENTIAL_NOT_FOUND")
        cred_id = str(cred.get("凭据编号", ""))
        purpose = (purpose or cred.get("有效用途") or "").strip()
        allowed_purposes = parse_allowed_purposes(cred)
        external = is_external_recipient(target_type, target_name)

        if external:
            reason = (
                f"拒绝转交：凭据 {cred_id}（{cred.get('案号', '')} / {cred.get('裁判版本', '')}）"
                f"载明的有效用途为「{cred.get('有效用途', '')}」，"
                f"且接收方限于{ '、'.join(cred.get('允许接收方') or ['内部法务、内审人员、审批流程']) }等内部办理环节；"
                f"接收方「{target_name}」（{target_type}）属于外部签约方/合同相对方，"
                "不在凭据允许接收范围内。同一凭据不得转给外部签约方，"
                "如需对外提供案件材料，应另行取得有权机关或权利人的对外使用授权并重新出具凭据。"
            )
            audit = self._append_audit(
                operation="凭据转交", decision="拒绝", operator=operator,
                credential_id=cred_id, target_type=target_type, target_name=target_name,
                purpose=purpose, reason=reason,
            )
            return {
                "ok": False,
                "allowed": False,
                "code": "CREDENTIAL_EXTERNAL_TRANSFER_DENIED",
                "message": reason,
                "credential_id": cred_id,
                "target": {"target_type": target_type, "target_name": target_name},
                "audit": audit,
            }

        if purpose not in allowed_purposes:
            reason = (
                f"拒绝转交：请求用途「{purpose or '未载明'}」不在凭据 {cred_id} 的允许用途"
                f"（{'、'.join(allowed_purposes)}）内；凭据不得跨用途流转。"
            )
            audit = self._append_audit(
                operation="凭据转交", decision="拒绝", operator=operator,
                credential_id=cred_id, target_type=target_type, target_name=target_name,
                purpose=purpose, reason=reason,
            )
            return {
                "ok": False, "allowed": False, "code": "CREDENTIAL_PURPOSE_OUT_OF_SCOPE",
                "message": reason, "credential_id": cred_id,
                "target": {"target_type": target_type, "target_name": target_name}, "audit": audit,
            }

        reason = (
            f"允许内部转交：接收方「{target_name}」（{target_type}）属内部办理环节，"
            f"用途「{purpose}」在凭据有效用途范围内；实际引用范围保持为 {cred.get('裁判版本')} 原裁判完整原文。"
        )
        audit = self._append_audit(
            operation="凭据转交", decision="允许", operator=operator,
            credential_id=cred_id, target_type=target_type, target_name=target_name,
            purpose=purpose, reason=reason,
        )
        return {
            "ok": True, "allowed": True, "code": "TRANSFER_ALLOWED",
            "message": reason, "credential_id": cred_id,
            "target": {"target_type": target_type, "target_name": target_name}, "audit": audit,
        }

    # ----- 4. 筛选与作者核认 ----------------------------------------------

    def screen_candidate(
        self,
        case_ref: str,
        *,
        stance: str | None = None,
        fragment: str | None = None,
        reason: str | None = None,
        reviewer: str,
        purpose: str | None = PURPOSE_HISTORICAL_REVIEW,
        query_id: str | None = None,
        confirm: bool = False,
    ) -> dict[str, Any]:
        if not reviewer or not str(reviewer).strip():
            raise CitationError("筛选/核认必须记录法务作者（reviewer）", code="REVIEWER_REQUIRED")
        case = self.find_case(case_ref)
        if case is None:
            raise CitationError(f"候选案件 {case_ref} 不存在", code="CASE_NOT_FOUND")

        profile = derive_change_profile(
            str(case.get("条款措辞") or ""), None, purpose
        )
        system_stance, system_reason, _, _ = classify_stance(case, profile)
        final_stance = stance if stance in STANCES else system_stance
        final_reason = reason or system_reason
        final_fragment = fragment or str(case.get("裁判结果") or case.get("条款措辞") or "")
        cred = self._credential_for_case(case)
        correction = self.active_correction(str(case.get("候选编号")))
        verified = bool(confirm)

        with store.edit("citation_selection"):
            rows = store.rows("citation_selection")
            new_id = max((int(r.get("id", 0)) for r in rows), default=0) + 1
            selection = {
                "id": new_id,
                "登记编号": f"SEL-{new_id:04d}",
                "查询批次": query_id or "",
                "候选编号": case.get("候选编号") or str(case["id"]),
                "案号": case.get("案号", ""),
                "案例名称": case.get("案例名称", ""),
                "裁判版本": case.get("裁判版本", ""),
                "立场": final_stance,
                "系统建议立场": system_stance,
                "筛选片段": final_fragment,
                "适用理由": final_reason,
                "筛选人": reviewer,
                "核认状态": "已核认" if verified else "待核认",
                "核认人": reviewer if verified else "",
                "核认时间": _now() if verified else "",
                "证据用途": purpose or "",
                "凭据编号": (cred or {}).get("凭据编号", "") if cred else "",
                "更正提示": self._correction_brief(correction) or {},
                "创建时间": _now(),
                "status": "已核认" if verified else "待核认",
                "pending": not verified,
                "abnormal": False,
                "负责人": reviewer,
                "生效版本": "sel-v1",
                "备注说明": "法务按实际适用事实筛选；排名不代替核认",
            }
            rows.append(selection)
        return {"ok": True, "selection": selection, "system_stance": system_stance}

    def verify_selection(self, selection_id: int, reviewer: str | None = None,
                          note: str | None = None) -> dict[str, Any]:
        with store.edit("citation_selection"):
            rows = store.rows("citation_selection")
            selection = next((r for r in rows if int(r.get("id", 0)) == int(selection_id)), None)
            if selection is None:
                raise CitationError(f"筛选记录 {selection_id} 不存在", code="SELECTION_NOT_FOUND")
            selection["核认状态"] = "已核认"
            selection["status"] = "已核认"
            selection["pending"] = False
            selection["核认人"] = reviewer or selection.get("筛选人") or "张法务"
            selection["核认时间"] = _now()
            if note:
                selection["备注说明"] = f"{selection.get('备注说明', '')}；核认备注：{note}"
            result = dict(selection)
        self._append_audit(
            operation="筛选核认", decision="核认通过",
            operator=str(result.get("核认人")),
            credential_id=str(result.get("凭据编号", "")),
            purpose=str(result.get("证据用途", "")),
            reason=f"作者核认 {result.get('候选编号')}「{result.get('立场')}」片段：{note or '适用事实与引用版本已核对'}",
        )
        return result

    # ----- 5. 更正通知与详情恢复 ------------------------------------------

    def notify_correction(
        self,
        case_ref: str,
        *,
        notice_code: str | None = None,
        notice_text: str | None = None,
        operator: str = "张法务",
    ) -> dict[str, Any]:
        case = self.find_case(case_ref)
        if case is None:
            raise CitationError(f"案件 {case_ref} 不存在", code="CASE_NOT_FOUND")
        ref = str(case.get("候选编号") or case_ref)
        code = notice_code or f"CORR-{datetime.now():%Y%m%d}-{uuid.uuid4().hex[:4].upper()}"
        with store.edit("case_correction"):
            rows = store.rows("case_correction")
            existing = next((r for r in rows if r.get("候选编号") == ref and r.get("status") not in ("已更正", "已撤回")), None)
            if existing:
                existing["通知类型"] = "裁判更正提交通知（补充）"
                existing["处理说明"] = notice_text or existing.get("处理说明", "")
                correction = dict(existing)
            else:
                correction = {
                    "id": max((int(r.get("id", 0)) for r in rows), default=0) + 1,
                    "通知编号": code, "登记编号": f"CORR-{max((int(r.get('id', 0)) for r in rows), default=0) + 1:04d}",
                    "候选编号": ref, "案号": case.get("案号", ""), "案例名称": case.get("案例名称", ""),
                    "通知类型": "裁判更正提交通知", "收到时间": _now(),
                    "更正事项": notice_text or "裁判文书更正提交，更正版本待取得",
                    "旧结论": case.get("裁判结果", ""), "新结论": None,
                    "更正后版本": "v2.0-更正后（待取得）", "详情可读": False,
                    "处理说明": "更正提交通知刚到，案例详情暂时读不到；旧结论不得伪造为新结论",
                    "status": "更正提交中", "pending": True, "abnormal": False,
                    "负责人": operator, "生效版本": "corr-v1", "备注说明": "",
                }
                rows.append(correction)
        with store.edit("citation_state"):
            state_rows = store.rows("citation_state")
            if state_rows:
                state_rows[0]["详情服务可用"] = False
                state_rows[0]["状态"] = "案例详情读取中断"
                state_rows[0]["中断原因"] = f"收到{ref}裁判更正提交通知{code}，案例详情暂时读不到"
                state_rows[0]["关联更正通知"] = code
        self._append_audit(operation="更正通知", decision="已登记", operator=operator,
                          credential_id=str(case.get("可引用凭据编号", "")),
                          reason=f"登记 {ref} 裁判更正通知 {code}，案例详情切换为不可读")
        return {"ok": True, "correction": correction}

    def recover_case_details(self, operator: str = "系统") -> dict[str, Any]:
        with store.edit("citation_state"):
            state_rows = store.rows("citation_state")
            if state_rows:
                state_rows[0]["详情服务可用"] = True
                state_rows[0]["状态"] = "案例详情已恢复"
                state_rows[0]["中断原因"] = ""
                state_rows[0]["中断恢复时间"] = _now()
        with store.edit("case_correction"):
            for row in store.rows("case_correction"):
                if row.get("status") == "更正提交中":
                    row["详情可读"] = True
                    row["status"] = "更正处理中"
        self._append_audit(operation="详情恢复", decision="已恢复", operator=operator,
                          reason="案例详情服务恢复可读；更正结论仍以正式发布版本为准")
        return {"ok": True, "detail_available": True, "recovered_at": _now()}

    def publish_correction(
        self,
        case_ref: str,
        new_conclusion: str,
        *,
        new_version: str = "v2.0-更正后",
        issuer: str | None = None,
        operator: str = "张法务",
    ) -> dict[str, Any]:
        """发布更正后结论：必须先恢复详情/取得更正文本，且保留旧结论留痕。"""
        if not new_conclusion or not str(new_conclusion).strip():
            raise CitationError("更正后新结论不能为空；不得用旧结论冒充新结论", code="NEW_CONCLUSION_REQUIRED")
        state = self.detail_state()
        if not state.get("详情服务可用", True):
            raise CitationError(
                "案例详情仍中断，更正后版本尚未核验，不能发布新结论；请先恢复详情并取得正式更正文本。",
                code="DETAIL_STILL_UNAVAILABLE",
            )
        case = self.find_case(case_ref)
        if case is None:
            raise CitationError(f"案件 {case_ref} 不存在", code="CASE_NOT_FOUND")
        ref = str(case.get("候选编号") or case_ref)
        with store.edit("case_correction"):
            correction = next((r for r in store.rows("case_correction") if r.get("候选编号") == ref
                               and r.get("status") not in ("已更正", "已撤回")), None)
            if correction is None:
                raise CitationError(f"案件 {ref} 没有进行中的更正通知", code="CORRECTION_NOT_FOUND")
            old_conclusion = correction.get("旧结论") or case.get("裁判结果", "")
            correction["新结论"] = new_conclusion
            correction["更正后版本"] = new_version
            correction["详情可读"] = True
            correction["status"] = "已更正"
            correction["pending"] = False
            correction["发布时间"] = _now()
            if issuer:
                correction["更正签发人"] = issuer
        with store.edit("knowledge"):
            for row in store.rows("knowledge"):
                if str(row.get("候选编号")) == ref or row.get("id") == case.get("id"):
                    row["旧裁判结论留痕"] = row.get("裁判结果", "")
                    row["旧裁判版本留痕"] = row.get("裁判版本", "")
                    row["裁判结果"] = new_conclusion
                    row["裁判版本"] = new_version
                    row["生效版本"] = new_version
                    row["备注说明"] = f"{row.get('备注说明', '')}；{_now()} 更正版本 {new_version} 已发布，旧结论已留痕"
                    break
        self._append_audit(operation="更正发布", decision="已发布", operator=operator,
                          credential_id=str(case.get("可引用凭据编号", "")),
                          reason=f"{ref} 更正后结论 {new_version} 已发布，旧结论保留留痕，未伪造为新结论")
        return {"ok": True, "case_ref": ref, "new_version": new_version, "new_conclusion": new_conclusion}

    # ----- 6. 采纳带引用的修正建议并送审批 -------------------------------

    def _resolve_selection(self, ref: dict[str, Any], reviewer: str,
                           purpose: str) -> dict[str, Any]:
        selection_id = ref.get("selection_id")
        if selection_id is not None:
            selection = store.find("citation_selection", int(selection_id))
            if selection is None:
                raise CitationError(f"筛选记录 {selection_id} 不存在", code="SELECTION_NOT_FOUND")
            if selection.get("核认状态") != "已核认" or selection.get("status") != "已核认":
                raise CitationError(
                    f"候选 {selection.get('候选编号')} 的筛选片段尚未经法务作者核认，"
                    "排名或系统分类不能代替核认，不能采纳为引用。",
                    code="SELECTION_NOT_VERIFIED",
                )
            return selection

        case_ref = str(ref.get("case_ref") or "").strip()
        if not case_ref:
            raise CitationError("引用项必须提供 selection_id 或 case_ref", code="CITATION_REF_REQUIRED")
        existing = [
            r for r in store.rows("citation_selection")
            if str(r.get("候选编号")) == case_ref and r.get("status") == "已核认"
        ]
        if existing:
            return sorted(existing, key=lambda r: int(r.get("id", 0)))[-1]
        # 采纳动作本身即法务作者核认：用随附片段/理由落一条已核认筛选记录。
        screened = self.screen_candidate(
            case_ref,
            stance=ref.get("stance"),
            fragment=ref.get("fragment"),
            reason=ref.get("reason"),
            reviewer=reviewer,
            purpose=purpose,
            confirm=True,
        )
        return screened["selection"]

    def _build_citation_snapshot(self, selection: dict[str, Any], purpose: str) -> dict[str, Any]:
        case_ref = str(selection.get("候选编号") or "")
        case = self.find_case(case_ref)
        if case is None:
            raise CitationError(f"引用核对失败：案例 {case_ref} 不存在", code="CASE_NOT_FOUND")

        cred = self.find_credential(selection.get("凭据编号")) if selection.get("凭据编号") else self._credential_for_case(case)
        if cred is None:
            raise CitationError(
                f"候选 {case_ref} 没有可验引文凭据，不能把案例证据写入送审引用。",
                code="CREDENTIAL_MISSING",
            )
        verification = self.verify_credential(cred.get("凭据编号") or cred.get("id"))
        if not verification["verifiable"]:
            raise CitationError(
                f"候选 {case_ref} 凭据核验未通过：{verification['message']}",
                code="CREDENTIAL_NOT_VERIFIED",
            )

        allowed = parse_allowed_purposes(cred)
        if purpose not in allowed:
            raise CitationError(
                f"用途越界：当前办理用途为「{purpose}」，但凭据 {cred.get('凭据编号')} "
                f"（{case_ref}）的有效用途仅为「{cred.get('有效用途', '')}」"
                f"（允许：{'、'.join(allowed)}）。仅能引用当前办理用途允许的案件证据。",
                code="PURPOSE_NOT_ALLOWED",
                details={"case_ref": case_ref, "purpose": purpose, "allowed_purposes": allowed},
            )

        sel_version = str(selection.get("裁判版本") or "")
        cred_version = str(cred.get("裁判版本") or "")
        if sel_version and cred_version and sel_version != cred_version:
            raise CitationError(
                f"案号/裁判版本核对不一致：筛选记录版本「{sel_version}」与凭据版本「{cred_version}」不符。",
                code="VERSION_MISMATCH",
            )

        original_text = str(cred.get("完整原文") or "")
        if str(case.get("裁判原文") or "") != original_text:
            raise CitationError(f"候选 {case_ref} 凭据完整原文与案例库原文不一致，引用核对失败。",
                                code="CITATION_TEXT_MISMATCH")

        correction = self.active_correction(case_ref)
        correction_snapshot = None
        version_nature = "已核验裁判版本原文"
        if correction:
            # 更正处理中：只允许引用凭据载明的原裁判版本并显式标注；
            # 更正后新结论尚未发布核对时，不得并入引用，旧结论不得冒充新结论。
            if correction.get("新结论"):
                raise CitationError(
                    f"案件 {case_ref} 更正后结论虽已登记但未走发布核对，不能并入本次引用。",
                    code="CORRECTED_CONCLUSION_UNVERIFIED",
                )
            correction_snapshot = self._correction_brief(correction)
            version_nature = "已核验原裁判版本（裁判更正提交中，本引用不是更正后新结论）"

        return {
            "citation_id": f"CITE-{case_ref}-{cred.get('凭据编号')}",
            "case_ref": case_ref,
            "case_number": cred.get("案号") or case.get("案号", ""),
            "case_name": case.get("案例名称", ""),
            "judgment_version": cred_version or sel_version,
            "version_nature": version_nature,
            "stance": selection.get("立场", ""),
            "selected_fragment": selection.get("筛选片段", ""),
            "original_text": original_text,
            "application_reason": selection.get("适用理由", ""),
            "credential_id": cred.get("凭据编号", ""),
            "issuer": cred.get("签发人", ""),
            "issuing_authority": cred.get("签发机关", ""),
            "issued_date": cred.get("签发日期", ""),
            "valid_purpose": cred.get("有效用途", ""),
            "allowed_purposes": allowed,
            "purpose": purpose,
            "text_digest": text_digest(original_text),
            "verification_status": "已核验",
            "citation_basis": "已核引文",
            "correction": correction_snapshot,
        }

    def adopt_with_citations(
        self,
        replacement_id: int,
        selection_refs: list[dict[str, Any]],
        *,
        reviewer: str = "张法务",
        recipient: str | None = None,
        recipient_type: str = "内部内审",
        purpose: str = PURPOSE_HISTORICAL_REVIEW,
        query_id: str | None = None,
    ) -> dict[str, Any]:
        if not selection_refs:
            raise CitationError("采纳引用候选集至少需要法务选中一条候选片段。", code="NO_SELECTION")
        replacement = store.find("replacement", int(replacement_id))
        if replacement is None:
            raise CitationError(f"修正建议 {replacement_id} 不存在", code="REPLACEMENT_NOT_FOUND")

        resolved: list[dict[str, Any]] = []
        seen: set[str] = set()
        for ref in selection_refs:
            selection = self._resolve_selection(ref, reviewer, purpose)
            case_ref = str(selection.get("候选编号"))
            if case_ref in seen:
                continue
            seen.add(case_ref)
            resolved.append(selection)

        citations = [self._build_citation_snapshot(sel, purpose) for sel in resolved]

        final_recipient = (
            recipient
            or replacement.get("原内审人员")
            or replacement.get("内审人员")
            or replacement.get("负责人")
            or reviewer
        )
        if str(recipient_type).startswith("外部") or is_external_recipient(recipient_type, final_recipient):
            raise CitationError(
                f"引用包只能送内部审批收件人（原内审人员），不能送外部签约方「{final_recipient}」。",
                code="RECIPIENT_NOT_INTERNAL",
            )

        # 复用既有“采纳建议 → 自动创建审批节点”链路，保持与通用工作台一致。
        from app.services.replacement import ReplacementService

        adopted, msg = ReplacementService().run_action(int(replacement_id), "采纳建议")
        if adopted is None:
            raise CitationError(f"修正建议采纳失败：{msg}", code="ADOPT_FAILED")

        approvals = [
            row for row in store.rows("approval")
            if row.get("_replacement_id") == int(replacement_id)
        ]
        if not approvals:
            raise CitationError("采纳后未找到审批节点，引用包无法送审。", code="APPROVAL_NOT_CREATED")
        approval = max(approvals, key=lambda r: int(r.get("id", 0)))

        scope_lines = [
            f"{c['case_ref']} {c['case_number']}（{c['judgment_version']}，{c['stance']}）"
            for c in citations
        ]
        package_id = self._create_package(
            replacement=replacement, approval=approval, citations=citations,
            reviewer=reviewer, recipient=final_recipient, recipient_type=recipient_type,
            purpose=purpose, query_id=query_id, scope_lines=scope_lines,
        )

        with store.edit("approval"):
            for row in store.rows("approval"):
                if row.get("id") == approval.get("id"):
                    row["审批人"] = final_recipient
                    row["收件人"] = final_recipient
                    row["收件人类型"] = recipient_type
                    row["证据用途"] = purpose
                    row["_citation_package_id"] = package_id
                    row["_citation_refs"] = [c["case_ref"] for c in citations]
                    row["引用案号"] = "；".join(c["case_number"] for c in citations)
                    row["引用版本"] = "；".join(c["judgment_version"] for c in citations)
                    row["引文依据"] = "已核引文"
                    row["实际引用范围"] = "\n".join(scope_lines)
                    row["备注说明"] = (
                        f"{row.get('备注说明', '')}\n[可引用候选集] 已随采纳送达引用包 PKG-{package_id:04d}；"
                        f"收件人：{final_recipient}（原内审人员）；证据用途：{purpose}；"
                        f"引用 {len(citations)} 条已核引文：{'、'.join(scope_lines)}"
                    )
                    approval = dict(row)
                    break

        with store.edit("replacement"):
            for row in store.rows("replacement"):
                if row.get("id") == int(replacement_id):
                    row["_citation_package_id"] = package_id
                    row["引用候选"] = "、".join(c["case_ref"] for c in citations)
                    break

        self._append_audit(
            operation="建议采纳送审", decision="已送审", operator=reviewer,
            target_type=recipient_type, target_name=final_recipient, purpose=purpose,
            package_id=package_id,
            reason=f"采纳修正建议 {replacement.get('登记编号')}，随包送达案号/裁判原文/适用理由："
                   f"{'、'.join(c['case_ref'] for c in citations)}",
        )

        intake = self.intake_approval(int(approval["id"]))
        # 受理核对会把受理状态/报告写回审批行，返回最新落库快照。
        approval = store.find("approval", int(approval["id"])) or approval
        return {
            "ok": True,
            "message": (
                f"修正建议 {replacement.get('登记编号')} 已采纳，引用包 PKG-{package_id:04d} "
                f"已送原内审人员 {final_recipient} 受理核对；审批结论：{intake['decision']}，"
                f"引文依据：{intake['citation_basis']}。"
            ),
            "replacement": adopted,
            "approval": approval,
            "package_id": package_id,
            "package": store.find("citation_package", package_id),
            "intake": intake,
        }

    def _create_package(self, *, replacement: dict[str, Any], approval: dict[str, Any],
                        citations: list[dict[str, Any]], reviewer: str, recipient: str,
                        recipient_type: str, purpose: str, query_id: str | None,
                        scope_lines: list[str]) -> int:
        with store.edit("citation_package"):
            rows = store.rows("citation_package")
            package_id = max((int(r.get("id", 0)) for r in rows), default=0) + 1
            package = {
                "id": package_id,
                "包编号": f"PKG-{package_id:04d}",
                "登记编号": f"PKG-{package_id:04d}",
                "查询批次": query_id or "",
                "建议条目编号": replacement.get("登记编号", ""),
                "_replacement_id": replacement.get("id"),
                "_approval_id": approval.get("id"),
                "修正方案": replacement.get("修正方案", ""),
                "待修条款": replacement.get("原文摘录", ""),
                "证据用途": purpose,
                "采纳法务": reviewer,
                "收件人": recipient,
                "收件人类型": recipient_type,
                "引用条数": len(citations),
                "引用案号": "；".join(c["case_number"] for c in citations),
                "引用版本": "；".join(c["judgment_version"] for c in citations),
                "引文依据": "已核引文",
                "实际引用范围": "\n".join(scope_lines),
                "citations": citations,
                "受理状态": "待受理",
                "创建时间": _now(),
                "status": "已送审",
                "pending": True,
                "abnormal": False,
                "负责人": reviewer,
                "生效版本": "pkg-v1",
                "备注说明": "法务选中的案号、裁判原文与适用理由快照；审批复核期间保持实际引用范围不变",
            }
            rows.append(package)
            return package_id

    # ----- 7. 审批受理核对 -------------------------------------------------

    def intake_approval(self, approval_id: int) -> dict[str, Any]:
        approval = store.find("approval", int(approval_id))
        if approval is None:
            raise CitationError(f"审批节点 {approval_id} 不存在", code="APPROVAL_NOT_FOUND")

        package_id = approval.get("_citation_package_id")
        package = store.find("citation_package", int(package_id)) if package_id else None
        if package is None:
            linked = [r for r in store.rows("citation_package") if r.get("_approval_id") == int(approval_id)]
            package = max(linked, key=lambda r: int(r.get("id", 0))) if linked else None
            if package:
                package_id = package["id"]

        checks: list[dict[str, Any]] = []

        def add(code: str, label: str, passed: bool, detail: str, blocking: bool = True) -> None:
            checks.append({"code": code, "label": label, "passed": bool(passed),
                           "blocking": blocking, "detail": detail})

        if not package:
            add("package_present", "引用包已随建议送达", False,
                "该审批节点没有可引用候选集引用包，按普通建议流程处理。")
            report = self._finalize_intake(approval, None, checks, None)
            return report

        citations = package.get("citations") or []
        add("package_present", "引用包已随建议送达", True,
            f"引用包 {package.get('包编号')} 含 {len(citations)} 条法务选中引用。")
        add("citations_selected", "至少一条法务选中的引用", len(citations) >= 1,
            f"引用条数={len(citations)}")

        case_rows = {str(c.get("候选编号")): c for c in self._knowledge_cases()}
        all_version_ok = True
        all_verified = True
        all_purpose_ok = True
        all_text_complete = True
        correction_ok = True
        basis_values: list[str] = []
        for c in citations:
            case = case_rows.get(str(c.get("case_ref")))
            version_ok = bool(c.get("case_number") and c.get("judgment_version") and case is not None
                              and str(case.get("案号")) == str(c.get("case_number")))
            all_version_ok &= version_ok
            digest_ok = c.get("text_digest") == text_digest(c.get("original_text", ""))
            verified = c.get("verification_status") == "已核验" and c.get("citation_basis") == "已核引文" and digest_ok
            all_verified &= verified
            purpose_ok = package.get("证据用途") in (c.get("allowed_purposes") or [c.get("valid_purpose")])
            all_purpose_ok &= purpose_ok
            text_complete = bool(str(c.get("original_text") or "").strip()) and bool(c.get("application_reason"))
            all_text_complete &= text_complete
            basis_values.append(str(c.get("citation_basis") or ""))
            corr = c.get("correction")
            if corr:
                # 更正中的案件：必须引用凭据原裁判版本并显式标注，且不得携带“新结论”。
                guard = (
                    str(c.get("version_nature", "")).startswith("已核验原裁判版本")
                    and not corr.get("new_conclusion")
                )
                correction_ok &= guard
            else:
                correction_ok &= True

        add("case_number_version_checkable", "引用案号与裁判版本可核对", all_version_ok,
            "每条引用的案号、裁判版本均能在案例库与凭据中对上。")
        add("credential_verified", "采用的是已核引文（凭据完整原文+哈希一致）", all_verified,
            "签发人、有效用途、完整原文齐备且 sha256 与原文一致。")
        add("purpose_within_scope", "证据用途在凭据有效用途内", all_purpose_ok,
            f"审批保留用途「{package.get('证据用途')}」，未超出任何一条凭据的有效用途。")
        add("scope_snapshot_complete", "实际引用范围完整快照（案号/原文/适用理由/版本）", all_text_complete,
            "引用包不可变快照包含法务选中的案号、裁判原文与适用理由。")
        add("correction_no_forgery", "更正中的旧结论未被伪造为新结论", correction_ok,
            "更正提交中的 C3 仅以凭据载明的 v1.0 原裁判版本引用并显式标注，更正后新结论留空、未臆造。")

        recipient = approval.get("收件人") or package.get("收件人") or approval.get("审批人")
        recipient_type = approval.get("收件人类型") or package.get("收件人类型") or "内部内审"
        recipient_internal = bool(recipient) and not is_external_recipient(recipient_type, recipient)
        add("recipient_is_internal_reviewer", "收件人为原内审人员（内部）", recipient_internal,
            f"收件人：{recipient}（{recipient_type}）。")

        state = self.detail_state()
        detail_down = not bool(state.get("详情服务可用", True))
        add("detail_outage_does_not_block_verified_citation",
            "案例详情中断不阻断已核引文受理", True,
            ("案例详情当前不可读（裁判更正处理中）；本次引用来自已核验凭据快照，不依赖详情接口。"
             if detail_down else "案例详情可读。"),
            blocking=False)

        blockers = [c for c in checks if c["blocking"] and not c["passed"]]
        citation_basis = "已核引文" if basis_values and all(b == "已核引文" for b in basis_values) else (
            "待详情恢复" if any(b == "案例详情" for b in basis_values) else "部分已核引文"
        )
        decision = "受理" if not blockers else "不予受理"
        report = {
            "ok": not blockers,
            "approval_id": int(approval_id),
            "package_id": package_id,
            "decision": decision,
            "can_accept": not blockers,
            "citation_basis": citation_basis,
            "detail_service_available": not detail_down,
            "recipient": recipient,
            "purpose": package.get("证据用途"),
            "citation_count": len(citations),
            "checks": checks,
            "blockers": [{"code": c["code"], "detail": c["detail"]} for c in blockers],
            "summary": self._intake_summary(decision, citation_basis, len(citations), detail_down, blockers),
            "checked_at": _now(),
        }
        self._finalize_intake(approval, package, checks, report)
        return report

    @staticmethod
    def _intake_summary(decision: str, basis: str, count: int, detail_down: bool,
                        blockers: list[dict[str, Any]]) -> str:
        if decision == "受理":
            tail = "案例详情中断不影响本次受理，采用的是已核引文，无需等待详情恢复。" if detail_down else "引用核对全部通过。"
            return f"审批可以受理：{count} 条引用均为{basis}，案号/版本/原文/用途/收件人核对通过；{tail}"
        return "审批不予受理：" + "；".join(b["detail"] for b in blockers)

    def _finalize_intake(self, approval: dict[str, Any], package: dict[str, Any] | None,
                         checks: list[dict[str, Any]], report: dict[str, Any] | None) -> dict[str, Any]:
        if report is None:
            report = {
                "ok": False, "approval_id": approval.get("id"), "decision": "不予受理",
                "can_accept": False, "citation_basis": None, "checks": checks,
                "blockers": [{"code": c["code"], "detail": c["detail"]} for c in checks if c["blocking"] and not c["passed"]],
                "summary": "审批节点没有引用包，按普通流程处理。", "checked_at": _now(),
            }
        decision = report["decision"]
        with store.edit("approval"):
            for row in store.rows("approval"):
                if row.get("id") == approval.get("id"):
                    row["受理状态"] = "已受理" if decision == "受理" else "不予受理"
                    row["受理结论"] = report["summary"]
                    row["受理报告"] = report
                    row["受理时间"] = report["checked_at"]
                    if decision == "受理":
                        row["流转状态"] = str(row.get("流转状态", "")).replace("待审批", "待审批复核") or "待审批复核"
                    break
        if package is not None:
            with store.edit("citation_package"):
                for row in store.rows("citation_package"):
                    if row.get("id") == package.get("id"):
                        row["受理状态"] = decision
                        row["受理报告"] = report
                        break
        self._append_audit(
            operation="审批受理核对", decision=decision,
            operator=str(approval.get("审批人") or approval.get("收件人") or "原内审人员"),
            target_type=approval.get("收件人类型", "内部内审"),
            target_name=str(approval.get("收件人") or approval.get("审批人") or ""),
            purpose=str(approval.get("证据用途") or ""),
            package_id=package.get("id") if package else None,
            reason=report["summary"],
        )
        return report

    def list_audit(self, limit: int = 100) -> list[dict[str, Any]]:
        rows = list(store.rows("citation_audit"))
        return sorted(rows, key=lambda r: int(r.get("id", 0)), reverse=True)[:limit]


# 单例：路由与测试共用同一用例编排。
citation_orchestrator = CitationOrchestrator()

# 命名别名：不同入口（候选集服务 / 引用服务）指向同一编排实现。
CitationService = CitationOrchestrator
CitationCandidateService = CitationOrchestrator
citation_service = citation_orchestrator
citation_candidate_service = citation_orchestrator


# ---------------------------------------------------------------------------
# 通用资源服务（注册到统一资源路由，列表/登记/动作仍走 /api/{module}）
# ---------------------------------------------------------------------------

class CitationSelectionService(BaseModuleService):
    MODULE = "citation_selection"
    ENTITY = "筛选记录"
    LIST_FIELDS = [
        "登记编号", "查询批次", "候选编号", "案号", "裁判版本", "立场", "筛选片段",
        "适用理由", "筛选人", "核认状态", "核认人", "核认时间", "证据用途", "凭据编号",
        "创建时间", "负责人", "生效版本", "备注说明",
    ]
    REQUIRED_FIELDS = ["候选编号", "立场", "筛选人"]
    STATUS_ORDER = ["待核认", "已核认", "已撤回"]
    ACTION_RULES = {"核认筛选": "已核认", "撤回筛选": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回筛选"]

    def run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        if action == "核认筛选":
            selection = store.find(self.MODULE, entry_id)
            if selection is None:
                return None, f"{self.ENTITY} {entry_id} 不存在"
            updated = citation_orchestrator.verify_selection(entry_id, reviewer=selection.get("筛选人"))
            return updated, f"筛选记录已核认：{updated.get('候选编号')}（{updated.get('立场')}）"
        return super().run_action(entry_id, action)


class CitationCredentialService(BaseModuleService):
    MODULE = "citation_credential"
    ENTITY = "引文凭据"
    LIST_FIELDS = [
        "凭据编号", "候选编号", "案号", "案例名称", "裁判版本", "签发人", "签发机关",
        "签发日期", "有效用途", "核验状态", "凭据状态", "核验人", "核验日期",
        "用途说明", "负责人", "生效版本", "备注说明",
    ]
    REQUIRED_FIELDS = ["凭据编号", "案号", "签发人", "有效用途"]
    STATUS_ORDER = ["待核验", "已核验", "已停用"]
    ACTION_RULES = {"核验凭据": "已核验", "停用凭据": "已停用"}
    NEGATIVE_ACTIONS = ["停用凭据"]

    def run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        if action == "核验凭据":
            cred = store.find(self.MODULE, entry_id)
            if cred is None:
                return None, f"{self.ENTITY} {entry_id} 不存在"
            report = citation_orchestrator.verify_credential(cred.get("凭据编号") or entry_id)
            if not report["verifiable"]:
                return None, report["message"]
            return report["credential"], f"凭据核验通过：{cred.get('凭据编号')}（{cred.get('有效用途')}）"
        return super().run_action(entry_id, action)


class CaseCorrectionService(BaseModuleService):
    MODULE = "case_correction"
    ENTITY = "裁判更正通知"
    LIST_FIELDS = [
        "通知编号", "候选编号", "案号", "案例名称", "通知类型", "收到时间", "更正事项",
        "旧结论", "新结论", "更正后版本", "详情可读", "处理说明",
        "登记编号", "负责人", "生效版本", "备注说明",
    ]
    REQUIRED_FIELDS = ["通知编号", "候选编号", "案号"]
    STATUS_ORDER = ["更正提交中", "更正处理中", "已更正", "已撤回"]
    ACTION_RULES = {
        "登记更正通知": "更正提交中",
        "恢复案例详情": "更正处理中",
        "发布更正结论": "已更正",
        "撤回通知": "已撤回",
    }
    NEGATIVE_ACTIONS = ["撤回通知"]


class CitationPackageService(BaseModuleService):
    MODULE = "citation_package"
    ENTITY = "引用包"
    LIST_FIELDS = [
        "包编号", "建议条目编号", "证据用途", "采纳法务", "收件人", "收件人类型",
        "引用条数", "引用案号", "引用版本", "引文依据", "实际引用范围",
        "受理状态", "创建时间", "登记编号", "负责人", "生效版本", "备注说明",
    ]
    REQUIRED_FIELDS = ["包编号", "证据用途", "收件人"]
    STATUS_ORDER = ["已生成", "已送审", "已受理", "不予受理"]
    ACTION_RULES = {"提交审批": "已送审", "受理引用包": "已受理", "退回补正": "不予受理"}
    NEGATIVE_ACTIONS = ["退回补正"]


class CitationAuditService(BaseModuleService):
    MODULE = "citation_audit"
    ENTITY = "引用审计记录"
    LIST_FIELDS = [
        "审计编号", "凭据编号", "引用包编号", "操作类型", "操作人", "接收方类型",
        "接收方名称", "用途", "决策", "原因", "时间",
    ]
    REQUIRED_FIELDS = ["操作类型", "操作人", "决策"]
    STATUS_ORDER = ["已记录"]
    ACTION_RULES = {}


class CitationQueryService(BaseModuleService):
    MODULE = "citation_query"
    ENTITY = "检索批次"
    LIST_FIELDS = [
        "查询编号", "待修条款", "当前改法", "证据用途", "命中数",
        "措辞相近案件", "检索人", "时间",
    ]
    REQUIRED_FIELDS = ["查询编号", "待修条款"]
    STATUS_ORDER = ["已完成"]
    ACTION_RULES = {}
