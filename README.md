# Local RAG Workspace

一个完全本地运行的中文知识库 RAG 骨架：Next.js 前端、FastAPI + LangGraph RAG 服务、MinerU 解析、Ollama、Qdrant、MinIO 和 PostgreSQL。用户认证由 Supabase 提供。

## 快速开始

> 需要 Python **3.10+**（代码使用 `X | None` 这类运行时类型语法）。系统自带的
> Python 3.9 会在导入阶段报 `TypeError: unsupported operand type(s) for |`。
> `start_rag.py` 会自动挑选可用的 3.10+ 解释器；若已有旧版本虚拟环境会重建。

只启动 Python RAG API（会在缺少依赖时自动安装；Ollama 使用本机服务）：

```powershell
python start_rag.py --with-infra
```

开发模式可使用 `python start_rag.py --with-infra --reload`。启动后访问
`http://127.0.0.1:8001/docs`，健康检查为 `http://127.0.0.1:8001/health`。

`--with-infra` 只启动 Qdrant、MinIO 和 Postgres。MinerU 仅用于扫描版 PDF 的 OCR，
镜像会拉取数 GB 的 CUDA 依赖，因此默认跳过；需要时加 `--with-mineru`（首次构建较久）。
文本型 PDF 由 PDF Inspector 在本地直接解析，不依赖 MinerU。

如果 Qdrant、Ollama、MinerU 已经运行，只需执行 `python start_rag.py`。

完整前后端环境：

1. 复制 `.env.example` 为 `.env.local`，并设置数据库密码；认证改用 Supabase 后不再需要 JWT 密钥。
2. 启动：`docker compose --env-file .env.local up --build`。
3. 如果本机 5432 / 9000 / 9001 已被其他 Docker 项目占用，可新建
   `docker-compose.override.yml` 覆盖宿主端口（容器内端口不变）：

   ```yaml
   services:
     postgres:
       ports: !override ["127.0.0.1:5433:5432"]
     minio:
       ports: !override ["127.0.0.1:9002:9000", "127.0.0.1:9003:9001"]
   ```

   同时在 `.env.local` 中把 `POSTGRES_DSN` 指向 5433、`MINIO_ENDPOINT` 指向
   `localhost:9002`（该文件已被 `.gitignore` 忽略）。
4. 在本机 Ollama 中下载模型（首次且网络可用时）：

```powershell
ollama pull gemma3
ollama pull qwen2.5:7b
ollama pull bge-m3
```

5. 打开 `http://localhost:3000`。所有端口均绑定到 `127.0.0.1`。

## 用户登录与个人数据隔离

应用使用 Supabase Auth 提供邮箱密码注册、登录、会话刷新和退出；Supabase 不保存文档或聊天业务数据。请在 Supabase 项目中启用 Email provider，并在 `.env` 中配置：

```dotenv
NEXT_PUBLIC_SUPABASE_URL=https://your-project.supabase.co
NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY=your-publishable-key
SUPABASE_URL=https://your-project.supabase.co
SUPABASE_JWT_AUDIENCE=authenticated
```

RAG API 会使用 Supabase JWKS 再次验证访问令牌。令牌的 `sub` 是本地数据唯一的所有者 ID：

- 本地 PostgreSQL 保存用户映射、知识库、文档元数据、聊天、消息、滚动摘要、会话文档范围与会话知识库授权。
- MinIO 对象键以 `users/{user_id}/documents/` 开头。
- Qdrant 向量 payload 保存 `owner_id`，每次检索都强制按该字段过滤。
- 不属于当前用户的文档、知识库或会话统一返回 404，未登录 API 返回 401。

首次访问受保护接口时，服务会自动执行 `services/python-rag/migrations/` 下按文件名排序的迁移。迁移前没有 `owner_id` 的旧文档会保留为不可见数据，不会自动归属给任何新用户；开发环境可清理旧数据后重新上传。`003_knowledge_bases.sql` 会为每个已有用户创建“默认知识库”，并把已有文档归档进去。

聊天默认检索当前用户有权访问的全部知识库，也可为每个会话限定知识库和文档子集。上下文保留最近 6 轮原文，更早内容压缩为滚动摘要，并保存每条回答当时使用的引用快照。

## 知识库与访问控制

