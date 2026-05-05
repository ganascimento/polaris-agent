# Feature 74 — ci_pipeline

## Objetivo

Implementar a **pipeline de CI** que roda unit + integration tests + lint em todo PR para a branch `main`. Esta é a **última peça do MVP** — sem ela, regressões podem entrar no `main` sem aviso, e a "regra do fluxo fechado" da PRD §7.6.2 (que nesta altura tem 1844+ tests cobrindo o produto inteiro) perde força operacional.

A feature entrega:

1. **GitHub Actions workflow** em `.github/workflows/ci.yml` que:
   - Roda em **push para `main`** e em **pull_request** abrindo, sincronizando ou re-abrindo PRs.
   - Instala dependências do dev extra (`pip install -e ".[dev]"`).
   - Instala deps de sistema mínimas pra não quebrar `pdftotext` (`libpoppler-cpp-dev`, `poppler-utils`).
   - Roda **lint** (`ruff check polaris tests`) e **format check** (`ruff format --check .`) — falha PR se algum estiver sujo.
   - Roda **suíte completa** (`pytest -q`) com `--maxfail=1` (corta na primeira falha pra reduzir tempo de CI).
   - Roda em **Python 3.12** (versão mínima do projeto, `pyproject.toml`).
   - Não roda em horário agendado (cron) — CI custa, e jobs do produto rodam no container do usuário, não em CI.
2. **README atualizado** com **badge** do status da CI no topo (já há badges; só adicionar o de CI quando o workflow existir).
3. **Sem alterações em código de produção** (`polaris/`) ou em testes (`tests/`).

A feature **não inclui**:
- Deploy automático (não há ambiente de deploy — single-user, self-hosted via Docker Hub manual ou git pull).
- Build/push de imagem Docker em CI — ver "Fora do Escopo".
- Coverage report uploads — ver "Fora do Escopo".

Destrava: encerramento do MVP — Bloco 1.9 completo. Pós-MVP, features de iteração já têm o gate de CI ativo desde o primeiro PR.

---

## Referência nos Specs

- CLAUDE.md:
  - "Stack" — Python 3.11+, ruff, pytest
  - "Convenções de código / Testes" — pytest + respx (strict via guarda da feature 70)
  - "Setup de desenvolvimento" — `pip install -e .[dev]`, `pdftotext` precisa de `libpoppler-cpp-dev` no host
