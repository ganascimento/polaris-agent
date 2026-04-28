# Tasks — Feature 14: structured_output_retry

## Antes de Começar

Leia antes de escrever qualquer linha:

- `.specs/features/14_structured_output_retry/spec.md`
- `CLAUDE.md`:
  - "Convenções de código / LLM" — wrapper canônico aplica retry
  - "Pydantic v2 obrigatório"
  - "DDD incremental" — esta feature é só helper functional + 1 exceção, sem domain DDD
- `.specs/prd.md` [§7.4 Integrações externas](../../prd.md#74-integrações-externas) — `with_structured_output` por provider, retry policy 2 re-prompts
- `.specs/prd.md` [§6.4.1 Mensagem estruturada](../../prd.md#641-mensagem-estruturada-json-com-schema) — schema do debate (caso uso futuro)
- `polaris/llm/factory.py` (features 10/12/13) — `get_llm` retorna chat model com callbacks; helper consome esse retorno
- `polaris/llm/budget.py` (feature 13) — `BudgetExceededError` que precisa propagar sem ser capturado
- `polaris/llm/usage_callback.py` (feature 12) — registra cada attempt em `llm_usage`
- LangChain reference:
  - `langchain_core.runnables.Runnable` (tipo do retorno de `chat.with_structured_output`)
  - `langchain_core.messages.{BaseMessage, HumanMessage, SystemMessage}`
  - `langchain_core.exceptions.OutputParserException` (catch além de `ValidationError`)
- Pydantic reference: `pydantic.BaseModel`, `pydantic.ValidationError`
- `.specs/state.md` — confirma dep `13` (que já traz `get_llm`, usage callback e budget gate)

Não ler:

- Specs do bloco 1.7 (debate) — vão consumir esta feature, mas trabalho é deles.
- Specs do bloco 1.2 (parsers) — idem.

---

## Plano de Execução

TDD aplica. Helper funcional, mocks para `runnable.invoke` cobrem todos os ramos. Sem DB direto (apenas teste de integração com callback de usage). Dois grupos sequenciais.

- **Grupo 1 — testes** (sequencial, **pausa para aprovação**): `tests/integration/llm/test_structured_output.py`. Pausa.
- **Grupo 2 — implementação** (após aprovação): `polaris/llm/structured.py` + re-export.

---

### Grupo 1 — Testes (um agente)

**Tarefa:** escrever `tests/integration/llm/test_structured_output.py` cobrindo todos os critérios — sem implementar.

1. Imports e fixtures:
   ```python
   from datetime import date, datetime, timezone
   from decimal import Decimal
   from unittest.mock import AsyncMock, MagicMock, patch

   import httpx
   import pytest
   from langchain_core.exceptions import OutputParserException
   from langchain_core.messages import HumanMessage, SystemMessage
   from pydantic import BaseModel, Field, ValidationError

   from polaris.llm import (
       BudgetExceededError,
       LLMUsageRepository,
       StructuredOutputError,
       astructured_output,
       structured_output,
   )
   from polaris.db.enums import LLMProvider
   ```

   Schema de teste:
   ```python
   class _AgentReply(BaseModel):
       stance: str = Field(..., pattern="^(favorable|against|conditional|need_info)$")
       confidence: str = Field(..., pattern="^(low|medium|high)$")
   ```

   Helper para construir `chat` mockado que age como `Runnable`:
   ```python
   def _make_chat_with_runnable(invoke_side_effect):
       runnable = MagicMock()
       runnable.invoke = MagicMock(side_effect=invoke_side_effect)
       runnable.ainvoke = AsyncMock(side_effect=invoke_side_effect)
       chat = MagicMock()
       chat.with_structured_output = MagicMock(return_value=runnable)
       return chat, runnable
   ```

2. Casos a cobrir:

   - `test_structured_output_success_first_try`:
     ```python
     valid = _AgentReply(stance="favorable", confidence="high")
     chat, runnable = _make_chat_with_runnable([valid])
     messages = [SystemMessage("..."), HumanMessage("...")]
     result = structured_output(chat, _AgentReply, messages)
     assert result == valid
     assert runnable.invoke.call_count == 1
     ```

   - `test_structured_output_success_on_retry`:
     ```python
     ve = ValidationError.from_exception_data("foo", [])  # ou helper
     valid = _AgentReply(stance="conditional", confidence="medium")
     chat, runnable = _make_chat_with_runnable([ve, valid])
     result = structured_output(chat, _AgentReply, messages)
     assert result == valid
     assert runnable.invoke.call_count == 2
     ```
     (Usar `pydantic._internal._core_construction` ou apenas levantar `ValidationError` via `_AgentReply(stance="bad")`.)

   - `test_structured_output_success_after_two_retries` — 2 ValidationError + 1 sucesso; `invoke.call_count == 3`; sink log captura 2 WARNINGs.

   - `test_structured_output_all_retries_fail_raises_structured_output_error` — 3 VE; `with pytest.raises(StructuredOutputError) as exc:`; assertir `exc.value.attempts == 3`, `isinstance(exc.value.last_error, ValidationError)`, `exc.value.schema is _AgentReply`; sink ERROR.

   - `test_structured_output_handles_output_parser_exception` — `OutputParserException("invalid json")` no 1º, sucesso no 2º.

   - `test_structured_output_propagates_other_exceptions` — `httpx.NetworkError("dns")`; `with pytest.raises(httpx.NetworkError):`; `runnable.invoke.call_count == 1` (sem retry).

   - `test_structured_output_propagates_budget_exceeded` — `side_effect=[BudgetExceededError(current_spend=Decimal("6"), budget=Decimal("5"), month=date(2026,4,1), reset_date=date(2026,5,1))]`; `with pytest.raises(BudgetExceededError):`; `invoke.call_count == 1`.

   - `test_structured_output_max_retries_zero` — `side_effect=[ValidationError]`; `structured_output(..., max_retries=0)`; raises `StructuredOutputError` com `attempts=1`; `invoke.call_count == 1`.

   - `test_structured_output_max_retries_negative_raises` — `with pytest.raises(ValueError, match="max_retries"):` `structured_output(chat, _AgentReply, messages, max_retries=-1)` (sem chamar invoke; validação na entrada).

   - `test_structured_output_invalid_schema_raises_type_error` — `class NotPydantic: ...`; `with pytest.raises(TypeError, match="BaseModel"):` `structured_output(chat, NotPydantic, messages)`.

   - `test_structured_output_empty_messages_raises` — `with pytest.raises(ValueError, match="empty"):` `structured_output(chat, _AgentReply, [])`.

   - `test_retry_messages_include_validation_error` — coletar args de cada `invoke` chamada (`runnable.invoke.call_args_list`); 1ª chamada com `messages` originais; 2ª chamada com lista contendo o original + `HumanMessage` cuja substring inclui `"Previous response failed validation"` e o str da exception (truncado).

   - `test_retry_messages_truncate_long_error` — construir `ValidationError` cuja `str(exc)` tenha 5000 chars; após retry, verificar que a mensagem extra tem no máximo ~1000 chars de erro + sufixo `"..."`.

   - `test_with_structured_output_called_once_for_all_attempts` — 2 VE + sucesso; assertir `chat.with_structured_output.call_count == 1` (binding feito uma vez fora do loop).

   - `test_async_structured_output_success`:
     ```python
     @pytest.mark.asyncio
     async def test_async_structured_output_success_first_try():
         valid = _AgentReply(stance="favorable", confidence="high")
         chat, runnable = _make_chat_with_runnable([valid])
         result = await astructured_output(chat, _AgentReply, messages)
         assert result == valid
         assert runnable.ainvoke.call_count == 1
     ```
     Idem para success_on_retry e exhausted (3 testes adicionais).

   - `test_each_attempt_records_llm_usage` (integration com DB):
     - Fixture `integration_db_session`. Patchar `polaris.llm.usage_callback.get_session` para apontar para session.
     - **Importante**: este teste vai usar `chat = get_llm("test")` real (com callback), e mockar apenas o método `invoke` do runnable interno via patch. Alternativa: simular o ciclo de callback diretamente disparando `handler.on_llm_start` + `on_llm_error` + (...) para 2 falhas + 1 sucesso. Isso é mais confiável do que tentar dispatch via mock parcial.
     - Verificação: `select(func.count()).select_from(LLMUsageModel)` retorna `3` (3 attempts = 3 rows); 2 com `error` populado + 1 sem.

3. Convenções dos testes:
   - Ajudante para construir `ValidationError` real: chamar `_AgentReply(stance="bad", confidence="bad")` dentro de `try/except ValidationError as e:` e capturar.
   - Para teste de truncação, gerar string longa via `_AgentReply(**{f"k{i}": "x" for i in range(500)})` ou similar — qualquer ValidationError com payload grande.
   - Sink loguru autouse para capturar warnings/errors.
   - **Sem hit real** em providers — `chat` é sempre mock; LangChain HTTP layer não toca rede.

4. **Parar após criar testes.** Aguardar aprovação.

---

### Grupo 2 — Implementação (um agente, após aprovação)

**Tarefa:** implementar `polaris/llm/structured.py` e re-export.

1. `polaris/llm/structured.py`:
   ```python
   from collections.abc import Sequence
   from typing import TYPE_CHECKING

   from langchain_core.exceptions import OutputParserException
   from langchain_core.messages import BaseMessage, HumanMessage
   from langchain_core.runnables import Runnable
   from loguru import logger
   from pydantic import BaseModel, ValidationError

   if TYPE_CHECKING:
       pass

   _MAX_ERROR_LEN = 1000


   class StructuredOutputError(Exception):
       def __init__(
           self,
           message: str,
           *,
           attempts: int,
           last_error: Exception | None,
           schema: type[BaseModel],
       ) -> None:
           super().__init__(message)
           self.attempts = attempts
           self.last_error = last_error
           self.schema = schema


   def _validate_inputs(
       schema: type[BaseModel], messages: Sequence[BaseMessage], max_retries: int
   ) -> None:
       if not isinstance(schema, type) or not issubclass(schema, BaseModel):
           raise TypeError("schema must be a pydantic BaseModel subclass")
       if not messages:
           raise ValueError("messages must not be empty")
       if max_retries < 0:
           raise ValueError("max_retries must be non-negative")


   def _truncate(s: str, limit: int = _MAX_ERROR_LEN) -> str:
       if len(s) <= limit:
           return s
       return s[:limit] + "..."


   def _build_retry_messages(
       original: Sequence[BaseMessage], attempt_number: int, total_attempts: int, exc: Exception
   ) -> list[BaseMessage]:
       error_text = _truncate(str(exc))
       retry_text = (
           f"Previous response failed validation:\n{error_text}\n\n"
           f"Please respond again, strictly following the required schema.\n"
           f"This is retry attempt {attempt_number}/{total_attempts}."
       )
       return [*original, HumanMessage(content=retry_text)]


   _RETRY_EXCS = (ValidationError, OutputParserException)


   def structured_output(
       chat: Runnable,
       schema: type[BaseModel],
       messages: Sequence[BaseMessage],
       *,
       max_retries: int = 2,
   ) -> BaseModel:
       _validate_inputs(schema, messages, max_retries)
       runnable = chat.with_structured_output(schema)
       total = max_retries + 1
       last_error: Exception | None = None
       current = list(messages)
       for attempt in range(total):
           try:
               return runnable.invoke(current)
           except _RETRY_EXCS as exc:
               last_error = exc
               logger.warning(
                   "structured output validation failed (attempt {}/{}): {}",
                   attempt + 1,
                   total,
                   exc,
               )
               if attempt + 1 < total:
                   current = _build_retry_messages(messages, attempt + 2, total, exc)
       logger.error(
           "structured output exhausted retries for schema {}: {}",
           schema.__name__,
           last_error,
       )
       raise StructuredOutputError(
           f"structured output failed after {total} attempts",
           attempts=total,
           last_error=last_error,
           schema=schema,
       ) from last_error


   async def astructured_output(
       chat: Runnable,
       schema: type[BaseModel],
       messages: Sequence[BaseMessage],
       *,
       max_retries: int = 2,
   ) -> BaseModel:
       _validate_inputs(schema, messages, max_retries)
       runnable = chat.with_structured_output(schema)
       total = max_retries + 1
       last_error: Exception | None = None
       current = list(messages)
       for attempt in range(total):
           try:
               return await runnable.ainvoke(current)
           except _RETRY_EXCS as exc:
               last_error = exc
               logger.warning(
                   "structured output validation failed (attempt {}/{}): {}",
                   attempt + 1,
                   total,
                   exc,
               )
               if attempt + 1 < total:
                   current = _build_retry_messages(messages, attempt + 2, total, exc)
       logger.error(
           "structured output exhausted retries for schema {}: {}",
           schema.__name__,
           last_error,
       )
       raise StructuredOutputError(
           f"structured output failed after {total} attempts",
           attempts=total,
           last_error=last_error,
           schema=schema,
       ) from last_error
   ```

2. Atualizar `polaris/llm/__init__.py`:
   ```python
   from polaris.llm.structured import (
       StructuredOutputError,
       astructured_output,
       structured_output,
   )

   __all__ = [
       # ... (já existentes da feature 13)
       "StructuredOutputError",
       "astructured_output",
       "structured_output",
   ]
   ```

3. Validar:
   - `pytest tests/integration/llm/test_structured_output.py -v` — todos passam.
   - `pytest` — suíte completa continua passando.
   - `ruff check polaris tests` — limpo.
   - Smoke manual:
     ```bash
     python -c "from polaris.llm import structured_output; print(structured_output.__name__)"
     ```

**Convenções obrigatórias:**

- Código em inglês.
- **`with_structured_output(schema)` chamado uma vez** fora do loop — economiza re-binding e evita estado fantasma.
- **Catch específico** (`ValidationError`, `OutputParserException`) — não capturar `Exception` genérico; outros erros (rede, budget) propagam.
- **`raise ... from last_error`** preserva chain.
- **Mensagem de retry truncada** para evitar payload gigante.
- Lazy import não necessário aqui (módulo é puro Python; caller já importou via `polaris.llm`).
- Não duplicar lógica entre sync e async (mas duplicação inline é OK — extrair função comum gera coupling com runnable async vs sync confuso).

---

## Condição de Conclusão

- Todos os critérios de aceitação do `spec.md` satisfeitos.
- `pytest tests/integration/llm/test_structured_output.py` passa.
- `pytest` (suíte completa) passa.
- `ruff check polaris tests` passa.
- Atualizar `.specs/state.md`: setar `14_structured_output_retry` para `concluida`.
- Registrar em `.specs/notes.md`:
  - **Catch específico** documentado: `ValidationError | OutputParserException`. Outras exceções (NetworkError, BudgetExceededError) propagam sem retry deliberadamente.
  - Schema de retry message é fixo em inglês — features que usem em chat (ex.: agente Conservador respondendo) **não** veem essa string (ela é interna do helper, não vai ao usuário).
  - Cada attempt é uma chamada LLM independente — comprovado pela contagem `3 rows in llm_usage` no test integration. Custo composto multiplica por número de attempts; `polaris stats` reflete.
