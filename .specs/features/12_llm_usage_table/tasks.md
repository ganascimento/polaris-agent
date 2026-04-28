# Tasks — Feature 12: llm_usage_table

## Antes de Começar

Leia antes de escrever qualquer linha:

- `.specs/features/12_llm_usage_table/spec.md`
- `CLAUDE.md`:
  - "Convenções de código / LLM" — toda chamada passa pelo wrapper que registra em `llm_usage`
  - "DDD incremental — não cerimonialize" — `polaris/llm/` é application/adapter; entidade magra com mapper + repository
  - "Notas práticas DDD / Transação / Unit of Work" — service não comita; **exceção justificada** aqui é o callback handler que abre/fecha sessão própria (boundary equivalente a controller)
- `.specs/prd.md` [§7.5.9 Controle de orçamento de LLM](../../prd.md#759-controle-de-orçamento-de-llm) — `cost_estimate` é o valor gravado em `llm_usage`
- `.specs/prd.md` [§7.5.6.5 Stats / observabilidade](../../prd.md#7565-stats--observabilidade) — toda chamada gera linha (sucesso ou falha)
- `.specs/schema.md` [`llm_usage`](../../schema.md#llm_usage) — 9 campos; `error` nullable
- `polaris/db/models/llm_usage.py` (feature 03) — model com `id` UUID, `Numeric(14, 6)` em cost
- `polaris/llm/factory.py` (feature 10) — função `get_llm` que será modificada para anexar callback
- `polaris/llm/pricing.py` (feature 11) — `cost_estimate` consumido pelo callback
- `polaris/llm/repository.py`, `polaris/llm/mapper.py`, `polaris/llm/service.py` (feature 09) — entender o padrão; estender com classes novas
- `polaris/db/engine.py` — `get_session()` lazy (callback abre sessão própria)
- LangChain reference: `langchain_core.callbacks.BaseCallbackHandler`, `langchain_core.outputs.LLMResult` (verificar caminhos exatos da versão instalada via `python -c "from langchain_core.callbacks import BaseCallbackHandler; print(BaseCallbackHandler.__module__)"`)
- `.specs/state.md` — confirma deps `03`, `10`, `11`

Não ler:

- Specs 13/14 — feature 13 consome este `llm_usage` para cache mensal; 14 é structured output retry, ortogonal.

---

## Plano de Execução

TDD aplica. Escopo é maior que features anteriores: 5 arquivos novos + 4 modificações. **3 grupos sequenciais**:

- **Grupo 1 — testes** (sequencial, **pausa para aprovação**): 4 arquivos de teste cobrindo domain + repo + callback + factory.
- **Grupo 2 — implementação base** (após aprovação): domain + mapper + repository.
- **Grupo 3 — implementação callback + factory** (após Grupo 2 verde): callback handler + modificação do `get_llm`.

Sem paralelismo útil — Grupos 2 e 3 dependem do 1; dentro de cada, ordem importa (mapper depende de domain, callback depende de repo).

---

### Grupo 1 — Testes (um agente)

**Tarefa:** escrever os 4 arquivos de teste — sem implementar.

1. `tests/unit/llm/test_llm_usage_domain.py`:
   - `test_valid_construction`, `test_function_role_not_empty`, `test_model_not_empty`, `test_negative_input_tokens_raises`, `test_negative_output_tokens_raises`, `test_negative_latency_raises`, `test_negative_cost_raises`.
   - `test_id_default_is_uuid` — sem `id`; `record.id` é UUID-parsable via `uuid.UUID(record.id)`.
   - `test_error_optional_default_none`.

2. `tests/integration/llm/test_llm_usage_repository.py`:
   - Fixture `integration_db_session`.
   - `test_record_persists_all_fields` — construir `LLMUsageRecord` com todos os 10 campos; `LLMUsageRepository(session).record(record)`; `session.commit()`; query `select(LLMUsageModel).where(id=record.id)`; comparar campo a campo (`function_role`, `provider`, `model`, `input_tokens`, `output_tokens`, `latency_ms`, `cost_estimate`, `error`, `timestamp` por proximidade).
   - `test_record_with_error_field_persists` — record com `error="rate limit hit"`; query confirma.
   - `test_record_with_null_error_persists` — `error=None`; query confirma `row.error is None`.
   - `test_record_does_not_commit_caller_session` — spy em `session.commit`; `repo.record(record)`; assertir 0 commits no spy. (Repository **não** comita; o callback comita por conta própria mas isso é teste do callback, não do repo.)
   - `test_record_returns_none` — `assert repo.record(record) is None`.
   - `test_repository_returns_entity_via_separate_query` — feature não tem `.load()` mas garante que se chamarmos `select(LLMUsageModel)...`, conseguimos converter via `LLMUsageMapper.to_entity(row) → LLMUsageRecord`.

3. `tests/integration/llm/test_usage_callback.py`:
   - Fixture `integration_db` (escopo função) que monta `get_session` apontando para SQLite efêmero. Pode ser preciso patchar `polaris.llm.usage_callback.get_session` para redirecionar à fixture.
   - Helper `_make_llm_result(prompt_tokens=100, completion_tokens=50)` que constrói um `LLMResult` mínimo válido com `llm_output={"token_usage": {"prompt_tokens": 100, "completion_tokens": 50}}`. (Verificar formato da versão real do `langchain_core` na hora.)
   - `test_on_llm_end_persists_success_record` — handler.on_llm_start(run_id, metadata={"function_role":"orchestrator","provider":"anthropic","model":"claude-sonnet-4-6"}); time.sleep(0.01); handler.on_llm_end(_make_llm_result(), run_id); query `llm_usage` count == 1; row tem campos esperados; `latency_ms >= 10`.
   - `test_on_llm_error_persists_error_record` — start; on_llm_error(RuntimeError("rate limit"), run_id); count == 1; `row.error == "rate limit"`; tokens 0; cost 0.
   - `test_callback_uses_cost_estimate_module` — patchar `polaris.llm.usage_callback.cost_estimate` com `MagicMock(return_value=Decimal("0.999"))`; full cycle; row tem `cost_estimate == Decimal("0.999")`; mock chamado 1× com `(LLMProvider.anthropic, "claude-sonnet-4-6", 100, 50)`.
   - `test_callback_missing_function_role_uses_unknown` — start sem `metadata`; on_llm_end; row tem `function_role == "unknown"`; sink log captura `WARNING` com `"missing function_role"` ou similar.
   - `test_callback_missing_token_usage_uses_zero` — on_llm_end com `LLMResult(generations=..., llm_output=None)`; row criada com `input_tokens=0, output_tokens=0`.
   - `test_callback_persist_failure_does_not_raise` — patchar `LLMUsageRepository.record` para `side_effect=Exception("db down")`; full cycle; **não** propaga; sink log captura `ERROR` com `"failed to persist llm_usage"`.
   - `test_callback_commits_own_transaction` — instalar event listener em `Session.commit` (count); full cycle; assertir count >= 1.
   - `test_callback_concurrent_run_ids_isolated` — start("a"); time.sleep(0.005); start("b"); end("a") com tokens 100/50; end("b") com tokens 200/100; query: 2 linhas, latências distintas, ambas corretas.

4. `tests/integration/llm/test_factory_callback_attached.py`:
   - Pré-popular config (`LLMConfigService.save(...)` + flush).
   - `test_get_llm_attaches_usage_callback` — `chat = get_llm("orchestrator", session=session)`; introspectar `chat.callbacks` (atributo da `Runnable.with_config`) ou similar; assertir 1 callback do tipo `UsageCallbackHandler`.
   - `test_get_llm_attaches_one_callback_per_call` — 2 chamadas; assertir 2 instâncias distintas (`id(callback_a) != id(callback_b)`).
   - `test_get_llm_metadata_includes_provider_and_model` — chat.metadata; assertir `metadata["function_role"] == "orchestrator"`, `metadata["provider"] == LLMProvider.anthropic.value` (string), `metadata["model"] == "claude-sonnet-4-6"`.

5. Convenções dos testes:
   - Sem hit real em provider — testes constroem `LLMResult` manualmente.
   - `respx` strict — qualquer outbound HTTP para api do provider falha o teste.
   - `time.sleep(0.005-0.01)` em vez de mocks de time para latência — mais simples, testes ainda determinísticos.
   - Patchar `polaris.llm.usage_callback.get_session` quando o callback abre sessão própria, redirecionando para fixture do teste.
   - Reset de cache `cost_estimate` warned-set entre testes (autouse fixture) se necessário.

6. **Parar após criar testes.** Aguardar aprovação.

---

### Grupo 2 — Implementação base (um agente, após aprovação)

**Tarefa:** implementar domain + mapper + repository até testes 1 e 2 passarem; testes 3 e 4 ainda devem falhar (sem callback nem factory mod).

1. `polaris/llm/domain/llm_usage.py`:
   ```python
   from dataclasses import dataclass, field
   from datetime import datetime
   from decimal import Decimal
   from uuid import uuid4

   from polaris.db.enums import LLMProvider


   @dataclass
   class LLMUsageRecord:
       timestamp: datetime
       function_role: str
       provider: LLMProvider
       model: str
       input_tokens: int
       output_tokens: int
       latency_ms: int
       cost_estimate: Decimal
       error: str | None = None
       id: str = field(default_factory=lambda: str(uuid4()))

       def __post_init__(self) -> None:
           if not self.function_role:
               raise ValueError("LLMUsageRecord.function_role must not be empty")
           if not self.model:
               raise ValueError("LLMUsageRecord.model must not be empty")
           for name, value in (
               ("input_tokens", self.input_tokens),
               ("output_tokens", self.output_tokens),
               ("latency_ms", self.latency_ms),
           ):
               if value < 0:
                   raise ValueError(f"LLMUsageRecord.{name} must be non-negative")
           if self.cost_estimate < Decimal("0"):
               raise ValueError("LLMUsageRecord.cost_estimate must be non-negative")
   ```

2. Estender `polaris/llm/mapper.py`:
   ```python
   from polaris.db.mapper import Mapper
   from polaris.db.models.llm_config import LLMConfigModel
   from polaris.db.models.llm_usage import LLMUsageModel
   from polaris.llm.domain.llm_config import LLMConfig
   from polaris.llm.domain.llm_usage import LLMUsageRecord


   class LLMConfigMapper(Mapper[LLMConfigModel, LLMConfig]):
       model = LLMConfigModel
       entity = LLMConfig


   class LLMUsageMapper(Mapper[LLMUsageModel, LLMUsageRecord]):
       model = LLMUsageModel
       entity = LLMUsageRecord
   ```

3. Estender `polaris/llm/repository.py`:
   - Manter `LLMConfigRepository` existente.
   - Adicionar `LLMUsageRepository`:
     ```python
     class LLMUsageRepository:
         def __init__(self, session: Session) -> None:
             self._session = session

         def record(self, record: LLMUsageRecord) -> None:
             row = LLMUsageMapper.to_model(record)
             self._session.add(row)
             self._session.flush()
     ```

4. Validar parcialmente:
   - `pytest tests/unit/llm/test_llm_usage_domain.py tests/integration/llm/test_llm_usage_repository.py -v` — passam.
   - Outros testes do bloco LLM continuam passando.
   - `ruff check polaris tests` — limpo.

---

### Grupo 3 — Implementação callback + factory (mesmo agente do Grupo 2 ou outro, após Grupo 2 verde)

**Tarefa:** implementar `UsageCallbackHandler`, modificar `get_llm` para anexá-lo, atualizar `__init__.py`.

1. `polaris/llm/usage_callback.py`:
   ```python
   from datetime import datetime, timezone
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

       def on_llm_start(
           self,
           serialized: dict[str, Any],
           prompts: list[str],
           *,
           run_id: UUID,
           metadata: dict[str, Any] | None = None,
           **kwargs: Any,
       ) -> None:
           self._starts[run_id] = datetime.now(timezone.utc)

       def on_llm_end(
           self,
           response: LLMResult,
           *,
           run_id: UUID,
           metadata: dict[str, Any] | None = None,
           **kwargs: Any,
       ) -> None:
           start = self._starts.pop(run_id, datetime.now(timezone.utc))
           latency_ms = int((datetime.now(timezone.utc) - start).total_seconds() * 1000)
           role, provider, model = self._extract_meta(metadata)
           input_tokens, output_tokens = self._extract_tokens(response)
           cost = cost_estimate(provider, model, input_tokens, output_tokens)
           record = LLMUsageRecord(
               timestamp=datetime.now(timezone.utc),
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
           start = self._starts.pop(run_id, datetime.now(timezone.utc))
           latency_ms = int((datetime.now(timezone.utc) - start).total_seconds() * 1000)
           role, provider, model = self._extract_meta(metadata)
           record = LLMUsageRecord(
               timestamp=datetime.now(timezone.utc),
               function_role=role,
               provider=provider,
               model=model,
               input_tokens=0,
               output_tokens=0,
               latency_ms=latency_ms,
               cost_estimate=Decimal("0"),
               error=str(error)[:500],
           )
           self._persist(record)

       def _extract_meta(
           self, metadata: dict[str, Any] | None
       ) -> tuple[str, LLMProvider, str]:
           md = metadata or {}
           role = md.get("function_role")
           if not role:
               logger.warning("usage callback: missing function_role in metadata")
               role = "unknown"
           provider_raw = md.get("provider")
           provider = (
               provider_raw if isinstance(provider_raw, LLMProvider)
               else LLMProvider(provider_raw) if provider_raw
               else LLMProvider.openai
           )
           model = md.get("model") or "unknown"
           return role, provider, model

       def _extract_tokens(self, response: LLMResult) -> tuple[int, int]:
           output = response.llm_output or {}
           usage = output.get("token_usage") or output.get("usage") or {}
           input_tokens = int(
               usage.get("prompt_tokens")
               or usage.get("input_tokens")
               or 0
           )
           output_tokens = int(
               usage.get("completion_tokens")
               or usage.get("output_tokens")
               or 0
           )
           return input_tokens, output_tokens

       def _persist(self, record: LLMUsageRecord) -> None:
           try:
               with get_session() as session:
                   LLMUsageRepository(session).record(record)
                   session.commit()
           except Exception as exc:  # noqa: BLE001 — observability falha gracefully
               logger.error("failed to persist llm_usage: {}", exc)
   ```
   - Comentário inline em `except Exception` justifica a quebra da regra "sem comentários óbvios": é decisão arquitetural não óbvia.

2. Modificar `polaris/llm/factory.py::get_llm` (mantendo testes da feature 10 passando):
   ```python
   def get_llm(role: str, *, session: Session | None = None) -> Any:
       if not role:
           raise ValueError("role must not be empty")
       if session is None:
           ctx = get_session()
       else:
           ctx = nullcontext(session)
       with ctx as effective_session:
           config = LLMConfigService(effective_session).load_or_default()
       try:
           build = _PROVIDER_FACTORIES[config.provider]
       except KeyError as err:
           raise ValueError(f"provider {config.provider} not supported by get_llm") from err
       chat = build(config.model, config.api_key, role)
       from polaris.llm.usage_callback import UsageCallbackHandler  # lazy: evita ciclo

       handler = UsageCallbackHandler()
       return chat.with_config(
           callbacks=[handler],
           tags=[role],
           metadata={
               "function_role": role,
               "provider": config.provider.value,
               "model": config.model,
           },
       )
   ```
   - Lazy import do `UsageCallbackHandler` evita ciclo (`factory ↔ usage_callback`).
   - `metadata["provider"]` é a string do enum (`"anthropic"`) para serialização consistente.

3. Atualizar `polaris/llm/__init__.py`:
   ```python
   from polaris.llm.defaults import default_model_for
   from polaris.llm.domain.llm_config import LLMConfig
   from polaris.llm.domain.llm_usage import LLMUsageRecord
   from polaris.llm.factory import get_llm
   from polaris.llm.mapper import LLMConfigMapper, LLMUsageMapper
   from polaris.llm.pricing import PRICING_TABLE, ModelPrice, cost_estimate, is_known
   from polaris.llm.repository import LLMConfigRepository, LLMUsageRepository
   from polaris.llm.service import LLMConfigService
   from polaris.llm.usage_callback import UsageCallbackHandler

   __all__ = [
       "LLMConfig",
       "LLMConfigMapper",
       "LLMConfigRepository",
       "LLMConfigService",
       "LLMUsageMapper",
       "LLMUsageRecord",
       "LLMUsageRepository",
       "ModelPrice",
       "PRICING_TABLE",
       "UsageCallbackHandler",
       "cost_estimate",
       "default_model_for",
       "get_llm",
       "is_known",
   ]
   ```

4. Validar:
   - `pytest tests/integration/llm tests/unit/llm -v` — todos passam.
   - `pytest` — suíte completa continua passando.
   - `ruff check polaris tests` — limpo.

**Convenções obrigatórias:**

- Código em inglês.
- **Domain puro**: `polaris/llm/domain/llm_usage.py` importa só de `polaris.db.enums` e stdlib.
- **Repository não comita**.
- **Callback comita** — exceção registrada em comentário inline (decisão arquitetural).
- **Falha de persist no callback não propaga** — observabilidade é best-effort. Caller já completou o `invoke()`.
- Lazy import de `UsageCallbackHandler` em `factory.py` para evitar ciclo.
- `respx` strict — testes nunca tocam api real.
- Provider/model/role no `metadata` da `with_config` — schema acordado entre features 10 (escreve) e 12 (lê).

---

## Condição de Conclusão

- Todos os critérios de aceitação do `spec.md` satisfeitos.
- `pytest tests/unit/llm tests/integration/llm` passa.
- `ruff check polaris tests` passa.
- Atualizar `.specs/state.md`: setar `12_llm_usage_table` para `concluida`.
- Registrar em `.specs/notes.md`:
  - Schema do `metadata` cabeado entre `factory.get_llm` e `usage_callback.UsageCallbackHandler` — chaves `function_role` (str), `provider` (str enum value), `model` (str). Mudar essas chaves quebra ambas; manter alinhado.
  - Callback comita transação curta própria — exceção justificada à regra "service não comita". Razão: invocação do LLM já saiu do escopo de qualquer transação do caller.
  - `_extract_tokens` tenta múltiplas estruturas de `LLMResult.llm_output` porque providers divergem; documentar em `.specs/notes.md` qualquer diferença observada na implementação real (OpenAI vs. Anthropic vs. Gemini).
