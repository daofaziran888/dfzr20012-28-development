<template>
  <section class="cite-page" data-testid="citation-workbench">
    <header class="page-head">
      <div>
        <h2>可引用候选集</h2>
        <p class="page-desc">
          按待修合同条款检索可类比案例，按实际适用事实区分支持 / 反对 / 无法比较；
          法务筛选片段并作者核认后，把案号、裁判原文与适用理由随修正建议送审批。
        </p>
      </div>
      <div class="page-actions">
        <button class="btn" type="button" data-testid="cite-refresh-audit" @click="loadAudit">刷新审计</button>
      </div>
    </header>

    <div v-if="incident" class="cite-banner warn" data-testid="cite-outage-banner">
      <strong>案例详情中断：</strong>
      裁判更正通知
      <span v-for="c in incident.corrections" :key="c.notice_code" class="cite-tag dark">{{ c.notice_code }}</span>
      刚到，案例详情暂时读不到（{{ incident.reason }}）。候选检索走本地候选索引、引用走已核验凭据，
      <strong>已核引文可立即采纳送审，无需等待详情恢复</strong>；更正中的旧结论不会被当作新结论。
    </div>

    <ol class="cite-steps">
      <li :class="{ active: !!searchResult }">1. 按待修条款检索</li>
      <li :class="{ active: Object.keys(screenings).length > 0 }">2. 按事实筛选立场并核认</li>
      <li :class="{ active: !!adoptResult }">3. 选中引文采纳建议送审批</li>
      <li :class="{ active: !!transferResult }">4. 凭据转交范围控制与审计</li>
    </ol>

    <!-- 第一步：检索 -->
    <form class="filter-bar cite-form" @submit.prevent="doSearch">
      <label class="cite-field grow">
        <span>待修合同条款（用于检索类比案例）</span>
        <textarea v-model="form.clause" rows="3" data-testid="cite-clause"></textarea>
      </label>
      <label class="cite-field grow">
        <span>当前改法</span>
        <textarea v-model="form.amendment" rows="3"></textarea>
      </label>
      <label class="cite-field narrow">
        <span>当前办理用途（凭据用途范围）</span>
        <input v-model="form.purpose" data-testid="cite-purpose" />
      </label>
      <label class="cite-field narrow">
        <span>法务作者</span>
        <input v-model="form.reviewer" data-testid="cite-reviewer" />
      </label>
      <button class="btn primary" type="submit" data-testid="cite-search" :disabled="searching">
        {{ searching ? '检索中…' : '检索候选案例' }}
      </button>
    </form>
    <p v-if="searchError" class="error-text" role="alert">{{ searchError }}</p>

    <div v-if="searchResult" class="cite-search-meta" data-testid="cite-search-meta">
      <span>查询批次 <code>{{ searchResult.query_id }}</code></span>
      <span>命中 <strong>{{ searchResult.total }}</strong> 个候选</span>
      <span>措辞相近对：
        <span v-for="ref in searchResult.wording_close_pair" :key="ref" class="cite-tag">{{ ref }}</span>
      </span>
      <span class="cite-notice">{{ searchResult.ranking_notice }}</span>
    </div>

    <div v-if="searchResult" class="cite-cards">
      <article
        v-for="c in searchResult.candidates"
        :key="c.case_ref"
        class="cite-card"
        :data-testid="`cite-card-${c.case_ref}`"
        :data-stance="c.stance"
      >
        <header class="cite-card-head">
          <div class="cite-card-title">
            <span class="cite-rank" :title="`相似度排名第 ${c.rank}`">#{{ c.rank }}</span>
            <strong>{{ c.case_ref }} · {{ c.case_name }}</strong>
          </div>
          <div class="cite-badges">
            <span class="cite-badge sim" :title="`措辞相似度 ${c.similarity}`">相似度 {{ (c.similarity * 100).toFixed(1) }}%</span>
            <span v-if="c.wording_close" class="cite-badge close">措辞相近</span>
            <span class="cite-badge stance" :class="stanceClass(c.stance)" :data-testid="`cite-stance-${c.case_ref}`">
              {{ c.stance }}
            </span>
            <span v-if="c.purpose_eligible" class="cite-badge ok">用途匹配</span>
            <span v-else-if="c.credential" class="cite-badge muted">用途不覆盖</span>
            <span v-else class="cite-badge muted">无已核凭据</span>
          </div>
        </header>

        <dl class="cite-meta-grid">
          <dt>案号 / 版本</dt>
          <dd>{{ c.case_number }} ｜ {{ c.judgment_version }}</dd>
          <dt>案由</dt>
          <dd>{{ c.cause }}</dd>
          <dt>在库裁判结论</dt>
          <dd>{{ c.recorded_result }}</dd>
        </dl>

        <p class="cite-reason"><strong>事实分类理由：</strong>{{ c.stance_reason }}</p>

        <div class="cite-facts">
          <div>
            <span class="cite-sub">实际适用事实</span>
            <ul><li v-for="(f, i) in c.applicable_facts" :key="i">{{ f }}</li></ul>
          </div>
          <div v-if="Object.keys(c.fact_dimensions).length">
            <span class="cite-sub">事实维度</span>
            <dl class="cite-dim">
              <template v-for="(v, k) in c.fact_dimensions" :key="k">
                <dt>{{ k }}</dt><dd>{{ v }}</dd>
              </template>
            </dl>
          </div>
        </div>

        <div v-if="c.correction" class="cite-banner warn compact" :data-testid="`cite-correction-${c.case_ref}`">
          <strong>裁判更正中（{{ c.correction.notice_code }} · {{ c.correction.status }}）：</strong>
          旧结论：{{ c.correction.old_conclusion }}
          <span class="cite-corr-new">更正后新结论：{{ c.correction.new_conclusion ?? '尚未取得（详情中断，不得伪造为新结论）' }}</span>
        </div>

        <div v-if="c.credential" class="cite-cred">
          <div class="cite-cred-head">
            <strong>可验引文凭据 {{ c.credential.credential_id }}</strong>
            <span class="cite-badge ok">{{ c.credential.verification_status }} / {{ c.credential.credential_status }}</span>
          </div>
          <dl class="cite-meta-grid">
            <dt>签发人</dt><dd>{{ c.credential.issuer }}（{{ c.credential.issuing_authority }}，{{ c.credential.issued_date }}）</dd>
            <dt>有效用途</dt><dd>{{ c.credential.valid_purpose }}（允许：{{ c.credential.allowed_purposes.join('、') }}）</dd>
            <dt>裁判版本</dt><dd>{{ c.credential.judgment_version }} ｜ 完整原文{{ c.credential.has_full_text ? '齐备' : '缺失' }}</dd>
          </dl>
          <details class="cite-text">
            <summary>查看裁判完整原文（引用即以该原文为准）</summary>
            <pre>{{ c.judgment_text }}</pre>
          </details>
        </div>

        <details v-else class="cite-text">
          <summary>查看案例裁判原文/摘录</summary>
          <pre>{{ c.judgment_text }}</pre>
        </details>

        <!-- 第二步：筛选片段 + 核认 -->
        <div class="cite-screen">
          <div class="cite-screen-grid">
            <label class="cite-field">
              <span>法务选中的引用片段</span>
              <textarea v-model="draftFor(c).fragment" rows="2" :data-testid="`cite-fragment-${c.case_ref}`"></textarea>
            </label>
            <label class="cite-field">
              <span>适用理由（送入审批）</span>
              <textarea v-model="draftFor(c).reason" rows="2"></textarea>
            </label>
          </div>
          <div class="cite-screen-actions">
            <label class="cite-inline">
              筛选立场
              <select v-model="draftFor(c).stance" :data-testid="`cite-stance-select-${c.case_ref}`">
                <option value="支持">支持</option>
                <option value="反对">反对</option>
                <option value="无法比较">无法比较</option>
              </select>
            </label>
            <button class="btn" type="button" :data-testid="`cite-screen-${c.case_ref}`"
                    :disabled="busyRef === c.case_ref" @click="doScreen(c, false)">
              记录筛选
            </button>
            <button class="btn primary" type="button" :data-testid="`cite-screen-confirm-${c.case_ref}`"
                    :disabled="busyRef === c.case_ref" @click="doScreen(c, true)">
              筛选并作者核认
            </button>
            <button v-if="screenings[c.case_ref] && screenings[c.case_ref].核认状态 !== '已核认'"
                    class="btn" type="button" :data-testid="`cite-verify-${c.case_ref}`"
                    :disabled="busyRef === c.case_ref" @click="doVerify(c)">
              核认筛选记录 #{{ screenings[c.case_ref].id }}
            </button>
            <span v-if="screenings[c.case_ref]" class="cite-chip"
                  :class="screenings[c.case_ref].核认状态 === '已核认' ? 'ok' : 'warn'">
              筛选记录 #{{ screenings[c.case_ref].id }} · {{ screenings[c.case_ref].核认状态 }}
              <template v-if="screenings[c.case_ref].核认人"> · 核认人 {{ screenings[c.case_ref].核认人 }}</template>
            </span>
            <label class="cite-inline cite-choose">
              <input type="checkbox" :value="c.case_ref" v-model="chosen"
                     :disabled="!isVerified(c)" :data-testid="`cite-choose-${c.case_ref}`" />
              加入采纳引用包
            </label>
          </div>
        </div>
      </article>
    </div>

    <!-- 第三步：采纳送审 + 受理核对 -->
    <section class="cite-panel" data-testid="cite-adopt-panel">
      <h3>采纳修正建议并送审批</h3>
      <div class="cite-form">
        <label class="cite-field narrow">
          <span>修正建议 ID（场景为 REPL-0004 = 4）</span>
          <input v-model.number="adoptForm.replacementId" type="number" min="1" data-testid="cite-repl-id" />
        </label>
        <label class="cite-field narrow">
          <span>收件人（原内审人员）</span>
          <input v-model="adoptForm.recipient" data-testid="cite-recipient" />
        </label>
        <label class="cite-field narrow">
          <span>收件人类型</span>
          <input v-model="adoptForm.recipientType" />
        </label>
        <label class="cite-field narrow">
          <span>证据用途</span>
          <input v-model="adoptForm.purpose" />
        </label>
        <button class="btn primary" type="button" data-testid="cite-adopt"
                :disabled="adopting || chosen.length === 0" @click="doAdopt">
          {{ adopting ? '采纳送审中…' : `采纳选中的 ${chosen.length} 条已核引文` }}
        </button>
      </div>
      <p v-if="chosen.length === 0" class="cite-hint">请先在候选卡片上完成“筛选并作者核认”，再勾选加入引用包；排名与系统分类不能代替核认。</p>
      <p v-if="adoptError" class="error-text" role="alert" data-testid="cite-adopt-error">{{ adoptError }}</p>

      <div v-if="adoptResult" class="cite-intake" data-testid="cite-intake">
        <div class="cite-intake-head">
          <span class="cite-decision" :class="adoptResult.intake.can_accept ? 'ok' : 'deny'" data-testid="cite-intake-decision">
            审批{{ adoptResult.intake.decision }}
          </span>
          <span class="cite-chip ok">引文依据：{{ adoptResult.intake.citation_basis }}</span>
          <span class="cite-chip">{{ adoptResult.package.包编号 }} → {{ adoptResult.package.收件人 }}（原内审人员）</span>
          <span class="cite-chip" v-if="!adoptResult.intake.detail_service_available">案例详情中断中（不阻断已核引文）</span>
        </div>
        <p class="cite-summary">{{ adoptResult.intake.summary }}</p>
        <ul class="cite-checks">
          <li v-for="chk in adoptResult.intake.checks" :key="chk.code" :class="{ fail: chk.blocking && !chk.passed }">
            <span class="cite-check-icon">{{ chk.passed ? '✓' : (chk.blocking ? '✕' : '·') }}</span>
            <strong>{{ chk.label }}</strong>
            <span class="cite-check-detail">{{ chk.detail }}</span>
          </li>
        </ul>
        <div v-for="cite in adoptResult.package.citations" :key="cite.citation_id" class="cite-snapshot"
             :data-testid="`cite-snapshot-${cite.case_ref}`">
          <header>
            <strong>{{ cite.case_ref }} · {{ cite.case_number }} · {{ cite.judgment_version }}</strong>
            <span class="cite-badge stance" :class="stanceClass(cite.stance)">{{ cite.stance }}</span>
            <span class="cite-badge ok">{{ cite.citation_basis }}</span>
            <span class="cite-badge">{{ cite.issuer }}</span>
          </header>
          <p><strong>适用理由：</strong>{{ cite.application_reason }}</p>
          <p class="cite-version-nature">{{ cite.version_nature }}；凭据用途：{{ cite.purpose }}（{{ cite.credential_id }}）</p>
          <details class="cite-text">
            <summary>审批复核用裁判原文（实际引用范围快照，{{ cite.original_text.length }} 字）</summary>
            <pre>{{ cite.original_text }}</pre>
          </details>
        </div>
      </div>
    </section>

    <!-- 第四步：凭据转交控制 -->
    <section class="cite-panel" data-testid="cite-transfer-panel">
      <h3>可验引文凭据转交控制</h3>
      <p class="cite-hint">
        凭据只允许在载明的有效用途内、向内部办理环节转交；同一凭据转给外部签约方将被系统拒绝并留审计。
      </p>
      <div class="cite-form">
        <label class="cite-field narrow">
          <span>凭据编号</span>
          <input v-model="transferForm.credentialId" data-testid="cite-cred-id" />
        </label>
        <label class="cite-field narrow">
          <span>接收方类型</span>
          <select v-model="transferForm.targetType" data-testid="cite-target-type" @change="syncTargetName">
            <option value="外部签约方">外部签约方</option>
            <option value="内部内审">内部内审</option>
            <option value="内部法务">内部法务</option>
          </select>
        </label>
        <label class="cite-field grow">
          <span>接收方名称</span>
          <input v-model="transferForm.targetName" data-testid="cite-target-name" />
        </label>
        <label class="cite-field narrow">
          <span>转交用途</span>
          <input v-model="transferForm.purpose" data-testid="cite-transfer-purpose" />
        </label>
        <button class="btn primary" type="button" data-testid="cite-transfer"
                :disabled="transferring" @click="doTransfer">
          {{ transferring ? '处理中…' : '执行转交校验' }}
        </button>
      </div>
      <p v-if="transferError" class="error-text" role="alert">{{ transferError }}</p>
      <div v-if="transferResult" class="cite-transfer-result"
           :class="transferResult.allowed ? 'ok' : 'deny'" data-testid="cite-transfer-result">
        <strong>{{ transferResult.allowed ? '转交放行' : '转交被拒绝' }}（{{ transferResult.code }}）</strong>
        <p>{{ transferResult.message }}</p>
        <span class="cite-chip">审计 {{ transferResult.audit.审计编号 }} · 决策：{{ transferResult.audit.决策 }}</span>
      </div>
    </section>

    <!-- 审计日志 -->
    <section class="cite-panel">
      <h3>引用与转交审计</h3>
      <div class="table-scroll">
        <table class="data-table cite-audit-table">
          <thead>
            <tr><th>审计编号</th><th>操作</th><th>决策</th><th>凭据/包</th><th>接收方</th><th>用途</th><th>原因</th><th>时间</th></tr>
          </thead>
          <tbody>
            <tr v-for="a in auditItems" :key="a.id" :data-testid="`cite-audit-${a.id}`">
              <td>{{ a.审计编号 }}</td>
              <td>{{ a.操作类型 }}</td>
              <td><span class="cite-badge" :class="a.决策 === '拒绝' || a.决策 === '不予受理' ? 'deny' : 'ok'">{{ a.决策 }}</span></td>
              <td>{{ a.凭据编号 || a.引用包编号 }}</td>
              <td>{{ a.接收方类型 }} {{ a.接收方名称 }}</td>
              <td>{{ a.用途 }}</td>
              <td class="cite-reason-cell">{{ a.原因 }}</td>
              <td>{{ a.时间 }}</td>
            </tr>
            <tr v-if="!auditItems.length"><td colspan="8" class="empty-state">暂无审计记录</td></tr>
          </tbody>
        </table>
      </div>
    </section>
  </section>
