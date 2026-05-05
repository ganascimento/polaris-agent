# Tasks — Feature 74: ci_pipeline

## Antes de Começar

Leia antes de escrever qualquer linha:

- `.specs/features/74_ci_pipeline/spec.md`
- `CLAUDE.md`:
  - "Stack" — Python 3.11+, ruff, pytest, libpoppler-cpp-dev no host
  - "Setup de desenvolvimento" — comandos canônicos: `pip install -e .[dev]`, `pytest`, `ruff check polaris tests migrations`
  - "Convenções de código / Testes" — pytest + respx strict (via guarda da feature 70)
- `.specs/prd.md` [§7.6.5 Posicionamento no fluxo de desenvolvimento](../../prd.md#765-posicionamento-no-fluxo-de-desenvolvimento) — "CI roda **unit + integration** em todo PR"
- `pyproject.toml` — `python_requires`, `dependencies`, `optional-dependencies.dev`, `tool.pytest.ini_options`
- `Dockerfile` (feature 02) — referência das deps de sistema (`libpoppler-cpp-dev`, `poppler-utils`, `lnav`)
- `README.md` — onde adicionar badge da CI

Não ler:

- Specs/tasks de 70-73; CI é independente, só assume que o guarda anti-LLM-real (feature 70) está ativo.
- `polaris/`, `tests/` em detalhe — esta feature **não** modifica código.

---

## Plano de Execução

TDD **não aplica** — esta feature é puro CI infra (YAML + README badge). Não há testes a escrever sobre o workflow em si (validação acontece no GitHub Actions). **Um único grupo**, sem pausa de aprovação.

---

### Grupo único — Workflow + badge (um agente)

**Tarefa:** criar `.github/workflows/ci.yml` e adicionar badge ao README.

1. Criar `.github/workflows/ci.yml`:

   ```yaml
   name: CI

   on:
     push:
       branches: [main]
     pull_request:
       branches: [main]

   permissions:
     contents: read

   concurrency:
     group: ${{ github.workflow }}-${{ github.ref }}
     cancel-in-progress: true

   jobs:
     test:
       name: test
       runs-on: ubuntu-latest
       timeout-minutes: 15

       steps:
         - name: Checkout
           uses: actions/checkout@v4

         - name: Setup Python
           uses: actions/setup-python@v5
           with:
             python-version: "3.12"
             cache: pip

         - name: Install system deps for pdftotext
           run: |
             sudo apt-get update
             sudo apt-get install -y --no-install-recommends \
               libpoppler-cpp-dev \
               poppler-utils

         - name: Install Python deps
           run: pip install -e ".[dev]"

         - name: Lint (ruff check)
           run: ruff check polaris tests

         - name: Format check (ruff format)
           run: ruff format --check .

         - name: Run tests
           run: pytest -q --maxfail=1
   ```

2. Modificar `README.md` adicionando badge de CI próximo aos badges existentes:
   - Identificar a linha onde os badges atuais (Python, License, etc.) ficam.
   - Inserir, **na ordem que faça sentido** (primeiro badge ou imediatamente após o de licença):
     ```markdown
     ![CI](https://github.com/<owner>/<repo>/actions/workflows/ci.yml/badge.svg)
     ```
   - Substituir `<owner>/<repo>` consultando `git config --get remote.origin.url` ou perguntar ao usuário se não houver remote configurado. Se ainda não houver remote do GitHub, usar placeholder `Guilherme-Nascimento/polaris-agent` (ou similar) e marcar comentário inline `<!-- TODO: confirm remote name -->` para revisão.

3. Validar localmente:
   - `ruff check polaris tests` passa.
   - `ruff format --check .` passa (se não passar, rodar `ruff format .` primeiro).
   - `pytest -q --maxfail=1` passa.
   - `cat .github/workflows/ci.yml` — sintaxe válida, indentação consistente.

4. Validar com `actionlint` se disponível localmente:
   - Tentar `actionlint .github/workflows/ci.yml` (best-effort; ferramenta não obrigatória).
   - Se não estiver instalada, pular.

5. Após push do PR, observar no GitHub Actions:
   - Workflow dispara.
   - Steps passam em ordem.
   - Job termina em < 10 minutos.
   - Badge no README "verde" pós-merge.

**Convenções obrigatórias:**

- Workflow YAML em inglês.
- `ubuntu-latest` (atualmente Ubuntu 24.04).
- Versões pinadas de actions: `@v4` para `checkout`, `@v5` para `setup-python` (versões major estáveis na altura desta feature).
- Sem `secrets:` ou `env:` com credenciais — testes não dependem de nenhum.
- Steps com `name:` claro pra debugging legível.
- Sem `if: failure()` em steps (deixar default — falha no primeiro step quebra job).

---

## Condição de Conclusão

- `.github/workflows/ci.yml` existe e tem o conteúdo descrito.
- `README.md` tem badge de CI.
- Push do PR dispara o workflow no GitHub Actions e ele passa (verde).
- Atualizar `.specs/state.md`: `74_ci_pipeline` → `concluida`.
- Em `.specs/notes.md`, anotar **apenas se** durante o setup descobrir uma incompatibilidade real (ex.: Ubuntu 24.04 não tem `libpoppler-cpp-dev` no nome esperado, ou pytest precisa de variável de ambiente extra). Caso contrário, **não escrever** — config de CI é o tipo de detalhe que vive no `git blame` do `ci.yml`.
