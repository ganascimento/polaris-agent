# Tasks — Feature 11: llm_pricing_table

## Antes de Começar

Leia antes de escrever qualquer linha:

- `.specs/features/11_llm_pricing_table/spec.md`
- `CLAUDE.md`:
  - "Convenções de código / SQLAlchemy" — `Decimal` para valores monetários (esta feature usa Decimal embora não toque DB; alinhamento com `llm_usage.cost_estimate`)
  - "DDD incremental" — `polaris/llm/` é infrastructure adapter; este módulo é **constante + função pura**, nem service nem domain
- `.specs/prd.md` [§7.5.9 Controle de orçamento de LLM](../../prd.md#759-controle-de-orçamento-de-llm) — "tabela de preços por (provider, model) mantida no código"
- `.specs/prd.md` [§7.4 Integrações externas](../../prd.md#74-integrações-externas) — modelos cobertos no MVP (3 providers, 2 modelos cada)
- `.specs/schema.md` [`llm_usage`](../../schema.md#llm_usage) — `cost_estimate` é `Numeric(14, 6)` → 6 casas decimais
- `polaris/db/enums.py` — `LLMProvider`
- `polaris/db/models/llm_usage.py` (feature 03) — confirma `Numeric(14, 6)` para cost_estimate
- `.specs/state.md` — confirma deps `03`

Pricing references (consultar pricing pages em abril/2026):

- OpenAI: https://openai.com/api/pricing/
- Anthropic: https://docs.anthropic.com/en/docs/about-claude/models/pricing
- Google AI: https://ai.google.dev/pricing

Se houver discrepância entre o spec e a pricing page atual, atualizar o `PRICING_TABLE` e registrar em `.specs/notes.md`.

Não ler:

- Specs de feature 12, 13 — vão consumir esta tabela mas o trabalho aqui é independente.
- Specs de bot, ingestão, debate — ortogonais.

---

## Plano de Execução

TDD aplica — função pura, mapeamento determinístico, 1 efeito colateral controlado (warn-once para modelo desconhecido). **Sem DB, sem LLM.** Dois grupos sequenciais.

- **Grupo 1 — testes** (sequencial, **pausa para aprovação**): `tests/unit/llm/test_pricing.py`. Pausa.
- **Grupo 2 — implementação** (após aprovação): `polaris/llm/pricing.py` + re-export.

Sem paralelismo — escopo coeso.

---

### Grupo 1 — Testes (um agente)

**Tarefa:** escrever `tests/unit/llm/test_pricing.py` cobrindo cada item do spec — sem implementar.

1. Imports:
   ```python
   import dataclasses
   from decimal import Decimal

   import pytest

   from polaris.db.enums import LLMProvider
   from polaris.llm.pricing import (
       PRICING_TABLE,
       ModelPrice,
       cost_estimate,
       is_known,
   )
   ```

2. Casos a cobrir:

   - `test_pricing_table_covers_default_models` — `assert (LLMProvider.openai, "gpt-4o-mini") in PRICING_TABLE`; idem `(anthropic, "claude-sonnet-4-6")` e `(gemini, "gemini-2.5-flash")`.

   - `test_pricing_table_covers_heavy_models` — `assert (openai, "gpt-4o") in PRICING_TABLE`; idem `claude-opus-4-7`, `gemini-2.5-pro`.

   - `test_pricing_table_values_are_decimal_not_float` — para cada `(k, v)` em `PRICING_TABLE.items()`: `assert isinstance(v, ModelPrice)`, `assert isinstance(v.price_in_per_1k, Decimal)`, `assert isinstance(v.price_out_per_1k, Decimal)`.

   - `test_model_price_is_frozen` — `mp = next(iter(PRICING_TABLE.values()))`; `with pytest.raises(dataclasses.FrozenInstanceError):` `mp.price_in_per_1k = Decimal("999")`.

   - `test_cost_estimate_known_model_openai_mini` — `cost_estimate(OPENAI, "gpt-4o-mini", 1000, 500)`; `expected = Decimal("0.000150") + Decimal("0.000300")`; `assert result == Decimal("0.000450")`.

   - `test_cost_estimate_known_model_anthropic_sonnet` — `cost_estimate(ANTHROPIC, "claude-sonnet-4-6", 1000, 1000); assert result == Decimal("0.018000")`.

   - `test_cost_estimate_known_model_gemini_flash` — `cost_estimate(GEMINI, "gemini-2.5-flash", 2000, 1000); assert result == Decimal("0.003100")`.

   - `test_cost_estimate_zero_tokens_known_model_no_warning` — sink de log captura WARNINGs; `cost_estimate(OPENAI, "gpt-4o-mini", 0, 0) == Decimal("0.000000")`; assertir 0 warnings.

   - `test_cost_estimate_unknown_model_returns_zero_and_warns` — sink de log; `cost_estimate(OPENAI, "future-model", 1000, 1000) == Decimal("0.000000")`; assertir 1 linha WARNING contendo `"unknown LLM pricing"` e `"future-model"`.

   - `test_cost_estimate_unknown_model_warning_only_once` — sink; chamar 3× para mesmo `(OPENAI, "future-model")`; assertir 1 linha de WARNING (não 3).

   - `test_cost_estimate_unknown_models_each_warn_once` — chamar com `("future-1")` 2× e `("future-2")` 2×; assertir 2 linhas WARNING (uma por modelo distinto).

   - `test_cost_estimate_negative_input_tokens_raises` — `with pytest.raises(ValueError, match="non-negative"):` `cost_estimate(OPENAI, "gpt-4o-mini", -1, 0)`.

   - `test_cost_estimate_negative_output_tokens_raises` — idem com `(0, -1)`.

   - `test_cost_estimate_arithmetic_precision_six_decimal_places` — `result = cost_estimate(OPENAI, "gpt-4o-mini", 1234, 5678)`; `assert result.as_tuple().exponent == -6`.

   - `test_cost_estimate_returns_decimal_not_float` — `result = cost_estimate(OPENAI, "gpt-4o-mini", 1000, 1000)`; `assert isinstance(result, Decimal); assert not isinstance(result, float)`.

   - `test_is_known_true_for_known_model` — `is_known(ANTHROPIC, "claude-sonnet-4-6") is True`.

   - `test_is_known_false_for_unknown_model_no_warning` — sink; `is_known(OPENAI, "future") is False`; assertir 0 warnings.

   - `test_warning_cache_isolated_per_test` — fixture autouse que limpa o cache de warnings (`pricing._warned_unknown.clear()`) entre testes para evitar dependência de ordem.

3. Convenções dos testes:
   - Sink loguru em memória via `logger.add(io.StringIO(), level="WARNING", format="{level}|{message}")` em fixture autouse; remover no teardown via `logger.remove(handler_id)`.
   - **Sem** integration_db_session — feature unit pura.
   - **Sem** mock de provider; LLM nunca é chamado.

4. **Parar após criar testes.** Aguardar aprovação.

---

### Grupo 2 — Implementação (um agente, após aprovação)

**Tarefa:** implementar `polaris/llm/pricing.py` e re-export até todos os testes passarem.

1. `polaris/llm/pricing.py`:
   ```python
   from dataclasses import dataclass
   from decimal import ROUND_HALF_UP, Decimal

   from loguru import logger

   from polaris.db.enums import LLMProvider


   @dataclass(frozen=True)
   class ModelPrice:
       price_in_per_1k: Decimal
       price_out_per_1k: Decimal


   # Pricing snapshot abril/2026 — atualizar com `git pull` + restart.
   # Sources: OpenAI/Anthropic/Google pricing pages (link em CLAUDE.md notes).
   PRICING_TABLE: dict[tuple[LLMProvider, str], ModelPrice] = {
       (LLMProvider.openai, "gpt-4o-mini"): ModelPrice(
           Decimal("0.000150"), Decimal("0.000600")
       ),
       (LLMProvider.openai, "gpt-4o"): ModelPrice(
           Decimal("0.0025"), Decimal("0.0100")
       ),
       (LLMProvider.anthropic, "claude-sonnet-4-6"): ModelPrice(
           Decimal("0.003"), Decimal("0.015")
       ),
       (LLMProvider.anthropic, "claude-opus-4-7"): ModelPrice(
           Decimal("0.005"), Decimal("0.025")
       ),
       (LLMProvider.gemini, "gemini-2.5-flash"): ModelPrice(
           Decimal("0.000300"), Decimal("0.002500")
       ),
       (LLMProvider.gemini, "gemini-2.5-pro"): ModelPrice(
           Decimal("0.00125"), Decimal("0.01000")
       ),
   }

   _SIX_DECIMALS = Decimal("0.000001")
   _warned_unknown: set[tuple[LLMProvider, str]] = set()


   def is_known(provider: LLMProvider, model: str) -> bool:
       return (provider, model) in PRICING_TABLE


   def cost_estimate(
       provider: LLMProvider,
       model: str,
       input_tokens: int,
       output_tokens: int,
   ) -> Decimal:
       if input_tokens < 0 or output_tokens < 0:
           raise ValueError("token counts must be non-negative")
       price = PRICING_TABLE.get((provider, model))
       if price is None:
           key = (provider, model)
           if key not in _warned_unknown:
               logger.warning(
                   "unknown LLM pricing: provider={} model={} — assuming cost 0",
                   provider,
                   model,
               )
               _warned_unknown.add(key)
           return Decimal("0").quantize(_SIX_DECIMALS, rounding=ROUND_HALF_UP)
       total = (
           Decimal(input_tokens) / Decimal(1000) * price.price_in_per_1k
           + Decimal(output_tokens) / Decimal(1000) * price.price_out_per_1k
       )
       return total.quantize(_SIX_DECIMALS, rounding=ROUND_HALF_UP)
   ```

2. Atualizar `polaris/llm/__init__.py`:
   ```python
   from polaris.llm.defaults import default_model_for
   from polaris.llm.domain.llm_config import LLMConfig
   from polaris.llm.factory import get_llm
   from polaris.llm.mapper import LLMConfigMapper
   from polaris.llm.pricing import PRICING_TABLE, ModelPrice, cost_estimate, is_known
   from polaris.llm.repository import LLMConfigRepository
   from polaris.llm.service import LLMConfigService

   __all__ = [
       "LLMConfig",
       "LLMConfigMapper",
       "LLMConfigRepository",
       "LLMConfigService",
       "ModelPrice",
       "PRICING_TABLE",
       "cost_estimate",
       "default_model_for",
       "get_llm",
       "is_known",
   ]
   ```

3. Validar:
   - `pytest tests/unit/llm/test_pricing.py -v` — todos passam.
   - `pytest` — suíte completa continua passando.
   - `ruff check polaris tests` — limpo.
   - Smoke manual:
     ```bash
     python -c "from polaris.llm import cost_estimate; from polaris.db.enums import LLMProvider; print(cost_estimate(LLMProvider.openai, 'gpt-4o-mini', 1000, 500))"
     ```
     deve imprimir `0.000450`.

**Convenções obrigatórias:**

- Código em inglês.
- **Sempre `Decimal`** — nunca `float` em valores monetários. Verificar nos testes (`isinstance` checks).
- Comentário inline acima de `PRICING_TABLE` justifica origem dos números (uma linha curta com data e referência) — exceção justificada à regra "sem comentários óbvios" porque os números mudam externos ao código.
- `loguru` para warning; cache em set para evitar spam.
- `ROUND_HALF_UP` para arredondar (consistente com a convenção contábil; meio centavo arredonda para cima).
- `_warned_unknown` é private (underscore prefix); testes podem acessar via `polaris.llm.pricing._warned_unknown` para limpar entre testes.

---

## Condição de Conclusão

- Todos os critérios de aceitação do `spec.md` satisfeitos.
- `pytest tests/unit/llm/test_pricing.py` passa.
- `ruff check polaris tests` passa.
- Atualizar `.specs/state.md`: setar `11_llm_pricing_table` para `concluida`.
- Registrar em `.specs/notes.md` (seção "Decisões de Implementação"):
  - Tabela de preços é code-only por decisão de [§7.5.9](../../prd.md#759-controle-de-orçamento-de-llm). Atualização de preço = PR + restart. Não migrar para DB sem revisitar.
  - Cache `_warned_unknown` é estado de módulo — em produção single-process não é problema; em testes precisa ser limpo entre runs (fixture autouse cobrir).
  - Snapshot dos valores foi feito em abril/2026 — registrar a data exata e a fonte (link da pricing page) no commit. Quando preços mudarem, atualizar tabela e fazer commit dedicado.
