# Feature 01 — dotenv_loading

## Objetivo

Centralizar leitura de configuração do ambiente em uma classe `Settings` única (Pydantic `BaseSettings`), versionar `.env.example` com **todas** as env vars de [§7.5.2](../../prd.md#752-configuração-env-vars) documentadas, e carregar `.env` automaticamente em dev local via `python-dotenv`. Em runtime no container, as variáveis vêm direto do ambiente — `.env` é só conforto local.

Esta feature destrava todas as outras: cada módulo (bot, llm, db, alerts, scheduler, audio) consome `Settings` em vez de ler `os.environ` espalhado pelo código. Sem ela, qualquer feature que precise de `TELEGRAM_BOT_TOKEN`, `LLM_API_KEY` ou `DATA_DIR` teria de re-implementar parsing/defaults.

---

## Referência nos Specs

- CLAUDE.md: "Pydantic v2 obrigatório" e "SQLAlchemy 2.x" em Convenções de código; `polaris/config/` é classificado como infrastructure/adapter
- prd.md: [§7.5.2 Configuração (env vars)](../../prd.md#752-configuração-env-vars), [§7.5.3 Controle de acesso em runtime](../../prd.md#753-controle-de-acesso-em-runtime), [§7.5.6.7 Persistência e precedência de configuração](../../prd.md#7567-persistência-e-precedência-de-configuração)
- schema.md: — (não toca DB; a precedência CLI > env é responsabilidade da camada de tabelas singleton em features futuras)
- tools.md: —
- use_cases.md: §1 (setup inicial), §11 (robustez)

---

## Arquivos Envolvidos

**Criar:**

- `.env.example` — versionado, com todas as env vars de [§7.5.2](../../prd.md#752-configuração-env-vars), placeholder por valor e comentário curto por linha
- `polaris/config/settings.py` — `class Settings(BaseSettings)` cobrindo as 11 envs, com defaults explícitos onde [§7.5.2](../../prd.md#752-configuração-env-vars) define
- `polaris/config/__init__.py` — re-exporta `Settings` e expõe `get_settings()` cached (lru_cache)
- `tests/unit/config/__init__.py`
- `tests/unit/config/test_settings.py` — testes da classe `Settings`

**Modificar:**

- `.gitignore` — adicionar `.env` (se ainda não estiver)
- `polaris/cli/main.py` — chamar `dotenv.load_dotenv()` no topo do módulo antes da instanciação do `Typer` (no-op se `.env` ausente, ideal pra dev local sem afetar container)

---

## Critérios de Aceitação

**`.env.example`**

- [ ] `.env.example` versionado contém **as 11 envs** de [§7.5.2](../../prd.md#752-configuração-env-vars): `TELEGRAM_BOT_TOKEN`, `AUTHORIZED_TELEGRAM_IDS`, `LLM_API_KEY`, `LLM_PROVIDER`, `LLM_MONTHLY_BUDGET_USD`, `STT_MODEL_SIZE`, `DATA_DIR`, `TIMEZONE`, `LOCALE`, `SKIP_AUTO_MIGRATE`, `LOG_LEVEL`
- [ ] Cada linha do `.env.example` tem placeholder (ex.: `TELEGRAM_BOT_TOKEN=your-bot-token-here`) e comentário curto identificando se é obrigatório/default
- [ ] `.env` está em `.gitignore`

**Classe `Settings`**

- [ ] `polaris.config.Settings` é um `pydantic_settings.BaseSettings` com `model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")`
- [ ] Campos obrigatórios (sem default) — `Settings()` levanta `ValidationError` se ausentes do ambiente: `telegram_bot_token: str`, `llm_api_key: str`
- [ ] `authorized_telegram_ids: Annotated[list[int], NoDecode]` aceita CSV vazio (`""` → `[]`), CSV simples (`"123,456"` → `[123, 456]`), parse robusto a espaços (`" 123 , 456 "` → `[123, 456]`). `NoDecode` é necessário porque `pydantic-settings` tenta interpretar listas de env como JSON antes dos validators
- [ ] `llm_provider: Literal["openai", "anthropic", "gemini"]` com default `"anthropic"`
- [ ] `llm_monthly_budget_usd: Decimal` com default `Decimal("5")`; aceita `"0"` (gate desabilitado)
- [ ] `stt_model_size: Literal["tiny", "base", "small", "medium"]` com default `"small"`
- [ ] `data_dir: Path` com default `Path("/data")`; convertido a `Path` mesmo se vier como string
- [ ] `timezone: str` com default `"America/Sao_Paulo"`
- [ ] `locale: Literal["pt-BR", "en-US"]` com default `"pt-BR"`
- [ ] `skip_auto_migrate: bool` com default `False`; aceita `"true"`, `"1"`, `"yes"` como `True` (parsing nativo do pydantic-settings)
- [ ] `log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"]` com default `"INFO"`
- [ ] Campos do model usam `snake_case`; mapeamento para envs `UPPER_CASE` é o default do `pydantic-settings` (não precisa de aliases explícitos)
- [ ] Validação rejeita valores inválidos: `LLM_PROVIDER=foo` levanta `ValidationError`; `LOCALE=fr-FR` levanta `ValidationError`; `LLM_MONTHLY_BUDGET_USD=-1` levanta `ValidationError` (validador custom: `>= 0`)

**Integração**

- [ ] `polaris.config.get_settings()` retorna instância memoizada (`@lru_cache`) de `Settings`
- [ ] `polaris/cli/main.py` chama `dotenv.load_dotenv()` antes de qualquer leitura de env (no-op se `.env` não existir)
- [ ] Em ambiente sem `.env` mas com envs reais setadas no shell, `Settings()` carrega do shell sem erro
- [ ] Em ambiente com `.env` carregado e envs do shell sobrepostas, **shell tem precedência** (comportamento default do `python-dotenv` quando chamado sem `override=True`)

**Testes**

- [ ] `tests/unit/config/test_settings.py` cobre: campos obrigatórios ausentes (erro), CSV de IDs vazio/simples/com espaços, validação de `llm_provider`/`locale`, parsing de `skip_auto_migrate` boolish, default de `data_dir` como `Path("/data")`, rejeição de budget negativo
- [ ] Testes usam `monkeypatch.setenv` / `monkeypatch.delenv` — não dependem de `.env` real no disco
- [ ] `pytest tests/unit/config` passa

---

## Fora do Escopo

- Persistência de configuração em DB com precedência CLI > env — coberto pelo singleton `llm_config` ([feature `09_llm_config_persistence`](../../state.md)) e demais tabelas. Esta feature implementa **só a camada de env vars**.
- `Dockerfile` que copia `.env.example` ou injeta envs — feature [`02_dockerfile_system_deps`](../02_dockerfile_system_deps/spec.md).
- Validação semântica cruzada (ex.: `LLM_API_KEY` válido pra `LLM_PROVIDER`) — fica no `polaris llm test` ([feature `16_cli_llm_config`](../../state.md)).
- Documentação de bootstrap (como criar bot no `@BotFather`, descobrir telegram_user_id) — feature [`17_setup_readme`](../../state.md).
- Configuração do `loguru` baseada em `LOG_LEVEL` — feature [`05_logging_redaction`](../05_logging_redaction/spec.md) consome `Settings.log_level`.