- prd.md:
  - [§7.6.5 Posicionamento no fluxo de desenvolvimento](../../prd.md#765-posicionamento-no-fluxo-de-desenvolvimento) — "CI roda **unit + integration** em todo PR"
  - [§7.6.4 LLM e Telegram em testes](../../prd.md#764-llm-e-telegram-em-testes) — "CI **falha** se algum teste tentar uma chamada HTTP real" (atendido pelo guarda da feature 70)
- schema.md, tools.md, use_cases.md: — (não aplica)

---

## Arquivos Envolvidos

**Criar:**

- `.github/workflows/ci.yml` — workflow GitHub Actions.
- `.github/dependabot.yml` (opcional, mas baixo custo) — pra atualizar Actions e pip dependencies semanalmente. **Decidir no momento da implementação se incluir**.

**Modificar:**

- `README.md` — adicionar badge `![CI](https://github.com/<owner>/<repo>/actions/workflows/ci.yml/badge.svg)` no topo (entre os badges existentes).

---

## Critérios de Aceitação

**Workflow `.github/workflows/ci.yml`**

- [ ] `name: CI` no topo.
- [ ] `on:` cobre `push: branches: [main]` **e** `pull_request: branches: [main]` (eventos `opened`, `synchronize`, `reopened` — defaults do `pull_request`).
- [ ] `concurrency:` configurado pra cancelar runs antigas no mesmo PR (`cancel-in-progress: true` por `github.ref`).
- [ ] **Permissões mínimas**: `permissions: contents: read` no nível do workflow.
- [ ] Job único `test` rodando em `ubuntu-latest`.
- [ ] Steps em ordem:
  1. `actions/checkout@v4`
  2. `actions/setup-python@v5` com `python-version: "3.12"` e `cache: pip`
  3. `apt-get install -y libpoppler-cpp-dev poppler-utils` (sudo) — necessários pra `pdftotext` e `pdftotext` python binding usados pelos parsers.
  4. `pip install -e ".[dev]"`
  5. `ruff check polaris tests`
  6. `ruff format --check .`
  7. `pytest -q --maxfail=1`
- [ ] `timeout-minutes: 15` no job (job atual roda em ~2 min localmente; teto de 15 protege contra travamentos infinitos).
- [ ] **Sem variáveis de secret** — testes não consomem nada externo (LLM mockado, Telegram mockado, DB efêmero).

**Performance e custo**

- [ ] CI termina em **< 10 minutos** em PR típico (suíte completa local roda em ~2 min; +overhead de checkout, setup-python, apt install).
- [ ] Cache de pip ativado via `actions/setup-python@v5` (parâmetro `cache: pip`).

**Lint e formatação**

- [ ] `ruff check polaris tests` falha o build se houver erro.
- [ ] `ruff format --check .` falha o build se algum arquivo estiver mal-formatado.
- [ ] **Sem fix automático em CI** — formatação é responsabilidade do desenvolvedor antes do commit.

**Testes**

- [ ] `pytest -q --maxfail=1` é o comando canônico. `-q` reduz output; `--maxfail=1` corta cedo.
- [ ] **Não** rodar com `-n auto` (parallelização) no MVP — overhead de orquestração não compensa pra suíte de 2 min, e alguns testes (especialmente fixture `cli_db`) podem ter side-effects entre runs paralelas.
- [ ] CI **falha** se algum teste tentar HTTP outbound real (cobertura via guarda da feature 70).

**README**

- [ ] Badge de CI adicionada no topo do README.md, entre os badges existentes (ou na primeira linha se não houver).
- [ ] URL do badge usa `<owner>/<repo>` conforme remote do git (substitution feita no momento da implementação).

**Branch protection (recomendação, não bloqueia merge desta feature)**

- [ ] Documentar em `README.md` ou em commit message: o repositório deveria ter **branch protection** em `main` exigindo a check `CI / test` antes de merge. **Configuração via GitHub UI**, não automatizável neste workflow.

**Convenções**

- [ ] Workflow em **inglês** (nomes de step, comments).
- [ ] Sem comentários redundantes ("# install python") — cada step já é declarativo via `name:`.
- [ ] PR de implementação roda a própria CI; CI verde antes de merge.

---

## Fora do Escopo

- **Deploy automático** — fora; Polaris é self-hosted, sem ambiente staging/prod gerenciado.
- **Build/push de imagem Docker em CI** — fora no MVP. Note dívida em `notes.md` "docker build real não validado em dev"; quando aparecer demanda, adicionar job `docker-build` com `docker buildx` em PR mas sem push.
- **Cobertura via Codecov / Coveralls** — fora; PRD §7.6 não exige métrica numérica em CI. Cobertura local funciona via `pytest --cov` quando necessário.
- **CI cron noturno** — fora; suíte é determinística (sem chamadas externas), não há razão pra rodar sem PR.
- **CI matriz de Python (3.11 + 3.12 + 3.13)** — fora; alvo é Python 3.12 como referência produtiva (Dockerfile usa `python:3.12-slim`).
- **CI matriz de SO (windows + macos)** — fora; Polaris roda em container Linux.
- **Pre-commit hooks** — fora; convenção atual é dev local rodar `ruff format` antes do commit. Pode ser feature pós-MVP.
- **Lint de YAML/Markdown** — fora.
- **Type checking (`mypy`/`pyright`)** — fora; pode ser feature pós-MVP.
- **Security scanning (`bandit`, `safety`)** — fora.
- **Dependabot config completa** — opcional na implementação, mas decisão fica para o PR.
