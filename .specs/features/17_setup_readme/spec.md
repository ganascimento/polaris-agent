# Feature 17 — setup_readme

## Objetivo

Entregar o `README.md` da raiz do repositório com **a documentação mínima de onboarding**: o que o Polaris é em uma frase, requisitos, **passo-a-passo de bootstrap** ([§7.5.3](../../prd.md#753-controle-de-acesso-em-runtime), [§7.5.6](../../prd.md#756-cli-de-administração)), variáveis de ambiente obrigatórias ([§7.5.2](../../prd.md#752-configuração-env-vars)), comandos básicos de runtime, e **ponteiros para `.specs/`** onde mora a documentação canônica detalhada.

O README **não** duplica conteúdo do PRD — funciona como **landing page** que orienta o leitor a partir do clone do repo. Detalhes (arquitetura multi-agente, schema, tools) ficam em `.specs/`.

Esta feature é a única do bloco 1.1 que não envolve código de produção: é puramente Markdown. A justificativa é que sem onboarding documentado, o usuário fica preso na configuração inicial mesmo com tudo funcionando — feature 07 e 08 entregam o caminho técnico, mas é o README que ensina **como exercitá-lo**.

Destrava: usuário externo conseguir subir o container, criar bot, descobrir `telegram_user_id` via bootstrap, e mandar a primeira mensagem com sucesso — fechando o ciclo de Phase 1 conforme [§10 Roadmap](../../prd.md#10-roadmap--fases).

---

## Referência nos Specs

- CLAUDE.md: "Visão geral" — copiar a frase de pitch (1 parágrafo); "Setup de desenvolvimento" — comandos `python -m venv` etc.
- prd.md:
  - [§1.1 Resumo executivo](../../prd.md#11-resumo-executivo) — origem da frase de pitch
  - [§7.5.1 Distribuição via imagem Docker](../../prd.md#751-distribuição-via-imagem-docker) — quickstart
  - [§7.5.2 Configuração (env vars)](../../prd.md#752-configuração-env-vars) — tabela de envs
  - [§7.5.3 Controle de acesso em runtime](../../prd.md#753-controle-de-acesso-em-runtime) — modo bootstrap
  - [§7.5.6 CLI de administração](../../prd.md#756-cli-de-administração) — comandos pós-setup
- schema.md: — (não citar)
- tools.md: — (não citar)
- use_cases.md: §1 (todo o setup inicial), §11 (privacidade / segurança)

---

## Arquivos Envolvidos

**Criar:**

- `README.md` (na raiz do repo)

**Modificar:**

- — (nenhum; README não atualiza specs nem código)

---

## Critérios de Aceitação

**Estrutura mínima — seções obrigatórias na ordem:**

- [ ] **Title + tagline em uma linha** — ex.: `# Polaris — Personal finance multi-agent assistant for Telegram`. Sem emoji (regra global do projeto)
- [ ] **What it is** (1 parágrafo) — derivado de [`CLAUDE.md` "Visão geral"](../../../CLAUDE.md): single-user, self-hosted, operado via Telegram (texto/áudio), 3 agentes LLM debatem decisões importantes, juiz determinístico, container Docker
- [ ] **Status** (1 linha) — `MVP em desenvolvimento (Phase 1) — ver .specs/state.md`
- [ ] **Requirements** (lista curta) — Docker + Docker Compose **OU** Python 3.11+ para dev local (se via instalação em fonte); Telegram bot token; chave de LLM (OpenAI/Anthropic/Gemini)
- [ ] **Quickstart (Docker)** — bloco com passos copiáveis:
  1. `git clone ...` (placeholder de URL — feature substitui se conhecida)
  2. `cp .env.example .env` e editar (ver "Environment variables" abaixo)
  3. `docker compose up -d` (assume `docker-compose.yml` da feature 02)
  4. Verificar logs: `docker compose logs -f polaris-agent`
- [ ] **Quickstart (local dev)** — bloco alternativo derivado de CLAUDE.md "Setup de desenvolvimento":
  1. `python -m venv .venv && .venv/bin/pip install -e .[dev]`
  2. Copiar `.env.example` → `.env` e editar
  3. `.venv/bin/polaris run` (sobe auto-migrate + bot)
- [ ] **Environment variables** — referenciar `.env.example` como fonte canônica (curta lista das 3 obrigatórias com link); **não** duplicar a tabela completa do PRD §7.5.2 (link)
- [ ] **Bootstrap: descobrir seu `telegram_user_id`** — bloco numerado (§7.5.3 é a fonte; replicar a UX final):
  1. Crie bot no `@BotFather` (link para `https://core.telegram.org/bots/tutorial`); guarde o token
  2. Coloque o token em `TELEGRAM_BOT_TOKEN` do `.env`. Deixe `AUTHORIZED_TELEGRAM_IDS=` (vazio)
  3. Configure `LLM_API_KEY` e `LLM_PROVIDER` (default `anthropic`)
  4. Suba o container (`docker compose up -d`)
  5. Mande qualquer mensagem ao bot pelo Telegram. **Bot não vai responder** — esperado em modo bootstrap
  6. Leia o log: `docker compose logs polaris-agent | grep BOOTSTRAP` — vai mostrar `[BOOTSTRAP] mensagem recebida de telegram_user_id=<seu-id>`
  7. Copie o ID, atualize `AUTHORIZED_TELEGRAM_IDS=<seu-id>` no `.env`, reinicie: `docker compose restart polaris-agent`
  8. **Alternativa runtime** (não exige restart): `docker exec polaris-agent polaris users add <seu-id>` (depende de feature 15)
- [ ] **Daily admin** — atalhos comuns (apontar para `polaris --help` como mestre):
  - `polaris llm show` / `set-provider` / `set-model` / `set-key` / `test`
  - `polaris users add/remove/list`
  - `polaris config show`
  - (`polaris stats`, `polaris logs view/tail/path`, `polaris db migrate/...` listados como "comandos futuros das próximas features" — não inflar)
- [ ] **Architecture overview (1 parágrafo + diagrama ASCII opcional)** — referenciar PRD §7.1 com link; não copiar
- [ ] **Where to look** — tabela curta apontando arquivos do `.specs/`:
  - `.specs/prd.md` — comportamento de produto, decisões, racional
  - `.specs/schema.md` — schema do banco
  - `.specs/tools.md` — function calling
  - `.specs/use_cases.md` — fluxos
  - `.specs/state.md` — roadmap por feature, status atual
  - `.specs/notes.md` — decisões acumuladas, edge cases
  - `CLAUDE.md` — convenções de código e arquitetura
- [ ] **License** (placeholder) — `LICENSE` separado é fora do escopo desta feature; mencionar `License: TBD` ou linkar arquivo se já existir. **Não criar `LICENSE`** nesta feature (decisão de produto separada)

**Bootstrap section — paridade literal com PRD §7.5.3**

- [ ] O passo "leia o log" cita o prefixo exato `[BOOTSTRAP]` (verificável via grep)
- [ ] A alternativa via `polaris users add` aparece como caminho disponível, porque esta feature depende da feature 15 no roadmap. Não incluir nota de "feature futura" quando 15 já estiver `concluida`

**Tom e formatação**

- [ ] Português ou inglês? **Inglês** — alinhado com a convenção do projeto (output do bot é pt-BR/en-US, mas comments, docs internas, README ficam em inglês). Justificativa: README é leitura de devs/operadores; alinhamento com Stack/Convenções do CLAUDE.md
- [ ] Sem emoji (regra global do projeto, exceto se o usuário pedir)
- [ ] Blocos de código com indentação correta e fence ` ```bash ` / ` ```yaml ` / ` ```env `
- [ ] Links relativos para arquivos do repo (`./.env.example`, `./.specs/prd.md`, `./CLAUDE.md`) — links absolutos só para externos (BotFather, Telegram docs)
- [ ] Tamanho total razoável: ~150-250 linhas. Não escrever um livro

**Verificação**

- [ ] `markdown-link-check` (ou inspeção manual) confirma que todos os links relativos resolvem
- [ ] Renderização no GitHub web fica correta (tabelas, fences, listas)
- [ ] Não duplica conteúdo de `.specs/prd.md` — comportamento documentado lá fica linkado, não copiado
- [ ] **Sem segredos** no `README.md` — placeholders genéricos (`your-bot-token-here`, `your-key-here`)

---

## Fora do Escopo

- **Tutorial completo de uso do bot** — fora; PRD §9 cobre fluxos canônicos, README só linka.
- **Documentação de cada CLI subcomando** — `polaris --help` (Typer auto-gerado) é a fonte. README só lista os principais e linka.
- **Diagrama de arquitetura renderizado (PNG/SVG)** — fora do MVP. ASCII opcional do `.specs/prd.md §7.1` é suficiente.
- **Badges (build status, coverage, version)** — fora; CI ainda não está montado (feature 74). Quando entrar, README ganha badges em PR separado.
- **Internationalization do próprio README** (versão pt-BR) — fora do MVP. Se houver demanda, fica em `README.pt-BR.md` paralelo.
- **Section "Contributing"** — fora; projeto é single-maintainer no momento.
- **`LICENSE` file** — decisão de produto fora do escopo desta feature. Se decidido por MIT/Apache, criar em PR separado.
- **`CHANGELOG.md`** — fora do MVP; versionamento semântico é decisão futura.
- **Screenshots/GIFs do bot em ação** — fora; demo visual fica para post-MVP.
- **`docs/` directory com tutoriais expandidos** — fora; `.specs/` é a documentação canônica.
- **Validação automatizada de README em CI** (markdown-lint, link-check) — fora; feature 74 (`74_ci_pipeline`) pode integrar depois.
- **Conteúdo sobre PRs / templates / issue forms** — fora.
