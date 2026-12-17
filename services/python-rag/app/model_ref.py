"""A resolved model plus the channel needed to talk to it.

`ModelRef` subclasses `str` on purpose: every existing caller treats a model as
a plain model name (state, traces, response JSON). Keeping the string identity
means the database-backed catalog can be introduced without changing the public
API or rewriting the agent/pipeline.
"""

from uuid import UUID


class ModelRef(str):
    def __new__(
        cls,
        *,
        id: UUID,
        provider: str,
        base_url: str,
        api_key: str,
        model_id: str,
        display_name: str = "",
    ):
        ref = str.__new__(cls, model_id)
        ref.id = id
        ref.provider = provider
        ref.base_url = base_url.rstrip("/")
        ref.api_key = api_key
        ref.model_id = model_id
        ref.display_name = display_name or model_id
        return ref

    @property
    def label(self) -> str:
        return f"{self.display_name} · {self.model_id}" if self.display_name != self.model_id else self.model_id

    def with_model_id(self, model_id: str) -> "ModelRef":
        return ModelRef(
            id=self.id,
            provider=self.provider,
            base_url=self.base_url,
            api_key=self.api_key,
            model_id=model_id,
            display_name=self.display_name,
        )
