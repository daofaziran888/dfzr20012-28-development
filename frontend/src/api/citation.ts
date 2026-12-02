/** 可引用候选集接口封装：检索、筛选核认、凭据转交、带引用采纳与受理核对。 */
import { request } from './client'

export type Stance = '支持' | '反对' | '无法比较'

export interface CredentialBrief {
  credential_id: string
  issuer: string
  issuing_authority: string
  issued_date: string
  valid_purpose: string
  allowed_purposes: string[]
  judgment_version: string
  verification_status: string
  credential_status: string
  has_full_text: boolean
  purpose_matches_query: boolean
}

export interface CorrectionBrief {
  notice_code: string
  status: string
  received_at: string
  old_conclusion: string
  new_conclusion: string | null
  new_version: string
  detail_readable: boolean
  notice: string
}

export interface Candidate {
  id: number
  case_ref: string
  case_code: string
  case_name: string
  case_number: string
  cause: string
  recorded_result: string
  judgment_version: string
  clause_wording: string
  judgment_text: string
  similarity: number
  rank: number
  stance: Stance | string
  stance_reason: string
  matched_facts: string[]
  fact_gaps: string[]
  applicable_facts: string[]
  fact_dimensions: Record<string, string>
  wording_close: boolean
  detail_available: boolean
  correction: CorrectionBrief | null
  credential: CredentialBrief | null
  purpose_eligible: boolean
}

export interface SearchResult {
  ok: boolean
  query_id: string
  clause: string
  amendment: string
  purpose: string
  profile: Record<string, string>
  total: number
  wording_close_pair: string[]
  detail_service_available: boolean
  ranking_notice: string
  candidates: Candidate[]
}

export interface SelectionRow {
  id: number
  登记编号: string
  查询批次?: string
  候选编号: string
  案号: string
  案例名称?: string
  裁判版本: string
  立场: string
  系统建议立场?: string
  筛选片段: string
  适用理由: string
  筛选人: string
  核认状态: string
  核认人: string
  核认时间?: string
  证据用途: string
  凭据编号: string
  status: string
  备注说明?: string
}

export interface IntakeCheck {
  code: string
  label: string
  passed: boolean
  blocking: boolean
  detail: string
}

export interface IntakeReport {
  ok: boolean
  approval_id: number
  package_id: number
  decision: string
  can_accept: boolean
  citation_basis: string
  detail_service_available: boolean
  recipient: string
  purpose: string
  citation_count: number
  checks: IntakeCheck[]
  blockers: { code: string; detail: string }[]
  summary: string
  checked_at: string
}

export interface CitationSnapshot {
  citation_id: string
  case_ref: string
  case_number: string
  case_name: string
  judgment_version: string
  version_nature: string
  stance: string
  selected_fragment: string
  original_text: string
  application_reason: string
  credential_id: string
  issuer: string
  issuing_authority: string
  issued_date: string
  valid_purpose: string
  allowed_purposes: string[]
  purpose: string
  text_digest: string
  verification_status: string
  citation_basis: string
  correction: CorrectionBrief | null
}

export interface CitationPackage {
  id: number
  包编号: string
  建议条目编号: string
  证据用途: string
  采纳法务: string
  收件人: string
  收件人类型: string
  引用条数: number
  引用案号: string
  引用版本: string
  引文依据: string
  实际引用范围: string
  citations: CitationSnapshot[]
  受理状态: string
}

export interface AdoptWithCitationsResult {
  ok: boolean
  message: string
  approval: Record<string, unknown> & { id: number; 受理状态?: string; 受理结论?: string }
  package_id: number
  package: CitationPackage
  intake: IntakeReport
}

export interface TransferResult {
  ok: boolean
  allowed: boolean
  code: string
  message: string
  credential_id: string
  target: { target_type: string; target_name: string }
  audit: { 审计编号: string; 决策: string }
}

export interface AuditEvent {
  id: number
  审计编号: string
  凭据编号: string
  引用包编号: string
  操作类型: string
  操作人: string
  接收方类型: string
  接收方名称: string
  用途: string
  决策: string
  原因: string
  时间: string
}

export interface CitationState {
  ok: boolean
  detail_state: { 详情服务可用?: boolean; 状态?: string; 中断原因?: string; 关联更正通知?: string }
  active_corrections: CorrectionBrief[]
}

async function parseJson<T>(response: Response): Promise<T> {
  let payload: unknown = null
  try {
    payload = await response.json()
  } catch {
    payload = null
  }
  if (!response.ok) {
    const p = (payload ?? {}) as Record<string, unknown>
    let message: string | undefined
    let code: string | undefined
    const detail = p.detail
    if (detail && typeof detail === 'object') {
      const d = detail as Record<string, unknown>
      if (typeof d.message === 'string') message = d.message
      if (typeof d.code === 'string') code = d.code
    }
    if (typeof p.message === 'string') message = message ?? p.message
    if (typeof p.code === 'string') code = code ?? p.code
    const error = new Error(message || `接口返回 ${response.status}`) as Error & { code?: string }
    if (code) error.code = code
    throw error
  }
  return payload as T
}

export async function searchCandidates(payload: {
  clause: string
  amendment?: string
  purpose?: string
  reviewer?: string
}): Promise<SearchResult> {
  const response = await request('/api/citation/search', {
    method: 'POST',
    body: JSON.stringify(payload),
  })
  return parseJson<SearchResult>(response)
}

export async function screenCandidate(payload: {
  case_ref: string
  stance?: string
  fragment?: string
  reason?: string
  reviewer: string
  purpose?: string
  confirm?: boolean
}): Promise<{ ok: boolean; selection: SelectionRow; system_stance: string }> {
  const response = await request('/api/citation/screen', {
    method: 'POST',
    body: JSON.stringify(payload),
  })
  return parseJson(response)
}

export async function verifySelection(
  selectionId: number,
  reviewer?: string,
): Promise<{ ok: boolean; selection: SelectionRow; message: string }> {
  const response = await request(`/api/citation/selections/${selectionId}/verify`, {
    method: 'POST',
    body: JSON.stringify({ reviewer }),
  })
  return parseJson(response)
}

export async function adoptWithCitations(payload: {
  replacementId: number
  selections: { selection_id?: number; case_ref?: string; stance?: string; fragment?: string; reason?: string }[]
  reviewer: string
  recipient?: string
  recipient_type?: string
  purpose: string
}): Promise<AdoptWithCitationsResult> {
  const response = await request(`/api/citation/replacements/${payload.replacementId}/adopt`, {
    method: 'POST',
    body: JSON.stringify({
      selections: payload.selections,
      reviewer: payload.reviewer,
      recipient: payload.recipient,
      recipient_type: payload.recipient_type ?? '内部内审',
      purpose: payload.purpose,
    }),
  })
  return parseJson<AdoptWithCitationsResult>(response)
}

export async function transferCredential(
  credentialId: string,
  payload: { target_type: string; target_name: string; purpose?: string; operator?: string },
): Promise<TransferResult> {
  const response = await request(`/api/citation/credentials/${encodeURIComponent(credentialId)}/transfer`, {
    method: 'POST',
    body: JSON.stringify(payload),
  })
  return parseJson<TransferResult>(response)
}

export async function listAudit(limit = 50): Promise<{ ok: boolean; items: AuditEvent[] }> {
  const response = await request(`/api/citation/audit?limit=${limit}`)
  return parseJson(response)
}

export async function getCitationState(): Promise<CitationState> {
  const response = await request('/api/citation/state')
  return parseJson<CitationState>(response)
}