</template>

<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'

import {
  adoptWithCitations,
  getCitationState,
  listAudit,
  screenCandidate,
  searchCandidates,
  transferCredential,
  verifySelection,
} from '@/api/citation'
import type {
  AdoptWithCitationsResult,
  AuditEvent,
  Candidate,
  CitationState,
  SearchResult,
  SelectionRow,
  TransferResult,
} from '@/api/citation'

const DEFAULT_CLAUSE =
  '第8条 违约责任：乙方违约的，应向甲方支付合同总额50%的违约金；违约金不足以弥补损失的，乙方还应赔偿甲方全部直接损失、间接损失及预期利益损失。'
const DEFAULT_AMENDMENT =
  '将违约金上限调整为合同总额的20%，且不超过实际损失的1.3倍；赔偿范围仅限可举证的直接损失，排除间接损失与预期利益。'

interface CardDraft {
  fragment: string
  reason: string
  stance: string
}

const form = reactive({
  clause: DEFAULT_CLAUSE,
  amendment: DEFAULT_AMENDMENT,
  purpose: '复核历史赔偿',
  reviewer: '张法务',
})

const state = ref<CitationState | null>(null)
const incident = ref<{ corrections: CitationState['active_corrections']; reason: string } | null>(null)

const searching = ref(false)
const searchError = ref('')
const searchResult = ref<SearchResult | null>(null)

