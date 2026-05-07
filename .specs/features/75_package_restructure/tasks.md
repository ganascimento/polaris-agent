# Tasks — Feature 75: package_restructure

## Antes de Começar

Leia antes de escrever qualquer linha:

- `.specs/features/75_package_restructure/spec.md` — escopo, layout final, critérios.
- `CLAUDE.md` — seções "Estrutura de pastas desejada", "Camadas — controller / service / domain / repository", "Convenções de código".
- `.specs/notes.md` — entradas "Imports lazy entre slices" e "Subcomandos administrativos da CLI não disparam `run_startup_migrations`".
- `pyproject.toml` — entry point `polaris = ...` e `[tool.setuptools.packages.find]` (ou equivalente).
- `migrations/env.py` — imports atuais.
- `Dockerfile`, `docker-compose.yml` — comandos que invocam `polaris`.

Não ler em detalhe:

- Conteúdo dos slices (`polaris/cards/`, `polaris/expenses/`, ...) — esta feature **não muda nada lá dentro**.
- Specs/tasks de outras features — isolada.
- `polaris/tools/` — não muda; só revisa imports que ele faz.

---

## Plano de Execução

TDD **não aplica** — feature é estrutural, sem código novo de produto. Validação é **a suíte existente passar idêntica**. **Quatro grupos sequenciais**, cada um deixando a base testável.

> **Regra de ouro**: ao final de cada grupo, `pytest -q --maxfail=1` precisa passar. Se quebrar, **não avançar** — corrigir antes.

---

### Grupo 1 — Mover `infra/` (audio, config, db, i18n, llm, observability)

**Tarefa:** mover os 6 pacotes para `polaris/infra/<nome>/` em uma única passada e atualizar todos os imports.

1. Criar diretório de destino:
   ```bash
   mkdir -p polaris/infra
   touch polaris/infra/__init__.py
   ```
2. `git mv` cada pacote (preserva history):
   ```bash
   git mv polaris/audio          polaris/infra/audio
   git mv polaris/config         polaris/infra/config
   git mv polaris/db             polaris/infra/db
   git mv polaris/i18n           polaris/infra/i18n
   git mv polaris/llm            polaris/infra/llm
   git mv polaris/observability  polaris/infra/observability
   ```
3. **Atualizar imports** em `polaris/` e `tests/` via script único (não editar manual). Sugestão (sed deterministico):
   ```bash
   for old in audio config db i18n llm observability; do
     grep -rl "polaris\.${old}" polaris tests migrations \
       | xargs sed -i "s/polaris\.${old}\b/polaris.infra.${old}/g"
   done
   ```
   Isso cobre `from polaris.X import ...`, `import polaris.X.Y`, e `polaris.X` em strings (raras, mas aceitáveis aqui pois não há colisão).
4. **Atualizar `migrations/env.py`** — confirmar que o sed pegou; se não, editar à mão.
5. **Atualizar `pyproject.toml`** — se houver entry point ou referência a `polaris.config`/`polaris.db`/etc., trocar para `polaris.infra.<nome>`. Há um entry point CLI (`polaris = "polaris.cli.main:app"`) que **ainda não muda neste grupo** (CLI move no Grupo 2).
6. **Atualizar `.specs/notes.md`** — entrada do `_engine_module`: trocar `from polaris.db import engine as _engine_module` para `from polaris.infra.db import engine as _engine_module`.
7. Validar:
   ```bash
   .venv/bin/pip install -e .[dev]   # confirma pacote ainda instalável
   .venv/bin/ruff check polaris tests
   .venv/bin/pytest -q --maxfail=1
   ```
   Tudo verde antes de avançar.

**Pontos de atenção:**

- `polaris.db` é particularmente intrusivo (engine, models, mapper genérico, upsert helper). Confirmar zero ocorrências de `polaris.db` (sem o prefixo `infra`) ao final via:
  ```bash
  grep -rn "polaris\.db\b\|from polaris\.db\b\|import polaris\.db\b" polaris tests migrations
  ```
- `polaris.config` aparece em vários `from polaris.config import get_settings`. O sed deve cobrir. Validar.
- O **lookup tardio de engine** (notes.md "owns_session") usa `from polaris.db import engine as _engine_module`. Após sed: `from polaris.infra.db import engine as _engine_module`. **Não trocar para forma direta**, mantém o monkey-patch test-friendly da feature 70.
- `polaris/__init__.py` — se houver re-exports, preservar.

---

### Grupo 2 — Mover `entrypoints/` (bot, cli, scheduler)

