# 合同风险条款审查台

法务、业务人员和签约方在审查台中对合同条款进行文本比对、风险提示和条款修正，系统基于本地规则匹配识别常见条款陷阱并提供替换建议。

界面使用 Vue 3 + Vite + TypeScript，服务使用 FastAPI（Python）。
两边各自独立启动，前端 dev server 已关掉自动打开页面，启动后按终端打印的地址手工打开。

## 目录结构

```text
.
├── frontend/                 Vue 3 + Vite + TypeScript 前端
│   ├── src/views/WorkbenchView.vue|tsx  全部模块共享工作台
│   ├── src/data/modules.ts              18个业务模块配置
│   ├── src/api/              统一请求封装
│   └── vite.config.ts        dev server 配置（open: false）
├── backend/                  FastAPI（Python） 后端
│   ├── app/routers/resource.py  通用查询/导出/登记/动作接口
│   ├── app/services/<key>.py    每个模块独立领域逻辑
│   ├── app/services/base.py     共享服务骨架
│   └── app/store.py          内存数据仓库与示例数据
├── .gitignore
└── docker-compose.yml
```

## 启动

### 后端

```bash
cd backend
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
./run.sh
```

健康检查：`curl http://127.0.0.1:8000/api/health`

### 前端

```bash
cd frontend
npm ci
npm run dev
```

前端默认监听 `http://127.0.0.1:5173/`，dev server 不会自动打开浏览器，
需要自己访问。`/api` 由 vite 代理到后端 `http://127.0.0.1:8000`。

## 业务模块

| 模块 | 目录 | 业务对象 | 主要字段 |
| --- | --- | --- | --- |
| 合同登记 | `contract` | 合同 | 合同名称、签约主体、合同金额 |
| 条款扫描 | `clause_scanner` | 扫描报告 | 被扫合同、扫描范围、扫描结果 |
| 风险记录 | `risk_entry` | 风险条目 | 风险类型、涉及条款、严重程度 |
| 修正建议 | `replacement` | 建议条目 | 原文摘录、风险说明、修正方案 |
| 审查规则 | `rule_set` | 规则 | 规则名称、适用情形、触发条件 |
| 模板管理 | `template` | 模板 | 模板名称、合同类型、版本号 |
| 版本比对 | `compare` | 比对记录 | 基准版本、对比版本、差异数量 |
| 审批流程 | `approval` | 审批节点 | 审批人、审批意见、审批时间 |
| 签章管理 | `stamp` | 签章记录 | 签章类型、用章时间、用章人员 |
| 签约方信息 | `party_info` | 签约方 | 主体名称、统一代码、法定代表人 |
| 归档记录 | `archive` | 归档 | 归档分类、保存位置、保管期限 |
| 到期提醒 | `expiry` | 提醒记录 | 关联合同、到期性质、提醒日期 |
| 条款冲突 | `conflict` | 冲突记录 | 冲突条款、冲突根源、协商方案 |
| 补充协议 | `amendment` | 补充协议 | 原始合同、补充内容、签署日期 |
| 争议案件 | `dispute` | 案件 | 案由、涉案合同、标的金额 |
| 风险统计 | `statistics` | 统计报告 | 统计周期、合同总数、风险合同数 |
| 外聘意见 | `external_opinion` | 意见书 | 律所名称、出具日期、法律意见 |
| 案例库 | `knowledge` | 案例 | 案例名称、案由分类、裁判结果 |

## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由。
- 各模块的校验和状态流转位于对应的服务文件中。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。

## 可引用候选集（案例库增强）

案例库新增“按待修合同条款检索可类比案例 → 法务筛选支持/反对片段并核认 →
把案号、裁判原文、适用理由随修正建议送审批 → 受理核对与凭据转交控制”的闭环。
前端入口为左侧导航「可引用候选集」（路由 `/citation`，视图
`frontend/src/views/CitationView.vue`）；领域逻辑在 `backend/app/services/citation.py`，
专用接口在 `backend/app/routers/citation.py`，`KnowledgeService` 同时以薄委托
暴露同一套能力。

### 场景种子（与任务脚本一一对应）

| 标识 | 含义 |
| --- | --- |
| `C2`（`KNOW-C2`，案号 `（2023）沪0115民初C2号`） | 与待修条款措辞几乎完全相同、相似度排名第一；实际事实为设备采购且损失已充分举证，按事实分类为**无法比较**（排名陷阱） |
| `C3`（`KNOW-C3`，案号 `（2024）京0108民初C3号`，版本 `v1.0-原裁判`） | 同次查询命中的另一个措辞相近案子；事实与改法一致，分类为**支持**；持有可验引文凭据 `CRED-C3-2026-001`（签发人沈砚之、有效用途`复核历史赔偿`、完整原文与哈希齐备） |
| `C4`（`KNOW-C4`，案号 `（2025）粤0305民初C4号`） | 事实相近但裁判方向相反（维持 50% 违约金），分类为**反对**；其凭据用途仅为`一般条款审查参考`，不能用于历史赔偿送审 |
| `REPL-0004`（修正建议 id=4） | 已准备好的历史赔偿复核专项建议，`原内审人员=张法务`，待修条款即检索输入 |
| `CORR-20261202-C3-01` | C3 裁判更正提交通知：状态`更正提交中`、新结论为空，`citation_state` 中案例详情服务中断 |

