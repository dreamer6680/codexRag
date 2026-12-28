from datetime import datetime
from typing import Any, Literal
from uuid import UUID
from pydantic import BaseModel, Field, field_validator

from .channel_probe import DiscoveredModel


class Citation(BaseModel):
    document_id: str
    document_name: str
    version: int
    page: int | None = None
    section: str | None = None
    excerpt: str
    confidence: float = Field(ge=0, le=1)


class TokenUsage(BaseModel):
    input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0
    estimated: bool = False


class ToolInvocation(BaseModel):
    id: str = ""
    name: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    result: str = ""
    status: Literal["ok", "error"] = "ok"
    duration_ms: int = 0
    hits: int = 0


class AgentStep(BaseModel):
    """One observable step of the Agent loop or RAG pipeline, persisted for later inspection."""

    round: int
    kind: Literal["agent_round", "rag_retrieve", "llm_answer", "status"] = "agent_round"
    title: str | None = None
    model: str | None = None
    duration_ms: int = 0
    thought: str | None = None
    queries: list[str] = Field(default_factory=list)
    new_evidence: int = 0
    evidence_total: int = 0
    usage: TokenUsage | None = None
    tool_calls: list[ToolInvocation] = Field(default_factory=list)
    note: str | None = None


class QueryRequest(BaseModel):
    question: str = Field(min_length=1, max_length=4000)
    document_ids: list[str] = Field(default_factory=list)
    # Empty means "every knowledge base the caller owns".
    knowledge_base_ids: list[str] = Field(default_factory=list)
    conversation_id: str | None = None
    strategy: Literal["vector", "keyword", "mqe", "hyde", "hybrid"] | None = None
    mode: Literal["pipeline", "agent"] | None = None
    thinking: bool | None = None
    agent_id: str | None = None


class ModelChannel(BaseModel):
    id: UUID
    name: str
    provider: Literal["ollama", "openai_compatible"]
    base_url: str
    api_key: str = ""
    enabled: bool = True
    created_at: datetime | None = None
    updated_at: datetime | None = None


class ModelChannelListResponse(BaseModel):
    channels: list[ModelChannel]


