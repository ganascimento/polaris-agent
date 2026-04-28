# Feature 09 — llm_config_persistence

## Objetivo

Cabear a persistência da configuração ativa do LLM ([`llm_config`](../../schema.md#llm_config) — singleton: `provider`, `model`, `api_key`) seguindo o padrão DDD do projeto: entidade pura `LLMConfig` (dataclass), `LLMConfigRepository` que retorna entidade (nunca `Model`), `LLMConfigMapper` (subclasse do mapper genérico de [`polaris/db/mapper.py`](../../../polaris/db/mapper.py)), e `LLMConfigService` que orquestra carregamento/escrita. Operações de upsert usam o helper da feature [`04_upsert_helper`](../04_upsert_helper/spec.md) — nunca `SELECT + INSERT/UPDATE`.

A tabela já foi criada pela feature [`03_db_models_alembic`](../03_db_models_alembic/spec.md) com a `CheckConstraint("id = 1")` que enforca o singleton; esta feature **não** mexe em schema. O que entrega é a **camada de aplicação** que lê/grava o singleton e a regra de precedência **CLI/DB > env > default** descrita em [§7.5.6.7](../../prd.md#7567-persistência-e-precedência-de-configuração).

Destrava: feature [`10_llm_wrapper_multi_provider`](../10_llm_wrapper_multi_provider/spec.md) (consome `LLMConfigService.load_or_default()` em `get_llm()`), feature [`16_cli_llm_config`](../16_cli_llm_config/spec.md) (`polaris llm show/set-*` chamam `LLMConfigService.save(...)` e `.load_or_default()`), e indiretamente toda chamada LLM do MVP.

---

## Referência nos Specs

- CLAUDE.md: "Camadas — controller / service / domain / repository" (DDD); "DDD incremental — não cerimonialize" — esta slice é **CRUD simples** (entidade magra sem invariantes ricas no MVP, mas com mapper + repository + service para preservar a invariante "Model não vaza"); "Upsert é regra"; "SQLAlchemy 2.x declarativo" + "Models são anêmicos"
- prd.md: [§7.5.6.7 Persistência e precedência de configuração](../../prd.md#7567-persistência-e-precedência-de-configuração) (fonte primária — define ordem de resolução), [§7.4 Integrações externas](../../prd.md#74-integrações-externas) (modelos default por provider), [§7.2 Stack técnica](../../prd.md#72-stack-técnica)
- schema.md: [`llm_config`](../../schema.md#llm_config) (entidade), [Chaves únicas (constraints)](../../schema.md#chaves-únicas-constraints) — singleton via `CheckConstraint("id = 1")`
- tools.md: — (sem tools nesta feature; `get_llm_config` em `system` group é feature `39_tools_system`)
- use_cases.md: §1 (configurar `LLM_API_KEY`/`LLM_PROVIDER` via env no bootstrap), §9 (administração via CLI)

---

## Arquivos Envolvidos

**Criar:**

- `polaris/llm/domain/__init__.py`
- `polaris/llm/domain/llm_config.py` — `@dataclass class LLMConfig` com `id: int`, `provider: LLMProvider`, `model: str`, `api_key: str`, `updated_at: datetime`. Sem métodos ricos (CRUD trivial); `__post_init__` valida `id == 1` e `api_key != ""`
- `polaris/llm/mapper.py` — `LLMConfigMapper(Mapper[LLMConfigModel, LLMConfig])` (subclasse do mapper genérico)
- `polaris/llm/repository.py` — `LLMConfigRepository(session)` com `.load() -> LLMConfig | None` e `.save(config: LLMConfig) -> LLMConfig`. Usa `polaris.db.upsert.upsert_returning(...)` quando salvar
- `polaris/llm/service.py` — `LLMConfigService(session)` com `.load_or_default() -> LLMConfig` (precedência DB → env → default por provider) e `.save(provider, model, api_key) -> LLMConfig` (upsert do singleton, atualiza `updated_at`)
- `polaris/llm/defaults.py` — função `default_model_for(provider: LLMProvider) -> str` mapeando o default por provider conforme [§7.4](../../prd.md#74-integrações-externas): `openai → "gpt-4o-mini"`, `anthropic → "claude-sonnet-4-6"`, `gemini → "gemini-2.5-flash"`
- `tests/unit/llm/__init__.py`
- `tests/unit/llm/test_llm_config_domain.py` — unit tests da dataclass (validações de `__post_init__`); sem DB
- `tests/unit/llm/test_defaults.py` — unit tests do mapeamento provider → default model
- `tests/integration/llm/__init__.py`
- `tests/integration/llm/test_llm_config_repository.py` — integration test do repository (carregar quando vazio retorna `None`; save cria; save 2× atualiza; mapper preserva campos)
- `tests/integration/llm/test_llm_config_service.py` — integration test do service (precedência DB → env → default; save persiste e atualiza `updated_at`)

**Modificar:**

- `polaris/llm/__init__.py` — re-exportar `LLMConfig`, `LLMConfigService`, `LLMConfigRepository`, `LLMConfigMapper`, `default_model_for` para uso pelas features 10 e 16

---

## Critérios de Aceitação

**Entidade `LLMConfig`**

- [ ] `polaris/llm/domain/llm_config.py` define `@dataclass class LLMConfig` com campos: `id: int`, `provider: LLMProvider`, `model: str`, `api_key: str`, `updated_at: datetime`
- [ ] `LLMProvider` é importado de `polaris.db.enums` (já existe — feature 03)
- [ ] `__post_init__` levanta `ValueError("LLMConfig.id must be 1 (singleton)")` quando `id != 1`
- [ ] `__post_init__` levanta `ValueError("LLMConfig.model must not be empty")` quando `model == ""`
- [ ] `__post_init__` levanta `ValueError("LLMConfig.api_key must not be empty")` quando `api_key == ""`
- [ ] Entidade é **dataclass pura** — sem `BaseModel` Pydantic, sem ORM, sem `polaris.db.*` imports diretos no domínio (importa apenas `polaris.db.enums`, que é Python puro)

**Mapper `LLMConfigMapper`**

- [ ] `polaris/llm/mapper.py::LLMConfigMapper` herda de `Mapper[LLMConfigModel, LLMConfig]` (mapper genérico de feature 03)
- [ ] `model = LLMConfigModel`, `entity = LLMConfig`, sem `relationships`, sem `ignore_columns`
- [ ] Validação de alinhamento ocorre em import (já é comportamento do mapper genérico) — se a entidade ou model divergirem, falha cedo
- [ ] `to_entity(row)` e `to_model(entity, row=None)` funcionam por inspeção genérica — esta feature não sobrescreve

**Repository `LLMConfigRepository`**

- [ ] `polaris/llm/repository.py::LLMConfigRepository.__init__(self, session: Session)` — recebe `Session`; **não** cria sessão, **não** comita
- [ ] `.load() -> LLMConfig | None` — query `select(LLMConfigModel).where(LLMConfigModel.id == 1)`; retorna `None` se ausente; senão converte via `LLMConfigMapper.to_entity(row)` antes de retornar
- [ ] `.save(config: LLMConfig) -> LLMConfig` — usa `polaris.db.upsert.upsert_returning(session, LLMConfigModel, conflict_columns=["id"], values={"id": 1, "provider": config.provider, "model": config.model, "api_key": config.api_key})`; recebe a row de retorno e converte de volta via `LLMConfigMapper.to_entity(row)` antes de retornar; o campo `updated_at` é preenchido pelo `server_default`/`onupdate` do model — **não** é setado manualmente no values
- [ ] Repository **nunca** retorna `LLMConfigModel` — o ponto inteiro de existir é isolar persistência
- [ ] Repository **nunca** chama `session.commit()` — caller (entrypoint) controla transação

**Service `LLMConfigService`**

- [ ] `polaris/llm/service.py::LLMConfigService.__init__(self, session: Session)` — instancia `self._repo = LLMConfigRepository(session)`. Service **não** importa `LLMConfigModel` (verificar: linter custom pode pegar isso, mas no mínimo o `from polaris.db.models...` não aparece em `service.py`)
- [ ] `.load_or_default() -> LLMConfig` — implementa precedência:
  1. `repo.load()` — se retorna `LLMConfig`, é o resultado.
  2. Se `None`: lê `Settings()` (env) → cria `LLMConfig(id=1, provider=settings.llm_provider, model=default_model_for(settings.llm_provider), api_key=settings.llm_api_key, updated_at=datetime.now(UTC))` e **persiste via `repo.save(...)`** antes de retornar (garante que próxima invocação cai no caminho 1).
- [ ] `.save(provider: LLMProvider, model: str, api_key: str) -> LLMConfig` — constrói `LLMConfig(id=1, provider=provider, model=model, api_key=api_key, updated_at=datetime.now(UTC))` e chama `repo.save(...)`. Usa `datetime.now(timezone.utc)` (não `datetime.utcnow`, deprecated)
- [ ] Service **não** filtra por id explicitamente em outros métodos — singleton é id fixo
- [ ] Service **não** comita — a feature 16 (CLI) e os testes integração comitam no entrypoint

**Defaults por provider**

- [ ] `polaris/llm/defaults.py::default_model_for(provider: LLMProvider) -> str` retorna:
  - `LLMProvider.OPENAI → "gpt-4o-mini"`
  - `LLMProvider.ANTHROPIC → "claude-sonnet-4-6"`
  - `LLMProvider.GEMINI → "gemini-2.5-flash"`
- [ ] Função pura, testável; sem branches escondidos. Exhaustividade verificada por unit test (cobertura dos 3 valores do enum)
- [ ] Quando enum `LLMProvider` ganha novo valor (futuro), `default_model_for` levanta `ValueError("no default model for provider {provider}")` — força adicionar default explicitamente

**Tests — domain**

- [ ] `tests/unit/llm/test_llm_config_domain.py::test_llm_config_valid_construction` — instanciar com `id=1, provider=LLMProvider.ANTHROPIC, model="claude-sonnet-4-6", api_key="sk-..."`; sem erro
- [ ] `test_llm_config_id_must_be_one` — `LLMConfig(id=2, ...)` levanta `ValueError`
- [ ] `test_llm_config_model_not_empty` — `model=""` levanta `ValueError`
- [ ] `test_llm_config_api_key_not_empty` — `api_key=""` levanta `ValueError`
- [ ] Sem DB, sem LLM, sem `polaris.db.*` (exceto `polaris.db.enums`) importados nos testes unit

**Tests — defaults**

- [ ] `test_default_model_openai_is_gpt_4o_mini`, `test_default_model_anthropic_is_claude_sonnet_4_6`, `test_default_model_gemini_is_gemini_2_5_flash`
- [ ] Cobre os 3 enum values; teste falhará se `LLMProvider` ganhar valor novo sem cobertura no helper

**Tests — repository (integration, SQLite efêmero)**

- [ ] `test_load_returns_none_when_empty` — DB recém-migrado, sem inserts; `LLMConfigRepository(session).load() is None`
- [ ] `test_save_creates_singleton` — `repo.save(LLMConfig(id=1, provider=ANTHROPIC, model="claude-sonnet-4-6", api_key="k", updated_at=...))`; `session.flush()`; `repo.load()` retorna entidade equivalente (`provider`, `model`, `api_key` iguais); `updated_at` preenchido pelo banco (server_default)
- [ ] `test_save_twice_updates_in_place` — save com chave A; save com chave B; consulta `SELECT COUNT(*) FROM llm_config` retorna `1`; `repo.load().api_key == "B"`; `updated_at` foi alterado (`onupdate`)
- [ ] `test_save_uses_upsert_helper_not_select_then_insert` — patchar `polaris.db.upsert.upsert_returning` para um spy; chamar `repo.save(...)`; assertir spy chamado 1×; assertir que **nenhum** `session.execute(insert(...))` direto foi feito (verificável via inspeção do query log do SQLAlchemy ou monkey-patch em `Session.execute` capturando SQL)
- [ ] `test_repository_returns_entity_not_model` — `result = repo.load()`; `assert isinstance(result, LLMConfig)`; `assert not isinstance(result, LLMConfigModel)` (verifica explicitamente a invariante "Model não vaza")

**Tests — service (integration, SQLite efêmero)**

- [ ] `test_load_or_default_returns_persisted_when_present` — pré-popular row via `repo.save(...)`; `service.load_or_default()` retorna entidade idêntica
- [ ] `test_load_or_default_persists_from_env_when_db_empty` — `monkeypatch.setenv("LLM_PROVIDER", "openai")`, `setenv("LLM_API_KEY", "sk-fake")`; `get_settings.cache_clear()`; DB vazio; `service.load_or_default()` retorna `LLMConfig(provider=OPENAI, model="gpt-4o-mini", api_key="sk-fake", id=1, updated_at=...)`; row foi persistida no DB (próxima `repo.load()` ≠ `None`)
- [ ] `test_load_or_default_idempotent` — chamar 2× quando DB vazio; ambas chamadas retornam entidade equivalente; `SELECT COUNT(*)` continua `1`
- [ ] `test_save_overwrites_existing` — DB com config provider=anthropic; `service.save(LLMProvider.GEMINI, "gemini-2.5-flash", "k2")`; `repo.load()` retorna config com `provider=GEMINI` e `api_key="k2"`
- [ ] `test_save_does_not_commit` — instalar listener em `Session.commit` (count); chamar `service.save(...)`; assertir `commit_count == 0`. (Caller comita.)

**Convenções**

- [ ] `pytest tests/unit/llm tests/integration/llm` passa
- [ ] `ruff check polaris tests` passa
- [ ] `import polaris.llm.domain.llm_config` **não** importa `polaris.db.models` nem `sqlalchemy` (verificável por unit test que faz import isolado e inspeciona `sys.modules` antes/depois)
- [ ] Service `polaris/llm/service.py` **não** contém a string `"LLMConfigModel"` (grep) — só consome via repo
- [ ] Toda escrita passa pelo helper `polaris.db.upsert.upsert_returning` — busca por `session.execute(insert(...))` direto em `polaris/llm/` retorna 0 ocorrências (exceto tests)

---

## Fora do Escopo

- **Wrapper `get_llm()` que consome `LLMConfigService`** — feature [`10_llm_wrapper_multi_provider`](../10_llm_wrapper_multi_provider/spec.md). Esta feature 09 só persiste/recupera config; o consumo real (instanciar `ChatOpenAI`/`ChatAnthropic`/`ChatGoogleGenerativeAI`) é feature 10.
- **CLI `polaris llm show/set-provider/set-model/set-key/test`** — feature [`16_cli_llm_config`](../16_cli_llm_config/spec.md). A feature 16 chama `LLMConfigService.save(...)` e `.load_or_default()`.
- **Cripto at-rest do `api_key`** — fora do MVP por [§7.5.8 Modelo de segurança](../../prd.md#758-modelo-de-segurança). Schema explicitamente: "API key em texto puro (cripto at-rest fora de escopo do MVP)".
- **Tabela de preços `(provider, model)` → `cost_estimate`** — feature [`11_llm_pricing_table`](../11_llm_pricing_table/spec.md). Não confundir com `llm_config`.
- **Healthcheck do provider (`polaris llm test`)** — feature 16; usa LLM real (mockado em CI).
- **Múltiplas configs / perfis** — explicitamente single-user / singleton por [§7.5.7](../../prd.md#757-por-que-single-user-e-não-multi-tenant). Não criar suporte a múltiplas linhas.
- **Renderização do enum `LLMProvider` em camadas externas** — feature 16 / system tools cuidam de apresentação. Esta feature trabalha sempre com o `LLMProvider` enum interno.
- **Migração de schema futura para criptografar `api_key`** — fora do MVP; nota técnica em `.specs/notes.md` ao concluir cobre o caminho.
