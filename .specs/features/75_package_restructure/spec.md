# Feature 75 — package_restructure

## Objetivo

Reorganizar o pacote `polaris/` em **três níveis claros** — `entrypoints/`, `infra/` e **slices flat** — sem alterar comportamento. Esta é a **primeira feature pós-MVP** e deve ser a primeira a entrar antes que novas integrações (Google Calendar/Drive/Gmail, automações e futuro frontend admin) inflem ainda mais o pacote.

A motivação prática:

1. **Identificar onde está cada categoria de código fica claro de fora.** Hoje há 23 diretórios irmãos sob `polaris/`, misturando entrypoints (`bot`, `cli`, `scheduler`), adapters de infraestrutura (`db`, `llm`, `audio`, `i18n`, `observability`, `config`) e slices de domínio (`cards`, `expenses`, `debate`, ...). A estrutura plana funciona enquanto o número é pequeno; com integrações Google e frontend chegando, a barreira de entrada pra um leitor novo cresce rápido.
2. **Casa óbvia para integrações externas futuras.** Google Calendar/Drive/Gmail e automações são adapters: vão sob `polaris/infra/integrations/<provider>/`. Hoje não há onde colocá-los sem poluir mais a raiz.
3. **Custo só cresce.** Refactor mecânico sobre ~24 pacotes e centenas de imports; quanto mais código entrar antes, maior o blast radius.

A feature **não** muda nenhuma regra de negócio, schema, prompts, comportamento de tools, fluxo de debate, ou contratos de I/O. **Só path.** Critério forte: a suíte completa deve passar idêntica antes/depois.

A feature **não inclui** a integração com Google nem o frontend — apenas prepara terreno (cria `polaris/infra/integrations/` vazio com `__init__.py` se útil; ou deixa para criar quando a feature respectiva entrar). Decisão fica em "Critérios de Aceitação".

---

## Referência nos Specs

- `CLAUDE.md`:
  - "Estrutura de pastas desejada" — **será atualizada** por esta feature
  - "Camadas — controller / service / domain / repository" — **mantém-se** (regra de fronteira não muda; só o caminho de imports)
  - "Convenções de código" — `snake_case`, ruff, regras existentes — sem mudança
  - "Notas práticas DDD" — slices ricas (`debate`, `cards`, `expenses`, `forecasts`) seguem flat (não vão sob `polaris/domain/`)
- `.specs/notes.md`:
  - "Imports lazy entre slices" — continua valendo após restructure
  - "Subcomandos administrativos da CLI não disparam `run_startup_migrations`" — caminho do CLI muda, mas a regra é a mesma
  - "**Sempre lookup tardio via `from polaris.db import engine as _engine_module`**" — vira `from polaris.infra.db import engine as _engine_module` (anotar nova convenção em `notes.md` após implementação)
- `prd.md`, `schema.md`, `tools.md`, `use_cases.md`: — não aplicam (feature é estrutural)

---

## Layout Final

```
polaris/
├── entrypoints/
│   ├── bot/                   # Telegram I/O (handlers, gateway, send_message)
│   ├── cli/                   # Typer app + subcomandos administrativos
│   └── scheduler/             # APScheduler in-process + jobs cron
├── infra/
│   ├── audio/                 # faster-whisper (STT local)
│   ├── config/                # Settings (BaseSettings) + get_settings
│   ├── db/                    # Persistência (engine, models, mapper genérico, upsert, startup)
│   ├── i18n/                  # Camada de tradução (pt-BR / en-US)
│   ├── llm/                   # Wrapper get_llm(), structured_output, budget gate, llm_usage
│   ├── observability/         # Logging (loguru) + redaction
│   └── integrations/          # vazio neste PR; futuro: google_calendar, google_drive, gmail
├── alerts/                    # slice
├── cards/                     # slice DDD rica
├── classification/            # slice (orchestration/adapter)
├── conversation/              # slice
├── debate/                    # slice DDD rica
├── expenses/                  # slice DDD rica
├── forecasts/                 # slice DDD rica
├── ingestion/                 # slice (orchestration/adapter)
├── market/                    # slice (CRUD)
├── profile/                   # slice (CRUD)
├── schemas/                   # cross-cutting Pydantic schemas (flat — não é infra nem slice)
├── tools/                     # LLM-facing API surface — function-calling registry
└── users/                     # slice (CRUD)
```

### Por que `tools/` fica flat (não em entrypoints/, não em infra/)

`tools/` é a **API que o LLM consome durante o turno de conversação**. Não é entrypoint — ninguém de fora bate ali; quem chama é o orchestrator de `conversation/`, que está dentro do mesmo processo, durante o tool-use loop do LangChain. Não é infra — não envolve sistema externo; expõe **services internos** do próprio Polaris para o LLM. É uma "API surface" sui generis. Manter flat ao lado dos slices mantém o módulo encontrável (`polaris/tools/expenses.py`) e permite que ele importe livremente de qualquer slice sem invariante de "infra não conhece domínio".

