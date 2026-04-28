# Feature 11 — llm_pricing_table

## Objetivo

Materializar a **tabela de preços `(provider, model) → (price_in, price_out)` em USD por 1K tokens** mantida no código ([§7.5.9](../../prd.md#759-controle-de-orçamento-de-llm) — "tabela de preços por `(provider, model)` mantida no código"). Expor a função `cost_estimate(provider, model, input_tokens, output_tokens) -> Decimal` que calcula `input_tokens × price_in + output_tokens × price_out` consumida pela feature [`12_llm_usage_table`](../12_llm_usage_table/spec.md) (`llm_usage.cost_estimate`) e pela [`13_llm_budget_gate`](../13_llm_budget_gate/spec.md) (acumulador mensal).

A tabela é um **dict Python** versionado — não tabela no SQLite. Razões:
- Preços mudam por release de modelo (OpenAI/Anthropic/Google), não por instalação. Versionar no código garante atomicidade entre alteração de preço e código que o consome.
- Single-user / self-hosted: o usuário pode atualizar preços fazendo `git pull` + `docker build` + restart. Não há painel administrativo.
- Sem persistência → sem migration → sem drift. Dependência reduzida para feature 03 apenas (Decimal, base).

A pasta deve cobrir os modelos default por provider de [`09_llm_config_persistence`](../09_llm_config_persistence/spec.md) (`gpt-4o-mini`, `claude-sonnet-4-6`, `gemini-2.5-flash`) **mais** os modelos pesados mencionados em [§7.4](../../prd.md#74-integrações-externas) (`gpt-4o`, `claude-opus-4-7`, `gemini-2.5-pro`). Modelos não cobertos retornam `Decimal("0")` com log `WARNING` — não levantam exceção (evitar quebrar o pipeline; o gate de budget vê custo zero e segue).

Destrava: features 12 (registro em `llm_usage`), 13 (cache mensal).

---

## Referência nos Specs

- CLAUDE.md: "Convenções de código / SQLAlchemy 2.x" → `Decimal` para valores monetários (mesmo aqui que não toca DB diretamente, o tipo de retorno preserva a invariante); "Stack" — módulo `polaris/llm/`
- prd.md: [§7.5.9 Controle de orçamento de LLM](../../prd.md#759-controle-de-orçamento-de-llm) (fonte primária — define que a tabela mora no código), [§7.4 Integrações externas](../../prd.md#74-integrações-externas) (modelos cobertos)
- schema.md: [`llm_usage`](../../schema.md#llm_usage) — `cost_estimate: decimal` (Numeric(14, 6) no model)
- tools.md: — (`get_llm_stats` em `system` é feature 39 — consome via `llm_usage`)
- use_cases.md: §10 (toda chamada LLM gera linha em `llm_usage` com custo estimado)

---

## Arquivos Envolvidos

**Criar:**

- `polaris/llm/pricing.py` — constante `PRICING_TABLE: dict[tuple[LLMProvider, str], ModelPrice]`, dataclass `ModelPrice` (frozen) com `price_in_per_1k: Decimal`, `price_out_per_1k: Decimal`, função pública `cost_estimate(provider, model, input_tokens, output_tokens) -> Decimal`, função pública `is_known(provider, model) -> bool`
- `tests/unit/llm/test_pricing.py` — unit tests cobrindo modelos conhecidos, modelos desconhecidos, edge cases (zero tokens, modelo conhecido com 0 tokens), arithmetic precision

**Modificar:**

- `polaris/llm/__init__.py` — re-exportar `cost_estimate`, `is_known`, `ModelPrice`, `PRICING_TABLE`

---

## Critérios de Aceitação

**Estrutura `ModelPrice`**

- [ ] `polaris/llm/pricing.py::ModelPrice` é `@dataclass(frozen=True)` com `price_in_per_1k: Decimal` e `price_out_per_1k: Decimal`
- [ ] Frozen → imutável; reuso seguro entre threads
- [ ] Valores **sempre `Decimal`** (não `float`) — alinha com schema do `llm_usage.cost_estimate`

**Constante `PRICING_TABLE`**

- [ ] Dict com chave `(LLMProvider, str)` e valor `ModelPrice`. Modelos cobertos no MVP (preços em USD por 1K tokens):
  - `(LLMProvider.openai, "gpt-4o-mini")` — `Decimal("0.000150")` in / `Decimal("0.000600")` out
  - `(LLMProvider.openai, "gpt-4o")` — `Decimal("0.0025")` in / `Decimal("0.0100")` out
  - `(LLMProvider.anthropic, "claude-sonnet-4-6")` — `Decimal("0.003")` in / `Decimal("0.015")` out
  - `(LLMProvider.anthropic, "claude-opus-4-7")` — `Decimal("0.005")` in / `Decimal("0.025")` out
  - `(LLMProvider.gemini, "gemini-2.5-flash")` — `Decimal("0.000300")` in / `Decimal("0.002500")` out
  - `(LLMProvider.gemini, "gemini-2.5-pro")` — `Decimal("0.00125")` in / `Decimal("0.01000")` out
- [ ] **Valores são placeholders calibrados pelas tabelas públicas dos providers em abril/2026**. Se algum preço diferir significativamente da realidade na hora da implementação, o agente que executa esta feature deve atualizar e registrar a fonte em comentário inline (uma linha com o link da pricing page do provider). Decisão registrada em `.specs/notes.md` na conclusão
- [ ] Tabela é fechada — no MVP, novos modelos exigem PR; sem entrada → `cost_estimate` retorna `Decimal("0")` + log `WARNING`

**Função `cost_estimate`**

- [ ] Assinatura: `def cost_estimate(provider: LLMProvider, model: str, input_tokens: int, output_tokens: int) -> Decimal`
- [ ] `input_tokens` e `output_tokens` são `int >= 0`. Valores negativos levantam `ValueError("token counts must be non-negative")`
- [ ] Cálculo: `(Decimal(input_tokens) / Decimal(1000)) * price_in_per_1k + (Decimal(output_tokens) / Decimal(1000)) * price_out_per_1k`
- [ ] Retorno **arredondado** para 6 casas decimais (compatível com `Numeric(14, 6)` do `llm_usage`): usar `.quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)`
- [ ] Se `(provider, model)` não está em `PRICING_TABLE`: emitir `logger.warning("unknown LLM pricing: provider={} model={} — assuming cost 0", provider, model)` **uma vez por chave** (cache em `set` em memória do módulo) e retornar `Decimal("0")`
- [ ] `cost_estimate(provider, model, 0, 0)` retorna `Decimal("0.000000")` mesmo para modelo conhecido — sem chamada LLM, sem custo
- [ ] Função é **determinística** (mesmos args → mesmo retorno) e **pura** (sem efeitos além do log de modelo desconhecido)

**Função `is_known`**

- [ ] `is_known(provider: LLMProvider, model: str) -> bool` retorna `True` se a chave existe em `PRICING_TABLE`, `False` caso contrário
- [ ] Não emite log; permite que callers (feature 16: `polaris llm test`) checkem antes de logar

**Tests**

- [ ] `test_pricing_table_covers_default_models` — verificar que os 3 defaults da feature 09 (`gpt-4o-mini`, `claude-sonnet-4-6`, `gemini-2.5-flash`) estão em `PRICING_TABLE`
- [ ] `test_pricing_table_covers_heavy_models` — `gpt-4o`, `claude-opus-4-7`, `gemini-2.5-pro` em `PRICING_TABLE`
- [ ] `test_cost_estimate_known_model_openai_mini` — `cost_estimate(OPENAI, "gpt-4o-mini", 1000, 500) == Decimal("0.000450")` (1×0.00015 + 0.5×0.0006)
- [ ] `test_cost_estimate_known_model_anthropic_sonnet` — `cost_estimate(ANTHROPIC, "claude-sonnet-4-6", 1000, 1000) == Decimal("0.018000")` (0.003 + 0.015)
- [ ] `test_cost_estimate_known_model_gemini_flash` — `cost_estimate(GEMINI, "gemini-2.5-flash", 2000, 1000) == Decimal("0.003100")` (2×0.0003 + 1×0.0025)
- [ ] `test_cost_estimate_zero_tokens` — `cost_estimate(OPENAI, "gpt-4o-mini", 0, 0) == Decimal("0.000000")` sem warning emitido
- [ ] `test_cost_estimate_unknown_model_returns_zero` — `cost_estimate(OPENAI, "future-model", 1000, 1000) == Decimal("0.000000")`; assertir log `WARNING` com `"unknown LLM pricing"` e `"future-model"`
- [ ] `test_cost_estimate_unknown_model_warning_only_once` — chamar 3× com `("future-model")`; capturar logs; assertir **uma única** linha de `WARNING` (cache evita ruído em alta cardinalidade)
- [ ] `test_cost_estimate_negative_tokens_raises` — `with pytest.raises(ValueError, match="non-negative"):` `cost_estimate(OPENAI, "gpt-4o-mini", -1, 0)` e idem `(0, -1)`
- [ ] `test_cost_estimate_arithmetic_precision` — `cost_estimate(OPENAI, "gpt-4o-mini", 1234, 5678)` retorna `Decimal` quantizado para 6 casas decimais (verificar `result.as_tuple().exponent == -6`)
- [ ] `test_is_known_returns_true_for_default_anthropic_model` — `is_known(ANTHROPIC, "claude-sonnet-4-6") is True`
- [ ] `test_is_known_returns_false_for_unknown_model` — `is_known(OPENAI, "future") is False`; sem warning emitido (silencioso)
- [ ] `test_pricing_table_values_are_decimal_not_float` — iterar todas as chaves e assertir `isinstance(price.price_in_per_1k, Decimal) and isinstance(price.price_out_per_1k, Decimal)` (proteção contra erro humano)
- [ ] `test_model_price_is_frozen` — `with pytest.raises(dataclasses.FrozenInstanceError):` `mp.price_in_per_1k = Decimal("999")`
- [ ] `pytest tests/unit/llm/test_pricing.py` passa
- [ ] `ruff check polaris tests` passa

**Integração futura**

- [ ] (verificável apenas em feature 12) — `cost_estimate` é o único caminho oficial para popular `llm_usage.cost_estimate`. Buscas por `* price_in` ou `tokens * price` em `polaris/llm/**` (exceto `pricing.py`) não devem aparecer

---

## Fora do Escopo

- **Persistir tabela de preços no banco** — explicitamente fora por [§7.5.9](../../prd.md#759-controle-de-orçamento-de-llm). Atualização de preço = `git pull` + restart.
- **Atualizar preço via CLI ou chat** — fora; alterações são via PR (single maintainer).
- **API/scraping de preço dos providers** — fora do MVP.
- **Cobertura de modelos não-MVP** (Mistral, Llama via Ollama, etc.) — Quando providers locais entrarem ([§7.4](../../prd.md#74-integrações-externas) "expansão futura"), adicionar entradas. Hoje ficam fora.
- **Custo cumulativo / agregação** — feature [`13_llm_budget_gate`](../13_llm_budget_gate/spec.md) e [`67_cli_stats`](../../state.md). Esta feature 11 só calcula por chamada.
- **Tabela `(provider, model)` no `system` group de tools** — feature [`39_tools_system`](../../state.md) → `get_market_rates` é macro (CDI/Selic), não preço de LLM. `get_llm_stats` consulta `llm_usage` agregado.
- **Câmbio para BRL** — fora do MVP. Custo é em USD (alinhado com `LLM_MONTHLY_BUDGET_USD`).
- **Token counter próprio** — features que invocam LLM leem `response.usage_metadata` da própria LangChain; esta feature 11 só recebe os números.
