from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.outputs import LLMResult
from loguru import logger

from polaris.db.engine import get_session
from polaris.db.enums import LLMProvider
from polaris.llm.domain.llm_usage import LLMUsageRecord
from polaris.llm.pricing import cost_estimate
from polaris.llm.repository import LLMUsageRepository


class UsageCallbackHandler(BaseCallbackHandler):
    def __init__(self) -> None:
        self._starts: dict[UUID, datetime] = {}
        # LangChain only passes `metadata` to start hooks (`on_llm_start` /
        # `on_chat_model_start`); end/error hooks don't receive it. We stash it
        # by run_id so the end hook can attribute usage to the right provider/
        # model/role. Without this, every record was being silently dropped by
        # `_extract_meta` returning None.
        self._meta: dict[UUID, dict[str, Any]] = {}

    def on_llm_start(
        self,
        serialized: dict[str, Any],
        prompts: list[str],
        *,
        run_id: UUID,
        metadata: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> None:
        self._record_start(run_id, metadata)

    def on_chat_model_start(
        self,
        serialized: dict[str, Any],
        messages: list[Any],
        *,
        run_id: UUID,
        metadata: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> None:
        # Chat models (ChatOpenAI/ChatAnthropic/ChatGoogleGenerativeAI) dispatch
        # this hook instead of `on_llm_start`. The end hook is shared.
        self._record_start(run_id, metadata)

    def _record_start(self, run_id: UUID, metadata: dict[str, Any] | None) -> None:
        self._starts[run_id] = datetime.now(UTC)
        if metadata:
            self._meta[run_id] = dict(metadata)

    def on_llm_end(
        self,
        response: LLMResult,
        *,
        run_id: UUID,
        metadata: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> None:
        latency_ms = self._latency_for(run_id)
        meta = self._extract_meta(metadata or self._meta.pop(run_id, None))
        if meta is None:
            return
        role, provider, model = meta
        input_tokens, output_tokens = self._extract_tokens(response)
        cost = cost_estimate(provider, model, input_tokens, output_tokens)
        record = LLMUsageRecord(
            timestamp=datetime.now(UTC),
            function_role=role,
            provider=provider,
            model=model,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            latency_ms=latency_ms,
            cost_estimate=cost,
            error=None,
        )
        self._persist(record)

    def on_llm_error(
        self,
        error: BaseException,
        *,
        run_id: UUID,
        metadata: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> None:
        latency_ms = self._latency_for(run_id)
        meta = self._extract_meta(metadata or self._meta.pop(run_id, None))
        if meta is None:
            return
        role, provider, model = meta
        record = LLMUsageRecord(
            timestamp=datetime.now(UTC),
            function_role=role,
            provider=provider,
            model=model,
            input_tokens=0,
            output_tokens=0,
            latency_ms=latency_ms,
            cost_estimate=Decimal("0"),
            error=str(error)[:500] or "unknown",
        )
        self._persist(record)

    def _latency_for(self, run_id: UUID) -> int:
        start = self._starts.pop(run_id, datetime.now(UTC))
        return int((datetime.now(UTC) - start).total_seconds() * 1000)

    def _extract_meta(self, metadata: dict[str, Any] | None) -> tuple[str, LLMProvider, str] | None:
        """Returns (role, provider, model) or None if metadata is unusable.

        `None` skips the record to avoid attributing cost to the wrong provider —
        observability is best-effort and a malformed call is better dropped than
        silently miscategorized.
        """
        md = metadata or {}
        role = md.get("function_role")
        if not role:
            logger.warning("usage callback: missing function_role in metadata")
            role = "unknown"
        provider_raw = md.get("provider")
        if isinstance(provider_raw, LLMProvider):
            provider: LLMProvider = provider_raw
        elif provider_raw:
            try:
                provider = LLMProvider(provider_raw)
            except ValueError:
                logger.warning(
                    "usage callback: unknown provider {} — skipping record", provider_raw
                )
                return None
        else:
            logger.warning("usage callback: missing provider/model metadata — skipping record")
            return None
        model = md.get("model")
        if not model:
            logger.warning("usage callback: missing provider/model metadata — skipping record")
            return None
        return role, provider, model

    def _extract_tokens(self, response: LLMResult) -> tuple[int, int]:
        output = response.llm_output or {}
        usage = output.get("token_usage") or output.get("usage") or {}
        input_tokens = int(usage.get("prompt_tokens") or usage.get("input_tokens") or 0)
        output_tokens = int(usage.get("completion_tokens") or usage.get("output_tokens") or 0)
        return input_tokens, output_tokens

    def _persist(self, record: LLMUsageRecord) -> None:
        # Observability is best-effort: failure to persist must not propagate to caller.
        try:
            with get_session() as session:
                LLMUsageRepository(session).record(record)
                session.commit()
        except Exception as exc:
            logger.error("failed to persist llm_usage: {}", exc)
