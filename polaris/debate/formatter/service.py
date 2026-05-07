from __future__ import annotations

import json
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutTimeout
from typing import Any

from langchain_core.messages import HumanMessage, SystemMessage
from loguru import logger

from polaris.debate.domain.services.judge import Recommendation, Verdict
from polaris.debate.formatter._helpers import verdict_to_prompt_dict
from polaris.debate.formatter.prompt import _FORMATTER_SYSTEM_PROMPT
from polaris.debate.formatter.schema import FormattedResponse
from polaris.infra.i18n.translator import t as i18n_t
from polaris.infra.llm import structured_output, with_today

_RECOMMENDATION_TO_KEY: dict[Recommendation, str] = {
    Recommendation.proceed: "formatter.fallback.proceed",
    Recommendation.reject: "formatter.fallback.reject",
    Recommendation.proceed_with_conditions: "formatter.fallback.proceed_with_conditions",
    Recommendation.no_recommendation: "formatter.fallback.no_recommendation",
}


class DebateFormatter:
    def __init__(self, *, llm_factory: Callable[..., Any], locale: str = "pt-BR") -> None:
        self._llm_factory = llm_factory
        self._locale = locale

    def format(self, verdict: Verdict, *, deadline_s: float = 10.0) -> str:
        prompt_user = json.dumps(
            verdict_to_prompt_dict(verdict, self._locale),
            ensure_ascii=False,
            separators=(",", ":"),
        )
        try:
            chat = self._llm_factory(role="debate_formatter")
            inner = ThreadPoolExecutor(max_workers=1)
            try:
                fut = inner.submit(
                    structured_output,
                    chat,
                    FormattedResponse,
                    [
                        SystemMessage(content=with_today(_FORMATTER_SYSTEM_PROMPT)),
                        HumanMessage(content=prompt_user),
                    ],
                )
                response = fut.result(timeout=deadline_s)
            except FutTimeout:
                fut.cancel()
                raise
            finally:
                inner.shutdown(wait=False, cancel_futures=True)
            return response.text
        except FutTimeout:
            logger.warning("debate formatter LLM timeout after {}s; falling back", deadline_s)
            return self._fallback_text(verdict)
        except Exception as exc:
            logger.warning("debate formatter LLM failed; falling back. detail={}", exc)
            return self._fallback_text(verdict)

    def _fallback_text(self, verdict: Verdict) -> str:
        key = _RECOMMENDATION_TO_KEY[verdict.recommendation]
        base = i18n_t(key, locale=self._locale)
        if verdict.caveats:
            caveats_text = "; ".join(c.detail for c in verdict.caveats)
            suffix = i18n_t(
                "formatter.fallback.with_caveats_suffix",
                locale=self._locale,
                caveats=caveats_text,
            )
            return base + suffix
        return base
