# Tasks — Feature 10: llm_wrapper_multi_provider

## Antes de Começar

Leia antes de escrever qualquer linha:

- `.specs/features/10_llm_wrapper_multi_provider/spec.md`
- `CLAUDE.md`:
  - "Stack" — LangChain chat models (`ChatOpenAI` / `ChatAnthropic` / `ChatGoogleGenerativeAI`), `langgraph` está no projeto mas não é tocada aqui
  - "Convenções de código / LLM" — wrapper canônico passa por gate + usage + retry. Esta feature **só** entrega o factory; gate/usage/retry são features 12/13/14
  - "DDD incremental" — `polaris/llm/` é infrastructure adapter, não é slice DDD com domain rico
- `.specs/prd.md` [§7.2 Stack técnica](../../prd.md#72-stack-técnica) e [§7.4 Integrações externas](../../prd.md#74-integrações-externas) — modelos default por provider; especificidades de structured output (informativo apenas)
- `.specs/features/09_llm_config_persistence/spec.md` — entender `LLMConfigService.load_or_default()`
- `polaris/llm/service.py`, `polaris/llm/repository.py`, `polaris/llm/domain/llm_config.py` (feature 09 — devem estar concluídas) — fonte de provider/model/api_key
- `polaris/db/engine.py` (feature 03) — `get_session()` lazy; usado quando o caller não passa `session`
- `polaris/db/enums.py` — `LLMProvider`
- `tests/integration/conftest.py` — fixtures de DB efêmero
- `.specs/state.md` — confirma deps `09`

Não ler:

- Specs de feature 12, 13, 14 — vão consumir o factory aqui mas seu trabalho é separado.
- Specs de feature 11 — pricing é tabela isolada; o factory aqui não calcula custo.

---

## Plano de Execução

TDD aplica — factory tem comportamento determinístico, mapeamento explícito por provider, e edge cases claros (role vazio, provider não-suportado, lazy import). **Sem hit real** em provider; testes constroem o chat model e inspecionam atributos.

- **Grupo 1 — testes** (sequencial, **pausa para aprovação**): `tests/integration/llm/test_factory.py`. Pausa.
- **Grupo 2 — implementação** (após aprovação): `polaris/llm/factory.py` + re-export em `polaris/llm/__init__.py`.

Sem paralelismo — escopo coeso (1 arquivo de implementação).

---

### Grupo 1 — Testes (um agente)

**Tarefa:** escrever `tests/integration/llm/test_factory.py` com cada caso do spec — sem implementar `polaris/llm/factory.py`.

1. Imports e fixtures:
   ```python
   import importlib
   import sys
   from unittest.mock import MagicMock, patch

   import pytest
   from langchain_anthropic import ChatAnthropic
   from langchain_google_genai import ChatGoogleGenerativeAI
   from langchain_openai import ChatOpenAI

   from polaris.config import get_settings
   from polaris.db.enums import LLMProvider
   from polaris.llm import LLMConfigService, get_llm
   from polaris.llm.domain.llm_config import LLMConfig
   ```

   Usar fixture `integration_db_session` da `tests/integration/conftest.py` (escopo função). Adicionar fixture autouse local pra limpar `get_settings.cache_clear()`.

2. Helpers:
   ```python
   def _persist_config(session, provider: LLMProvider, model: str, api_key: str) -> None:
       LLMConfigService(session).save(provider, model, api_key)
       session.flush()
   ```

3. Casos a cobrir:

   - `test_get_llm_openai_returns_chat_openai` — `_persist_config(session, LLMProvider.OPENAI, "gpt-4o-mini", "sk-fake-openai")`; `chat = get_llm("orchestrator", session=session)`; assertir `isinstance(chat, ChatOpenAI)`. Inspecionar `chat.model_name` (ou `chat.model`, dependendo da versão de `langchain-openai`) == `"gpt-4o-mini"`. Inspecionar key — `chat.openai_api_key.get_secret_value()` ou similar — == `"sk-fake-openai"`. Inspecionar `chat.metadata` ou `chat.tags` para confirmar `function_role`.

   - `test_get_llm_anthropic_returns_chat_anthropic` — análogo com `LLMProvider.ANTHROPIC`, `"claude-sonnet-4-6"`, `"sk-ant-fake"`. Verificar `chat.model` == `"claude-sonnet-4-6"`.

   - `test_get_llm_gemini_returns_chat_google_generative_ai` — análogo com `LLMProvider.GEMINI`, `"gemini-2.5-flash"`, `"AIzaSyFAKE"`. Verificar que o construtor recebeu `google_api_key` (parâmetro distinto de `api_key`). Pode ser checado por inspecionar atributo de instância (ex.: `chat.google_api_key`) ou patchar `ChatGoogleGenerativeAI.__init__` para registrar kwargs.

   - `test_get_llm_uses_config_service_load_or_default` — patchar `polaris.llm.factory.LLMConfigService` (ou `LLMConfigService.load_or_default`) com mock retornando `LLMConfig(id=1, provider=ANTHROPIC, model="claude-sonnet-4-6", api_key="k", updated_at=...)`. Chamar `get_llm("test", session=session)`. Assertir mock chamado 1× e que a config retornada foi propagada (chat.model == "claude-sonnet-4-6").

   - `test_get_llm_reflects_config_change` — `_persist_config(session, OPENAI, ...)`; chat1 = get_llm("a"); `_persist_config(session, ANTHROPIC, ...)`; chat2 = get_llm("a"); assertir `isinstance(chat1, ChatOpenAI)` e `isinstance(chat2, ChatAnthropic)`.

   - `test_get_llm_role_empty_raises` — `with pytest.raises(ValueError, match="role"):` `get_llm("", session=session)`.

   - `test_get_llm_role_required_no_default` — `with pytest.raises(TypeError):` `get_llm(session=session)` (signature obriga).

   - `test_get_llm_role_propagated_to_metadata` — chat = get_llm("agent_conservative", session=session); assertir que `"agent_conservative"` aparece em `chat.tags` **ou** em `chat.metadata["function_role"]`. Especificar qual via leitura do retorno; o assert do teste valida pelo menos um.

   - `test_get_llm_does_not_call_provider` — `respx_mock` (fixture) em strict mode; `_persist_config(...)`; chamar `get_llm("orchestrator", session=session)`; nenhum request fora — `respx_mock.calls.call_count == 0`.

   - `test_get_llm_lazy_imports_per_provider`:
     ```python
     subprocess.run(
         ["python", "-c", "import polaris.llm; assert 'langchain_openai' not in sys.modules"],
         check=True,
     )
     ```
     Para garantir, melhor: rodar o teste em `subprocess.check_output` para garantir interpretador limpo. Verificar 3 vezes (uma por provider): após chamar `get_llm` com provider X, sysmodules tem só `langchain_X` carregado. Implementação alternativa: invalidar `sys.modules` e medir antes/depois — pode dar falso negativo se outro teste já importou. Usar `subprocess.run` com script in-line é mais robusto.

   - `test_get_llm_unsupported_provider_raises` — pode-se patchar o mapping interno `_PROVIDER_FACTORIES` em `factory.py` adicionando `Mock(value="future")` ou — melhor — patchar `LLMConfigService.load_or_default` para retornar uma entidade com `provider` que não está no mapeamento. Estratégia: usar `patch.dict(polaris.llm.factory._PROVIDER_FACTORIES, ...)` removendo um provider e configurando para usá-lo. `with pytest.raises(ValueError, match="not supported"):` `get_llm("test", session=session)`.

   - `test_get_llm_without_session_uses_get_session` — patchar `polaris.llm.factory.get_session` para retornar context manager mock que retorna `MagicMock(spec=Session)`; configurar mock para fornecer config válida via `LLMConfigService.load_or_default`; chamar `get_llm("test")` sem `session`; assertir `get_session` foi invocado 1×.

4. Convenções:
   - Testes **não** chamam `.invoke()` em nenhum chat model — instanciam só.
   - **Não** mockar `respx` para Telegram aqui (escopo `polaris.llm` apenas).
   - Sink loguru em memória só se quiser confirmar logs informativos (opcional — esta feature não tem log obrigatório além de erro).
   - Para `test_get_llm_does_not_call_provider`, usar a fixture `respx_mock` se já existir no projeto (feature 70) ou registrar `with respx.mock(assert_all_called=False) as rmock:` localmente.

5. **Parar após criar testes.** Aguardar aprovação.

---

### Grupo 2 — Implementação (um agente, após aprovação)

**Tarefa:** implementar `polaris/llm/factory.py` e re-export até todos os testes passarem.

1. `polaris/llm/factory.py`:
   ```python
   from contextlib import nullcontext
   from typing import Any, Callable

   from sqlalchemy.orm import Session

   from polaris.db.enums import LLMProvider
   from polaris.db.engine import get_session
   from polaris.llm.service import LLMConfigService


   def _build_openai(model: str, api_key: str, role: str) -> Any:
       from langchain_openai import ChatOpenAI
       return ChatOpenAI(
           model=model,
           api_key=api_key,
           tags=[role],
           metadata={"function_role": role},
       )


   def _build_anthropic(model: str, api_key: str, role: str) -> Any:
       from langchain_anthropic import ChatAnthropic
       return ChatAnthropic(
           model=model,
           api_key=api_key,
           tags=[role],
           metadata={"function_role": role},
       )


   def _build_gemini(model: str, api_key: str, role: str) -> Any:
       from langchain_google_genai import ChatGoogleGenerativeAI
       return ChatGoogleGenerativeAI(
           model=model,
           google_api_key=api_key,
           tags=[role],
           metadata={"function_role": role},
       )


   _PROVIDER_FACTORIES: dict[LLMProvider, Callable[[str, str, str], Any]] = {
       LLMProvider.openai: _build_openai,
       LLMProvider.anthropic: _build_anthropic,
       LLMProvider.gemini: _build_gemini,
   }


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
       return build(config.model, config.api_key, role)
   ```
   Notas:
   - `nullcontext(session)` evita fechar sessão fornecida pelo caller.
   - Imports lazy (`from langchain_openai import ChatOpenAI`) garantem que `import polaris.llm.factory` não puxa as 3 libs.
   - Tipo de retorno `Any` documentado: contrato é `BaseChatModel` mas evitar import top-level. Pode-se anotar `-> "BaseChatModel"` se a importação for puramente for typing (`from typing import TYPE_CHECKING; if TYPE_CHECKING: from langchain_core.language_models import BaseChatModel`).

2. `polaris/llm/__init__.py` — adicionar:
   ```python
   from polaris.llm.factory import get_llm

   __all__ = [
       "LLMConfig",
       "LLMConfigMapper",
       "LLMConfigRepository",
       "LLMConfigService",
       "default_model_for",
       "get_llm",
   ]
   ```

3. Validar:
   - `pytest tests/integration/llm -v` — todos passam.
   - `pytest` — suíte completa continua passando.
   - `ruff check polaris tests` — limpo.
   - Smoke manual:
     ```bash
     python -c "from polaris.llm import get_llm; print(type(get_llm('orchestrator')).__name__)"
     ```
     deve imprimir `ChatAnthropic` (com `.env` apontando para anthropic) sem chamar a API.

**Convenções obrigatórias:**

- Código em inglês.
- Imports lazy das 3 libs LangChain — top-level só importa stdlib + sqlalchemy + polaris.
- **Não** logar `api_key` (sequer em DEBUG). Sequer mencionar em log; o redact da feature 05 é rede de segurança, não desculpa.
- **Não** cachear chat model — cada chamada constrói novo (decisão registrada em spec; pode mudar se features 12/13 introduzirem necessidade).
- **Não** propagar `Settings` ou `LLMConfigModel` pra fora — a fronteira do factory é só o `BaseChatModel`.
- Parameter `role` sem default — força chamadores a explicitarem contexto.

---

## Condição de Conclusão

- Todos os critérios de aceitação do `spec.md` satisfeitos.
- `pytest tests/integration/llm` passa (factory + repo + service da feature 09).
- `ruff check polaris tests` passa.
- Atualizar `.specs/state.md`: setar `10_llm_wrapper_multi_provider` para `concluida`.
- Registrar em `.specs/notes.md` (seção "Decisões de Implementação"):
  - Imports lazy por provider são deliberados — preservam `polaris --help` rápido em ambiente sem todas as libs instaladas.
  - `tags=[role]` + `metadata={"function_role": role}` são plumbing pré-feature 12: callback handler de usage vai ler `function_role` do `metadata` no `on_llm_end`.
  - Decisão de **não cachear** instâncias do chat model — feature 13 (budget gate) provavelmente reusará via callback handler e não exige caching.
