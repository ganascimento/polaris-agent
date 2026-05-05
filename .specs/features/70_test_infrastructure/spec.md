# Feature 70 — test_infrastructure

## Objetivo

Codificar a infraestrutura de testes do Polaris como **API estável** consumida pelas demais features de Bloco 1.9 (71-74). A maior parte do que esta feature precisa **já existe** — o TDD per-feature ao longo dos blocos 1.0-1.8 produziu `tests/integration/conftest.py` (com `integration_db`, `integration_db_engine`, `integration_db_session`, `cli_db`) e 171 arquivos de teste. O objetivo aqui é **estabilizar** essa superfície:

1. Documentar o contrato dos fixtures existentes (escopo, semântica, monkeypatches incluídos) em uma única docstring de módulo no conftest.
2. Adicionar **guarda anti-LLM-real** — autouse fixture que falha qualquer chamada HTTP outbound para `api.openai.com`, `api.anthropic.com`, `generativelanguage.googleapis.com` (PRD §7.6.4: "CI falha se algum teste tentar uma chamada HTTP real"). Modo strict do respx **gating**, não opcional.
3. Adicionar 3 helpers reutilizáveis pra padrões já duplicados nas suítes:
   - `mock_structured_output(slice_module, return_value)` — wrapper sobre `monkeypatch.setattr` que cobre o ponto canônico de mock (`polaris.<slice>.<file>.structured_output`) — referência: notes.md "Mock LLM em testes de agente".
   - `mock_telegram_send(bot_module)` — intercepta `bot.send_message` e devolve `MagicMock` pra inspeção; helper já replicado em `test_morning_evening_jobs.py`, `test_session_cleanup_job.py`, `test_orchestrator_*.py`.
   - `seed_llm_usage(session, *, role, ...)` — helper que comita uma row em `llm_usage` (já replicado em `test_usage_stats_errors.py`, `test_cli_stats.py`, `test_budget_integration.py`).
4. Migrar **todos os testes existentes** que tenham `import respx` no top-level pra dependerem do guarda autouse via `respx.mock(assert_all_called=False)` apenas quando precisarem mockar HTTP de fato (caso real: `tests/integration/llm/test_factory.py`).

A feature **não introduz** nenhum teste de produção novo, **não muda** schema, **não toca em código fora de `tests/`**. Sua entrega é um conftest mais explícito, mais seguro (guarda) e três helpers que a feature 71/72/73/74 vão consumir.

Destrava: features 71 (flow integration tests — passa a usar `mock_structured_output` e `mock_telegram_send`), 72 (debate matrix — usa `mock_structured_output` por agente), 73 (judge unit tests — não depende, mas codifica padrão), 74 (CI — confia no guarda autouse).

---

## Referência nos Specs

- CLAUDE.md:
  - "Convenções de código / Testes" — `pytest` + `respx` (strict mode); LLM **sempre** mockado em CI
  - "Estrutura de pastas / tests/" — unit (sem DB, sem LLM) vs. integration (SQLite efêmero + LLM mockado)
