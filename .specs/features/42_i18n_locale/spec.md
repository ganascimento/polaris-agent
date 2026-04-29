# Feature 42 — i18n_locale

## Objetivo

Entregar a **camada de localização** do Polaris (PRD §5.6.4) — o ponto único por onde toda string visível ao usuário (resposta do bot, confirmações inline, mensagens de erro amigáveis, formatter de alertas, formatter de debate) é traduzida do **identificador interno em inglês** para o **idioma de apresentação** (`pt-BR` default ou `en-US`). Sem essa camada cada feature de UX hardcoda strings em pt-BR (como já fazem `bot/handlers/_messages.py` da feature 25 e o catálogo de alertas) e a troca de idioma vira refactor de N módulos. A separação rígida do PRD §5.6.4 é: **representação interna sempre em inglês** (enums, schemas, prompts do LLM, taxonomia, output da CLI, logs, mensagens internas) **vs. apresentação ao usuário** (Telegram), que passa pelo formatter `t(key, **params)` — única função de saída traduzida do sistema.

A feature entrega:

1. **Persistência do locale.** O valor ativo é singleton lido em runtime — fonte primária é tabela própria (gap em `schema.md`; criar `locale_config` análogo a `llm_config`); fallback bootstrap é a env `LOCALE`.
2. **Estrutura de catálogos.** `polaris/i18n/locales/pt-BR.json` e `polaris/i18n/locales/en-US.json` — JSONs flat, chaves em `snake_case`, valores em prosa do idioma. Camadas 1+2 do PRD §5.6.4 cobertas no MVP: (1) **taxonomia** (`category.housing` → "Moradia"/"Housing") + subcategorias de assinatura; (2) **mensagens canônicas** já hardcoded em `bot/handlers/_messages.py`.
3. **API de tradução `t(key, locale=None, **params)`.** Single-entry function que retorna a string traduzida com placeholder substitution (ex.: `t("ingestion.summary", count=3)` → `"Importei 3 itens."`); falha amigável (loga warning, devolve a key) quando a chave não existe — nunca levanta no caminho quente do bot.
4. **CLI `polaris locale show/set <locale>`.** Espelha o padrão das features 15 e 16 (`users` / `llm`): `show` imprime o locale ativo + fonte (DB | env | default); `set` valida contra `{pt-BR, en-US}`, persiste em `locale_config`, retorna confirmação. CLI output **em inglês** (não traduzido — convenção CLI da feature 16).
5. **Migração das strings já hardcoded** em `bot/handlers/_messages.py` para o catálogo, fazendo `_messages.py` virar wrapper fino sobre `t()` (preserva os call sites de feature 25; testes continuam passando).
6. **Bootstrap pré-popula `locale_config`** com `LOCALE` da env (default `pt-BR`) na primeira leitura — mesmo padrão de feature 09 (`LLMConfigService.load_or_default()`).

Decisões deliberadas:

