# Polaris — Personal finance multi-agent assistant for Telegram

Polaris is a single-user, self-hosted personal finance assistant operated entirely
via Telegram. Three LLM agents debate important financial decisions; a deterministic
judge produces an auditable verdict. Runs in a single Docker container.

> Voice input via on-device STT (faster-whisper) is on the roadmap (features 43–44);
> this MVP iteration handles text only.

**Status:** MVP under development (Phase 1) — see [`.specs/state.md`](./.specs/state.md).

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

See [`CLAUDE.md`](./CLAUDE.md) for notes on system dependencies (poppler, faster-whisper)
and code conventions.

## Environment variables

The minimum required variables are:

- `TELEGRAM_BOT_TOKEN` — token from @BotFather
- `LLM_API_KEY` — provider API key
- `AUTHORIZED_TELEGRAM_IDS` — start empty for bootstrap (see below)

The full list is in [`.env.example`](./.env.example) and documented in
[`.specs/prd.md` §7.5.2](./.specs/prd.md#752-configuração-env-vars).

## Bootstrap: discover your `telegram_user_id`

1. Create a bot via [@BotFather](https://core.telegram.org/bots/tutorial); save the token.
2. In your `.env`, set `TELEGRAM_BOT_TOKEN=<your-token>` and **leave `AUTHORIZED_TELEGRAM_IDS=` empty**.
3. Set `LLM_API_KEY=<your-key>` (and optionally `LLM_PROVIDER`, default `anthropic`).
4. Start the container: `docker compose up -d`.
5. Send any message to the bot from Telegram. **The bot will not reply** — this is expected in bootstrap mode.
6. Read the log: `docker compose logs polaris-agent | grep BOOTSTRAP`. You will see
   `[BOOTSTRAP] mensagem recebida de telegram_user_id=<your-id> ...`.
7. Copy that id and either:
   - Update `AUTHORIZED_TELEGRAM_IDS=<your-id>` in `.env` and `docker compose restart polaris-agent`, or
   - Run `docker exec polaris-agent polaris users add <your-id>` (no restart needed).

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

| Question                                    | File                                          |
| ------------------------------------------- | --------------------------------------------- |
| Product behavior, decisions, rationale      | [`.specs/prd.md`](./.specs/prd.md)            |
| Database schema                             | [`.specs/schema.md`](./.specs/schema.md)      |
| Function calling tools (LLM orchestrator)   | [`.specs/tools.md`](./.specs/tools.md)        |
| User-facing flows                           | [`.specs/use_cases.md`](./.specs/use_cases.md)|
| Roadmap and feature status                  | [`.specs/state.md`](./.specs/state.md)        |
| Implementation decisions, edge cases        | [`.specs/notes.md`](./.specs/notes.md)        |
| Code conventions and architecture           | [`CLAUDE.md`](./CLAUDE.md)                    |

## License

License: TBD.