- prd.md:
  - [§7.6.1 Tipos de teste](../../prd.md#761-tipos-de-teste) — distinção unit vs. integration
  - [§7.6.2 Regra do fluxo fechado](../../prd.md#762-regra-do-fluxo-fechado) — todo fluxo precisa de integration test
  - [§7.6.3 Setup de integration test — SQLite efêmero](../../prd.md#763-setup-de-integration-test--sqlite-efêmero) — fixture canônica
  - [§7.6.4 LLM e Telegram em testes](../../prd.md#764-llm-e-telegram-em-testes) — princípio inviolável (zero token); modo strict
- schema.md: — (não aplica; feature é puramente test infra)
- tools.md: — (não aplica)
- use_cases.md: §10 (Observabilidade & controle de custo — "CI falha se algum teste tentar chamar LLM de verdade")

---

## Arquivos Envolvidos

**Criar:**

- `tests/_helpers/__init__.py` — pacote pra helpers compartilhados.
- `tests/_helpers/llm_mocks.py` — `mock_structured_output(monkeypatch, target, return_value)`, `mock_get_llm(monkeypatch, target=None)`.
- `tests/_helpers/telegram_mocks.py` — `mock_telegram_send(monkeypatch, target="polaris.bot.gateway.send_message")` retorna `MagicMock`.
- `tests/_helpers/llm_usage.py` — `seed_llm_usage(session, *, role="orchestrator", model="claude-sonnet-4-6", cost=Decimal("0"), ts=None, error=None, in_tokens=10, out_tokens=20, provider=LLMProvider.anthropic)`.
- `tests/_helpers/network_guard.py` — função `install_outbound_llm_guard()` que registra um `respx` global em modo `assert_all_mocked=True` para os hosts `api.openai.com`, `api.anthropic.com`, `generativelanguage.googleapis.com`.
- `tests/integration/_helpers/__init__.py` — `from tests._helpers import *` re-export.

**Modificar:**

- `tests/integration/conftest.py` — adicionar:
  - Docstring de módulo de ~20 linhas explicando os fixtures (escopo, monkeypatches incluídos, quando usar qual).
  - Autouse fixture `_block_outbound_llm` (escopo de sessão) que ativa o guarda de rede.
  - `pyproject.toml` ainda **não** ganha config global de `respx_mode = strict` (respx pytest plugin não tem esse modo nativo; o guarda é manual).
- `tests/conftest.py` (criar se não existir) — conftest top-level com o mesmo guarda autouse, pra que tests/unit também sejam protegidos.
- `pyproject.toml` — adicionar `markers` (se não tiver) pra `slow` e `requires_network` (sem mudar dependencies).
- `tests/integration/llm/test_factory.py` — único arquivo que usa `respx.mock` direto; ajustar pra coexistir com o guarda global (provavelmente já compatível, mas confirmar).

---

## Critérios de Aceitação

**Conftest documentado**

- [ ] `tests/integration/conftest.py` ganha docstring de módulo explicando, fixture-a-fixture (`integration_db`, `integration_db_engine`, `integration_db_session`, `cli_db`):
  - escopo (`session` / `function`),
  - o que retorna,
  - quais módulos têm `get_session` patchado em `cli_db`,
  - quando preferir cada um.
- [ ] Cada fixture pública mantém retrocompat 100% — nenhum dos 171 arquivos existentes precisa mudar para passar.

**Guarda anti-LLM real**

- [ ] `tests/_helpers/network_guard.py::install_outbound_llm_guard()` instala `respx.mock(base_url=...)` cobrindo prefixos `https://api.openai.com`, `https://api.anthropic.com`, `https://generativelanguage.googleapis.com` (e `:443` quando aplicável).
- [ ] Qualquer requisição HTTP que escapar dos prefixos acima sem rota mockada **levanta** com mensagem incluindo `unmocked HTTP call to <host>`.
- [ ] Autouse fixture `_block_outbound_llm` em `tests/conftest.py` (top-level) ativa o guarda em escopo de sessão. Aplica-se a `tests/unit` **e** `tests/integration`.
- [ ] Teste de meta `tests/_helpers/test_network_guard.py::test_outbound_llm_call_is_blocked` injeta uma chamada `httpx.post("https://api.openai.com/v1/chat/completions")` e verifica que levanta. (Sanidade do guarda.)
- [ ] CI da feature 74 ativa esse guarda implicitamente — basta rodar `pytest`, sem flags adicionais.

**Helpers `tests/_helpers/`**

- [ ] `mock_structured_output(monkeypatch, target: str, return_value)` — wrapper que faz `monkeypatch.setattr(target, MagicMock(return_value=return_value))` e retorna o mock pra inspeção. `target` é o caminho dotted (ex.: `"polaris.debate.agents._base.structured_output"`).
- [ ] `mock_telegram_send(monkeypatch, target: str = "polaris.bot.gateway.send_message")` retorna `MagicMock` substituído. Argumento explícito de target porque scheduler jobs e bot handlers podem patchar caminhos diferentes.
- [ ] `seed_llm_usage(session, *, role, model, cost, ts=None, error=None, in_tokens=10, out_tokens=20, provider=LLMProvider.anthropic)` insere e comita uma row em `llm_usage`. Default de `ts` é `datetime.now(timezone.utc)`.
- [ ] Cada helper tem **um** unit test em `tests/unit/_helpers/` cobrindo construção e retorno.

**Markers**

- [ ] `pyproject.toml` declara markers `slow` e `requires_network` em `[tool.pytest.ini_options].markers` (lista). Não remove markers existentes.
- [ ] Ao menos 1 teste candidato existente é re-marcado com `@pytest.mark.slow` se levar > 5s isolado (auditar via `pytest --durations=10`); **opcional** — não bloqueia a feature.

**Tests — meta-tests**

- [ ] `tests/_helpers/test_network_guard.py` (1 teste): `httpx.post("https://api.openai.com/...")` levanta erro de "unmocked".
- [ ] `tests/unit/_helpers/test_llm_mocks.py` (2-3 testes): `mock_structured_output` patcha o target e retorna mock; `mock_get_llm` análogo.
- [ ] `tests/unit/_helpers/test_telegram_mocks.py` (1 teste): `mock_telegram_send` retorna `MagicMock` que captura calls.
- [ ] `tests/integration/_helpers/test_seed_llm_usage.py` (1 teste): seed insere uma row, `select(...)` confirma.

**Convenções**

- [ ] `pytest` (suíte completa) passa após esta feature; nenhum teste existente regride.
- [ ] `ruff check polaris tests` passa.
- [ ] **Zero** chamadas HTTP outbound em CI (verificável via guarda).
- [ ] `tests/_helpers/` é importável de `tests/unit` e `tests/integration` indistintamente.

---

## Fora do Escopo

- **Reescrever os 171 arquivos de teste pra usar os helpers** — fora; helpers ficam disponíveis e **futuras** features (71-74) os usam. Refactor de testes existentes só quando o arquivo for tocado por outro motivo.
- **Cobertura de branches / linhas (`pytest --cov`)** — fora; pode ser adicionada na feature 74 (CI) se desejado, mas o PRD §7.6 não mandata.
- **Property-based testing (`hypothesis`)** — fora.
- **Mutation testing (`mutmut`)** — fora.
- **Fixtures novas para slices que ainda não têm** — fora; cada feature adiciona fixtures locais quando precisa, conforme o padrão de `tests/integration/<slice>/conftest.py`.
- **Mock genérico de `python-telegram-bot Update`** — fora; testes que precisam de `Update` real continuam construindo localmente (já há padrão em `test_gateway.py`).
- **Mock de `faster-whisper`** — fora; já tem padrão local em `tests/unit/audio/`.
- **Performance benchmarks** — fora.
- **Pytest plugin custom** — fora; helpers ficam como funções importáveis, não como plugin.
