# Tasks — Feature 17: setup_readme

## Antes de Começar

Leia antes de escrever qualquer linha:

- `.specs/features/17_setup_readme/spec.md` — esta feature
- `CLAUDE.md` — "Visão geral", "Setup de desenvolvimento", "Convenções de código" (estilo de doc, sem emojis)
- `.specs/prd.md`:
  - [§1.1 Resumo executivo](../../prd.md#11-resumo-executivo) — origem da frase de pitch
  - [§7.5.1 Distribuição via imagem Docker](../../prd.md#751-distribuição-via-imagem-docker)
  - [§7.5.2 Configuração (env vars)](../../prd.md#752-configuração-env-vars)
  - [§7.5.3 Controle de acesso em runtime](../../prd.md#753-controle-de-acesso-em-runtime) — bootstrap **literal**
  - [§7.5.6 CLI de administração](../../prd.md#756-cli-de-administração)
- `.env.example` (feature 01) — fonte canônica de envs
- `docker-compose.yml` + `Dockerfile` (feature 02) — entender o que `docker compose up` faz
- `polaris/cli/main.py` (features 00/06/15/16) — comandos disponíveis
- `.specs/state.md` — confirmar status das features 07, 08, 15 (paridade do README com o que está pronto)

Não ler:

- Specs de bloco 1.2 / 1.3 / 1.4 / 1.5 / 1.6 / 1.7 — README do MVP cobre só o ciclo "subiu container, mandou mensagem, bot respondeu". Funcionalidades de produto vêm em iterações.

---

## Plano de Execução

**TDD não se aplica** — feature de documentação pura, sem lógica testável. Verificação é por inspeção visual + spec.md como check-list.

Um único grupo sequencial.

---

### Grupo 1 — Escrever README.md (um agente)

**Tarefa:** criar `README.md` na raiz do repo seguindo a estrutura definida em spec.md, com paridade literal ao PRD §7.5.3 na seção bootstrap.

1. Criar `README.md` na raiz com a estrutura abaixo (template; o agente preenche conteúdo a partir das fontes referenciadas):

   ```markdown
   # Polaris — Personal finance multi-agent assistant for Telegram

   Polaris is a single-user, self-hosted personal finance assistant operated entirely
   via Telegram (text or voice). Three LLM agents debate important financial decisions;
   a deterministic judge produces an auditable verdict. Runs in a single Docker container.

   **Status:** MVP under development (Phase 1) — see [.specs/state.md](./.specs/state.md).

   ## Requirements

   - Docker + Docker Compose **or** Python 3.11+ for local development
   - A Telegram bot token (from @BotFather)
   - An LLM API key (OpenAI, Anthropic, or Gemini)

   ## Quickstart (Docker)

   ```bash
   git clone <repo-url>
   cd polaris-agent
   cp .env.example .env  # edit with your tokens
   docker compose up -d
   docker compose logs -f polaris-agent
   ```

   ## Quickstart (local development)

   ```bash
   python -m venv .venv
   .venv/bin/pip install -e .[dev]
   cp .env.example .env  # edit with your tokens
   .venv/bin/polaris run
   ```

   See [CLAUDE.md — Setup de desenvolvimento](./CLAUDE.md#setup-de-desenvolvimento) for
   notes on system dependencies (poppler, faster-whisper).

   ## Environment variables

   The minimum required variables are:

   - `TELEGRAM_BOT_TOKEN` — token from @BotFather
   - `LLM_API_KEY` — provider API key
   - `AUTHORIZED_TELEGRAM_IDS` — start empty for bootstrap (see below)

   The full list is in [`.env.example`](./.env.example) and documented in
   [`.specs/prd.md` §7.5.2](./.specs/prd.md#752-configuração-env-vars).

   ## Bootstrap: discover your `telegram_user_id`

   1. Create a bot in [@BotFather](https://core.telegram.org/bots/tutorial); save the token.
   2. In your `.env`, set `TELEGRAM_BOT_TOKEN=<your-token>` and **leave `AUTHORIZED_TELEGRAM_IDS=` empty**.
   3. Set `LLM_API_KEY=<your-key>` (and optionally `LLM_PROVIDER`, default `anthropic`).
   4. Start the container: `docker compose up -d`.
   5. Send any message to the bot from Telegram. **The bot will not reply** — this is expected in bootstrap mode.
   6. Read the log: `docker compose logs polaris-agent | grep BOOTSTRAP`. You will see
      `[BOOTSTRAP] mensagem recebida de telegram_user_id=<your-id> ...`.
   7. Copy that id and either:
      - Update `AUTHORIZED_TELEGRAM_IDS=<your-id>` in `.env` and `docker compose restart polaris-agent`, or
      - Run `docker exec polaris-agent polaris users add <your-id>` (no restart needed).

   _`polaris users add` is the runtime path added by feature 15._

   ## Daily admin

   Inside the running container (`docker exec -it polaris-agent polaris ...`):

   - `polaris llm show` — current LLM config (without the key)
   - `polaris llm set-provider <openai|anthropic|gemini>`
   - `polaris llm set-model <model_id>`
   - `polaris llm set-key` — interactive prompt
   - `polaris llm test` — healthcheck
   - `polaris users add/remove/list` — authorize Telegram users at runtime
   - `polaris config show` — aggregate config snapshot

   `polaris stats`, `polaris logs view/tail/path`, `polaris db migrate/...` are
   planned in upcoming features (see [`.specs/state.md`](./.specs/state.md)).

   ## Architecture overview

   See [`.specs/prd.md` §7.1 Components](./.specs/prd.md#71-componentes) for the full
   architecture diagram. In short: Telegram → access gateway → STT (when audio) → LLM
   orchestrator (function calling) → ingestion / queries / multi-agent debate /
   config — backed by a single SQLite database. Background scheduler runs alerts and
   recurring jobs.

   ## Where to look

   | Question                                    | File                                  |
   | ------------------------------------------- | ------------------------------------- |
   | Product behavior, decisions, rationale      | [`.specs/prd.md`](./.specs/prd.md)    |
   | Database schema                             | [`.specs/schema.md`](./.specs/schema.md) |
   | Function calling tools (LLM orchestrator)   | [`.specs/tools.md`](./.specs/tools.md) |
   | User-facing flows                           | [`.specs/use_cases.md`](./.specs/use_cases.md) |
   | Roadmap and feature status                  | [`.specs/state.md`](./.specs/state.md) |
   | Implementation decisions, edge cases        | [`.specs/notes.md`](./.specs/notes.md) |
   | Code conventions and architecture           | [`CLAUDE.md`](./CLAUDE.md)             |

   ## License

   License: TBD.
   ```

2. Conferências antes de finalizar:
   - **Bootstrap section** literalmente menciona o prefixo `[BOOTSTRAP]` (cf. PRD §7.5.3).
   - **Inglês** — sem fragmentos em pt-BR (exceto a substring do log de bootstrap, que é citação literal do PRD §7.5.3 — registrar em comentário HTML inline se a localização do README for revisitada futuramente).
   - **Sem emoji** em qualquer lugar (regra global).
   - **Sem segredos** — placeholders genéricos (`<your-token>`, `<your-key>`).
   - **Links relativos resolvem**:
     - `./.env.example`
     - `./.specs/prd.md`, `./.specs/state.md`, etc.
     - `./CLAUDE.md`
     Verificar manualmente abrindo os arquivos.
   - **Tamanho** — ~150-250 linhas. Cortar verbosidade onde possível.

3. Verificação manual:
   - Renderizar README via `glow README.md` (CLI tool) ou pré-visualização do GitHub: tabelas, fences, listas se mostram corretamente.
   - Conferir cada link relativo apontando para arquivo existente.
   - Pegar uma máquina limpa e seguir o quickstart Docker mentalmente: ele faz sentido sem contexto extra?

4. **Não criar** `LICENSE`, `CHANGELOG.md`, `CONTRIBUTING.md` — fora do escopo (decisão de produto separada).

**Convenções obrigatórias:**

- Inglês.
- Sem emoji.
- Markdown padrão GitHub-flavored.
- Code fences com linguagem (` ```bash `, ` ```yaml `, ` ```env `).
- Links relativos para tudo dentro do repo.
- Sem segredos / tokens / chaves reais.

---

## Condição de Conclusão

- `README.md` criado na raiz com todas as seções listadas no `spec.md` "Estrutura mínima".
- Bootstrap section paridade literal com PRD §7.5.3 (prefixo `[BOOTSTRAP]`, ordem dos passos).
- Todos os links relativos resolvem.
- Sem segredos no arquivo.
- Atualizar `.specs/state.md`: setar `17_setup_readme` para `concluida`.
- Como 17 depende de 15 no roadmap, não incluir nota dizendo que `polaris users` ainda é futuro.
- Nota em `.specs/notes.md` (seção "Decisões de Implementação"):
  - README inteiro em inglês — alinhado com Stack/Convenções (output do bot é pt-BR/en-US, mas docs/comments/README ficam em inglês).
  - Section "License" como placeholder — decisão de produto separada.
  - README **não** duplica PRD/schema; aponta para `.specs/`.