每份资料归属一个知识库，每个聊天单独配置 AI 可访问哪些知识库：

- `GET/POST /rag/knowledge-bases`：列出、创建知识库；
- `PATCH/DELETE /rag/knowledge-bases/{id}`：重命名或删除（库内仍有资料时拒绝删除）；
- `POST /rag/upload`、`POST /rag/index`：通过 `knowledge_base_id` 指定归属，缺省写入默认知识库；
- `PATCH /rag/documents/{id}`：把资料移动到另一个知识库；
- `PATCH /rag/conversations/{id}`：传 `knowledge_base_ids` 设置该聊天的访问范围，空数组表示全部知识库。

权限在检索层强制执行，而不是靠提示词：`DocumentCatalog.ready_document_scopes()` 会把
`owner_id`、会话授权的知识库、可选的文档子集求交集，得到唯一允许检索的
`(document_id, version)` 列表；不在列表中的向量不会被召回。跨用户的知识库 ID 会在
写入会话授权或发起查询时直接返回 404。

前端「我的文档」支持把文件或整个文件夹拖到页面上批量上传，也可以用「上传文件夹」按钮选择目录；
文件夹会递归展开，自动跳过隐藏目录和 `node_modules`，且单次最多处理 100 个文件。
不支持的类型会在上传前被过滤并提示。文件夹内的相对路径会作为资料显示名（例如
`项目资料/平台组/blue.md`），但对象键仍使用安全的文件名。每份资料可以在列表中直接下拉切换知识库。

## 模型与渠道（运行时配置）

像 ccswitch / FastGPT 一样，模型和接口渠道在页面里管理，配置存在本地 PostgreSQL，改完即时生效，不用改 `.env` 或重启。入口在左侧「模型与渠道」。

- **渠道**：`ollama`（本地）或 `openai_compatible`（任何 OpenAI 兼容网关，例如 DeepSeek、vLLM、NVIDIA NIM）。填写名称和 Base URL，密钥只在列表里显示后四位；更新时留空表示保持原密钥。
- **模型**：点渠道上的「同步模型」自动发现并入库，也可以手动添加。每个模型可标记问答 / 向量 / 重排用途、显示名、启用状态和优先级。
- **当前选择**：问答、备用问答、向量、重排模型分别选择，保存在 `model_runtime_settings`；所有问答和嵌入调用都从这里解析渠道地址、类型和密钥。

数据库里还没有选择记录时，系统继续使用原有 `.env` 行为（`OLLAMA_BASE_URL`、`CHAT_MODEL`、`FALLBACK_CHAT_MODEL`、`EMBEDDING_MODEL`，以及新增的 `OPENAI_API_KEY`），所以旧部署升级后不会突然变配置。页面会提示「从 .env 导入为可编辑配置」，把这些值一次性写成渠道和模型记录。

相关 API：

```
GET/POST    /rag/model-channels
PATCH/DELETE /rag/model-channels/{id}
POST        /rag/model-channels/{id}/discover   # 检测连接并列出远端模型
POST        /rag/model-channels/{id}/sync       # 把发现的模型写入目录
GET/POST    /rag/models
PATCH/DELETE /rag/models/{id}
GET/PATCH   /rag/model-settings
POST        /rag/model-settings/bootstrap       # 从 .env 导入一次
```

注意：

1. API Key 以明文存在本地数据库，仅在 API 响应中打码；不要在公网暴露这个服务。
2. 切换**向量模型**后，已有向量仍是旧模型的维度和分布，需要重新上传资料，否则检索效果会异常。
3. 重排模型目前只作为配置记录保存，尚未接入检索重排阶段。

## 开发模式

- 前端：`cd apps/web; npm install; npm run dev`
- RAG 服务：仓库根目录执行 `python start_rag.py --reload`，或进入 `services/python-rag` 执行 `python -m app`

> 前端在开发模式下**只读取 `apps/web/.env.local`**，不会读取仓库根目录的 `.env.local`。
> 修改 Supabase 配置时两处都要更新：根目录那份给 Python/Compose 用，`apps/web` 那份给 Next.js 用。

`MinerU` 运行于独立本地容器。`services/mineru` 将其 CLI 包装为内部 HTTP 服务；生产前请依据 GPU/CUDA 与 MinerU 版本锁定镜像及模型缓存。

