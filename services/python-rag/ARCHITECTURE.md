# Python RAG 服务设计

该服务参考 HelloAgents 的分层方式，但按当前仓库已有的 FastAPI、LangGraph、
Ollama、Qdrant 和 MinerU 组件做了收敛。

```text
API / 编排层
├── main.py               FastAPI 接口、健康检查
├── graph.py              固定流程（检索 → 证据门控 → 生成/拒答）与模式分发
├── agent.py              ReAct 循环：决策 → 工具 → 决策 → 作答（预算硬约束）
├── tools.py              模型可调用的工具；检索流程本身保持固定
└── pipeline.py           文档入库与检索的统一门面

文档处理层
├── models.Document       标准文档与元数据
└── DocumentProcessor     文本归一化、重叠切块；复杂格式交给 MinerU

嵌入表示层
├── BaseEmbedding         可替换的统一接口
└── OllamaEmbedding       当前本地实现（bge-m3）

检索与上下文层
├── MultiStrategyRetriever 向量、MQE、HyDE、混合检索与 RRF 融合
└── ContextBuilder          去重、编号、字符预算截断

存储与模型适配层
├── VectorStore           Qdrant 集合、命名过滤、可信度过滤
└── OllamaClient          模型发现、生成、嵌入
```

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
while 工具预算未用完:
    模型输出 = chat(messages, tools=[search_knowledge])
    若模型不再调用工具 → 用它给出的答案结束
    并行执行模型要求的检索，去重合并证据并按全局编号回填工具结果
    连续 N 次没有新证据 → 强制作答
预算用尽 → 不带 tools 再调用一次模型，只要求依据已有资料作答
```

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

## 配置

所有配置均可通过环境变量覆盖，主要包括：

| 变量 | 默认值 | 作用 |
|---|---:|---|
| `RAG_DEFAULT_MODE` | `agent` | 默认问答模式：`agent` 或 `pipeline` |
| `AGENT_MAX_TOOL_CALLS` | `6` | 单次提问允许的工具调用总数 |
| `AGENT_TOOL_RESULT_CHARS` | `2000` | 每轮回填给模型的证据字符上限 |
| `AGENT_STOP_AFTER_EMPTY_SEARCHES` | `2` | 连续多少次检索无新证据后强制作答 |
| `RETRIEVAL_STRATEGY` | `vector` | 默认检索策略 |
| `RETRIEVAL_TOP_K` | `12` | 最终召回数量 |
| `RETRIEVAL_SCORE_THRESHOLD` | `0.35` | Qdrant 初召回相似度门槛 |
| `RETRIEVAL_MIN_EVIDENCE_SCORE` | `0.52` | 允许进入回答节点的最低证据分数 |
| `RETRIEVAL_MAX_EVIDENCE` | `6` | 最终发送给模型的最大证据数 |
| `CONTEXT_MAX_CHARS` | `12000` | 发送给生成模型的最大证据字符数 |
| `RAG_HOST` / `RAG_PORT` | `127.0.0.1` / `8001` | API 监听地址 |

生产环境应优先使用 `vector` 或 `hybrid`，并在自己的文档集上评测阈值。MQE/HyDE
会增加模型调用次数与延迟，在 Ollama 不可用时会自动降级为普通向量检索。
