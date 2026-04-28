# Feature 12 — llm_usage_table

## Objetivo

Garantir que **toda chamada LLM** (sucesso ou falha) ganhe uma linha em [`llm_usage`](../../schema.md#llm_usage) com `function_role`, `provider`, `model`, `input_tokens`, `output_tokens`, `latency_ms`, `cost_estimate` e `error` (nullable). Sem persistência de uso, não há observabilidade ([§7.5.6.5 Stats](../../prd.md#7565-stats--observabilidade)), não há acumulador mensal para o gate de orçamento ([§7.5.9](../../prd.md#759-controle-de-orçamento-de-llm) — feature [`13_llm_budget_gate`](../13_llm_budget_gate/spec.md)) e não há rastreamento de erros ([§8](../../prd.md#8-requisitos-não-funcionais)).

A feature entrega:

1. **Entidade `LLMUsageRecord`** (dataclass pura) representando uma linha de uso.
2. **`LLMUsageMapper`** (subclasse do mapper genérico) ↔ `LLMUsageModel`.
3. **`LLMUsageRepository`** com `.record(record: LLMUsageRecord) -> None` (insert puro — sem upsert; cada call é registro distinto, PK uuid auto-gerado).
4. **`UsageCallbackHandler(BaseCallbackHandler)`** — handler de callback do LangChain que captura `on_llm_start`/`on_llm_end`/`on_llm_error`, lê `metadata["function_role"]` (cabeada pela feature [`10_llm_wrapper_multi_provider`](../10_llm_wrapper_multi_provider/spec.md)), calcula latência e custo (via [`11_llm_pricing_table`](../11_llm_pricing_table/spec.md) `cost_estimate`), persiste a linha em transação curta própria.
5. **Modificação em `polaris/llm/factory.py::get_llm`** — anexar uma instância do `UsageCallbackHandler` ao chat model retornado, via `chat.with_config(callbacks=[handler])`.

Após esta feature, qualquer caller que use `get_llm("role").invoke(...)` (síncrono ou async) tem o registro automaticamente. Sem necessidade de wrapping manual no caller — um dos princípios de "sem boilerplate" do CLAUDE.md.

Destrava: feature 13 (cache mensal lê `SUM(cost_estimate)` na cold start), 67 (CLI `polaris stats` consulta `llm_usage`), 39 (`get_llm_stats` tool).

---

## Referência nos Specs

- CLAUDE.md: "Convenções de código / LLM" — toda chamada passa pelo wrapper que registra `llm_usage`; "DDD incremental" — `polaris/llm/` é application/adapter, com domain magro mas mapper + repository preservando invariante "Model não vaza"
- prd.md: [§7.5.9 Controle de orçamento de LLM](../../prd.md#759-controle-de-orçamento-de-llm) (consumo do `cost_estimate` salvo aqui), [§7.5.6.5 Stats / observabilidade](../../prd.md#7565-stats--observabilidade), [§8 Requisitos não-funcionais](../../prd.md#8-requisitos-não-funcionais)
- schema.md: [`llm_usage`](../../schema.md#llm_usage) (entidade com 9 campos)
- tools.md: — (consumido por `get_llm_stats` em feature 39)
- use_cases.md: §10 (toda chamada LLM gera linha em `llm_usage` — sucesso ou falha; CI falha se algum teste tentar chamar LLM real)

---

## Arquivos Envolvidos

**Criar:**

- `polaris/llm/domain/llm_usage.py` — `@dataclass class LLMUsageRecord` com 9 campos (`id: str`, `timestamp: datetime`, `function_role: str`, `provider: LLMProvider`, `model: str`, `input_tokens: int`, `output_tokens: int`, `latency_ms: int`, `cost_estimate: Decimal`, `error: str | None`)
- `polaris/llm/usage_callback.py` — `UsageCallbackHandler(BaseCallbackHandler)` que captura ciclo de vida da chamada LLM e persiste via repository
- `tests/unit/llm/test_llm_usage_domain.py` — unit tests da entidade
- `tests/integration/llm/test_llm_usage_repository.py` — integration test do repo (record cria linha; campos persistidos batem)
- `tests/integration/llm/test_usage_callback.py` — integration test do callback (sucesso, erro, tokens lidos do `LLMResult`, latência, função `cost_estimate` chamada)
- `tests/integration/llm/test_factory_callback_attached.py` — integration test que `get_llm` (já modificado) retorna chat model com `UsageCallbackHandler` anexado

**Modificar:**

- `polaris/llm/repository.py` — adicionar `class LLMUsageRepository` com `.record(record: LLMUsageRecord) -> None` (sem retorno; insert simples via `session.add(model_row)` + `session.flush()`). `LLMConfigRepository` continua existindo no mesmo arquivo
- `polaris/llm/mapper.py` — adicionar `class LLMUsageMapper(Mapper[LLMUsageModel, LLMUsageRecord])`. `LLMConfigMapper` permanece
- `polaris/llm/factory.py::get_llm` — após instanciar o chat model, executar `chat = chat.with_config(callbacks=[UsageCallbackHandler()])` e retornar o resultado. Lazy import de `UsageCallbackHandler` para evitar ciclo
- `polaris/llm/__init__.py` — re-exportar `LLMUsageRecord`, `LLMUsageRepository`, `LLMUsageMapper`, `UsageCallbackHandler`

---

## Critérios de Aceitação

**Entidade `LLMUsageRecord`**

- [ ] Dataclass com 10 campos (incluindo `error: str | None`):
  - `id: str` — UUID; default factory `lambda: str(uuid4())` se não fornecido
  - `timestamp: datetime` — UTC
  - `function_role: str` — não-vazio, validado em `__post_init__`
  - `provider: LLMProvider`
  - `model: str` — não-vazio
  - `input_tokens: int` — `>= 0`
  - `output_tokens: int` — `>= 0`
  - `latency_ms: int` — `>= 0`
  - `cost_estimate: Decimal` — `>= 0`
  - `error: str | None` — `None` em sucesso; mensagem curta em falha
- [ ] `__post_init__` levanta `ValueError` para violações (`function_role == ""`, `model == ""`, contadores negativos)
- [ ] Domain puro — importa só `polaris.db.enums` e stdlib

**Mapper**

- [ ] `LLMUsageMapper` herda de `Mapper[LLMUsageModel, LLMUsageRecord]`. Validação de alinhamento ocorre em import (mapper genérico)

**Repository**

- [ ] `LLMUsageRepository(session: Session)` com `.record(record: LLMUsageRecord) -> None`
- [ ] `record` converte via `LLMUsageMapper.to_model(record)`, faz `session.add(model_row)` e `session.flush()` (necessário pra capturar erros de constraint cedo; commit fica no caller)
- [ ] **Insert puro** — não usa `upsert` (cada linha é distinta; `id` é PK random, sem chave única)
- [ ] Repository não comita

**Callback handler**

- [ ] `UsageCallbackHandler(BaseCallbackHandler)` em `polaris/llm/usage_callback.py`
- [ ] Atributos por `run_id` (`dict[UUID, datetime]`) para correlacionar `on_llm_start` com `on_llm_end`/`on_llm_error`
- [ ] `on_llm_start(serialized, prompts, run_id, metadata=None, **kwargs)`:
  - Salva `run_id → datetime.now(UTC)` no estado
  - Não persiste nada ainda
- [ ] `on_llm_end(response: LLMResult, run_id, metadata=None, **kwargs)`:
  - `latency_ms = int((datetime.now(UTC) - start).total_seconds() * 1000)`
  - Lê `usage_metadata` do `LLMResult` — busca `input_tokens` / `output_tokens` em `response.llm_output["token_usage"]` ou `response.generations[0][0].generation_info` (varia por provider; helper interno tenta as 2 estruturas e cai em `0/0` se nenhuma existir)
  - Lê `function_role` do `metadata` (se vier `None` ou ausente, usa `"unknown"` e loga `WARNING`)
  - Lê `provider`/`model` do `serialized` ou `metadata`. Se possível, capturar via `metadata["function_role"]` + relacionar com `LLMConfigService.load_or_default()` — alternativa: callback recebe os dados via construtor da factory e não precisa consultar DB de novo
  - Calcula `cost_estimate = polaris.llm.cost_estimate(provider, model, input_tokens, output_tokens)`
  - Constrói `LLMUsageRecord(...)` com `error=None`
  - Abre `get_session()` própria (curta, atômica) e chama `LLMUsageRepository(session).record(record)` + `session.commit()`. **Sim, comita** — callback de LLM não está dentro de transação do caller; comitar é responsabilidade local. Nota inline justificando esta exceção à regra "service não comita" (callback handler é boundary próprio, equivalente a controller)
  - Remove `run_id` do estado
- [ ] `on_llm_error(error: BaseException, run_id, metadata=None, **kwargs)`:
  - Mesmo cálculo de latência
  - `input_tokens = output_tokens = 0` (LangChain pode não fornecer tokens em erro)
  - `cost_estimate = Decimal("0")` em erro (sem custo verificável)
  - `error = str(error)[:500]` — truncar para evitar payload grande
  - Persiste via mesma rota (`get_session()` curta + commit)
- [ ] **Falha do persist** (DB indisponível, etc.) **não** propaga — o callback emite `logger.error("failed to persist llm_usage: {}", exc)` e retorna; o caller não vê a falha. Razão: callback de LLM falhar não pode propagar erro pro caller (ambos os caminhos: invoke já completou); a observabilidade falha *gracefully*

**Cabeamento em `get_llm`**

- [ ] `polaris/llm/factory.py::get_llm` instancia uma `UsageCallbackHandler` por chamada e anexa ao chat model via `chat.with_config(callbacks=[handler], tags=[role], metadata={"function_role": role, "provider": config.provider, "model": config.model})` — passa também `provider` e `model` no metadata para o callback ler depois
- [ ] Cada chat model retornado por `get_llm` tem **uma única** instância de `UsageCallbackHandler` anexada (não acumular duplicatas)
- [ ] Modificação **mantém** a assinatura pública `get_llm(role, *, session=None) -> BaseChatModel` — chat model retornado se comporta como antes, com efeito colateral de log + persistência

**Tests — domain**

- [ ] `tests/unit/llm/test_llm_usage_domain.py::test_valid_construction` — entidade construída com todos os campos válidos
- [ ] `test_function_role_not_empty`, `test_model_not_empty`, `test_negative_tokens_raise`, `test_negative_latency_raises`, `test_negative_cost_raises`
- [ ] `test_id_default_is_uuid` — `record = LLMUsageRecord(...)` sem `id`; `assert UUID(record.id)` válido (parsable)
- [ ] `test_error_optional_default_none` — sem `error` → `record.error is None`

**Tests — repository (integration)**

- [ ] `test_record_persists_all_fields` — instanciar `LLMUsageRecord(timestamp=..., function_role="orchestrator", provider=ANTHROPIC, model="claude-sonnet-4-6", input_tokens=100, output_tokens=50, latency_ms=1234, cost_estimate=Decimal("0.001050"), error=None)`; `repo.record(record)`; `session.commit()`; `select(LLMUsageModel).where(LLMUsageModel.id == record.id)` retorna row com todos os campos preservados
- [ ] `test_record_with_error_field` — record com `error="provider rate limit hit"`; persistido OK
- [ ] `test_repository_does_not_commit` — spy em `session.commit`; `repo.record(...)`; assertir 0 commits (caller comita; mas o callback comita por conta própria — testar isso só no callback test)
- [ ] `test_record_returns_none` — `assert repo.record(record) is None`

**Tests — usage_callback (integration)**

- [ ] `test_on_llm_end_persists_success_record` — instanciar handler; simular `on_llm_start(run_id="x", metadata={"function_role": "orchestrator", "provider": "anthropic", "model": "claude-sonnet-4-6"})`; aguardar 5ms; simular `on_llm_end(LLMResult(generations=..., llm_output={"token_usage": {"prompt_tokens": 100, "completion_tokens": 50}}), run_id="x")`; consultar `llm_usage`: 1 linha com `input_tokens=100, output_tokens=50, function_role="orchestrator", error=None`, `latency_ms >= 5`
- [ ] `test_on_llm_error_persists_error_record` — start; `on_llm_error(RuntimeError("rate limit"), run_id="x")`; query: 1 linha com `error == "rate limit"`, tokens 0, `cost_estimate = Decimal("0")`
- [ ] `test_callback_uses_cost_estimate` — patchar `polaris.llm.usage_callback.cost_estimate` com mock retornando `Decimal("0.999")`; full cycle; row tem `cost_estimate == Decimal("0.999")`; mock chamado 1× com argumentos esperados
- [ ] `test_callback_handles_missing_function_role` — `on_llm_start` com `metadata={}`; `on_llm_end`; row criada com `function_role == "unknown"` e log `WARNING` emitido
- [ ] `test_callback_handles_missing_token_usage` — `on_llm_end` com `LLMResult` sem `llm_output`; row criada com `input_tokens=0, output_tokens=0`
- [ ] `test_callback_failure_to_persist_does_not_raise` — patchar `LLMUsageRepository.record` para `side_effect = OperationalError("db down")`; `on_llm_end` invocado; **não** levanta; log `ERROR "failed to persist llm_usage"` emitido
- [ ] `test_callback_commits_own_transaction` — sink em `Session.commit`; full cycle; assertir 1 commit
- [ ] `test_callback_run_id_isolated` — disparar 2 cycles concorrentes (run_id="a" e "b"); cada um persiste 1 linha distinta; latency calculada por run_id próprio (não confundido)

**Tests — factory**

- [ ] `tests/integration/llm/test_factory_callback_attached.py::test_get_llm_attaches_usage_callback` — pré-popular config; `chat = get_llm("orchestrator", session=session)`; inspecionar `chat.callbacks` (ou `chat.config["callbacks"]` ou `chat.tags`); assertir presença de um `UsageCallbackHandler`
- [ ] `test_get_llm_attaches_one_callback_per_call` — 2× `get_llm` retorna 2 chat models distintos, cada um com seu próprio handler (não compartilham instância)
- [ ] `test_get_llm_metadata_includes_provider_and_model` — `chat.metadata["provider"]` e `chat.metadata["model"]` populados (consumidos por callback)

**Convenções e cobertura**

- [ ] `pytest tests/unit/llm tests/integration/llm` passa (incluindo features 09, 10, 11 + esta)
- [ ] `ruff check polaris tests` passa
- [ ] **Sem hit em LLM real** — `respx` strict; `LLMResult` é construído manualmente nos testes
- [ ] Domain (`polaris/llm/domain/llm_usage.py`) **não** importa `polaris.db.models`, `sqlalchemy`, `langchain`
- [ ] `UsageCallbackHandler` herda de `langchain_core.callbacks.BaseCallbackHandler` (caminho exato pode variar por versão da lib — verificar import no momento da implementação)

---

## Fora do Escopo

- **Cache em memória do gasto mensal** — feature [`13_llm_budget_gate`](../13_llm_budget_gate/spec.md). Esta feature 12 só persiste; o cache é construído sobre as queries do `llm_usage`.
- **CLI `polaris stats`** — feature [`67_cli_stats`](../../state.md). Consome `llm_usage` agregado.
- **Tool `get_llm_stats`** — feature [`39_tools_system`](../../state.md). Mesma fonte; saída em chat.
- **Retry em falha de LLM** — fora aqui. `on_llm_error` registra a falha, mas retry é decisão do caller (parsers, agentes — features dos blocos respectivos).
- **`with_structured_output` retry** — feature [`14_structured_output_retry`](../14_structured_output_retry/spec.md). Cada retry conta como chamada nova em `llm_usage` (cada `on_llm_start`/`on_llm_end` é um registro).
- **Sampling de logs em alta cardinalidade** — fora do MVP; volume previsto é baixo (single-user).
- **Métricas Prometheus / Langfuse** — explicitamente fora ([§7.5.6.5](../../prd.md#7565-stats--observabilidade): Langfuse pós-MVP).
- **Anonimização de prompts/conteúdo** — esta feature **não persiste** o conteúdo da mensagem (apenas tokens, modelo, role). A redaction de tokens em log é feature 05.
- **Async-only callback (`AsyncCallbackHandler`)** — LangChain `BaseCallbackHandler` cobre sync e async (delega `aon_llm_*` pra `on_llm_*` por default). Se feature futura exigir async-real, adicionar variante.
