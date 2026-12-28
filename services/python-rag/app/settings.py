from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


def _env_file() -> Path | None:
    """Repository-root .env.local in local dev; the container image has no such file."""
    parents = Path(__file__).resolve().parents
    candidate = parents[3] / ".env.local" if len(parents) > 3 else None
    return candidate if candidate and candidate.is_file() else None


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=_env_file(),
        env_file_encoding="utf-8",
        extra="ignore",
    )
    ollama_base_url: str = "http://localhost:11434"
    ollama_enable_thinking: bool = True
    openai_api_key: str = ""
    chat_model: str = "gemma3:latest"
    fallback_chat_model: str = "qwen2.5:7b"
    embedding_model: str = "bge-m3"
    rerank_model: str = "qllama/bge-reranker-v2-m3"
    qdrant_url: str = "http://localhost:6333"
    mineru_url: str = "http://localhost:8002"
    postgres_dsn: str = "postgresql://localrag:localrag-change-me@localhost:5432/rag_state"
    minio_endpoint: str = "localhost:9000"
    minio_access_key: str = "localrag"
    minio_secret_key: str = "localrag-change-me"
    minio_bucket: str = "rag-documents"
    minio_secure: bool = False
    rag_host: str = "127.0.0.1"
    rag_port: int = 8001
    rag_default_mode: str = "agent"
    agent_max_tool_calls: int = 6
    agent_tool_result_chars: int = 2000
    agent_stop_after_empty_searches: int = 1
    # Comma-separated hostnames the generic HTTP tool may call. Empty = tool disabled.
    agent_api_allowlist: str = ""
    agent_api_timeout_seconds: int = 20
    # Base URL of the project platform; its tool stays disabled until set.
    agent_project_platform_url: str = ""
    agent_project_platform_token: str = ""
    retrieval_strategy: str = "hybrid"
    retrieval_enable_query_expansion: bool = False
    retrieval_rrf_k: int = 60
    retrieval_vector_weight: float = 1.0
    retrieval_keyword_weight: float = 1.0
    retrieval_top_k: int = 12
    retrieval_score_threshold: float = 0.35
    retrieval_min_evidence_score: float = 0.52
    retrieval_medium_confidence_score: float = 0.65
    retrieval_high_confidence_score: float = 0.78
    retrieval_max_evidence: int = 6
    context_max_chars: int = 12000
    max_upload_mb: int = 50
    supabase_url: str = ""
    supabase_jwt_audience: str = "authenticated"
    admin_user_ids: str = ""
    allow_open_model_admin: bool = False
    # Multi-tenant & agent platform settings
    encryption_master_key: str = "localrag-dev-master-key-change-me"
    tenant_rls_enforced: bool = True
    agent_approval_ttl_hours: int = 24
    connector_block_private_ips: bool = True
    eval_max_concurrent_runs_per_tenant: int = 1
    local_dev_auth_bypass: bool = False


settings = Settings()
