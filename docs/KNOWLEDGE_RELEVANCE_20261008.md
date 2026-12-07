# Knowledge Retrieval evidence 判定（2026-12-03 更新）

> 2026-10-08 的车型/意图/资料类型词法规则已退役。历史实现不再参与生产检索。

## 当前流程

1. **授权与状态**：仍由 SQL 限定当前工作空间、启用知识库、当前 Agent 私有库或已绑定公共库、启用且未过期文档，并复核 Agent 使用权限。硬约束不交给模型。
2. **候选召回**：按当前可读正文（优先完整正文，其次索引片段、历史正文、摘要）分块，用通用 BM25/jieba 召回最多 8 个片段。分词只用于排序，不用于判定证据。
3. **独立模型判定**：一次调用把原问题和候选正文交给 `rag_evidence` 场景模型。模型返回 `requirements`、`missing` 和每个候选的 `grade/supported_claims/conflict/reason`。prompt 不包含行业、车型、文档类型或固定意图词表。
4. **服务端校验**：
   - 候选 ID 必须与送审集合完全一致；
   - `quote` 必须逐字出现在该候选的 `text` 中；
   - `DIRECT` 必须至少有一条有效引用；
   - `summary` 候选不能成为 `DIRECT`；
   - `conflict` 事项不能由冲突来源补齐；
   - 引用只对明确支持的事项生效，未覆盖事项保持缺失。
5. **展示**：按 `DIRECT`、`RELATED`、`BACKGROUND` 排序；`IRRELEVANT` 不注入。预算按实际注入片段计算，超预算不截断事实。无模型、超时、非法 JSON、未知候选或伪造引用返回 `EVIDENCE_UNVERIFIED`，只作检索线索，不冒充事实。

## 等级

| 等级 | 含义 |
| --- | --- |
| DIRECT | 片段明确支持至少一个查询事项，且引用可在原文逐字核实 |
| RELATED | 相关但未证实目标事实 |
| BACKGROUND | 仅作背景 |
| IRRELEVANT | 不注入 |
| UNVERIFIED | 判定服务不可用或输出不可信；不作为事实 |

## 配置

- `model_routing.rag_evidence` 可选择判定模型；未配置时跟随当前 Agent 的模型。
- 知识工具超时 45 秒；判定按每批 4 个候选并行调用（单批 40 秒），避免长候选集拖垮一次调用。判定结果按查询、送审正文哈希、模型和 prompt 版本缓存，失败不缓存。
- Goal 的知识缓存 scope 为 `entity_evidence_v3`，旧词法缓存不会复用。

## 已验证

- 跨领域同样的 prompt 可处理产品手册、保险条款、人事制度，无需新增词表。
- 伪造引用、错误候选 ID、缺引用 DIRECT、超时、无供应商均降级为 `UNVERIFIED`。
- summary-only 不会冒充原文；多事项请求未覆盖事项保持 `EVIDENCE_INSUFFICIENT`。
- 上下文预算不足时，被省略的 DIRECT 会使整体证据不足，而不是静默当作完整。

## 后续

`message-route`、业务工具必要性、协作发现、记忆召回和完成校验中的词法规则仍待后续阶段迁移。本阶段只改知识库/RAG。