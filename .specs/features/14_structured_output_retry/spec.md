# Feature 14 — structured_output_retry

## Objetivo

Entregar o helper `structured_output(chat, schema, messages, *, max_retries=2) -> BaseModel` — único caminho oficial para extrair **respostas estruturadas (Pydantic v2)** de qualquer chat model retornado por `get_llm` (feature [`10_llm_wrapper_multi_provider`](../10_llm_wrapper_multi_provider/spec.md)). O helper aplica a estratégia de [§7.4 Integrações externas](../../prd.md#74-integrações-externas):

> Validação contra schema → se falhar, re-prompt incluindo o erro de validação, até 2 retries. Se todos falharem, registra `error` em `llm_usage` e propaga falha amigável.

Cada tentativa é uma chamada LLM independente — gravada como linha própria em `llm_usage` (via callback de feature [`12_llm_usage_table`](../12_llm_usage_table/spec.md)) e contada no orçamento (via gate de feature [`13_llm_budget_gate`](../13_llm_budget_gate/spec.md)). **Esta feature 14 não duplica registro nem gate** — apenas compõe `chat.with_structured_output(schema)` com lógica de re-prompt e levanta `StructuredOutputError` se todas as tentativas falharem.

Casos de uso (definidos em features futuras, mas já mapeados):

- **Debate** ([§6.4.1](../../prd.md#641-mensagem-estruturada-json-com-schema)) — agentes produzem mensagens validadas contra schema rígido (`agent`, `round`, `stance`, `confidence`, `data_used`, `responds_to`, `conditions`, `missing_info`).
- **Parsers** ([§5.1.1, §5.1.4, §5.1.5](../../prd.md#51-ingestão-de-dados)) — extração estruturada de planilhas/faturas/extratos.
- **Classificador** ([§5.2](../../prd.md#52-classificação-automática)) — categoria + subcategoria + confidence.
- **File classifier** ([§5.1.6](../../prd.md#516-classificação-e-roteamento-do-arquivo-recebido)) — `planilha | fatura | extrato | desconhecido`.

Destrava: features 18, 19, 20, 21, 29, 32, 53, 54, 55, 56, 57, 58, 59, 60.

---

## Referência nos Specs

- CLAUDE.md: "Convenções de código / LLM" — wrapper canônico aplica retry de structured output (até 2 re-prompts); "Pydantic v2 obrigatório" — schemas são `BaseModel` (não dataclass)
- prd.md: [§7.4 Integrações externas](../../prd.md#74-integrações-externas) — fonte primária; [§6.4.1 Mensagem estruturada (JSON com schema)](../../prd.md#641-mensagem-estruturada-json-com-schema) — caso uso debate
- schema.md: [`llm_usage`](../../schema.md#llm_usage) — campo `error` populado pelo callback quando `runnable.invoke` levanta antes de cada retry
- tools.md: — (function calling de tools usa Pydantic schemas; tools são features 33-39)
- use_cases.md: §11 (validação de schema em structured output → 2 retries com re-prompt → falha registrada)

---

## Arquivos Envolvidos

**Criar:**

- `polaris/llm/structured.py`:
  - `class StructuredOutputError(Exception)` — atributo `last_error: Exception | None`, `attempts: int`, `schema: type[BaseModel]`
  - `def structured_output(chat: Runnable, schema: type[BaseModel], messages: Sequence[BaseMessage], *, max_retries: int = 2) -> BaseModel` — helper síncrono
  - `async def astructured_output(...) -> BaseModel` — variante async (cobertura futura para handlers async; assinatura paralela)
  - Helper privado `_build_retry_messages(original_messages, attempt_number, exc) -> list[BaseMessage]` que produz a sequência re-prompt
- `tests/integration/llm/test_structured_output.py` — integration tests cobrindo success first try, success on retry, all retries exhausted, exception types tratadas, max_retries=0 (no retry), retry messages contêm erro

**Modificar:**

- `polaris/llm/__init__.py` — re-exportar `structured_output`, `astructured_output`, `StructuredOutputError`

---

## Critérios de Aceitação

**Assinatura e contrato**

- [ ] `structured_output(chat, schema, messages, *, max_retries=2) -> BaseModel` — kwargs-only para `max_retries`
- [ ] `chat`: o `Runnable` retornado por `get_llm("role")` (após feature 13 anexa callbacks). Tipado como `Runnable` (de `langchain_core.runnables`) para aceitar tanto `BaseChatModel` quanto chains compostos
- [ ] `schema`: subclasse de `pydantic.BaseModel`. Se passar dataclass ou outro tipo: `TypeError("schema must be a pydantic BaseModel subclass")`
- [ ] `messages`: `Sequence[BaseMessage]` (de `langchain_core.messages`). Lista vazia: `ValueError("messages must not be empty")`
- [ ] `max_retries`: `int >= 0`. Default `2` (= 3 tentativas total). `< 0`: `ValueError("max_retries must be non-negative")`
- [ ] Retorno: instância de `schema` (validada)

**Lógica de retry**

- [ ] Tentativa 1 (attempt=0):
  - `runnable = chat.with_structured_output(schema)`
  - `result = runnable.invoke(messages)`
  - Sucesso → retorna `result`
- [ ] Em falha: capturar `pydantic.ValidationError` **e** `langchain_core.exceptions.OutputParserException` (catch específico, não genérico `Exception`)
- [ ] Se `attempt < max_retries`: construir `current_messages = _build_retry_messages(messages, attempt + 1, exc)` e tentar de novo
- [ ] Se `attempt == max_retries`: levantar `StructuredOutputError(f"structured output failed after {max_retries + 1} attempts", attempts=max_retries+1, last_error=exc, schema=schema) from exc`
- [ ] Logs por tentativa:
  - Tentativa que falha: `logger.warning("structured output validation failed (attempt {}/{}): {}", attempt + 1, max_retries + 1, exc)`
  - Após todas: `logger.error("structured output exhausted retries for schema {}: {}", schema.__name__, last_error)`

**`_build_retry_messages`**

- [ ] Retorna `original_messages + [retry_prompt_message]` — a mensagem de retry é uma **única `HumanMessage`** com texto em inglês:
  ```
  Previous response failed validation:
  {error_str}

  Please respond again, strictly following the required schema.
  This is retry attempt {attempt}/{max_retries+1}.
  ```
- [ ] **Não inclui** a resposta do LLM anterior — o `with_structured_output` não expõe a raw response de forma confiável entre providers; a re-mensagem dá contexto suficiente
- [ ] `error_str` é `str(exc)` truncado a 1000 chars (proteção contra ValidationError gigante)

**Variante async**

- [ ] `astructured_output(chat, schema, messages, *, max_retries=2) -> BaseModel` — mesma lógica via `await runnable.ainvoke(messages)`
- [ ] Mesmas exceções, mesma propagação de `StructuredOutputError`
- [ ] Não há comportamento diferente além de `await` — não cabeia retries diferentes para async

**Composição com features 12 e 13**

- [ ] Cada `runnable.invoke(...)` (sucesso ou falha) dispara os callbacks já anexados pelo `get_llm`:
  - `BudgetGateCallbackHandler.on_llm_start` → check_or_raise (pode levantar `BudgetExceededError`, que **não** é tratado pelo helper — propaga)
  - `BudgetGateCallbackHandler.on_llm_end` → record(cost)
  - `UsageCallbackHandler.on_llm_end` → grava linha em `llm_usage`
  - `UsageCallbackHandler.on_llm_error` → grava linha com `error` populado
- [ ] Em retry, o ciclo se repete — cada attempt = nova linha em `llm_usage`. Verificável por integration test (count >= 2 quando há 1 retry)
- [ ] **`BudgetExceededError`** propaga sem ser convertido em `StructuredOutputError` — caller deve diferenciar (UX e telemetria distintas)

**Casos especiais**

- [ ] `max_retries=0` → 1 tentativa só; falha levanta `StructuredOutputError` direto. Útil para casos onde retry não faz sentido (ex.: classificador que nem deveria precisar de retry)
- [ ] `max_retries > 2` é permitido tecnicamente, mas raramente útil. Helper não impõe ceiling; configuração fica com o caller (PRD prescreve 2 como default)
- [ ] Schema com campos opcionais: helper não muda comportamento — Pydantic decide se validação passa
- [ ] Exception não-`ValidationError`/`OutputParserException` (ex.: `httpx.NetworkError`, `BudgetExceededError`): **propaga sem retry** (não é falha de schema)

**Tests**

- [ ] `test_structured_output_success_first_try` — mock `chat.with_structured_output(schema).invoke` para retornar `MyModel(...)` válido; chamar helper; resultado correto; `runnable.invoke` chamado 1×
- [ ] `test_structured_output_success_on_retry` — mock `invoke` com `side_effect=[ValidationError(...), MyModel(...)]`; helper retorna o segundo; `invoke` chamado 2×
- [ ] `test_structured_output_success_after_two_retries` — `side_effect=[ValidationError, ValidationError, MyModel]`; helper retorna 3º; chamado 3×; sink log captura 2 WARNINGs
- [ ] `test_structured_output_all_retries_fail_raises_structured_output_error` — `side_effect=[VE, VE, VE]`; `with pytest.raises(StructuredOutputError) as exc:`; `exc.value.attempts == 3`; `isinstance(exc.value.last_error, ValidationError)`; `exc.value.schema is MyModel`; sink log captura `ERROR "exhausted retries"`
- [ ] `test_structured_output_handles_output_parser_exception` — `side_effect=[OutputParserException("bad json"), MyModel(...)]`; sucesso no 2º
- [ ] `test_structured_output_propagates_other_exceptions` — `side_effect=[httpx.NetworkError("dns")]`; `with pytest.raises(httpx.NetworkError):` (não converte; sem retry)
- [ ] `test_structured_output_propagates_budget_exceeded` — `side_effect=[BudgetExceededError(current_spend=Decimal("6"), budget=Decimal("5"), month=date(...), reset_date=date(...))]`; `with pytest.raises(BudgetExceededError):`; sem retry
- [ ] `test_structured_output_max_retries_zero` — `side_effect=[ValidationError]`; helper com `max_retries=0`; `with pytest.raises(StructuredOutputError):`; `exc.value.attempts == 1`; `invoke` chamado 1×
- [ ] `test_structured_output_max_retries_negative_raises_value_error` — `with pytest.raises(ValueError, match="max_retries"):` `structured_output(..., max_retries=-1)`
- [ ] `test_structured_output_invalid_schema_raises_type_error` — passar `dataclass`-baseado em vez de `BaseModel`; `with pytest.raises(TypeError, match="BaseModel"):`
- [ ] `test_structured_output_empty_messages_raises_value_error` — `with pytest.raises(ValueError, match="empty"):` chamar com `messages=[]`
- [ ] `test_retry_messages_include_validation_error` — capturar `current_messages` passado em cada `invoke` (via spy do mock); 2ª chamada deve ter mensagem extra contendo `"Previous response failed validation"` e o str da exception
- [ ] `test_retry_messages_truncate_long_error` — fabricar `ValidationError` cuja `str()` excede 1000 chars; verificar que a mensagem de retry contém apenas os primeiros 1000 chars + `"..."`
- [ ] `test_async_structured_output_mirror_sync` — testar `astructured_output` com `pytest.mark.asyncio` cobrindo: sucesso primeiro, retry, exhausted
- [ ] `test_each_attempt_records_llm_usage` — usar fixture `integration_db_session` e patchar `polaris.llm.usage_callback.get_session` para apontar para session; runnable que falha 2× e sucede no 3º; após helper retornar, `select(LLMUsageModel)` retorna **3 rows** (1 sucesso + 2 erros). Verifica que cada attempt é registrada
- [ ] `pytest tests/integration/llm/test_structured_output.py` passa
- [ ] `ruff check polaris tests` passa

**Convenções**

- [ ] **Sem hit em LLM real** — `chat.with_structured_output(schema).invoke` é mockado; respx strict cobre rede
- [ ] Logs em inglês via `loguru`
- [ ] Pydantic v2 (`BaseModel`, não `BaseModel.model_validate` em forma legacy)
- [ ] `runnable = chat.with_structured_output(schema)` é **chamado uma vez fora do loop** — economiza re-binding em cada attempt; testar via spy de `with_structured_output` chamado 1× para 3 attempts

---

## Fora do Escopo

- **Cap de 150s na operação de chat** — feature [`65_debate_timeouts`](../../state.md). O helper aqui não impõe timeout próprio; usa o do chat model. Para casos onde o caller exige timeout específico, embrulhar com `asyncio.timeout(...)` ou similar.
- **Conversão de `StructuredOutputError` em mensagem de usuário** — responsabilidade dos callers (parser → flagged em `ingestion_log`; debate → "agente timeout" em `r1_messages`). Esta feature 14 só levanta a exceção.
- **Retry com backoff exponencial** — fora; PRD prescreve 2 retries imediatos com re-prompt, não com delay.
- **Streaming de structured output** — fora do MVP. `with_structured_output` retorna o objeto completo; streaming é otimização futura.
- **Validação semântica do conteúdo** (ex.: "decisão deve fazer sentido com snapshot") — fora; validação aqui é **estrutural** (schema). Validação semântica é responsabilidade do caller (ex.: juiz determinístico no debate).
- **Cache de structured output** entre chamadas idênticas — fora do MVP; nada no PRD pede.
- **Helper específico para tools** (`with_structured_output` em function calling) — `tool_loader_dispatcher` (feature 33) usa LangChain function calling diretamente, não passa por este helper. O helper aqui é para extração de schemas Pydantic explícitos, não para tools (que são function metadata).
- **Suporte a `JsonOutputParser` legado** — fora; usar `with_structured_output` que é o caminho moderno do LangChain.