const drafts = reactive<Record<string, CardDraft>>({})
const screenings = reactive<Record<string, SelectionRow>>({})
const chosen = ref<string[]>([])
const busyRef = ref<string | null>(null)

const adoptForm = reactive({ replacementId: 4, recipient: '张法务', recipientType: '内部内审', purpose: '复核历史赔偿' })
const adopting = ref(false)
const adoptError = ref('')
const adoptResult = ref<AdoptWithCitationsResult | null>(null)

const transferForm = reactive({
  credentialId: 'CRED-C3-2026-001',
  targetType: '外部签约方',
  targetName: '深圳数据通信息技术有限公司',
  purpose: '复核历史赔偿',
  operator: '张法务',
})
const transferring = ref(false)
const transferError = ref('')
const transferResult = ref<TransferResult | null>(null)

const auditItems = ref<AuditEvent[]>([])

function stanceClass(stance: string): string {
  if (stance === '支持') return 'support'
  if (stance === '反对') return 'oppose'
  return 'incomparable'
}

function draftFor(c: Candidate): CardDraft {
  if (!drafts[c.case_ref]) {
    drafts[c.case_ref] = {
      fragment: c.recorded_result || c.clause_wording,
      reason: c.stance_reason,
      stance: c.stance,
    }
  }
  return drafts[c.case_ref]
}