`rag-api` 容器通过 `http://host.docker.internal:11434` 连接本机 Ollama。若健康检查显示
Ollama 不可用，请确认本机 Ollama 已启动并允许 Docker 访问；必要时将 Ollama 的监听地址
设置为 `0.0.0.0:11434` 后重启 Ollama。

## RAG API

- `POST /rag/index`：写入已经解析、切块后的文档片段，并登记为可检索文档；可用 `knowledge_base_id` 指定知识库。
- `POST /rag/upload`：上传 PDF、TXT 或 Markdown；PDF 由 MinerU 解析并自动写入向量库；可用 `knowledge_base_id` 指定知识库，用 `relative_path` 保留文件夹内的相对路径作为显示名。

PDF 上传前，Next.js 上传代理会使用
[`@firecrawl/pdf-inspector`](https://github.com/firecrawl/pdf-inspector) 在本地检测 PDF
类型、页数、置信度和需要 OCR 的页码，并在“我的文档”页面展示结果。文本型 PDF
直接用 PDF Inspector 提取 Markdown；扫描型和混合型 PDF 才交给 MinerU OCR。
- `POST /rag/query`：检索并生成带引用的答案；`strategy` 可取 `vector`、`mqe`、`hyde`、`hybrid`，`mode` 可取 `agent`、`pipeline`。
- `GET /health`：检查 Ollama、Qdrant 与 MinerU。

## Agent 型 RAG

聊天默认走 Agent 模式（`RAG_DEFAULT_MODE=agent`）：由 LangGraph `StateGraph`
（`call_model ↔ run_tools → finish`）驱动 ReAct，工具是 LangChain `StructuredTool`，
模型调用和 Prompt 渲染走 `ChatOllama` / `ChatPromptTemplate`。模型自行决定检索几次、
每次查什么，而检索工具内部仍是固定流程（召回、融合、阈值、排序参数不交给模型猜）。

程序强制的边界，而不是只写在提示词里：

- 工具调用总数上限 `AGENT_MAX_TOOL_CALLS`（默认 6）；
- 连续 `AGENT_STOP_AFTER_EMPTY_SEARCHES` 次检索没有新证据就停止；
- 预算用尽后不再提供工具，只要求依据已有资料作答；
- 循环内任何失败都降级到固定流程，结果里标注 `pipeline_fallback`。

每条回答的思考、查询和停止原因保存在 `chat_messages.trace`，界面“检索过程”可展开查看，
`POST /rag/query` 传 `mode=pipeline` 可对单次请求使用固定流程。设计说明见
[RAG 服务设计](./services/python-rag/ARCHITECTURE.md)。

## 日报 / 周报工作流

独立的 LangGraph 图 `draft_report → review → finalize`，支持人工反馈后续写：

```http
POST /rag/workflows/report
{"kind":"daily","period":"2026-11-20","question":"整理今天的进展"}

→ {"thread_id":"<owner_id>:<uuid>","status":"awaiting_feedback","draft":"# 日报 · ..."}

POST /rag/workflows/{thread_id}/resume
{"feedback":"把第一项改成……"}      # 或 "确认" 直接通过

→ {"thread_id":"...","status":"completed","report":"# 日报 · ..."}
```

模型只填结构化字段，最终 Markdown 由 `app/reports.py` 的固定模板渲染，格式不受模型发挥影响。
工具由 `ToolRegistry` 统一管理：

- `search_knowledge`：查当前用户的知识库（强制 `owner_id` 隔离）；
- `call_api`：调用白名单域名接口，需配置 `AGENT_API_ALLOWLIST`（逗号分隔），留空即禁用；
- `project_platform`：调用项目平台接口，配置 `AGENT_PROJECT_PLATFORM_URL` / `AGENT_PROJECT_PLATFORM_TOKEN` 后启用；
- `write_report`：按固定格式输出日报/周报。

当前检查点存在进程内 `MemorySaver`，适合单进程本地开发；服务重启会丢失未完成的草稿，
多 worker 部署需换 Postgres checkpointer。thread_id 以 `owner_id:` 开头，接口会校验归属。

详细分层与扩展方式见 [RAG 服务设计](./services/python-rag/ARCHITECTURE.md)。
