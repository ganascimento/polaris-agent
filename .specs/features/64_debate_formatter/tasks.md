# Tasks — Feature 64: debate_formatter

## Antes de Começar

Ler antes de escrever qualquer código:

- `CLAUDE.md` — convenções gerais; especificamente "Convenções de código" (prompts em inglês ASCII; LLM via wrapper; texto user-facing por i18n).
- `.specs/features/64_debate_formatter/spec.md` — contrato e critérios.
- `.specs/features/63_deterministic_judge/spec.md` — entender shape do `Verdict` consumido como input.
- `.specs/features/55_agent_conservative/spec.md` e `56_agent_quality_of_life/spec.md` — referência de pattern de mock LLM (`patch` em `structured_output`).
- `.specs/features/48_alert_formatter_llm/spec.md` (se existir) — pattern de "formatter LLM com fallback determinístico".
- `.specs/prd.md` §6.4.7 (810–851 — formatter LLM imutabilidade), §5.6.4 (472–513 — i18n: identifiers em inglês trafegam internamente; tradução só na apresentação).
- `polaris/debate/domain/services/judge.py` (criado pela feature 63) — `Verdict`, `Recommendation`, `Caveat`, `WeightApplied`.
- `polaris/llm/__init__.py` — wrapper `structured_output`.
- `polaris/i18n/` — onde estão `locale_data/pt-BR.json` e `en-US.json`; serviço de lookup.
- `tests/integration/debate/test_agent_quality_of_life.py` — referência de fixtures `llm_factory` + `log_sink` + pattern de mock.
- `.specs/notes.md` "Padrões reutilizáveis" — Mock LLM em testes de agente, formatter LLM com fallback.

---

## Plano de Execução

3 grupos.

- **Grupo 1 (sequencial):** testes do formatter — caminhos LLM ok + fallback. **Pausa para aprovação.**
- **Grupo 2 (paralelo após 1 — 2 subagentes):**
  - **Grupo 2a:** schema (`FormattedResponse`) + system prompt + helper `_verdict_to_prompt_dict`.
  - **Grupo 2b:** chaves i18n em pt-BR.json e en-US.json + fallback templates.
- **Grupo 3 (sequencial após 2):** `DebateFormatter.format` + fallback + re-exports.

**Dependências:** features 63 (juiz, fornece `Verdict`), 14 (`structured_output_retry`), 13 (`llm_budget_gate`), 42 (`i18n_locale`) — todas `concluida`.

---

### Grupo 1 — Testes (one agent)

**Tarefa:** Escrever testes antes da implementação.

1. Criar `tests/integration/debate/test_debate_formatter.py`:
   - Helpers: `_make_verdict(recommendation=..., caveats=..., locale=...)` constrói um `Verdict` mínimo.
   - Fixtures: `llm_factory` (MagicMock retornando MagicMock chat), `log_sink` (loguru sink).
   - Cobertura conforme `spec.md`:
     - LLM call (3 testes).
     - Imutabilidade (1 teste comparando `verdict` pré/pós).
     - Locale incluído no prompt (1 teste).
     - Fallback determinístico (5 testes — exception, validation error, pt-BR, en-US, no_recommendation, com caveats).
     - System prompt (3 testes — ASCII, menciona imutáveis, sem emojis).

2. Padrão de mock: `with patch("polaris.debate.formatter.service.structured_output", return_value=FormattedResponse(text="..."))`.

3. Rodar `.venv/bin/pytest tests/integration/debate/test_debate_formatter.py -v` → **vermelho**.

**Pausa para aprovação.**

---

### Grupo 2a — Schema + Prompt + Helper (one agent, paralelo após 1)

**Tarefa:** Schema Pydantic v2 + system prompt + serialização do verdict para prompt.

1. Criar `polaris/debate/formatter/__init__.py` (vazio inicialmente).

2. Criar `polaris/debate/formatter/schema.py`:
   ```python
   from pydantic import BaseModel, Field

   class FormattedResponse(BaseModel):
       text: str = Field(min_length=1)
   ```

3. Criar `polaris/debate/formatter/prompt.py`:
   - `_FORMATTER_SYSTEM_PROMPT` em inglês ASCII multiline cobrindo:
     1. Role: format a structured verdict into friendly prose.
     2. You do NOT make decisions. You MUST NOT alter `recommendation`, `confidence`, `weights_applied`, or `caveats`.
     3. You produce ONLY a string in the target locale.
     4. Tone: respectful, factual, concise. No emojis. No invented caveats.
     5. Structure: 1) clear recommendation in 1 sentence; 2) brief justifications citing data; 3) caveats when present.
     6. Output schema: `FormattedResponse(text: str)`.