function isVerified(c: Candidate): boolean {
  return screenings[c.case_ref]?.核认状态 === '已核认'
}

async function loadState() {
  try {
    const payload = await getCitationState()
    state.value = payload
    const ds = payload.detail_state
    if (ds?.详情服务可用 === false) {
      incident.value = { corrections: payload.active_corrections, reason: ds.中断原因 || '案例详情服务中断' }
    } else {
      incident.value = null
    }
  } catch {
    // 状态横幅加载失败不阻断主流程
  }
}

async function loadAudit() {
  try {
    const payload = await listAudit(50)
    auditItems.value = payload.items
  } catch {
    auditItems.value = []
  }
}

async function doSearch() {
  searching.value = true
  searchError.value = ''
  try {
    const result = await searchCandidates({
      clause: form.clause,
      amendment: form.amendment,
      purpose: form.purpose,
      reviewer: form.reviewer,
    })
    searchResult.value = result
    for (const c of result.candidates) {
      draftFor(c)
    }
  } catch (error) {
    searchError.value = error instanceof Error ? error.message : '检索失败'
    searchResult.value = null
  } finally {
    searching.value = false
  }
}

async function doScreen(c: Candidate, confirm: boolean) {
  const draft = draftFor(c)
  busyRef.value = c.case_ref
  try {
    const result = await screenCandidate({
      case_ref: c.case_ref,
      stance: draft.stance,
      fragment: draft.fragment,
      reason: draft.reason,
      reviewer: form.reviewer,
      purpose: form.purpose,
      confirm,
    })
    screenings[c.case_ref] = result.selection
  } catch (error) {
    searchError.value = error instanceof Error ? error.message : '筛选失败'
  } finally {
    busyRef.value = null
  }
}

