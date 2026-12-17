# Python RAG 服务设计

该服务以 **LangChain + LangGraph** 为编排骨架：所有 LLM 调用、嵌入、Prompt
渲染和工具定义走 LangChain，两条问答流程（Agent / 固定流程）都是 LangGraph
`StateGraph`。FastAPI 只负责 HTTP、鉴权和持久化；Ollama、Qdrant、MinerU 是
外部运行时。

```text
API / 持久化层（不依赖 LangChain）
├── main.py               FastAPI 接口、健康检查
├── auth.py               Supabase JWT / JWKS 验签
├── document_catalog.py   Postgres 文档元数据与版本预约
├── chat_catalog.py       Postgres 会话、消息、引用与 trace
└── object_storage.py     MinIO 原始文件与解析产物

LangGraph 编排层
├── graph.py              固定流程 StateGraph：retrieve → 证据门控 → 生成/拒答
├── agent.py              ReAct StateGraph：call_model ↔ run_tools → finish
│                         预算与停止条件由条件边强制执行，不依赖提示词
└── tools.py              LangChain StructuredTool（参数校验 + JSON schema）

LangChain 适配层
├── ollama.py             ChatOllama / OllamaEmbeddings / ChatPromptTemplate
│                         + 仅模型发现仍用 Ollama REST /api/tags
├── embeddings.py         LangChain Embeddings → 异步端口桥接
├── retrieval.py          MQE / HyDE 由 ChatPromptTemplate 渲染，RRF 融合
└── document_processor.py RecursiveCharacterTextSplitter（带字符偏移）

底层存储
├── vector_store.py       Qdrant 原始客户端：owner_id + 版本对精确过滤
└── context.py / evidence.py  证据去重、编号、预算截断与置信度策略
```

`VectorStore` 刻意保留原始 `qdrant-client`：LangChain 的 `QdrantVectorStore`
要求 `metadata` 嵌套 payload，而现有索引使用扁平 payload + `uuid5` 确定性 ID，
且检索必须强制 `owner_id` 与 `(document_id, version)` 精确对过滤。换用封装层
会改变已入库向量的结构，收益不足以抵消迁移风险。其余模型相关层均已框架化。

## 请求流程

1. `/rag/index` 接收切块数据，通过统一嵌入接口生成向量并写入 Qdrant。
2. `/rag/query` 根据 `strategy` 生成一个或多个检索查询。
3. 多路结果使用 Reciprocal Rank Fusion 去重与排序。
4. `ContextBuilder` 在上下文预算内组装证据。
5. 没有证据时直接拒答；有证据时才调用 Ollama，并返回引用。

## Agent 模式（`mode=agent`，默认）

固定流程的问题不在于查不准，而在于“下一步做什么”被写死：比较题、多跳题、宽泛汇总题
需要先查 A、看到结果再决定查 B。Agent 模式把这部分交给模型，其余不变。

```text
StateGraph(AgentState)
  START → call_model ──有工具调用──→ run_tools ──未停止──→ call_model
                    └──无工具调用──→ finish
                    run_tools ──达到停止条件──→ finish
  finish ──→ END

call_model : ChatOllama.bind_tools([search_knowledge])，按剩余预算裁剪工具调用
run_tools  : 并行执行 StructuredTool，去重证据、生成 [n] 编号、写入 trace
finish     : 无证据拒答；预算/空检索触发的强制结束会再调用一次无工具模型
```

停止条件写在条件边里（`route_after_tools`），不是写在提示词里。

关键取舍：

- **检索流程固定**：`search_knowledge` 内部仍是召回 → RRF 融合 → 证据阈值 → 重排排序，
  参数由文档集评测确定，不让模型猜。
- **按子查询过滤**：工具用本次子查询（而不是完整用户问题）计算相关度，比较题的证据
  不会被完整问题稀释到阈值以下。
- **硬约束而非提示词**：`AGENT_MAX_TOOL_CALLS`、`AGENT_STOP_AFTER_EMPTY_SEARCHES`
  在代码里执行。只在提示词里写“够用就停”并不能阻止模型继续检索。
- **失败降级**：循环内任何异常都回落到固定流程，并写入 `trace` 的 `pipeline_fallback`。
- **可观测**：每轮思考、查询、新增证据和结束原因保存在 `chat_messages.trace`，前端
  “检索过程”可展开查看。

Agent 只在复杂问题上更优；简单事实查询固定流程更快更省，可用 `mode=pipeline` 指定。

## 与记忆系统的边界

RAG 知识库保存经过审核、可引用的文档事实；记忆系统保存会话工作状态、用户事件和
抽象语义关系。两者共享 `BaseEmbedding`，未来可共享 Qdrant 客户端，但应使用不同集合
或租户命名空间，避免会话记忆污染正式知识库。

推荐后续按需求增加：

- `DashScopeEmbedding`、`LocalTransformerEmbedding` 和 `TFIDFEmbedding` 适配器；
- SQLite 文档元数据与版本状态，保证旧版本向量可追踪和删除；
- Neo4j 图谱检索，作为混合检索的另一条召回通道；
- 真正的 reranker 服务。目前实现的是多路召回融合，配置中的 rerank 模型尚未接入打分；
- 租户字段与 Qdrant payload 强制过滤，用于生产环境数据隔离。

## 知识库与访问控制

知识库是资料归档与检索授权的单位。`rag_documents.knowledge_base_id` 指向
`knowledge_bases`；迁移 `003_knowledge_bases.sql` 会为已有用户创建“默认知识库”
并归档旧文档，因此升级后检索行为不变。

会话级授权保存在 `conversation_knowledge_bases`：

- 没有记录 = 允许访问该用户的全部知识库（兼容旧会话）；
- 有记录 = 只允许访问列出的知识库；
- `document_ids` 是更窄的第二层筛选，与知识库授权取交集。

