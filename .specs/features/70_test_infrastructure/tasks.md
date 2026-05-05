# Tasks — Feature 70: test_infrastructure

## Antes de Começar

Leia antes de escrever qualquer linha:

- `.specs/features/70_test_infrastructure/spec.md`
- `CLAUDE.md`:
  - "Convenções de código / Testes" — pytest + respx + LLM sempre mockado
  - "Estrutura de pastas / tests/" — unit vs. integration
- `.specs/prd.md` [§7.6.1–§7.6.4 Estratégia de testes](../../prd.md#76-estratégia-de-testes)
- `tests/integration/conftest.py` (atual) — fixtures `integration_db`, `integration_db_engine`, `integration_db_session`, `cli_db` a serem documentadas
- `tests/integration/llm/test_factory.py` — único arquivo que usa `respx.mock` direto hoje
- `tests/integration/scheduler/test_morning_evening_jobs.py` — exemplo do padrão `mock_telegram_send` que vai ser extraído pra helper
- `tests/integration/llm/test_usage_stats_errors.py` (feature 67) — exemplo do padrão `seed_llm_usage` que vai ser extraído pra helper
- `tests/integration/debate/test_round_1.py` (qualquer test_round_*.py) — exemplo do padrão `mock_structured_output` que vai ser extraído
- `pyproject.toml` — onde declarar markers
- `.specs/notes.md` — entrada **"Mock LLM em testes de agente"** (Padrões reutilizáveis) é a fonte do `mock_structured_output`

Não ler:

- Specs/tests das features 71-74 — não dependem desta na implementação.
- `polaris/` — esta feature **não** toca código de produção.

---

## Plano de Execução

TDD aplica (testes existem para os próprios helpers). **Dois grupos sequenciais** — o pacote de helpers tem que existir antes do conftest poder importar dele:

- **Grupo 1 — testes** (sequencial, **pausa para aprovação**): meta-tests dos helpers + teste do guarda de rede. Stubs dos helpers ficam vazios pra import passar.
- **Grupo 2 — implementação** (após aprovação): preencher helpers, conftest, autouse guard. Retrocompat 100% com os 171 testes existentes.

---

### Grupo 1 — Testes (um agente)

**Tarefa:** escrever todos os meta-tests + criar stubs vazios dos helpers.

1. Estrutura:
   - `tests/_helpers/__init__.py` (vazio).
   - `tests/_helpers/llm_mocks.py` — stubs: `def mock_structured_output(*a, **kw): raise NotImplementedError`, `def mock_get_llm(*a, **kw): raise NotImplementedError`.
   - `tests/_helpers/telegram_mocks.py` — stub: `def mock_telegram_send(*a, **kw): raise NotImplementedError`.
   - `tests/_helpers/llm_usage.py` — stub: `def seed_llm_usage(*a, **kw): raise NotImplementedError`.
   - `tests/_helpers/network_guard.py` — stub: `def install_outbound_llm_guard(): raise NotImplementedError`.
   - `tests/unit/_helpers/__init__.py`.
   - `tests/integration/_helpers/__init__.py` re-exporta de `tests/_helpers`.

2. `tests/_helpers/test_network_guard.py`:
   - `test_outbound_llm_call_is_blocked`: dentro de um teste qualquer (autouse já ativo), chamar `httpx.post("https://api.openai.com/v1/chat/completions", json={})` e esperar `respx.MockResponse` ou exceção contendo `"unmocked"` / `"allowed_hosts"` (depende do shape final do guarda).

3. `tests/unit/_helpers/test_llm_mocks.py`:
   - `test_mock_structured_output_patches_target_and_returns_value`:
     - Definir um módulo dummy ou usar um real (`polaris.llm.structured.structured_output`).
     - Chamar `mock_structured_output(monkeypatch, "polaris.llm.structured.structured_output", return_value=SomeBaseModelInstance)`; importar e chamar; verificar retorno.
   - `test_mock_get_llm_patches_factory`: análogo pra `polaris.llm.factory.get_llm`.

4. `tests/unit/_helpers/test_telegram_mocks.py`:
   - `test_mock_telegram_send_returns_capturing_mock`: patcha `polaris.bot.gateway.send_message`; importa e invoca; mock recebeu `call_args`.

5. `tests/integration/_helpers/test_seed_llm_usage.py`:
   - Usa `integration_db_session`.
   - `test_seed_llm_usage_inserts_row_with_defaults`: chamar `seed_llm_usage(session, role="orchestrator", model="claude-sonnet-4-6", cost=Decimal("0.05"))`; verificar via `select(LLMUsageModel)` que existe 1 row com esses campos.
   - `test_seed_llm_usage_accepts_error_kwarg`: `error="boom"`; row tem `error == "boom"`.
   - `test_seed_llm_usage_uses_now_when_ts_omitted`: ts default é `datetime.now(timezone.utc)` (tolerância de 5s).

6. **Parar após criar testes.** Aguardar aprovação.

---

### Grupo 2 — Implementação (um agente, após aprovação)

**Tarefa:** preencher os helpers, conftest e guarda autouse.

1. `tests/_helpers/llm_mocks.py`:
   ```python
   from unittest.mock import MagicMock

   def mock_structured_output(monkeypatch, target: str, return_value):
       mock = MagicMock(return_value=return_value)
       monkeypatch.setattr(target, mock)
       return mock

   def mock_get_llm(monkeypatch, target: str = "polaris.llm.factory.get_llm"):
       mock = MagicMock(return_value=MagicMock())
       monkeypatch.setattr(target, mock)
       return mock
   ```

2. `tests/_helpers/telegram_mocks.py`:
   ```python
   from unittest.mock import MagicMock

   def mock_telegram_send(monkeypatch, target: str = "polaris.bot.gateway.send_message"):
       mock = MagicMock()
       monkeypatch.setattr(target, mock)
       return mock
   ```

3. `tests/_helpers/llm_usage.py`:
   ```python
   from datetime import datetime, timezone
   from decimal import Decimal

   from polaris.db.enums import LLMProvider
   from polaris.db.models.llm_usage import LLMUsageModel

   def seed_llm_usage(session, *, role="orchestrator",
                      model="claude-sonnet-4-6",
                      cost=Decimal("0"),
                      ts=None, error=None,
                      in_tokens=10, out_tokens=20,
                      provider=LLMProvider.anthropic):
       row = LLMUsageModel(
           timestamp=ts or datetime.now(timezone.utc),
           function_role=role,
           provider=provider,
           model=model,
           input_tokens=in_tokens,
           output_tokens=out_tokens,
           latency_ms=100,
           cost_estimate=cost,
           error=error,
       )
       session.add(row)
       session.commit()
       return row
   ```

4. `tests/_helpers/network_guard.py`:
   ```python
   import respx

   _BLOCKED_HOSTS = (
       "https://api.openai.com",
       "https://api.anthropic.com",
       "https://generativelanguage.googleapis.com",
   )

   def install_outbound_llm_guard():
       """Returns a respx.mock instance covering LLM provider hosts in strict mode.
       Tests that need to mock specific routes call .route(...) on the returned object."""
       guard = respx.mock(assert_all_called=False)
       for host in _BLOCKED_HOSTS:
           guard.route(host__startswith=host).mock(
               side_effect=AssertionError(f"unmocked HTTP call to {host}")
           )
       return guard
   ```

5. `tests/conftest.py` (top-level, criar):
   ```python
   import pytest

   from tests._helpers.network_guard import install_outbound_llm_guard


   @pytest.fixture(autouse=True, scope="session")
   def _block_outbound_llm():
       guard = install_outbound_llm_guard()
       guard.start()
       yield
       guard.stop()
   ```

6. `tests/integration/conftest.py` — adicionar docstring de módulo no topo, sem mexer nas fixtures existentes:
   ```python
   """Integration test fixtures.

   Available fixtures:

   - integration_db (session-scoped): creates a tempfile SQLite, runs
     `alembic upgrade head` against it, returns the URL string. Tears down
     the file at session end. Use only for read-only access to URL.

   - integration_db_engine (function-scoped): SQLAlchemy Engine on top of
     integration_db. Disposed at the end of each test.

   - integration_db_session (function-scoped): Session bound to a connection
     wrapped in an outer transaction; rolled back at teardown so no DB state
     leaks across tests.

   - cli_db (function-scoped): fresh SQLite per test (NOT the session-scoped
     one) under DATA_DIR=tmp_path; monkeypatches `get_session` in every
     module that imports it at module-top-level (cli/, bot/, llm/), and resets
     the budget gate cache. Yields (engine, fake_get_session_ctx). Use this
     when the test invokes the Typer CliRunner or the bot gateway, since the
     code under test opens its own session.

   See tests/_helpers/ for shared helpers (mock_structured_output,
   mock_telegram_send, seed_llm_usage).
   """
   ```

7. `pyproject.toml`:
   ```toml
   [tool.pytest.ini_options]
   testpaths = ["tests"]
   asyncio_mode = "auto"
   markers = [
       "slow: tests that take > 5s isolated",
       "requires_network: tests that need real outbound HTTP (excluded by default in CI)",
   ]
   ```

8. Validar:
   - `pytest -q` (suíte completa): todos os 1844+ testes passam (incluindo os novos meta-tests).
   - `ruff check polaris tests` limpo.
   - Sanidade manual: rodar `pytest tests/_helpers/test_network_guard.py -v` e confirmar que o teste passa.

**Convenções obrigatórias:**

- Helpers em inglês.
- Helpers são **funções**, não classes. Sem state global.
- Autouse guarda escopo de sessão; tests que precisem de mocks específicos abrem `respx.mock` interno (já compatível).
- `tests/_helpers/` **não importa** nada de produção em import-time pesado — só dataclasses leves.
- Nenhuma alteração em código de produção (`polaris/`).

---

## Condição de Conclusão

- Todos os critérios de aceitação do `spec.md` satisfeitos.
- `pytest` (suíte completa) passa, sem regressão.
- `ruff check polaris tests` passa.
- Atualizar `.specs/state.md`: setar `70_test_infrastructure` para `concluida`.
- Em `.specs/notes.md`, anotar **apenas se** o guarda autouse pegar uma chamada outbound real de algum teste existente (caso descubra que o respx do `test_factory.py` precisa de ajuste pra coexistir). Caso contrário, **não escrever**.
