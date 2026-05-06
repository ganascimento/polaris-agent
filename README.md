# Polaris

![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)
![Tests](https://img.shields.io/badge/unit%20%2B%20integration-1866%20passed-2EA44F?logo=pytest&logoColor=white)
![Lint](https://img.shields.io/badge/ruff-passing-46A758)
![Status](https://img.shields.io/badge/status-MVP%20Phase%201-f59e0b)
![License](https://img.shields.io/badge/license-TBD-lightgrey)

Self-hosted personal assistant operated primarily through Telegram. Polaris starts
with personal finance because it is a real, high-signal domain: sensitive data,
recurring workflows, file ingestion, auditability, and cost control all matter
from day one.

The long-term direction is broader than finance: reminders, calendar workflows,
email organization, personal automation, a visual configuration area, and an API
for dashboards and richer web views.

> Current MVP focus: finance, Telegram, files, admin CLI, persistence, tests, and
> LLM plumbing. Voice input via local STT and broader assistant domains are on the
> roadmap.

## ✨ What It Does

- Runs as a Telegram-first personal assistant inside one Docker container.
- Authorizes Telegram users through env bootstrap or runtime CLI commands.
- Classifies and parses financial uploads such as statements, invoices, and
  fixed-expense spreadsheets.
- Persists domain data through SQLAlchemy models, repositories, and Alembic
  migrations.
- Supports OpenAI, Anthropic, and Gemini through LangChain adapters.
- Tracks LLM usage, pricing, and monthly budget guardrails.
- Is designed to grow into new personal-assistant domains without turning each
  feature into a separate app.

## 🧱 Stack

| Area      | Stack                                      |
| --------- | ------------------------------------------ |
| Runtime   | Python 3.11+, Docker, Docker Compose       |
| Bot       | python-telegram-bot                        |
| CLI       | Typer                                      |
| LLM       | LangChain, OpenAI, Anthropic, Gemini       |
| Data      | SQLite, SQLAlchemy 2.x, Alembic            |
| Parsing   | pandas, pdftotext                          |
| Scheduler | APScheduler                                |
| Settings  | Pydantic v2, pydantic-settings, dotenv     |
| Logging   | loguru                                     |
| Tests     | pytest, pytest-asyncio, pytest-mock, respx |
| Lint      | Ruff                                       |

## 🚀 Quickstart

### Docker

```bash
git clone <repo-url>
cd polaris-agent
cp .env.example .env
docker compose up -d
docker compose logs -f polaris-agent
```

### Local Development

System dependencies (Debian/Ubuntu — required to build `pdftotext` from
`pyproject.toml`):

```bash
sudo apt install libpoppler-cpp-dev pkg-config
```

Without these the wheel for `pdftotext` fails to build. Spreadsheet (`.xlsx` /
`.csv`) and CSV statement ingestion still work, but PDF invoices and PDF
statements will fail at parse time.

Then the venv:

```bash
python -m venv .venv
.venv/bin/pip install -e .[dev]
cp .env.example .env
.venv/bin/polaris run
```

> First voice message downloads the `faster-whisper` model (~500 MB) into
> `${DATA_DIR}/whisper_models/`. Subsequent runs are cached. If you skip
> `pip install -e .[dev]` (e.g. install only some deps manually), make sure
> `faster-whisper` is in the venv — otherwise voice transcription returns
> `AudioBackendUnavailableError`.

Docker handles all of this automatically — the `Dockerfile` installs
`libpoppler-cpp-dev` and the Python deps for you.

## ⚙️ Environment

Minimum required variables:

| Variable                  | Purpose                             |
| ------------------------- | ----------------------------------- |
| `TELEGRAM_BOT_TOKEN`      | Bot token from BotFather            |
| `LLM_API_KEY`             | Provider API key                    |
| `AUTHORIZED_TELEGRAM_IDS` | Leave empty for first-run bootstrap |

The full list lives in [`.env.example`](./.env.example).

### First User Bootstrap

1. Create a Telegram bot with BotFather and set `TELEGRAM_BOT_TOKEN`.
2. Set `LLM_API_KEY`.
3. Leave `AUTHORIZED_TELEGRAM_IDS=` empty.
4. Start Polaris with Docker or `.venv/bin/polaris run`.
5. Send any message to the bot.
6. Read the logs and find the `BOOTSTRAP` line with your `telegram_user_id`.
7. Add the id to `.env` or run:

```bash
docker exec polaris-agent polaris users add <telegram_user_id>
```

## 🛠️ CLI

Run inside the container with `docker exec -it polaris-agent polaris ...`, or
locally with `.venv/bin/polaris ...`.

| Command                                                | What it does                                               |
| ------------------------------------------------------ | ---------------------------------------------------------- |
| `polaris run`                                          | Runs startup migrations, then starts the bot and scheduler |
| `polaris --version`                                    | Prints the installed Polaris version                       |
| `polaris users list`                                   | Lists authorized Telegram users                            |
| `polaris users add <id> --label <name>`                | Authorizes a Telegram user                                 |
| `polaris users remove <id>`                            | Revokes a Telegram user                                    |
| `polaris llm show`                                     | Shows provider, model, key status, and pricing status      |
| `polaris llm set-provider <openai\|anthropic\|gemini>` | Switches provider and resets model to the provider default |
| `polaris llm set-model <model_id>`                     | Sets the active model id                                   |
| `polaris llm set-key`                                  | Updates the LLM API key through a hidden prompt            |
| `polaris llm test`                                     | Performs a small structured-output LLM healthcheck         |
| `polaris config show`                                  | Prints a safe runtime configuration snapshot               |
| `polaris stats [--month YYYY-MM] [--by-role\|--by-model]` | LLM usage summary, monthly budget, top roles, errors    |
| `polaris stats budget`                                 | Current budget gate state                                  |
| `polaris stats errors [--limit N]`                     | Recent failed LLM calls                                    |
| `polaris locale show / set <pt-BR\|en-US>`             | View or change the active locale                           |
| `polaris market set <key> <value>`                     | Set macro rates used by the Investments debate agent       |
| `polaris logs path / view / tail`                      | Inspect rotated logs (uses `lnav` for `view`)              |
| `polaris db migrate / rollback / backup / restore`     | Database maintenance with pre-migrate backups              |

## 🧭 Architecture

See [`.specs/prd.md`](./.specs/prd.md) for the product-level architecture. In
short: Telegram input enters through the bot, files go through ingestion and
domain services, data is stored in SQLite, LLM calls go through the LLM adapter,
and background jobs run through the scheduler.

### Code Organization

`polaris/` is organized primarily by feature/slice, not by global technical
layers. Keep each business area close to its domain, service, repository, and
mapper instead of spreading it across global `services/`, `repositories/`, or
`controllers/` folders.

```text
polaris/
  bot/           # Telegram entrypoint
  cli/           # CLI entrypoint
  scheduler/     # Scheduled jobs entrypoint
  tools/         # LLM function-calling entrypoint

  cards/         # Business slice: cards, invoices, installments
  expenses/      # Business slice: fixed expenses and bank transactions
  users/         # Business slice: authorized Telegram users
  ingestion/     # File classification, parsing, and ingestion orchestration
  conversation/  # Conversation state and turn orchestration
  debate/        # Multi-agent debate slice
  alerts/        # Alerts slice

  db/            # SQLAlchemy, sessions, models, migration support
  llm/           # LLM factory, config, budget, usage tracking
  config/        # Settings and environment configuration
  observability/ # Logging and redaction
  audio/         # Speech-to-text adapter
  i18n/          # User-facing translations/messages
```

Business slices with their own rules should use this shape:

```text
polaris/<slice>/
  domain/        # Pure dataclasses, value objects, exceptions, domain services
  service.py     # Application use cases
  repository.py  # Database access and ORM/domain conversion
  mapper.py      # ORM <-> domain mapping
```

Current examples: `cards/`, `expenses/`, and `users/`.

Boundary rules:

- Entrypoints are `bot/`, `cli/`, `tools/`, and `scheduler/jobs/`.
- Services coordinate use cases, but should not contain low-level database code.
- Domain code is pure Python: no SQLAlchemy, Telegram, LangChain, files, or HTTP.
- Repositories are the slice boundary for SQLAlchemy models.
- Shared adapters live in `db/`, `llm/`, `config/`, `observability/`, `audio/`,
  and `i18n/`.

Do not create empty architecture folders just because they might be useful later.
Create structure when a feature needs it.

## 🗺️ Project Map

| Need                                | Start here                                     |
| ----------------------------------- | ---------------------------------------------- |
| Product behavior and rationale      | [`.specs/prd.md`](./.specs/prd.md)             |
| Database schema                     | [`.specs/schema.md`](./.specs/schema.md)       |
| LLM function-calling contracts      | [`.specs/tools.md`](./.specs/tools.md)         |
| User-facing flows                   | [`.specs/use_cases.md`](./.specs/use_cases.md) |
| Roadmap and feature status          | [`.specs/state.md`](./.specs/state.md)         |
| Implementation notes and edge cases | [`.specs/notes.md`](./.specs/notes.md)         |
| Code conventions                    | [`CLAUDE.md`](./CLAUDE.md)                     |

## 📄 License

TBD.