### Por que `schemas/` fica flat

`schemas/` é cross-cutting Pydantic schemas (DTOs de fronteira reutilizáveis entre slices). Não é infra (não wrappa sistema externo) e não é domínio (Pydantic não é o domain). Fica flat como sibling dos slices.

### Por que slices ficam flat (não sob `polaris/domain/`)

Os próprios slices (`cards`, `expenses`, `debate`, ...) já carregam **internamente** seu `domain/` (entidades puras, value objects, domain services), `service.py`, `repository.py`, `mapper.py`. Sufixá-los como `polaris/domain/cards/...` adiciona um nível de path sem clarificar nada — `polaris/cards/` já é um bounded context. CLAUDE.md "Camadas" continua sendo a referência de "onde mora a regra de negócio" (resposta: dentro do `<slice>/domain/`).

### `polaris/infra/integrations/` neste PR

**Decisão recomendada:** criar `polaris/infra/integrations/__init__.py` vazio neste PR (custo zero, evita dúvida quando a primeira integração Google chegar). Se preferível adiar, deletar e criar no PR da feature respectiva — sem dívida. Decidir no momento da implementação; ambas as opções são aceitáveis.

---

## Arquivos Envolvidos

**Operações de mover (git mv):**

| De | Para |
|---|---|
| `polaris/bot/` | `polaris/entrypoints/bot/` |
| `polaris/cli/` | `polaris/entrypoints/cli/` |
| `polaris/scheduler/` | `polaris/entrypoints/scheduler/` |
| `polaris/audio/` | `polaris/infra/audio/` |
| `polaris/config/` | `polaris/infra/config/` |
| `polaris/db/` | `polaris/infra/db/` |
| `polaris/i18n/` | `polaris/infra/i18n/` |
| `polaris/llm/` | `polaris/infra/llm/` |
| `polaris/observability/` | `polaris/infra/observability/` |

**Não movem (ficam flat):**

`alerts/`, `cards/`, `classification/`, `conversation/`, `debate/`, `expenses/`, `forecasts/`, `ingestion/`, `market/`, `profile/`, `schemas/`, `tools/`, `users/`.

**Criar:**

- `polaris/entrypoints/__init__.py` (vazio)
- `polaris/infra/__init__.py` (vazio)
- `polaris/infra/integrations/__init__.py` (vazio, ou ver decisão acima)

**Modificar:**

- `pyproject.toml` — entry point `polaris = "polaris.cli.main:app"` → `polaris = "polaris.entrypoints.cli.main:app"`. Verificar se há outros entry points (scripts, plugins).
- `migrations/env.py` — `from polaris.config import ...` → `from polaris.infra.config import ...`; `from polaris.db import models` → `from polaris.infra.db import models`; `from polaris.db.base import Base` → `from polaris.infra.db.base import Base`.
- `alembic.ini` — verificar se referencia algum path em código (default `script_location = migrations` não muda).
- **Todos os imports** em `polaris/` e `tests/` que tocam:
  - `polaris.bot.*` → `polaris.entrypoints.bot.*`
  - `polaris.cli.*` → `polaris.entrypoints.cli.*`
  - `polaris.scheduler.*` → `polaris.entrypoints.scheduler.*`
  - `polaris.audio.*` → `polaris.infra.audio.*`
  - `polaris.config.*` → `polaris.infra.config.*`
  - `polaris.db.*` → `polaris.infra.db.*`
  - `polaris.i18n.*` → `polaris.infra.i18n.*`
  - `polaris.llm.*` → `polaris.infra.llm.*`
  - `polaris.observability.*` → `polaris.infra.observability.*`
- `Dockerfile` — verificar `CMD`/`ENTRYPOINT` se referenciam paths Python (geralmente apenas `polaris run`, que vem do entry point do `pyproject.toml`; sem mudança de path direto).
- `docker-compose.yml` — idem.
- `CLAUDE.md` — atualizar a seção "Estrutura de pastas desejada" com o novo layout. **Esta atualização é parte da feature** e fica registrada no commit da restructure.
- `.specs/notes.md` — atualizar a anotação sobre `_engine_module` para refletir `polaris.infra.db`.
- `.specs/state.md` — adicionar linha de feature 75 e mover convenção "(00-74)" → "(00-75)".
- Strings dinâmicas (importação por `import_module`, paths em prompts/system messages, etc.) — auditar via grep.

**Não modificar:**

- `polaris/<slice>/` — nenhum arquivo dentro dos slices muda.
- `polaris/tools/` — nenhuma mudança.
- `polaris/schemas/` — nenhuma mudança.
- `migrations/versions/*.py` — revisões existentes não importam de paths que se movem (seedam por `op.create_table` direto). Confirmar via grep.
- `tests/` (conteúdo) — só os imports atualizam; **nenhum teste muda lógica**.