**Tarefa:** mover bot, cli e scheduler para `polaris/entrypoints/<nome>/`. Atualizar entry point do `pyproject.toml`.

1. Criar destino:
   ```bash
   mkdir -p polaris/entrypoints
   touch polaris/entrypoints/__init__.py
   ```
2. `git mv`:
   ```bash
   git mv polaris/bot        polaris/entrypoints/bot
   git mv polaris/cli        polaris/entrypoints/cli
   git mv polaris/scheduler  polaris/entrypoints/scheduler
   ```
3. Atualizar imports:
   ```bash
   for old in bot cli scheduler; do
     grep -rl "polaris\.${old}" polaris tests migrations \
       | xargs sed -i "s/polaris\.${old}\b/polaris.entrypoints.${old}/g"
   done
   ```
4. **`pyproject.toml`** — atualizar entry point:
   ```toml
   [project.scripts]
   polaris = "polaris.entrypoints.cli.main:app"
   ```
5. **`Dockerfile` / `docker-compose.yml`** — se invocam `python -m polaris.cli` ou similar, atualizar pra `python -m polaris.entrypoints.cli`. Se invocam só `polaris ...` (entry point script), **não muda** (resolve via `pyproject.toml`).
6. Validar:
   ```bash
   .venv/bin/pip install -e .[dev]
   .venv/bin/polaris --help          # entry point funciona
   .venv/bin/polaris users list      # subcomando funciona
   .venv/bin/ruff check polaris tests
   .venv/bin/pytest -q --maxfail=1
   ```

**Pontos de atenção:**

- Typer apps às vezes têm referências dinâmicas (`add_typer(other_app, name=...)`) usando módulos importados — a sed deve cobrir, mas validar.
- O scheduler registra jobs via `@scheduled(cron=...)`. O caminho do decorator não muda (importado de `polaris.entrypoints.scheduler.registry`), mas confirmar que os jobs em `polaris/entrypoints/scheduler/jobs/` são descobertos no startup (se houver auto-import via filesystem walk, paths podem precisar ajuste).
- Se `bot/handlers/` referencia `polaris.bot.<x>` em strings (raro), sed cobre.

---

### Grupo 3 — Criar `infra/integrations/` esqueleto + auditoria final

**Tarefa:** criar `polaris/infra/integrations/__init__.py` vazio (decisão recomendada do spec) e fazer a auditoria final por imports remanescentes / referências em string.

1. Criar:
   ```bash
   mkdir -p polaris/infra/integrations
   touch polaris/infra/integrations/__init__.py
   ```
   Se a decisão na implementação for **não criar** ainda, pular este passo.
2. **Auditoria final** — buscar qualquer referência aos paths antigos:
   ```bash
   grep -rEn "from polaris\.(bot|cli|scheduler|audio|config|db|i18n|llm|observability)\b" polaris tests migrations
   grep -rEn "import polaris\.(bot|cli|scheduler|audio|config|db|i18n|llm|observability)\b" polaris tests migrations
   grep -rEn "\"polaris\.(bot|cli|scheduler|audio|config|db|i18n|llm|observability)\b" polaris tests migrations  # strings
   grep -rEn "polaris/(bot|cli|scheduler|audio|config|db|i18n|llm|observability)/" polaris tests migrations docs README.md  # paths
   ```
   **Cada um deve retornar vazio.** Se algo aparecer, ajustar manualmente e re-rodar.
3. Auditoria de docstrings/prompts: confirmar que nenhum prompt LLM ou docstring referencia path antigo (sed normal cobre `polaris.X` mas não comentários verbais como "see `polaris/db/engine.py`"). Buscar:
   ```bash
   grep -rn "polaris/db/\|polaris/llm/\|polaris/bot/\|polaris/cli/\|polaris/audio/\|polaris/i18n/\|polaris/config/\|polaris/observability/\|polaris/scheduler/" polaris tests
   ```
4. Auditoria de `__pycache__` e `.pyc` órfãos:
   ```bash
   find polaris -name "__pycache__" -exec rm -rf {} + 2>/dev/null
   find polaris -name "*.pyc" -delete
   ```
5. Validar:
   ```bash
   .venv/bin/ruff check polaris tests
   .venv/bin/ruff format --check .
   .venv/bin/pytest -q --maxfail=1
   ```

**Pontos de atenção:**

- O grep por strings (`"polaris.X"`) pode pegar falsos positivos em docstrings ou mensagens de erro intencionais. Avaliar caso a caso.
- Se `polaris/entrypoints/scheduler/` tem auto-discovery de jobs via diretório, validar manualmente que **todos os 4-6 jobs** registrados aparecem em `polaris run` (ver lista de cron jobs em CLAUDE.md/state.md).