class CreateModelChannelRequest(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    provider: Literal["ollama", "openai_compatible"]
    base_url: str = Field(min_length=1, max_length=500)
    api_key: str = Field(default="", max_length=2000)
    enabled: bool = True

    @field_validator("base_url")
    @classmethod
    def _valid_url(cls, value: str) -> str:
        value = value.strip().rstrip("/")
        if not value.startswith(("http://", "https://")):
            raise ValueError("base_url 必须以 http:// 或 https:// 开头")
        return value


class UpdateModelChannelRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    provider: Literal["ollama", "openai_compatible"] | None = None
    base_url: str | None = Field(default=None, min_length=1, max_length=500)
    api_key: str | None = Field(default=None, max_length=2000)
    enabled: bool | None = None

    @field_validator("base_url")
    @classmethod
    def _valid_url(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip().rstrip("/")
        if not value.startswith(("http://", "https://")):
            raise ValueError("base_url 必须以 http:// 或 https:// 开头")
        return value


class CatalogModel(BaseModel):
    id: UUID
    channel_id: UUID
    channel_name: str = ""
    channel_provider: str = "ollama"
    model_id: str
    display_name: str = ""
    chat: bool = True
    embedding: bool = False
    rerank: bool = False
    enabled: bool = True
    priority: int = 100
    channel_enabled: bool = True
    created_at: datetime | None = None
    updated_at: datetime | None = None


class CatalogModelListResponse(BaseModel):
    models: list[CatalogModel]


class CreateCatalogModelRequest(BaseModel):
    channel_id: UUID
    model_id: str = Field(min_length=1, max_length=300)
    display_name: str = Field(default="", max_length=120)
    chat: bool = True
    embedding: bool = False
    rerank: bool = False
    enabled: bool = True
    priority: int = 100


class UpdateCatalogModelRequest(BaseModel):
    model_id: str | None = Field(default=None, min_length=1, max_length=300)
    display_name: str | None = Field(default=None, max_length=120)
    chat: bool | None = None
    embedding: bool | None = None
    rerank: bool | None = None
    enabled: bool | None = None
    priority: int | None = None


class ChannelDiscoveryResponse(BaseModel):
    models: list[str] = Field(default_factory=list)
    discovered: list[DiscoveredModel] = Field(default_factory=list)
    reachable: bool = False
    latency_ms: int = 0
    endpoint: str = ""
    status_code: int | None = None
    detail: str = ""


class TestModelChannelRequest(BaseModel):
    provider: Literal["ollama", "openai_compatible"]
    base_url: str = Field(min_length=1, max_length=500)
    api_key: str = Field(default="", max_length=2000)
    channel_id: UUID | None = None
    model_id: str | None = Field(default=None, max_length=300)
    capability: Literal["auto", "chat", "embedding", "rerank"] = "auto"

    @field_validator("base_url")
    @classmethod
    def _valid_url(cls, value: str) -> str:
        value = value.strip().rstrip("/")
        if not value.startswith(("http://", "https://")):
            raise ValueError("base_url 必须以 http:// 或 https:// 开头")
        return value


class ModelSettings(BaseModel):
    source: Literal["env", "database"] = "env"
    chat_model_id: UUID | None = None
    fallback_chat_model_id: UUID | None = None
    embedding_model_id: UUID | None = None
    rerank_model_id: UUID | None = None
    chat_label: str = ""
    fallback_chat_label: str = ""
    embedding_label: str = ""
    rerank_label: str = ""


class UpdateModelSettingsRequest(BaseModel):
    chat_model_id: UUID | None = None
    fallback_chat_model_id: UUID | None = None
    embedding_model_id: UUID | None = None
    rerank_model_id: UUID | None = None


class KnowledgeBase(BaseModel):
    id: UUID
    name: str
    description: str = ""
    document_count: int = 0
    created_at: datetime | None = None
    updated_at: datetime | None = None


class KnowledgeBaseListResponse(BaseModel):
    knowledge_bases: list[KnowledgeBase]


class CreateKnowledgeBaseRequest(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    description: str = Field(default="", max_length=500)


class UpdateKnowledgeBaseRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=60)
    description: str | None = Field(default=None, max_length=500)


class MoveDocumentRequest(BaseModel):
    knowledge_base_id: str | None = Field(default=None, min_length=1)
    visibility: Literal["private", "department", "tenant"] | None = None
    allowed_department_ids: list[str] | None = None


class QueryResponse(BaseModel):
    status: Literal["answered", "refused", "unavailable"]
    answer: str
    citations: list[Citation] = Field(default_factory=list)
    confidence: Literal["high", "medium", "low", "none"] = "none"
    model: str | None = None
    reason: str | None = None
    mode: Literal["pipeline", "agent"] = "pipeline"
    trace: list[AgentStep] = Field(default_factory=list)


class ChunkInput(BaseModel):
    text: str = Field(min_length=1)
    page: int | None = None
    section: str | None = None
    confidence: float = Field(default=1, ge=0, le=1)
    char_start: int | None = Field(default=None, ge=0)
    char_end: int | None = Field(default=None, ge=0)

    @field_validator("text")
    @classmethod
    def text_must_contain_non_whitespace(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("chunk text must not be blank")
        return value


class IndexRequest(BaseModel):
    owner_id: UUID | None = None
    document_id: str
    document_name: str
    version: int = Field(ge=1)
    # Optional: omitted means the owner's default knowledge base.
    knowledge_base_id: str | None = None
    tenant_id: str | None = None
    visibility: Literal["private", "department", "tenant"] = "private"
    allowed_department_ids: list[str] = Field(default_factory=list)
    chunks: list[ChunkInput] = Field(min_length=1)


class DocumentChunkDetail(BaseModel):
    index: int
    page: int | None = None
    section: str | None = None
    text: str
    char_start: int | None = None
    char_end: int | None = None
    confidence: float = Field(default=1, ge=0, le=1)


class ServiceHealth(BaseModel):
    name: str
    healthy: bool
    detail: str | None = None


class UploadResponse(BaseModel):
    document_id: str
    document_name: str
    version: int
    indexed_chunks: int
    parser: str
    status: Literal["ready"] = "ready"


class DocumentRecord(BaseModel):
    owner_id: UUID | None = None
    document_id: str
    document_name: str
    version: int
    content_type: str | None = None
    parser: str
    status: Literal["indexing", "ready", "index_failed"] = "ready"
    knowledge_base_id: str | None = None
    knowledge_base_name: str | None = None
    tenant_id: str | None = None
    visibility: Literal["private", "department", "tenant"] = "private"
    allowed_department_ids: list[str] = Field(default_factory=list)
    page_count: int | None = None
    pdf_type: str | None = None
    chunk_count: int
    original_object_key: str
    markdown_object_key: str
    created_at: str | None = None
    updated_at: str | None = None

    @field_validator("tenant_id", mode="before")
    @classmethod
    def _normalize_tenant_id(cls, value: Any) -> str | None:
        if value is None:
            return None
        text = str(value).strip()
        return text or None

    @field_validator("visibility", mode="before")
    @classmethod
    def _normalize_visibility(cls, value: Any) -> str:
        if value is None or not str(value).strip():
            return "private"
        return str(value).strip().lower()

    @field_validator("allowed_department_ids", mode="before")
    @classmethod
    def _normalize_allowed_department_ids(cls, value: Any) -> list[str]:
        if value is None:
            return []
        if isinstance(value, (list, tuple, set)):
            return [str(item) for item in value if item is not None and str(item).strip()]
        text = str(value).strip()
        return [text] if text else []


class DocumentListResponse(BaseModel):
    documents: list[DocumentRecord]


class DocumentDetailResponse(DocumentRecord):
    original_url: str
    markdown: str
    chunks: list[DocumentChunkDetail]


class Document(BaseModel):
    """Normalized document exchanged by all processing/indexing stages."""

    document_id: str
    name: str
    content: str
    version: int = Field(default=1, ge=1)
    metadata: dict[str, Any] = Field(default_factory=dict)


class ConversationSummary(BaseModel):
    id: UUID
    title: str
    created_at: datetime
    updated_at: datetime


class ChatMessage(BaseModel):
    id: UUID
    conversation_id: UUID
    role: Literal["user", "assistant"]
    content: str
    status: Literal["pending", "completed", "failed"]
    citations: list[Citation] = Field(default_factory=list)
    confidence: Literal["high", "medium", "low", "none"] = "none"
    trace: list[AgentStep] = Field(default_factory=list)
    error: str | None = None
    created_at: datetime


class ConversationDetail(ConversationSummary):
    summary: str = ""
    summarized_through_message_id: UUID | None = None
    selected_document_ids: list[str] = Field(default_factory=list)
    # Empty means the conversation may use every knowledge base the owner has.
    knowledge_base_ids: list[str] = Field(default_factory=list)
    messages: list[ChatMessage] = Field(default_factory=list)


class ConversationListResponse(BaseModel):
    conversations: list[ConversationSummary]


class CreateConversationRequest(BaseModel):
    title: str | None = Field(default=None, max_length=120)


class ForkConversationRequest(BaseModel):
    up_to_message_id: UUID | None = None
    title: str | None = Field(default=None, max_length=120)


class UpdateConversationRequest(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=120)
    document_ids: list[str] | None = None
    knowledge_base_ids: list[str] | None = None


class SendMessageRequest(BaseModel):
    question: str = Field(min_length=1, max_length=4000)
    thinking: bool | None = None
    agent_id: str | None = None


class RegenerateMessageRequest(BaseModel):
    thinking: bool | None = None
    agent_id: str | None = None


class SendMessageResponse(BaseModel):
    conversation: ConversationSummary
    user_message: ChatMessage
    assistant_message: ChatMessage


class StartWorkflowRequest(BaseModel):
    kind: str = Field(pattern="^(daily|weekly)$")
    period: str = Field(min_length=1, max_length=60)
    question: str = Field(min_length=1, max_length=4000)
    conversation_id: str | None = None


class WorkflowStartResponse(BaseModel):
    thread_id: str
    status: str
    draft: str = ""
    prompt: str = ""


class ResumeWorkflowRequest(BaseModel):
    feedback: str = Field(min_length=1, max_length=4000)


class WorkflowResultResponse(BaseModel):
    thread_id: str
    status: str
    report: str = ""