- **`locale_config` em tabela nova, não em `llm_config`.** PRD §7.5.6.7 cita "Locale, alert_config, market_rate: tabelas próprias respectivas" — locale é configuração administrativa de runtime, igual a `llm_config`. Singleton (PK `id=1`), 1 coluna `locale: str`, 1 `updated_at`. Migração `0004_locale_config`.
- **JSONs em `polaris/i18n/locales/`, não em `i18n/` no repo root.** Ficar dentro do pacote permite distribuir via `importlib.resources` sem depender de path relativo (cwd-independent — convenção lembrada na feature 02 sobre `alembic.ini`). Em runtime, `_load_catalog(locale)` faz `importlib.resources.files("polaris.i18n.locales").joinpath(f"{locale}.json").read_text()`.
- **Catálogo flat com namespacing por dot-path nas keys.** Exemplos: `category.housing`, `subscription_subcategory.streaming`, `bot.unknown_file`, `bot.ingestion_summary`, `cli.locale.set_ok`. Evita estruturas aninhadas que complicam o lookup; dot-path nas keys é o padrão de gettext-like sem precisar do gettext.
- **Camadas 1+2 do PRD §5.6.4 no MVP.** Camada 1 (dados fixos): 11 categorias da taxonomia + 6 subcategorias de assinatura. Camada 2 (templates): cobre o que `bot/handlers/_messages.py` já hardcoda (rejeição de PDF-imagem, ingestão concluída/parcial/falha, ambíguos, dedup). Templates de **alerta** ficam **fora** desta feature (feature 48 `alert_formatter_llm` e a camada de alerta dispatcher consome a mesma `t()` quando aterrissarem). Texto dinâmico de debate (feature 64) também consome `t()` ao chegar.
- **Placeholder substitution via `str.format_map`.** `t("bot.ingestion_summary", count=3, total_value="R$ 1.500,00")` → `"Importei {count} itens; total {total_value}."` formatado. Catálogo inclui a string com placeholders nomeados; `format_map` ignora chaves extras passadas mas levanta `KeyError` se faltar — capturamos e devolvemos a key + log warning (resiliente em runtime).
- **`t()` aceita `locale=None`** → resolve via `LocaleService.current()` (lê de DB, fallback env, fallback default `pt-BR`). Caller pode forçar locale explícito (testes; futuro multi-user).
- **Cache em memória de catálogo carregado.** `_CATALOG_CACHE: dict[str, dict[str, str]]` — primeiro `t()` em runtime carrega o JSON. TTL infinito (catálogo só muda em re-deploy). Em testes, fixture autouse limpa o cache.
- **Output da CLI fica em inglês.** Confirma a convenção da feature 16 — CLI é admin tooling, não UX do usuário final. Strings hardcoded como `"Locale set to {locale}."`. Nunca passa por `t()`.
- **Logs e prompts do LLM nunca passam por `t()`.** PRD §5.6.4 explicita. CLAUDE.md "Mensagens em inglês" no logging.
- **Fallback graceful em chave ausente.** `t("bot.does_not_exist")` → loga `WARNING("i18n key not found: bot.does_not_exist (locale=pt-BR)")` e retorna `"bot.does_not_exist"` (a própria key). Nunca quebra o caminho quente. Em testes, podemos elevar pra exception via flag `_strict_mode=True` na fixture.
- **Migração das mensagens existentes em `bot/handlers/_messages.py`.** Feature 25 hardcodou mensagens em pt-BR (notes.md feature 25). Esta feature 42 substitui cada call site por `t("bot.<key>", **params)`; o conteúdo das mensagens move pro `pt-BR.json`. `_messages.py` vira fino com helpers `format_X(...)` chamando `t(...)`. Sem mudança de comportamento em pt-BR; en-US fica igualmente populado. Feature 25 tests continuam passando (fixture autouse usa locale `pt-BR`).
- **`current()` não comita em rotas hot.** Singleton pattern do `LocaleConfigService.load_or_default()` espelha feature 09: bootstrap (DB vazio) persiste 1x; depois é só leitura. Service não comita; entrypoint owns UoW (CLAUDE.md).

Esta feature **não** entrega: catálogo de alertas traduzidos (feature 48 acopla alerts → i18n quando chegar), formatter LLM do debate (feature 64 acopla), suporte a fallback hierárquico (chave ausente em pt-BR caindo em en-US — não compensa pro MVP), pluralização (cada key plural tem própria entrada).

Destrava: feature 25 (refactor para usar `t()`), feature 47 (catálogo de alertas usa `t()` ao montar payloads), feature 48 (formatter consome `t()` em vez de hardcode), feature 64 (debate formatter pt-BR/en-US), futuras tools que respondem ao usuário no chat (todas via `t()`).

---

## Referência nos Specs