---

### Grupo 4 — Atualizar documentação

**Tarefa:** sincronizar `CLAUDE.md`, `.specs/notes.md` e `.specs/state.md`.

1. **`CLAUDE.md`** — substituir a árvore "Estrutura de pastas desejada" pelo novo layout (cópia da seção "Layout Final" do spec, em formato compatível com o resto do CLAUDE.md). Atualizar:
   - Os apontamentos `‡` (slices não-criadas ainda) — manter os que continuam pendentes.
   - "Regras de organização de arquivos" item 4 (`audio/` separado de `bot/`) — agora `infra/audio/` separado de `entrypoints/bot/`. Reescrever pra refletir.
   - "Regras de organização de arquivos" item 5 (`migrations/` fora do pacote) — sem mudança, mas confirmar que o exemplo do `Config("alembic.ini")` continua válido.
   - "Regras de organização de arquivos" item 6 (`classification/` separado de `ingestion/`) — sem mudança (ambos slices flat).
   - "Camadas — controller / service / domain / repository" tabela — atualizar a coluna "Camada" das pastas:
     - `bot/`, `cli/`, `tools/`, `scheduler/jobs/` → `entrypoints/bot/`, `entrypoints/cli/`, `tools/`, `entrypoints/scheduler/jobs/`
     - `db/`, `llm/`, `audio/`, `observability/`, `i18n/`, `config/` → `infra/db/`, `infra/llm/`, etc.
2. **`.specs/notes.md`** — atualizar **apenas a entrada do `_engine_module`**. **Não criar entrada nova** sobre o restructure em si — a árvore vive em `CLAUDE.md`, e detalhes de implementação ficam no `git log`.
3. **`.specs/state.md`**:
   - Adicionar bloco/seção "**Bloco 2.0 — Pós-MVP**" (ou equivalente) e linha:
     ```markdown
     | 75  | package_restructure | concluida | 74      | —         | Reorganização: entrypoints/ + infra/ + slices flat. `git mv` + sed em imports. Zero mudança de comportamento. |
     ```
   - Atualizar a convenção "(00-74)" para "(00-75)" no preâmbulo.

4. Validar:
   ```bash
   grep -n "polaris/db\|polaris/llm\|polaris/bot\|polaris/cli\|polaris/audio\|polaris/i18n\|polaris/config\|polaris/observability\|polaris/scheduler" CLAUDE.md
   ```
   Resultado esperado: cada match aparece **com prefixo `entrypoints/` ou `infra/`** (ou em contexto histórico explícito que cite "antiga estrutura"). Idealmente nada antigo restante.

5. Final: rodar a suíte uma última vez + lint + format check.

**Convenções obrigatórias:**

- Commits — opções aceitáveis:
  - **Um commit por grupo** (4 commits): `refactor(infra): move db/llm/audio/i18n/config/observability under polaris/infra/`, etc. Cada commit deixa testes verdes.
  - **Um único commit** abrangendo tudo: `refactor: restructure package into entrypoints/, infra/, and flat slices`. Aceitável se preferir histórico limpo, mas o diff fica enorme.
- **Nenhuma mudança de lógica** — `git diff --stat` deve mostrar essencialmente renomeações + edição de imports/docs. Se aparecer mudança em arquivo `domain/`, `service.py`, ou `repository.py`, **algo está errado**.
- Sem `--no-verify` no commit (CI da feature 74 valida; se falhar, corrigir antes do merge).

---

## Condição de Conclusão

- Layout final igual ao "Layout Final" do spec.
- `pyproject.toml` aponta `polaris = "polaris.entrypoints.cli.main:app"`.
- `polaris --help`, `polaris users list`, `polaris llm show`, `polaris db migrate` funcionam.
- `pytest -q --maxfail=1` passa: zero falhas, zero novos skips, zero warnings novos.
- `ruff check polaris tests` limpo. `ruff format --check .` limpo.
- CI (feature 74) verde no PR.
- `CLAUDE.md` "Estrutura de pastas desejada" reflete o novo layout.
- `.specs/notes.md` tem `_engine_module` atualizado.
- `.specs/state.md` tem feature 75 marcada `concluida`.
- **Nenhum import remanescente** das formas antigas. Auditoria do Grupo 3 retorna vazio.
- Smoke run: `polaris run` inicia em modo bootstrap (sem token configurado) e loga sem erro.
