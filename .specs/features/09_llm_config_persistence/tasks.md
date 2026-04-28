# Tasks — Feature 09: llm_config_persistence

## Antes de Começar

Leia antes de escrever qualquer linha:

- `.specs/features/09_llm_config_persistence/spec.md` — esta feature
- `CLAUDE.md`:
  - "Camadas — controller / service / domain / repository" — entender DDD em uso aqui
  - "DDD incremental — não cerimonialize" — esta slice é CRUD simples; entidade magra, mas com mapper + repo + service para preservar "Model não vaza"
  - "Upsert é regra"
  - "Notas práticas DDD / Transação / Unit of Work" — service não comita; entrypoint comita
- `.specs/prd.md` [§7.5.6.7 Persistência e precedência de configuração](../../prd.md#7567-persistência-e-precedência-de-configuração) — fonte da regra DB > env > default
- `.specs/prd.md` [§7.4 Integrações externas](../../prd.md#74-integrações-externas) — modelos default por provider (`gpt-4o-mini`, `claude-sonnet-4-6`, `gemini-2.5-flash`)
- `.specs/schema.md` [`llm_config`](../../schema.md#llm_config) — entender a tabela já existente
- `polaris/db/models/llm_config.py` (feature 03) — model SQLAlchemy com `CheckConstraint("id = 1")`
- `polaris/db/mapper.py` (feature 03) — mapper genérico que será subclassado
- `polaris/db/upsert.py` (feature 04) — `upsert_returning` que será consumido pelo repository
- `polaris/db/enums.py` (feature 03) — `LLMProvider` enum
- `polaris/config/settings.py` (feature 01) — `Settings.llm_provider`, `Settings.llm_api_key`
- `polaris/cards/` (slice exemplar concluída — referência viva do padrão DDD; ver `polaris/cards/repository.py`, `polaris/cards/mapper.py`, `polaris/cards/service.py`)
- `tests/integration/conftest.py` (feature 03) — fixture `integration_db_session` e companheiras
- `.specs/state.md` — confirma deps `03`, `04`

Não ler:

- Specs de feature 10/11/12/13/14 — todas dependem desta mas o trabalho aqui é independente.
- Specs de bot/áudio — ortogonais.

---

## Plano de Execução

TDD aplica — entidade tem invariantes (`id == 1`, strings não-vazias), repository tem comportamento determinístico (load None / save creates / save updates), service tem precedência testável. Estrutura em **dois grupos sequenciais**, dado que mapper + repository + service são pequenos e interdependentes — paralelismo gera mais sincronização do que velocidade.

- **Grupo 1 — testes** (sequencial, **pausa para aprovação**): unit (`test_llm_config_domain.py`, `test_defaults.py`) + integration (`test_llm_config_repository.py`, `test_llm_config_service.py`). Pausa.
- **Grupo 2 — implementação** (após aprovação): domain → mapper → repository → service → defaults → re-export em `__init__.py`.

---

### Grupo 1 — Testes (um agente)

**Tarefa:** escrever os 4 arquivos de teste (2 unit + 2 integration) cobrindo todos os critérios do spec — sem implementar nada em `polaris/llm/`. Execução de testes deve falhar com `ImportError` antes da implementação.

1. Criar `tests/unit/llm/__init__.py` e `tests/integration/llm/__init__.py` vazios.

2. `tests/unit/llm/test_llm_config_domain.py`:
   - `test_llm_config_valid_construction` — instancia com `id=1, provider=LLMProvider.ANTHROPIC, model="claude-sonnet-4-6", api_key="sk-fake", updated_at=datetime.now(UTC)`; sem erro; campos preservados.
   - `test_llm_config_id_must_be_one` — `with pytest.raises(ValueError, match="must be 1"):` instanciar com `id=0` e `id=2`.
   - `test_llm_config_model_not_empty` — `with pytest.raises(ValueError, match="model"):` instanciar com `model=""`.
   - `test_llm_config_api_key_not_empty` — `with pytest.raises(ValueError, match="api_key"):` instanciar com `api_key=""`.
   - `test_llm_config_does_not_import_sqlalchemy` — em testes unit, simular import isolado: `import importlib; mod = importlib.import_module("polaris.llm.domain.llm_config")` e assertir `"sqlalchemy" not in {m.split(".")[0] for m in sys.modules}` **após** invalidar caches relevantes. Alternativa robusta: `import polaris.llm.domain.llm_config; assert "sqlalchemy" not in sys.modules` antes de qualquer outro import. (Se inviável por ordem de teste, usar `subprocess` rodando `python -c "import polaris.llm.domain.llm_config; import sys; assert 'sqlalchemy' not in sys.modules"` e assertir exit 0.)

3. `tests/unit/llm/test_defaults.py`:
   - `test_default_model_for_openai` — `default_model_for(LLMProvider.OPENAI) == "gpt-4o-mini"`.
   - `test_default_model_for_anthropic` — `... == "claude-sonnet-4-6"`.
   - `test_default_model_for_gemini` — `... == "gemini-2.5-flash"`.
   - `test_default_model_for_unknown_raises` — usar `enum.Enum` ou criar fake; chamar `default_model_for("foo")` (cast); `with pytest.raises(ValueError, match="no default model")`. Esse teste documenta que o enum não pode crescer silenciosamente.

4. `tests/integration/llm/test_llm_config_repository.py`:
   - Fixture: usar `integration_db_session` da `tests/integration/conftest.py`. Cada teste recebe sessão com schema migrado e tabela vazia.
   - `test_load_returns_none_when_empty` — `LLMConfigRepository(session).load() is None`.
   - `test_save_creates_singleton` — instanciar `LLMConfig(id=1, provider=ANTHROPIC, model="claude-sonnet-4-6", api_key="k", updated_at=datetime.now(UTC))`; `repo.save(cfg)`; `session.flush()`; `repo.load()` retorna entidade equivalente nos campos `id, provider, model, api_key`; `updated_at` preenchido (não-nulo).
   - `test_save_twice_updates_in_place` — chamar save com config A, depois com config B (mesmo id=1, api_key diferente); `session.scalar(select(func.count()).select_from(LLMConfigModel))` retorna `1`; `repo.load().api_key == "B_key"`; `repo.load().updated_at >= save_a_updated_at`.
   - `test_save_uses_upsert_helper_not_select_then_insert` — patchar `polaris.llm.repository.upsert_returning` (após o `from polaris.db.upsert import upsert_returning`) com `MagicMock(side_effect=upsert_returning)`; chamar save; assertir mock chamado 1× com kwargs `conflict_columns=["id"]`. Alternativa direta: monkeypatch.setattr na função e checar `mock.call_count`.
   - `test_repository_returns_entity_not_model` — chamar save + flush + load; `result = repo.load()`; `assert isinstance(result, LLMConfig)`; `assert not isinstance(result, LLMConfigModel)` (importar `LLMConfigModel` apenas no teste).
   - `test_repository_does_not_commit` — instalar event listener em `Session.commit` ou patchar `session.commit` com spy; chamar save; assertir spy `call_count == 0`.

5. `tests/integration/llm/test_llm_config_service.py`:
   - Fixture autouse para limpar `get_settings.cache_clear()` no setup/teardown.
   - `test_load_or_default_returns_persisted_when_present` — pré-popular via `repo.save(LLMConfig(id=1, provider=ANTHROPIC, model="claude-sonnet-4-6", api_key="persisted", updated_at=datetime.now(UTC)))`; `session.flush()`; `cfg = LLMConfigService(session).load_or_default()`; assertir `cfg.api_key == "persisted"`.
   - `test_load_or_default_persists_from_env_when_db_empty` — `monkeypatch.setenv("LLM_PROVIDER", "openai")`, `setenv("LLM_API_KEY", "sk-fake")`, `get_settings.cache_clear()`; DB vazio; `cfg = service.load_or_default()`; assertir `cfg.provider == LLMProvider.OPENAI`, `cfg.model == "gpt-4o-mini"`, `cfg.api_key == "sk-fake"`; assertir que `repo.load()` agora retorna a entidade (foi persistida).
   - `test_load_or_default_idempotent` — DB vazio; chamar `service.load_or_default()` 2×; assertir `select(func.count()).select_from(LLMConfigModel)` retorna `1`; ambas chamadas retornam entidade equivalente.
   - `test_save_overwrites_existing` — pré-popular A; `service.save(LLMProvider.GEMINI, "gemini-2.5-flash", "k2")`; `session.flush()`; `repo.load().provider == GEMINI` e `.api_key == "k2"`.
   - `test_save_does_not_commit` — spy em `session.commit`; `service.save(...)`; assertir 0 commits.
   - `test_service_does_not_import_model` — abrir `polaris/llm/service.py` via `Path.read_text()`; assertir `"LLMConfigModel" not in content` e `"polaris.db.models" not in content`.

6. Convenções dos testes:
   - Unit tests **sem** `integration_db_session`; integration tests **sempre** com.
   - **Não** chamar provider LLM real; nesta feature nem se fala de LangChain — só persistência.
   - `respx` strict mode garante que nenhum outbound HTTP escape (já cabeado em conftest da feature 03/70).
   - Entidades comparadas por igualdade direta (`==`) onde dataclass; campos `updated_at` comparados por proximidade (`abs((a - b).total_seconds()) < 5`) quando vier do banco.

7. **Parar após criar testes.** Aguardar aprovação.

---

### Grupo 2 — Implementação (um agente, após aprovação)

**Tarefa:** implementar os arquivos em `polaris/llm/` na ordem domain → mapper → repository → service → defaults → `__init__.py`, até todos os testes passarem.

1. `polaris/llm/domain/__init__.py` vazio.

2. `polaris/llm/domain/llm_config.py`:
   ```python
   from dataclasses import dataclass
   from datetime import datetime

   from polaris.db.enums import LLMProvider


   @dataclass
   class LLMConfig:
       id: int
       provider: LLMProvider
       model: str
       api_key: str
       updated_at: datetime

       def __post_init__(self) -> None:
           if self.id != 1:
               raise ValueError("LLMConfig.id must be 1 (singleton)")
           if not self.model:
               raise ValueError("LLMConfig.model must not be empty")
           if not self.api_key:
               raise ValueError("LLMConfig.api_key must not be empty")
   ```
   Pure dataclass. Nenhum import de SQLAlchemy ou pydantic.

3. `polaris/llm/mapper.py`:
   ```python
   from polaris.db.mapper import Mapper
   from polaris.db.models.llm_config import LLMConfigModel
   from polaris.llm.domain.llm_config import LLMConfig


   class LLMConfigMapper(Mapper[LLMConfigModel, LLMConfig]):
       model = LLMConfigModel
       entity = LLMConfig
   ```
   O mapper genérico cuida do resto.

4. `polaris/llm/repository.py`:
   ```python
   from sqlalchemy import select
   from sqlalchemy.orm import Session

   from polaris.db.models.llm_config import LLMConfigModel
   from polaris.db.upsert import upsert_returning
   from polaris.llm.domain.llm_config import LLMConfig
   from polaris.llm.mapper import LLMConfigMapper


   class LLMConfigRepository:
       def __init__(self, session: Session) -> None:
           self._session = session

       def load(self) -> LLMConfig | None:
           row = self._session.execute(
               select(LLMConfigModel).where(LLMConfigModel.id == 1)
           ).scalar_one_or_none()
           if row is None:
               return None
           return LLMConfigMapper.to_entity(row)

       def save(self, config: LLMConfig) -> LLMConfig:
           row = upsert_returning(
               self._session,
               LLMConfigModel,
               conflict_columns=["id"],
               values={
                   "id": 1,
                   "provider": config.provider,
                   "model": config.model,
                   "api_key": config.api_key,
               },
           )
           return LLMConfigMapper.to_entity(row)
   ```
   `updated_at` não vai em `values` — server_default/onupdate cuida.

5. `polaris/llm/defaults.py`:
   ```python
   from polaris.db.enums import LLMProvider

   _DEFAULTS: dict[LLMProvider, str] = {
       LLMProvider.OPENAI: "gpt-4o-mini",
       LLMProvider.ANTHROPIC: "claude-sonnet-4-6",
       LLMProvider.GEMINI: "gemini-2.5-flash",
   }


   def default_model_for(provider: LLMProvider) -> str:
       try:
           return _DEFAULTS[provider]
       except KeyError as err:
           raise ValueError(f"no default model for provider {provider}") from err
   ```

6. `polaris/llm/service.py`:
   ```python
   from datetime import datetime, timezone

   from sqlalchemy.orm import Session

   from polaris.config import get_settings
   from polaris.db.enums import LLMProvider
   from polaris.llm.defaults import default_model_for
   from polaris.llm.domain.llm_config import LLMConfig
   from polaris.llm.repository import LLMConfigRepository


   class LLMConfigService:
       def __init__(self, session: Session) -> None:
           self._repo = LLMConfigRepository(session)

       def load_or_default(self) -> LLMConfig:
           existing = self._repo.load()
           if existing is not None:
               return existing
           settings = get_settings()
           bootstrap = LLMConfig(
               id=1,
               provider=settings.llm_provider,
               model=default_model_for(settings.llm_provider),
               api_key=settings.llm_api_key,
               updated_at=datetime.now(timezone.utc),
           )
           return self._repo.save(bootstrap)

       def save(self, provider: LLMProvider, model: str, api_key: str) -> LLMConfig:
           return self._repo.save(
               LLMConfig(
                   id=1,
                   provider=provider,
                   model=model,
                   api_key=api_key,
                   updated_at=datetime.now(timezone.utc),
               )
           )
   ```
   - `Settings.llm_provider` já é `Literal["openai", "anthropic", "gemini"]` — converter para `LLMProvider(settings.llm_provider)` se necessário (verificar tipo: pode já vir como enum se feature 01 fez `Literal` em vez do enum). **Ajustar** com cast: se `settings.llm_provider` é string Literal, usar `LLMProvider(settings.llm_provider)`.

7. `polaris/llm/__init__.py`:
   ```python
   from polaris.llm.defaults import default_model_for
   from polaris.llm.domain.llm_config import LLMConfig
   from polaris.llm.mapper import LLMConfigMapper
   from polaris.llm.repository import LLMConfigRepository
   from polaris.llm.service import LLMConfigService

   __all__ = [
       "LLMConfig",
       "LLMConfigMapper",
       "LLMConfigRepository",
       "LLMConfigService",
       "default_model_for",
   ]
   ```

8. Validar:
   - `pytest tests/unit/llm tests/integration/llm -v` — todos passam.
   - `pytest` — suíte completa continua passando.
   - `ruff check polaris tests` — limpo.
   - Smoke manual: `python -c "from polaris.llm import LLMConfigService, LLMConfig; print(LLMConfig.__dataclass_fields__)"` lista os 5 campos.

**Convenções obrigatórias:**

- Código em inglês.
- **Domain puro**: `polaris/llm/domain/llm_config.py` importa apenas de `polaris.db.enums` (Python puro) e stdlib. Nenhum `sqlalchemy`, `pydantic`, `langchain`.
- **Service não importa Model**: `polaris/llm/service.py` não contém a string `"LLMConfigModel"` nem `"polaris.db.models"`.
- **Repository usa upsert_returning**: nenhuma chamada direta a `session.execute(insert(...))` em `polaris/llm/repository.py`.
- **Sem comentários óbvios**. Sem docstrings em métodos triviais (`load`, `save`).
- `datetime.now(timezone.utc)` (não `datetime.utcnow`).
- Re-export limpo em `__init__.py` — features 10, 16 consomem `from polaris.llm import LLMConfigService` etc.

---

## Condição de Conclusão

- Todos os critérios de aceitação do `spec.md` satisfeitos.
- `pytest tests/unit/llm tests/integration/llm` passa.
- `ruff check polaris tests` passa.
- Atualizar `.specs/state.md`: setar `09_llm_config_persistence` para `concluida`.
- Registrar em `.specs/notes.md` (seção "Decisões de Implementação"):
  - O `Settings.llm_provider` é `Literal[str]` na feature 01, mas a entidade de domínio guarda `LLMProvider` enum — conversão acontece no `LLMConfigService.load_or_default()`. Manter essa fronteira para não vazar `Literal[str]` pra dentro do domínio.
  - `api_key` em texto puro está consciente — nota técnica para revisita pós-MVP por §7.5.8.