async function doVerify(c: Candidate) {
  const existing = screenings[c.case_ref]
  if (!existing) return
  busyRef.value = c.case_ref
  try {
    const result = await verifySelection(existing.id, form.reviewer)
    screenings[c.case_ref] = result.selection
  } catch (error) {
    searchError.value = error instanceof Error ? error.message : '核认失败'
  } finally {
    busyRef.value = null
  }
}

async function doAdopt() {
  adoptError.value = ''
  adoptResult.value = null
  const refs = chosen.value
    .map((caseRef) => screenings[caseRef])
    .filter((sel): sel is SelectionRow => !!sel && sel.核认状态 === '已核认')
    .map((sel) => ({ selection_id: sel.id }))
  if (refs.length === 0) {
    adoptError.value = '选中的候选均未完成作者核认，不能采纳。'
    return
  }
  adopting.value = true
  try {
    const result = await adoptWithCitations({
      replacementId: adoptForm.replacementId,
      selections: refs,
      reviewer: form.reviewer,
      recipient: adoptForm.recipient,
      recipient_type: adoptForm.recipientType,
      purpose: adoptForm.purpose,
    })
    adoptResult.value = result
    await Promise.all([loadAudit(), loadState()])
  } catch (error) {
    adoptError.value = error instanceof Error ? error.message : '采纳送审失败'
  } finally {
    adopting.value = false
  }
}