---

## Critérios de Aceitação

**Estrutura final**

- [ ] Layout sob `polaris/` bate exatamente com a árvore acima ("Layout Final").
- [ ] `polaris/entrypoints/` contém `bot/`, `cli/`, `scheduler/` e mais nada (além de `__init__.py`).
- [ ] `polaris/infra/` contém `audio/`, `config/`, `db/`, `i18n/`, `llm/`, `observability/` e (decisão pendente) `integrations/`.
- [ ] Slices flat permanecem: `alerts/`, `cards/`, `classification/`, `conversation/`, `debate/`, `expenses/`, `forecasts/`, `ingestion/`, `market/`, `profile/`, `schemas/`, `tools/`, `users/`.

**Imports e entry points**

- [ ] `pyproject.toml` aponta `polaris = "polaris.entrypoints.cli.main:app"`.
- [ ] `pip install -e .[dev]` passa sem erro.
- [ ] `.venv/bin/polaris --help` funciona (entry point CLI).
- [ ] `migrations/env.py` importa de `polaris.infra.db` e `polaris.infra.config`.
- [ ] `alembic upgrade head` funciona sobre SQLite efêmero (validado pelos testes de migration existentes).
- [ ] **Nenhum import remanescente** das formas antigas em `polaris/` ou `tests/`. Verificação: `grep -rn "from polaris\\.\\(bot\\|cli\\|scheduler\\|audio\\|config\\|db\\|i18n\\|llm\\|observability\\)" polaris tests` retorna **vazio**.
- [ ] Strings dinâmicas (Typer apps via `import_module`, paths em prompts) auditadas e atualizadas.

**Comportamento (regressão)**

- [ ] **`pytest -q --maxfail=1` continua passando integralmente** — mesmos 1925+ tests, zero falhas, zero novos skips.
- [ ] **`ruff check polaris tests`** limpo.
- [ ] **`ruff format --check .`** limpo.
- [ ] CI (feature 74) passa no PR de implementação.
- [ ] Rodar manualmente um cenário smoke: `polaris run` inicia (modo bootstrap se sem `TELEGRAM_BOT_TOKEN`); `polaris users list`, `polaris llm show`, `polaris db migrate` operam.

**Documentação**

- [ ] `CLAUDE.md` seção "Estrutura de pastas desejada" reflete o novo layout, incluindo a justificativa para `tools/` flat e `schemas/` flat.
- [ ] `.specs/notes.md` atualizado: nova convenção do `_engine_module`.
- [ ] `.specs/state.md` tem linha da feature 75 marcada `concluida` ao final, e a convenção "(00-74)" vira "(00-75)".
- [ ] **Sem nova nota em `notes.md`** além da do `_engine_module` — esta feature não introduz padrões reutilizáveis novos.

**Convenções**

- [ ] Cada `mv` é um `git mv` real (preserva history). Não aceito copiar e deletar.
- [ ] Imports atualizados via ferramenta automatizada (ruff `--fix`, ou sed deterministico, ou `rope`/`libcst` script) — **não manualmente arquivo a arquivo**, pra evitar drift.
- [ ] **Um único PR**, **um único commit lógico** (ou um por movimentação se preferível, mas testes verdes em cada commit). Nada de "pega, é mistura com outras coisas".
- [ ] Sem mudança de regra, prompt, schema, comportamento. Diff exclusivo de path.

---

## Fora do Escopo

- **Renomear slices** (ex.: `cards` → `credit_cards`, `expenses` → `expense_tracking`) — fora; ortogonal e ruidoso. Se quiser nomes diferentes, abrir feature dedicada.
- **Subdividir `infra/integrations/`** com adapters reais (Google Calendar/Drive/Gmail) — fora; só esqueleto vazio neste PR.
- **Mexer no layout interno dos slices** (DDD interno) — fora; CLAUDE.md "Layout interno de uma slice" continua valendo.
- **Refatorar `polaris/tools/` em sub-módulos** (ex.: `tools/expenses/`, `tools/cards/`) — fora; CLAUDE.md regra "Em `polaris/tools/`: 1 arquivo por grupo de tool" continua.
- **Alterar `migrations/`** — fora; vivem fora do pacote por convenção.
- **Frontend admin** — fora deste pacote; quando entrar, fica em outro repo ou em `frontend/` na raiz, não em `polaris/`.
- **Backend HTTP/API** pro frontend — quando entrar, fica em `polaris/entrypoints/api/`. Não cria-se neste PR (esqueleto sem uso é dívida).
- **Mudança de naming convention** (PascalCase, kebab-case, etc.) — fora; mantém `snake_case` em paths.
- **Ajustar `MEMORY.md` ou docs externos** que mencionam paths antigos — fora; esses docs estão fora do repo.
- **Type-checking estrito** (`mypy`/`pyright`) — fora; pode ser feature pós-MVP independente.
