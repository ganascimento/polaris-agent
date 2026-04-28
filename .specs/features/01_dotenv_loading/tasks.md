# Tasks — Feature 01: dotenv_loading

## Antes de Começar

Leia antes de escrever qualquer linha:

- `.specs/features/01_dotenv_loading/spec.md`
- `CLAUDE.md` — convenções de arquitetura e código (Pydantic v2, naming, infrastructure layer); `polaris/config/` é classificado como infrastructure/adapter
- `.specs/prd.md` [§7.5.2 Configuração (env vars)](../../prd.md#752-configuração-env-vars) — fonte canônica das 11 envs
- `.specs/prd.md` [§7.5.3 Controle de acesso em runtime](../../prd.md#753-controle-de-acesso-em-runtime) — explica modo bootstrap (lista vazia de IDs autorizados é caso de uso real, não erro)
- `.specs/state.md` — confirma que `00_project_skeleton` é a única dependência

---

## Plano de Execução

TDD aplica — `Settings` é classe com lógica de parsing/validação. Dois grupos sequenciais:

- **Grupo 1 — testes**: escreve `tests/unit/config/test_settings.py` cobrindo todos os critérios de validação. **Para após criar testes**, aguarda aprovação do usuário.
- **Grupo 2 — implementação + scaffolding**: depois da aprovação dos testes, implementa `Settings`, `.env.example`, `get_settings()`, `load_dotenv()` no CLI.

Não há paralelização útil — implementação é pequena e o `.env.example` é trivial demais pra justificar grupo separado.

---

### Grupo 1 — Testes (um agente)

**Tarefa:** escrever `tests/unit/config/test_settings.py` cobrindo cada critério de validação do `spec.md`. Não implementar `Settings` ainda.

1. Criar `tests/unit/config/__init__.py` vazio.

2. Criar `tests/unit/config/test_settings.py` com pytest. Estrutura:
   - Fixture `clean_env` (autouse) que usa `monkeypatch.delenv` em todas as 11 envs para garantir isolamento — cada teste seta só o que precisa.
   - Helper `set_minimum_required(monkeypatch)` que seta `TELEGRAM_BOT_TOKEN` e `LLM_API_KEY` com valores fictícios — atalho pros testes que querem foco em outros campos.

3. Casos a cobrir (um teste por caso):
   - `test_missing_telegram_bot_token_raises` — só seta `LLM_API_KEY` → `Settings()` levanta `ValidationError`.
   - `test_missing_llm_api_key_raises` — só seta `TELEGRAM_BOT_TOKEN` → `ValidationError`.
   - `test_authorized_ids_empty_csv` — `AUTHORIZED_TELEGRAM_IDS=""` → `settings.authorized_telegram_ids == []`.
   - `test_authorized_ids_simple_csv` — `AUTHORIZED_TELEGRAM_IDS="123,456"` → `[123, 456]`.
   - `test_authorized_ids_strips_whitespace` — `AUTHORIZED_TELEGRAM_IDS=" 123 , 456 "` → `[123, 456]`.
   - `test_llm_provider_default_anthropic` — não setar `LLM_PROVIDER` → `settings.llm_provider == "anthropic"`.
   - `test_llm_provider_invalid_raises` — `LLM_PROVIDER=foo` → `ValidationError`.
   - `test_locale_default_pt_br`, `test_locale_invalid_raises` (`LOCALE=fr-FR` → erro).
   - `test_llm_monthly_budget_default_5` — default `Decimal("5")`.
   - `test_llm_monthly_budget_zero_disables_gate` — `LLM_MONTHLY_BUDGET_USD=0` → `Decimal("0")` aceito.
   - `test_llm_monthly_budget_negative_raises` — `LLM_MONTHLY_BUDGET_USD=-1` → `ValidationError`.
   - `test_skip_auto_migrate_truthy_strings` — paramétrico (`"true"`, `"1"`, `"yes"`) → `True`; paramétrico (`"false"`, `"0"`, `""`) → `False`.
   - `test_data_dir_is_path_with_default` — sem `DATA_DIR` → `settings.data_dir == Path("/data")`; com `DATA_DIR=/tmp/x` → `Path("/tmp/x")`.
   - `test_stt_model_size_default_small` e `test_stt_model_size_invalid_raises`.
   - `test_log_level_default_info` e `test_log_level_invalid_raises`.
   - `test_get_settings_is_memoized` — chama `get_settings()` 2x → mesma instância (`is`).

4. Convenções:
   - `pytest` puro, sem `pytest-asyncio` aqui.
   - Sem mocks de `dotenv`; testes pegam env via `monkeypatch.setenv` que `BaseSettings` lê na construção.
   - Usar `pytest.raises(ValidationError)` (de `pydantic`) — não `Exception` genérico.
   - Sem comentários explicando o óbvio; nomes dos testes carregam o "what".

5. **Parar após criar testes.** Não implementar a `Settings` ainda. Esperar aprovação do usuário antes de seguir para o Grupo 2.

---

### Grupo 2 — Implementação (um agente, após aprovação dos testes)

**Tarefa:** implementar `Settings`, `.env.example`, `get_settings()` e `load_dotenv()` na CLI até todos os testes do Grupo 1 passarem.

1. Criar `polaris/config/settings.py`:
   - Imports: `from pathlib import Path`, `from decimal import Decimal`, `from typing import Annotated, Literal`, `from pydantic import field_validator`, `from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict`.
   - Classe `Settings(BaseSettings)` com `model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore", case_sensitive=False)`.
   - Campos exatos do spec, com tipos `Literal` para enums e `Decimal` para `llm_monthly_budget_usd`.
   - Declarar `authorized_telegram_ids: Annotated[list[int], NoDecode]` para evitar JSON decode automático de listas pelo `pydantic-settings`; o validator `@field_validator("authorized_telegram_ids", mode="before")` aceita string (CSV → lista de int) ou já lista. Vazio → `[]`.
   - Validador `@field_validator("llm_monthly_budget_usd")` rejeitando `< 0`.
   - `data_dir` declarado como `Path`; pydantic-settings já converte string → `Path`.

2. Modificar `polaris/config/__init__.py`:
   - `from polaris.config.settings import Settings`
   - `from functools import lru_cache`
   - `@lru_cache(maxsize=1)` em `def get_settings() -> Settings: return Settings()`
   - Exportar `__all__ = ["Settings", "get_settings"]`.

3. Criar `.env.example` no repo raiz com as 11 envs, agrupadas por obrigatoriedade:
   ```
   # Required
   TELEGRAM_BOT_TOKEN=your-bot-token-here
   AUTHORIZED_TELEGRAM_IDS=          # CSV de IDs (vazio = modo bootstrap, loga ID das mensagens)
   LLM_API_KEY=your-llm-api-key-here

   # Optional (defaults from PRD §7.5.2)
   LLM_PROVIDER=anthropic            # openai | anthropic | gemini
   LLM_MONTHLY_BUDGET_USD=5          # 0 desabilita o gate
   STT_MODEL_SIZE=small              # tiny | base | small | medium
   DATA_DIR=/data
   TIMEZONE=America/Sao_Paulo
   LOCALE=pt-BR                      # pt-BR | en-US
   SKIP_AUTO_MIGRATE=false
   LOG_LEVEL=INFO                    # DEBUG | INFO | WARNING | ERROR
   ```

4. Adicionar `.env` ao `.gitignore` se não estiver.

5. Modificar `polaris/cli/main.py`:
   - No topo do módulo, antes da definição de `app`:
     ```python
     from dotenv import load_dotenv
     load_dotenv()
     ```
   - `load_dotenv()` é no-op se `.env` ausente — comportamento desejado em produção (container).

6. Rodar `pytest tests/unit/config -v` — todos os testes do Grupo 1 devem passar. `ruff check polaris tests` deve passar.

**Convenções obrigatórias:**

- Código em inglês; nomes dos campos em snake_case.
- Pydantic v2 (`field_validator`, `model_config`, `SettingsConfigDict`); não usar `validator` v1 nem `Config` antigo.
- Sem docstrings em métodos triviais; sem comentários explicando o óbvio.
- Nada de `os.getenv` espalhado — toda leitura de env passa por `Settings`.

---

## Condição de Conclusão

- Todos os critérios de aceitação do `spec.md` satisfeitos.
- `pytest tests/unit/config` passa.
- `ruff check polaris tests` passa.
- Atualizar `.specs/state.md`: setar `01_dotenv_loading` para `concluida`.
