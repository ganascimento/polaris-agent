from __future__ import annotations

from typing import Any

from polaris.debate.domain.services.judge import Verdict


def verdict_to_prompt_dict(verdict: Verdict, locale: str) -> dict[str, Any]:
    return {
        "locale": locale,
        "recommendation": verdict.recommendation.value,
        "confidence": verdict.confidence.value,
        "rationale": verdict.rationale,
        "data_cited": list(verdict.data_cited),
        "arguments_by_agent": {
            a.value: list(args) for a, args in verdict.arguments_by_agent.items()
        },
        "weights_applied": [
            {"agent": w.agent.value, "weight": str(w.weight), "reason": w.reason}
            for w in verdict.weights_applied
        ],
        "caveats": [{"kind": c.kind, "detail": c.detail} for c in verdict.caveats],
    }