- CLAUDE.md: "Convenções de código" — código em inglês, **texto pro usuário em pt-BR/en-US via camada `i18n/`**; "Stack" — Pydantic v2 / SQLAlchemy 2.x; "DDD incremental" — `i18n/` é orchestration/adapter sem `domain/`; "Testes" — unit sem DB
- prd.md: [§5.6.4 Localização (i18n)](../../prd.md#564-localização-i18n) — separação interno/apresentação, camadas 1/2/3, JSONs por locale; [§7.5.6.3 Localização](../../prd.md#7563-localização) — comandos `locale show/set`; [§7.5.2](../../prd.md#752-configuração-env-vars) — env `LOCALE`
- schema.md: `llm_config` (modelo do singleton); **gap**: `locale_config` precisa ser adicionada
- tools.md: §6.6 grupo `system` — `get_locale`/`set_locale` consomem o service desta feature 42 (implementação dos tools acontece em feature 39)
- use_cases.md: §1 ("Configurar `LOCALE` (`pt-BR` default ou `en-US`) via env"); §9 ("`polaris locale show/set`"); §12 ("Default `pt-BR`; alternativa `en-US`")

---

## Arquivos Envolvidos

**Criar:**

- `polaris/i18n/locales/pt-BR.json` — catálogo pt-BR. Camadas 1+2:
  - `category.housing` → `"Moradia"`, `category.food` → `"Alimentação"`, etc. (11 entradas, exatamente as keys do `TransactionCategory` enum da feature 28)
  - `subscription_subcategory.streaming` → `"Streaming"`, ... (6 entradas)
  - `bot.unknown_file` → `"Não identifiquei esse tipo de arquivo. Esperava planilha de gastos fixos, fatura PDF ou extrato."` (e assemelhados — copiar dos textos hardcoded em `polaris/bot/handlers/_messages.py` da feature 25)
  - Estrutura completa documentada na seção "Catálogo de chaves" abaixo
- `polaris/i18n/locales/en-US.json` — mesmas chaves traduzidas para inglês americano
- `polaris/i18n/translator.py`:
  - `def t(key: str, locale: str | None = None, **params: object) -> str` — função pública
  - `def _load_catalog(locale: str) -> dict[str, str]` — usa `importlib.resources`
  - `_CATALOG_CACHE: dict[str, dict[str, str]] = {}` (module-level)
  - `_DEFAULT_LOCALE = "pt-BR"`
  - `SUPPORTED_LOCALES = frozenset({"pt-BR", "en-US"})`
- `polaris/i18n/domain/locale_config.py`:
  - dataclass `LocaleConfig(locale: str, updated_at: datetime)` — entidade singleton; `__post_init__` valida `locale in SUPPORTED_LOCALES`
- `polaris/i18n/repository.py`:
  - `LocaleConfigRepository(session)` com `load() -> LocaleConfig | None` e `save(config: LocaleConfig)` — espelha `LLMConfigRepository` (feature 09)
  - Usa `upsert` por `id=1` (singleton); `updated_at` passado em `values` (notes.md feature 09 — preserva precisão)
- `polaris/i18n/mapper.py`:
  - `LocaleConfigMapper(Mapper[LocaleConfigModel, LocaleConfig])` — pequeno, 2 colunas
- `polaris/i18n/service.py`:
  - `LocaleConfigService(session, settings=None)` com:
    - `current() -> str` — lê DB; se vazio, bootstrap a partir de `Settings.locale` (env), persiste, retorna o valor
    - `set(locale: str) -> None` — valida em `SUPPORTED_LOCALES`, persiste via repo
    - `load_or_default() -> LocaleConfig` — bootstrap (mesmo padrão de feature 09)
- `polaris/db/models/locale_config.py`:
  - `LocaleConfigModel`: `id: Mapped[int] = mapped_column(primary_key=True)` (default 1, com check constraint singleton), `locale: Mapped[str]`, `updated_at: Mapped[datetime]`
- `polaris/cli/locale.py`:
  - `locale_app = typer.Typer(help="Locale configuration commands.")`
  - `locale show` → imprime `"locale: <value> (source: db | env | default)"`
  - `locale set <locale>` → persiste via service, imprime `"Locale set to <locale>."`; falha com `typer.BadParameter` se locale inválido
- `migrations/versions/0004_locale_config.py`:
  - `op.create_table("locale_config", ...)` com `CheckConstraint("id = 1")` ou `PrimaryKeyConstraint("id")` reforçado por insert de bootstrap
  - **Não fazer** `op.execute("INSERT INTO locale_config ...")` na migration — bootstrap acontece via `LocaleConfigService.load_or_default()` (lazy). Migration cria a tabela vazia
- `tests/unit/i18n/__init__.py`
- `tests/unit/i18n/test_translator.py` — `t()` resolve key, faz format_map, lida com chave ausente, troca de locale
- `tests/unit/i18n/test_locale_validation.py` — domain entity valida `locale` em SUPPORTED_LOCALES
- `tests/integration/i18n/__init__.py`
- `tests/integration/i18n/test_locale_config_persistence.py` — service round-trip + bootstrap a partir de env
- `tests/integration/i18n/test_locale_migration.py` — migration cria tabela; `compare_metadata` zero-diff
- `tests/integration/cli/test_cli_locale.py` — `polaris locale show/set` end-to-end

**Modificar:**

- `polaris/i18n/__init__.py`:
  - Re-exportar `t`, `LocaleConfigService`, `LocaleConfig`, `SUPPORTED_LOCALES`
- `polaris/cli/main.py`:
  - Adicionar `app.add_typer(locale_app, name="locale")` (após `users` e `llm`)
  - **Subcomando admin não dispara `run_startup_migrations`** (notes.md feature 15) — `locale show/set` segue mesma convenção
- `polaris/bot/handlers/_messages.py`:
  - Substituir cada string hardcoded em pt-BR por chamada a `t("bot.<key>", **params)`
  - Funções helper continuam (preservam call sites de `file_handler.py`/`callback_handler.py`)
- `polaris/config/settings.py`:
  - Garantir que `Settings.locale: str = "pt-BR"` exista (env `LOCALE`); validador `_validate_locale` rejeita valores fora de `SUPPORTED_LOCALES`
- `polaris/db/models/__init__.py`:
  - Adicionar import + re-export de `LocaleConfigModel` se houver convenção de listar models
- `migrations/versions/0001_initial_schema.py`:
  - Adicionar `"locale_config"` em `_COLUMNS_ADDED_LATER` se necessário (notes.md feature 28 — pattern de strip do snapshot inicial)
  - **Provavelmente desnecessário** porque a tabela toda nasce na 0004; `_COLUMNS_ADDED_LATER` é pra colunas adicionadas a tabelas existentes. Verificar antes de mexer

**Não modificar:**

- `polaris/i18n/locales/*.json` depois de criados via i18n key sem coordenação — JSONs são contrato com testes
- Logs em `loguru` — convenção CLAUDE.md, sempre inglês
- Output da CLI da feature 16 (`polaris llm show`) — segue inglês

---

## Catálogo de chaves (camadas 1+2 do MVP)

**Camada 1 — dados fixos:**

```
category.housing                   "Moradia"           / "Housing"
category.food                      "Alimentação"       / "Food"
category.transport                 "Transporte"        / "Transport"
category.health                    "Saúde"             / "Health"
category.education                 "Educação"          / "Education"
category.leisure_and_personal      "Lazer e pessoal"   / "Leisure & personal"
category.subscriptions             "Assinaturas"       / "Subscriptions"
category.debt_and_interest         "Dívidas e juros"   / "Debt & interest"
category.income                    "Entrada"           / "Income"
category.investments               "Investimentos"     / "Investments"
category.other                     "Outro"             / "Other"

subscription_subcategory.streaming     "Streaming"
subscription_subcategory.gym           "Academia"          / "Gym"
subscription_subcategory.saas          "SaaS"
subscription_subcategory.news          "Notícias"          / "News"
subscription_subcategory.app_subscription  "Aplicativo"    / "App subscription"
subscription_subcategory.other         "Outra"             / "Other"
```

**Camada 2 — templates / mensagens canônicas:**

A lista **mínima** vem dos textos hardcoded em `polaris/bot/handlers/_messages.py` (feature 25). Auditar o arquivo no momento da implementação e mover cada string. Exemplos:

```
bot.unknown_file
bot.pdf_image_rejected
bot.ingestion_started
bot.ingestion_summary           "Importei {count} itens (R$ {total_value} no total)."
bot.ingestion_partial           "Ingestão parcial: {parsed} OK, {flagged} para revisar."
bot.ingestion_failed            "Falhou: {reason}."
bot.dedup_dropped               "{count} itens já estavam registrados — pulei."
bot.confirm_match_template
bot.confirm_match_purchase
bot.confirm_card_pick
bot.confirm_no_match
bot.session_expired             "Faz {minutes} min que aguardo sua resposta sobre {context}. Vou encerrar essa pendência — quando quiser retomar, é só pedir."
bot.idempotency_already_handled "Essa ação já foi processada."
bot.budget_exceeded             "Atingi o teto de gasto com LLM esse mês (R$ {spent} de R$ {limit}). Reseta no dia 1."
bot.tool_failed                 "Não consegui executar essa ação ({tool}). Motivo: {message}."
bot.confirm_tool                "Você quer mesmo {description}? (sim / não)"
bot.confirm_yes_or_no           "Não entendi — sim ou não?"
bot.tool_cancelled              "Beleza, cancelei essa ação."
bot.internal_error              "Tive um erro interno; tente de novo em instantes."
bot.group_not_implemented       "Essa categoria de ação ({group}) ainda está em desenvolvimento."
```

Nomes finais saem do refactor de `_messages.py`. Convenção: namespaces `bot.`, `category.`, `subscription_subcategory.` no MVP; `alert.`, `debate.` aterrissam com features 47 e 64.

---

## Critérios de Aceitação

**Persistência (`locale_config`)**

- [ ] Migration `0004_locale_config` cria a tabela com `id INT PK`, `locale TEXT NOT NULL`, `updated_at TIMESTAMPTZ NOT NULL`
- [ ] Constraint singleton: PK fixa em 1 (via `op.create_table` + `Index` único; ou `CheckConstraint("id = 1")`)
- [ ] `LocaleConfigModel` em `polaris/db/models/locale_config.py` com `Mapped[...]` + `mapped_column`
- [ ] `compare_metadata` retorna diff vazio (drift check)
- [ ] `LocaleConfigRepository.save` usa `upsert` por `id=1`; `updated_at` passado em `values` (precisão monotônica — notes.md feature 09)
- [ ] `LocaleConfigService.load_or_default()` retorna entidade existente; se vazio, persiste com `locale=Settings.locale` (default `pt-BR`); padrão `owns_session` aplicado quando service abre sessão própria

**API `t()`**

- [ ] `t("category.housing")` retorna `"Moradia"` quando locale ativo é `pt-BR`
- [ ] `t("category.housing", locale="en-US")` retorna `"Housing"`
- [ ] `t("bot.ingestion_summary", count=3, total_value="1.500,00")` retorna a string formatada com placeholders substituídos
- [ ] `t("does.not.exist")` loga `WARNING` e retorna `"does.not.exist"` (a própria key) — não levanta
- [ ] Placeholder ausente (`t("bot.ingestion_summary")` sem `count`) loga `WARNING` e retorna a string sem-substituição (graceful)
- [ ] `t()` sem `locale=` resolve via `LocaleConfigService.current()`
- [ ] Cache de catálogo (`_CATALOG_CACHE`) carrega o JSON 1x por locale; chamadas seguintes leem do dict
- [ ] Catálogo `pt-BR.json` tem **exatamente** 11 entradas `category.*` e **exatamente** 6 entradas `subscription_subcategory.*`
- [ ] Catálogo inclui as mensagens canônicas consumidas pelo orquestrador da feature 33: `bot.tool_failed`, `bot.confirm_tool`, `bot.confirm_yes_or_no`, `bot.tool_cancelled`, `bot.internal_error`, `bot.group_not_implemented`, além de `bot.budget_exceeded`
- [ ] Catálogo `en-US.json` tem o mesmo conjunto de chaves do `pt-BR.json` (set equality) — diff de chaves entre locales é **0**

**CLI `polaris locale`**

- [ ] `polaris locale show` imprime `"locale: pt-BR (source: db|env|default)"` em inglês — sem `t()`
- [ ] `polaris locale set pt-BR` persiste em `locale_config` e imprime `"Locale set to pt-BR."`
- [ ] `polaris locale set en-US` persiste e imprime `"Locale set to en-US."`
- [ ] `polaris locale set fr-FR` falha com `typer.BadParameter("Unsupported locale: fr-FR. Supported: pt-BR, en-US.")` — exit code != 0
- [ ] `polaris locale show` em DB vazio imprime `"locale: pt-BR (source: env)"` ou `(source: default)` se a env também estiver vazia (`env_ignore_empty` da feature 01) — não cria a linha (read-only)
- [ ] `polaris locale set` cria a linha quando vazio
- [ ] Subcomando `locale` não dispara `run_startup_migrations` (CLI admin convention)

**Refactor de `bot/handlers/_messages.py`**

- [ ] Cada string em pt-BR pré-existente hoje é movida pro `pt-BR.json` com chave `bot.<nome>` correspondente
- [ ] Funções helper de `_messages.py` chamam `t("bot.<key>", **params)`; os call sites em `file_handler.py` e `callback_handler.py` continuam idênticos
- [ ] **Tests da feature 25** continuam passando sem alteração (fixture autouse usa `locale=pt-BR`)
- [ ] **Cada chave migrada tem entrada** em `pt-BR.json` E em `en-US.json`

**Tests (unit)**

- [ ] `test_t_resolves_category_pt_br`
- [ ] `test_t_resolves_category_en_us`
- [ ] `test_t_substitutes_named_placeholders`
- [ ] `test_t_returns_key_when_missing`
- [ ] `test_t_returns_string_when_param_missing`
- [ ] `test_t_uses_current_locale_when_locale_arg_omitted`
- [ ] `test_catalog_cache_loads_once_per_locale`
- [ ] `test_pt_br_and_en_us_have_same_keys` — set equality
- [ ] `test_pt_br_has_11_category_keys`
- [ ] `test_pt_br_has_6_subscription_subcategory_keys`
- [ ] `test_locale_config_post_init_rejects_unsupported`

**Tests (integration)**

- [ ] `test_locale_config_table_exists` — `inspect(engine).get_table_names()` inclui `locale_config`
- [ ] `test_locale_config_singleton_constraint` — segundo insert com `id=1` falha com `IntegrityError`
- [ ] `test_locale_service_bootstraps_from_env` — DB vazio + `LOCALE=en-US` → `current()` retorna `"en-US"` E persiste a linha
- [ ] `test_locale_service_persists_set` — `service.set("en-US")` → `current()` lê do DB
- [ ] `test_alembic_drift_after_0004` — `compare_metadata` retorna diff vazio
- [ ] `test_cli_locale_show_default` — em DB vazio, sem env, imprime `"locale: pt-BR (source: default)"`
- [ ] `test_cli_locale_show_after_set` — `set en-US` → `show` imprime `"locale: en-US (source: db)"`
- [ ] `test_cli_locale_set_invalid` — `set fr-FR` → exit code != 0
- [ ] `test_cli_locale_does_not_run_migrations` — patch em `run_startup_migrations` confirma que **não** é chamado pelo `locale show`/`set`

**Convenções**

- [ ] Catálogo + service + CLI **em inglês** internamente; valores dos JSONs são as únicas strings traduzidas
- [ ] `loguru` para tudo; `WARNING` em chave ausente / placeholder ausente — sem `print`
- [ ] Migration usa `op.create_table` (não `Base.metadata.create_all`)
- [ ] `pyproject.toml` lista o package data dos `*.json` de `polaris/i18n/locales/` para que o sdist/wheel + Docker copy funcionem
- [ ] `ruff check polaris tests migrations` passa
- [ ] `pytest` (suíte completa) passa

---

## Fora do Escopo

- **Catálogo de mensagens de alerta** — feature [`47_alert_catalog_rules`](../47_alert_catalog_rules/spec.md) e [`48_alert_formatter_llm`](../48_alert_formatter_llm/spec.md). Quando aterrissarem, consomem `t("alert.<id>", **payload)` e adicionam as chaves nos JSONs.
- **Formatter de debate** — feature [`64_debate_formatter`](../64_debate_formatter/spec.md). Adiciona chaves `debate.<role>.summary`, `debate.weights_applied`, etc.
- **Tools `get_locale` / `set_locale`** — feature [`39_tools_system`](../39_tools_system/spec.md). Esta feature 42 entrega o **service**; a tool é wrapper fino sobre `LocaleConfigService`.
- **Pluralização** ("1 item" vs. "2 itens"). MVP usa chaves separadas (`bot.item_count_one` vs. `bot.item_count_other`) só onde for necessário; ICU MessageFormat fica fora.
- **Fallback hierárquico** — chave ausente em `pt-BR` → tenta `en-US`. Não compensa: todas as chaves devem existir em ambos os locales (test enforce isso).
- **Locale per-user** — multi-user vai exigir join de `telegram_user_id` → preferência. Single-user MVP: 1 locale global.
- **Adicionar locale 3** (es-ES, etc.). Adicionar entry no `SUPPORTED_LOCALES` + criar JSON. Sem código novo no service.
- **i18n da CLI / dos logs / dos prompts do LLM**. PRD §5.6.4 explicita que ficam em inglês hardcoded — convenção mantida.
- **Tradução automática via LLM** — escapa o princípio "LLM opera em inglês interno". Tradução é estática nos JSONs.
- **Migração de Layer 3 do PRD §5.6.4** ("debate dinâmico"). Aterrissa quando o formatter de debate (feature 64) for implementado — o formatter LLM gera prosa direta no idioma do `current_locale`; `t()` cuida só dos templates fixos.
- **Persistência das traduções no banco** (em vez de JSON). JSON estático é o padrão; trocar pra DB é overkill no MVP.