4. Criar `polaris/debate/formatter/_helpers.py`:
   ```python
   def _verdict_to_prompt_dict(verdict: Verdict, locale: str) -> dict[str, Any]:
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
           "caveats": [
               {"kind": c.kind, "detail": c.detail} for c in verdict.caveats
           ],
       }
   ```

**Convenções obrigatórias:** prompt ASCII inglês; sem comentários óbvios.

---

### Grupo 2b — i18n keys (one agent, paralelo após 1)

**Tarefa:** Adicionar chaves de fallback em pt-BR e en-US.

1. Modificar `polaris/i18n/locale_data/pt-BR.json`:
   ```json
   "formatter": {
     "fallback": {
       "proceed": "Com base no debate, eu recomendaria prosseguir.",
       "reject": "Com base no debate, eu recomendaria não prosseguir agora.",
       "proceed_with_conditions": "Recomendo prosseguir com algumas condições.",
       "no_recommendation": "Não há dados suficientes para uma recomendação confiável.",
       "with_caveats_suffix": " Observações: {caveats}."
     }
   }
   ```

2. Modificar `polaris/i18n/locale_data/en-US.json`:
   ```json
   "formatter": {
     "fallback": {
       "proceed": "Based on the debate, I would recommend proceeding.",
       "reject": "Based on the debate, I would recommend not proceeding now.",
       "proceed_with_conditions": "I would recommend proceeding with some conditions.",
       "no_recommendation": "There is not enough data for a reliable recommendation.",
       "with_caveats_suffix": " Notes: {caveats}."
     }
   }
   ```

3. Validar via service de i18n existente que as chaves resolvem.

**Convenções obrigatórias:** texto user-facing localizado.

---

### Grupo 3 — DebateFormatter implementation + re-exports (one agent, sequencial após 2a + 2b)

**Tarefa:** Wire prompt + helper + fallback.

1. Criar `polaris/debate/formatter/service.py`:
   ```python
   from typing import Any, Callable

   from langchain_core.messages import HumanMessage, SystemMessage
   from loguru import logger

   from polaris.debate.domain.services.judge import (
       Caveat, Recommendation, Verdict,
   )
   from polaris.debate.formatter.prompt import _FORMATTER_SYSTEM_PROMPT
   from polaris.debate.formatter.schema import FormattedResponse
   from polaris.debate.formatter._helpers import _verdict_to_prompt_dict
   from polaris.i18n import get_locale_text  # exact import per i18n module
   from polaris.llm import structured_output

   _RECOMMENDATION_TO_KEY = {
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
           import json as _json
           prompt_user = _json.dumps(
               _verdict_to_prompt_dict(verdict, self._locale), indent=2, ensure_ascii=False
           )
           try:
               chat = self._llm_factory(role="debate_formatter")
               response = structured_output(
                   chat,
                   FormattedResponse,
                   [
                       SystemMessage(content=_FORMATTER_SYSTEM_PROMPT),
                       HumanMessage(content=prompt_user),
                   ],
               )
               return response.text
           except Exception as exc:  # noqa: BLE001
               logger.warning(
                   "debate formatter LLM failed; falling back. detail={}", exc
               )
               return self._fallback_text(verdict)

       def _fallback_text(self, verdict: Verdict) -> str:
           key = _RECOMMENDATION_TO_KEY[verdict.recommendation]
           base = get_locale_text(key, locale=self._locale)
           if verdict.caveats:
               caveats_text = "; ".join(c.detail for c in verdict.caveats)
               suffix = get_locale_text(
                   "formatter.fallback.with_caveats_suffix", locale=self._locale
               ).format(caveats=caveats_text)
               return base + suffix
           return base
   ```
   - **Nota:** verificar nome exato da função em `polaris.i18n` (e.g., `t(key, locale=...)` ou `get_text(...)`); usar o existente sem alterar a API.

2. Modificar `polaris/debate/__init__.py`:
   - Re-exportar `DebateFormatter`, `FormattedResponse`.

3. Rodar `.venv/bin/pytest tests/integration/debate/test_debate_formatter.py -v` → **verde**.
4. Rodar `.venv/bin/pytest -q` (suite completa).
5. Rodar `.venv/bin/ruff check polaris tests` + `ruff format`.

**Convenções obrigatórias:**

- LLM call via wrapper `structured_output` apenas; nunca client direto.
- Fallback determinístico não pode raise; sempre retorna string não-vazia.
- `Verdict` é frozen — não há como mutar; o teste de imutabilidade é um sanity check.

---

## Condição de Conclusão

- Todos os critérios em `spec.md` satisfeitos.
- `.venv/bin/pytest tests/integration/debate -v` passa.
- `.venv/bin/pytest -q` passa.
- `.venv/bin/ruff check polaris tests migrations` passa.
- Atualizar `.specs/state.md`: feature 64 → `concluida`.