### 关键业务规则

1. **检索与分类分离**：相似度（序列匹配 + 字符二元组覆盖 + 词覆盖）只决定排序；
   `classify_stance` 按案例结构化的实际适用事实（合同类型家族、损失举证基础、
   办理场景、裁判方向）判定 `支持 / 反对 / 无法比较`。同一次查询的措辞相近对为
   `C2、C3`，但榜首 C2 是“无法比较”。
2. **作者核认不可省略**：筛选记录有 `待核认/已核认` 两态；采纳引用必须携带
   `已核认` 的筛选记录（或采纳时由法务作者当场核认），排名与系统分类不能代替核认。
3. **引用可核对案号与版本**：采纳时逐条核对案号、裁判版本、凭据完整原文与
   sha256；引用包是不可变快照（案号 + 裁判原文 + 适用理由 + 签发人 + 用途 +
   版本 + 更正状态），审批复核期间保留实际引用范围。
4. **用途最小范围**：仅当办理用途（如`复核历史赔偿`）在凭据`允许用途`内才允许
   进入引用包；C4 等用途不匹配的证据只能用于筛选反对片段，不能送审。
5. **更正不伪造新结论**：更正处理中的 C3 只能引用凭据载明的 `v1.0-原裁判`
   版本并显式标注“非更正后新结论”；中断期发布新结论会被拒绝，必须先恢复详情、
   取得正式更正文本，发布时旧结论留痕、版本切换为 `v2.0-更正后`。
6. **受理核对**：`POST /api/citation/approvals/{id}/intake`（或通用动作
   `POST /api/approval/{id}/actions {"action":"受理"}`）逐项检查引用包、核引文、
   用途、内部收件人、更正防护与范围完整性，给出 `受理/不予受理` 与
   `citation_basis=已核引文/待详情恢复`。
7. **凭据转交控制**：`POST /api/citation/credentials/{id}/transfer` 对
   `外部签约方` 一律返回 `ok=false, code=CREDENTIAL_EXTERNAL_TRANSFER_DENIED`
   并写 `citation_audit` 拒绝记录；内部同用途转交放行；用途越界返回
   `CREDENTIAL_PURPOSE_OUT_OF_SCOPE`。

### 主要接口

```text
POST /api/citation/search                       按条款检索候选集（另有 GET、/citation/candidates/search、/knowledge/candidates/search 别名）
GET  /api/citation/state                         详情中断状态与活动更正
GET  /api/knowledge/cases/{case_ref}/detail      案例详情（中断时 503 CASE_DETAIL_UNAVAILABLE）
POST /api/citation/screen                       记录筛选/筛选并核认
POST /api/citation/selections/{id}/verify       作者核认
GET  /api/citation/credentials/{cred_ref}        凭据核验（完整性 + 哈希）
POST /api/citation/credentials/{cred_ref}/transfer  凭据转交（外部拒绝/内部放行）
POST /api/citation/replacements/{id}/adopt       带选中引用采纳建议并生成引用包+审批+受理
POST /api/citation/approvals/{id}/intake         审批受理核对
POST /api/citation/corrections/notice|recover|{case_ref}/publish  更正通知/恢复/发布
GET  /api/citation/audit                         引用与转交审计
```

新增通用资源模块（同样支持 `/api/{module}` 列表/登记/动作）：
`citation_selection`（筛选记录）、`citation_credential`（凭据）、
`case_correction`（更正通知）、`citation_package`（引用包）、
`citation_audit`（审计）、`citation_query`（检索批次）。

### 本次场景的三项检查结论

- **审批能否受理**：能。法务在详情中断时采纳 REPL-0004 并携带 C3 已核引文，
  系统自动生成引用包与审批节点（收件人=原内审人员张法务），受理核对 8 项检查
  全部通过，审批状态落为`已受理`。
- **用的是已核引文还是等详情恢复**：用的是**已核引文**。C3 凭据
  `CRED-C3-2026-001` 含签发人、有效用途与完整原文且哈希一致，独立于详情服务；
  受理报告 `citation_basis=已核引文`，详情中断仅为非阻断提示，无需等待恢复；
  C3 更正中的旧原裁判按 `v1.0-原裁判` 版本引用并显式标注，未被伪造为新结论。
- **同一凭据转给外部签约方怎样拒绝**：转交请求以 `target_type=外部签约方`
  （如深圳数据通信息技术有限公司）提交时，服务返回
  `CREDENTIAL_EXTERNAL_TRANSFER_DENIED`，说明凭据有效用途仅为`复核历史赔偿`、
  接收方限内部法务/内审/审批，外部签约方不在允许范围；拒绝事件写入
  `citation_audit`，凭据保持有效、不产生对外副本。内部同用途转交则放行并留审计。

测试：`cd backend && .venv/bin/python -m pytest tests/ -q`
（`tests/test_citation_candidates.py` 覆盖上述全部链路与反向守卫，共 30 个用例）。