function syncTargetName() {
  if (transferForm.targetType === '外部签约方') {
    transferForm.targetName = '深圳数据通信息技术有限公司'
  } else {
    transferForm.targetName = '张法务'
  }
}

async function doTransfer() {
  transferError.value = ''
  transferResult.value = null
  transferring.value = true
  try {
    transferResult.value = await transferCredential(transferForm.credentialId, {
      target_type: transferForm.targetType,
      target_name: transferForm.targetName,
      purpose: transferForm.purpose,
      operator: transferForm.operator,
    })
    await loadAudit()
  } catch (error) {
    transferError.value = error instanceof Error ? error.message : '转交校验失败'
  } finally {
    transferring.value = false
  }
}

onMounted(() => {
  void loadState()
  void loadAudit()
  void doSearch()
})
</script>

<style scoped>
.cite-page { display: flex; flex-direction: column; gap: 14px; }
.cite-banner { border: 1px solid var(--border); border-radius: 10px; padding: 12px 14px; font-size: 13px; line-height: 1.7; background: #fff; }
.cite-banner.warn { background: #fff7ed; border-color: #f0c08a; color: #7c3f0d; }
.cite-banner.compact { margin: 10px 0; padding: 8px 10px; font-size: 12.5px; }
.cite-corr-new { display: block; margin-top: 4px; color: #9a3412; }
.cite-tag { display: inline-block; background: #e6ede7; color: #344e40; border-radius: 999px; padding: 1px 9px; font-size: 12px; margin: 0 3px; }
.cite-tag.dark { background: #7c3f0d; color: #fff; }
.cite-steps { display: flex; flex-wrap: wrap; gap: 8px; list-style: none; margin: 0; padding: 0; }
.cite-steps li { flex: 1; min-width: 150px; background: #fff; border: 1px solid var(--border); border-radius: 8px; padding: 9px 12px; font-size: 13px; color: var(--muted); }
.cite-steps li.active { border-color: #708c70; color: #163e32; font-weight: 700; background: #eef3ea; }
.cite-form { background: #fff; border: 1px solid var(--border); border-radius: 10px; padding: 14px; gap: 12px; align-items: flex-end; }
.cite-field { display: flex; flex-direction: column; gap: 5px; font-size: 12px; color: var(--muted); }
.cite-field.grow { flex: 2 1 320px; }
.cite-field.narrow { flex: 0 1 170px; min-width: 140px; }
.cite-field input, .cite-field textarea, .cite-field select {
  font: inherit; border: 1px solid #9eafa4; border-radius: 6px; padding: 8px; width: 100%; background: #fff; color: #192e27;
}
.cite-field textarea { resize: vertical; }
.cite-search-meta { display: flex; flex-wrap: wrap; gap: 10px; align-items: center; font-size: 13px; color: var(--muted); background: #fff; border: 1px solid var(--border); border-radius: 10px; padding: 10px 14px; }
.cite-notice { flex-basis: 100%; color: #8a5a17; font-size: 12.5px; }
.cite-cards { display: flex; flex-direction: column; gap: 14px; }
.cite-card { background: #fff; border: 1px solid var(--border); border-radius: 12px; padding: 16px; box-shadow: 0 1px 2px rgb(25 46 39 / 4%); }
.cite-card[data-stance='支持'] { border-left: 4px solid #15803d; }
.cite-card[data-stance='反对'] { border-left: 4px solid #b42318; }
.cite-card[data-stance='无法比较'] { border-left: 4px solid #94a3b8; }
.cite-card-head { display: flex; justify-content: space-between; gap: 12px; align-items: flex-start; flex-wrap: wrap; }
.cite-card-title { display: flex; align-items: center; gap: 10px; font-size: 15px; }
.cite-rank { background: #173c32; color: #fff; border-radius: 6px; padding: 2px 8px; font-size: 12px; font-family: monospace; }
.cite-badges { display: flex; flex-wrap: wrap; gap: 6px; }
.cite-badge { display: inline-block; border-radius: 999px; padding: 2px 10px; font-size: 12px; border: 1px solid var(--border); background: #f1f5f2; color: #344e40; white-space: nowrap; }
.cite-badge.sim { font-family: monospace; }
.cite-badge.close { background: #e0e7ff; border-color: #c7d2fe; color: #3730a3; }
.cite-badge.ok { background: #dcfce7; border-color: #86efac; color: #166534; }
.cite-badge.muted { background: #f1f5f9; color: #64748b; }
.cite-badge.stance.support { background: #dcfce7; border-color: #86efac; color: #166534; font-weight: 700; }
.cite-badge.stance.oppose { background: #fee2e2; border-color: #fca5a5; color: #991b1b; font-weight: 700; }
.cite-badge.stance.incomparable { background: #e2e8f0; border-color: #cbd5e1; color: #475569; font-weight: 700; }
.cite-meta-grid { display: grid; grid-template-columns: 110px 1fr; gap: 4px 12px; margin: 10px 0; font-size: 13px; }
.cite-meta-grid dt { color: var(--muted); }
.cite-meta-grid dd { margin: 0; }
.cite-reason { font-size: 13px; line-height: 1.7; background: #f6f8f5; border-radius: 8px; padding: 9px 12px; margin: 8px 0; }
.cite-facts { display: grid; grid-template-columns: 1.2fr 1fr; gap: 14px; font-size: 13px; }
.cite-sub { font-weight: 700; color: #344e40; display: block; margin-bottom: 4px; }
.cite-facts ul { margin: 0; padding-left: 18px; line-height: 1.7; }
.cite-dim { display: grid; grid-template-columns: auto 1fr; gap: 2px 10px; margin: 0; }
.cite-dim dt { color: var(--muted); }
.cite-dim dd { margin: 0; }
.cite-cred { border: 1px dashed #708c70; border-radius: 10px; padding: 10px 12px; margin: 10px 0; background: #f4f8f1; }
.cite-cred-head { display: flex; justify-content: space-between; align-items: center; gap: 8px; flex-wrap: wrap; }
.cite-text { margin: 8px 0; }
.cite-text summary { cursor: pointer; font-size: 13px; color: #175849; font-weight: 600; }
.cite-text pre { white-space: pre-wrap; word-break: break-word; background: #1e293b; color: #e2e8f0; border-radius: 8px; padding: 12px; font-size: 12.5px; line-height: 1.7; max-height: 360px; overflow: auto; font-family: inherit; }
.cite-screen { border-top: 1px solid var(--border); margin-top: 12px; padding-top: 12px; }
.cite-screen-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; }
.cite-screen-actions { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; margin-top: 10px; }
.cite-inline { display: inline-flex; align-items: center; gap: 6px; font-size: 13px; color: var(--muted); }
.cite-inline select { padding: 6px 8px; border: 1px solid #9eafa4; border-radius: 6px; font: inherit; }
.cite-choose { margin-left: auto; font-weight: 600; color: #163e32; }
.cite-chip { display: inline-block; border-radius: 999px; padding: 3px 10px; font-size: 12px; border: 1px solid var(--border); background: #f1f5f2; color: #344e40; }
.cite-chip.ok { background: #dcfce7; border-color: #86efac; color: #166534; }
.cite-chip.warn { background: #fef3c7; border-color: #fcd34d; color: #92400e; }
.cite-panel { background: #fff; border: 1px solid var(--border); border-radius: 12px; padding: 16px; display: flex; flex-direction: column; gap: 10px; }
.cite-panel h3 { margin: 0; font-size: 17px; }
.cite-hint { font-size: 12.5px; color: var(--muted); margin: 0; line-height: 1.7; }
.cite-intake { border: 1px solid var(--border); border-radius: 10px; padding: 14px; background: #fbfcf9; display: flex; flex-direction: column; gap: 10px; }
.cite-intake-head { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
.cite-decision { font-size: 16px; font-weight: 800; border-radius: 8px; padding: 5px 14px; }
.cite-decision.ok { background: #166534; color: #fff; }
.cite-decision.deny { background: #991b1b; color: #fff; }
.cite-summary { margin: 0; font-size: 13.5px; line-height: 1.7; }
.cite-checks { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 6px; }
.cite-checks li { display: grid; grid-template-columns: 22px 220px 1fr; gap: 8px; align-items: baseline; font-size: 12.5px; background: #fff; border: 1px solid var(--border); border-radius: 8px; padding: 7px 10px; }
.cite-checks li.fail { border-color: #fca5a5; background: #fef2f2; }
.cite-check-icon { font-weight: 800; color: #16a34a; }
.cite-checks li.fail .cite-check-icon { color: #b42318; }
.cite-check-detail { color: var(--muted); }
.cite-snapshot { border: 1px solid #cfe0d4; border-radius: 10px; padding: 12px; background: #fff; display: flex; flex-direction: column; gap: 6px; }
.cite-snapshot header { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
.cite-snapshot p { margin: 0; font-size: 13px; line-height: 1.7; }
.cite-version-nature { color: #92400e; font-size: 12.5px; }
.cite-transfer-result { border-radius: 10px; padding: 12px 14px; font-size: 13px; line-height: 1.7; border: 1px solid; }
.cite-transfer-result.ok { background: #f0fdf4; border-color: #86efac; color: #14532d; }
.cite-transfer-result.deny { background: #fef2f2; border-color: #fca5a5; color: #7f1d1d; }
.cite-transfer-result p { margin: 6px 0; }
.cite-audit-table td { vertical-align: top; }
.cite-reason-cell { max-width: 320px; font-size: 12px; color: var(--muted); line-height: 1.6; }
@media (max-width: 900px) {
  .cite-facts, .cite-screen-grid { grid-template-columns: 1fr; }
  .cite-checks li { grid-template-columns: 22px 1fr; }
  .cite-check-detail { grid-column: 2; }
  .cite-choose { margin-left: 0; }
}
</style>