权限边界在 `DocumentCatalog.ready_document_scopes()` 中实现：

```sql
SELECT document_id, version
FROM rag_documents
WHERE owner_id = %s
  AND status = 'ready'
  [AND document_id = ANY(%s)]
  [AND knowledge_base_id = ANY(%s)]
```

检索只接受这份白名单里的 `(document_id, version)`，因此即使向量库中存在其他资料，
也无法被召回。`owner_id` 过滤、知识库过滤和文档过滤同时生效，任何一层不通过都不会
返回证据。写入会话授权、上传或查询时，不属于当前用户的知识库 ID 会返回 404。

默认知识库由 `KnowledgeBaseCatalog.ensure_default()` 幂等创建；上传或索引未指定
知识库时自动使用它。删除知识库前必须先移走或删除其中的资料。

上传时可用 `relative_path` 传入文件夹内的相对路径，它只用于生成可读的
`document_name`（如 `项目资料/平台组/blue.md`），会去掉 `.`/`..` 并截断到 255 字符；
MinIO 对象键仍然只使用 `Path(...).name` 得到的安全文件名。

## 模型渠道与运行时选择

迁移 `004_model_channels.sql` 建立三张表：`model_channels`（渠道类型、地址、密钥）、
`model_catalog`（模型 ID、用途、启停、优先级）和 `model_runtime_settings`（当前使用的
模型）。迁移只建表，不写数据，因此升级后仍按 `.env` 运行，直到用户在页面保存选择。

解析链路：

```text
ModelCatalog.active_ref(kind)
  → 读 model_runtime_settings 的模型 ID
  → 关联 model_catalog + model_channels
  → ModelRef(provider, base_url, api_key, model_id)
  → OllamaClient.chat_model() / embeddings()
       ollama            → ChatOllama / OllamaEmbeddings
       openai_compatible → ChatOpenAI / OpenAIEmbeddings
```

`ModelRef` 继承 `str`，所以它既能携带渠道配置，又能直接传给原有的
`chat()` / `chat_tools()` / agent 状态，不需要修改这些调用方。
`choose_chat_model()` 对本地 Ollama 渠道仍会校验 `/api/tags`，对 OpenAI 兼容渠道
直接返回配置；渠道或模型被停用/删除时回退到备用模型。
没有运行时设置行时走原来的 `.env` 分支，保证测试和旧部署行为不变。

## 工具与人工反馈工作流

`app/tools.py` 用 LangChain `StructuredTool` 统一管理模型可调用的工具：

| 工具 | 作用 | 启用条件 |
|---|---|---|
| `search_knowledge` | 查询当前用户的知识库（强制 `owner_id` 过滤） | 始终 |
| `call_api` | 调用白名单域名下的 HTTP 接口 | `AGENT_API_ALLOWLIST` 非空 |
| `write_report` | 按固定模板渲染日报/周报 Markdown | 始终 |
| `project_platform` | 调用项目平台接口（path 相对于根路径） | `AGENT_PROJECT_PLATFORM_URL` 非空 |

`app/reports.py` 定义日报/周报的固定字段与模板；模型只填结构化字段，
最终 Markdown 由代码渲染，因此格式不会随模型发挥而变化。

`app/workflow.py` 是独立于问答的 LangGraph 图：
`draft_report → review → finalize → END`。`review` 节点调用
`langgraph.types.interrupt` 暂停，把草稿返回给用户；用户通过
`POST /rag/workflows/{thread_id}/resume` 提交反馈后从检查点恢复。
当前使用进程内 `MemorySaver`（thread_id = `owner_id:conversation_id`），
只适合单进程本地开发；多 worker 环境需换成 Postgres checkpointer。

## 配置

所有配置均可通过环境变量覆盖，主要包括：

| 变量 | 默认值 | 作用 |
|---|---:|---|
| `RAG_DEFAULT_MODE` | `agent` | 默认问答模式：`agent` 或 `pipeline` |
| `AGENT_MAX_TOOL_CALLS` | `6` | 单次提问允许的工具调用总数 |
| `AGENT_TOOL_RESULT_CHARS` | `2000` | 每轮回填给模型的证据字符上限 |
| `AGENT_STOP_AFTER_EMPTY_SEARCHES` | `2` | 连续多少次检索无新证据后强制作答 |
| `AGENT_API_ALLOWLIST` | 空 | `call_api` 允许的域名，逗号分隔；空则禁用该工具 |
| `AGENT_API_TIMEOUT_SECONDS` | `20` | HTTP 工具超时 |
| `AGENT_PROJECT_PLATFORM_URL` / `AGENT_PROJECT_PLATFORM_TOKEN` | 空 | 项目平台根地址/令牌；URL 为空则禁用该工具 |
| `RETRIEVAL_STRATEGY` | `vector` | 默认检索策略 |
| `RETRIEVAL_TOP_K` | `12` | 最终召回数量 |
| `RETRIEVAL_SCORE_THRESHOLD` | `0.35` | Qdrant 初召回相似度门槛 |
| `RETRIEVAL_MIN_EVIDENCE_SCORE` | `0.52` | 允许进入回答节点的最低证据分数 |
| `RETRIEVAL_MAX_EVIDENCE` | `6` | 最终发送给模型的最大证据数 |
| `CONTEXT_MAX_CHARS` | `12000` | 发送给生成模型的最大证据字符数 |
| `RAG_HOST` / `RAG_PORT` | `127.0.0.1` / `8001` | API 监听地址 |

生产环境应优先使用 `vector` 或 `hybrid`，并在自己的文档集上评测阈值。MQE/HyDE
会增加模型调用次数与延迟，在 Ollama 不可用时会自动降级为普通向量检索。
