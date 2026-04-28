# Feature 00 — project_skeleton

## Objetivo

Estabelecer a fundação física do projeto Polaris: `pyproject.toml` com toda a stack declarada ([§7.2](../../prd.md#72-stack-técnica)), estrutura inicial de pacotes Python por área de concern, e o entrypoint da CLI `polaris` registrado como console script. Toda feature subsequente depende desta — sem `pyproject.toml` e sem `polaris/` instalável, nada compila ou roda.

Esta feature **não** mexe em ambiente externo (Docker, env vars, banco) — só prepara o esqueleto. Depois dela, `pip install -e .` no diretório dá um comando `polaris` funcional (ainda que com saída mínima), e `from polaris.<modulo> import ...` resolve em todos os pacotes iniciais do projeto.

**Arquitetura:** [`CLAUDE.md`](../../../CLAUDE.md) é a autoridade sobre layout (DDD, layers, naming). Esta feature cria apenas os **shells iniciais** dos pacotes existentes hoje. Slices DDD adicionais (`expenses/`, `cards/`, `forecasts/`, `scheduler/`, `schemas/`) são criados sob demanda nas features que os requerem, seguindo o "Layout interno de uma slice" descrito em CLAUDE.md.

---

## Referência nos Specs

- CLAUDE.md: "Estrutura de pastas desejada", "Layout interno de uma slice", "Camadas", "Convenções de nomenclatura" — esta feature implementa os shells iniciais; demais slices ficam sob demanda
- prd.md: [§7.1 Componentes](../../prd.md#71-componentes), [§7.2 Stack técnica](../../prd.md#72-stack-técnica)
- schema.md: — (esta feature não toca DB)
- tools.md: — (esta feature não toca tools)
- use_cases.md: — (esta feature é pré-requisito de todas as use cases; nenhuma cobertura direta)

---

## Arquivos Envolvidos

**Criar:**

- `pyproject.toml` — metadados do projeto, dependências, console script `polaris = "polaris.cli.main:app"`, configuração de `ruff` e `pytest`
- `polaris/__init__.py` — pacote raiz (declara `__version__`)
- `polaris/cli/__init__.py`
- `polaris/cli/main.py` — `typer.Typer()` app raiz e função `app()` exportada como entrypoint
- `polaris/bot/__init__.py`
- `polaris/llm/__init__.py`
- `polaris/db/__init__.py`
- `polaris/ingestion/__init__.py`
- `polaris/classification/__init__.py`
- `polaris/conversation/__init__.py`
- `polaris/tools/__init__.py`
- `polaris/debate/__init__.py`
- `polaris/alerts/__init__.py`
- `polaris/audio/__init__.py`
- `polaris/i18n/__init__.py`
- `polaris/observability/__init__.py`
- `polaris/config/__init__.py`
- `tests/__init__.py`
- `tests/unit/__init__.py`
- `tests/integration/__init__.py`

**Modificar:**

- `.gitignore` — adicionar `__pycache__/`, `*.egg-info/`, `.pytest_cache/`, `.ruff_cache/`, `dist/`, `build/`, `*.sqlite`, `/data/` (se ainda não cobertos)

---

## Critérios de Aceitação

**Pacote e instalação**

- [ ] `pyproject.toml` declara `name = "polaris-agent"`, `requires-python = ">=3.11"`, e versão inicial `0.1.0`
- [ ] `pyproject.toml` declara as dependências runtime de [§7.2](../../prd.md#72-stack-técnica): `langchain`, `langchain-openai`, `langchain-anthropic`, `langchain-google-genai`, `langgraph`, `pandas`, `sqlalchemy>=2.0`, `alembic`, `python-telegram-bot>=20`, `apscheduler`, `pydantic>=2`, `pydantic-settings`, `typer`, `loguru`, `python-dotenv`, `faster-whisper`, `pdftotext`
- [ ] `pyproject.toml` declara dependências de dev em grupo opcional `[project.optional-dependencies] dev = [...]`: `pytest`, `pytest-asyncio`, `pytest-mock`, `respx`, `ruff`
- [ ] `pyproject.toml` registra console script: `[project.scripts] polaris = "polaris.cli.main:app"`
- [ ] `pip install -e .` no repo raiz instala o pacote sem erro
- [ ] Após `pip install -e .[dev]`, `polaris --help` imprime help do Typer com exit code `0`
- [ ] `python -c "import polaris; print(polaris.__version__)"` imprime `0.1.0`

**Estrutura de módulos**

- [ ] Existem os pacotes (com `__init__.py`): `polaris.cli`, `polaris.bot`, `polaris.llm`, `polaris.db`, `polaris.ingestion`, `polaris.classification`, `polaris.conversation`, `polaris.tools`, `polaris.debate`, `polaris.alerts`, `polaris.audio`, `polaris.i18n`, `polaris.observability`, `polaris.config`
- [ ] `from polaris.cli.main import app` resolve sem `ImportError`
- [ ] `app` é instância de `typer.Typer`

**CLI raiz**

- [ ] `polaris --version` imprime `polaris 0.1.0` e sai com código `0`
- [ ] `polaris` sem argumentos imprime help e sai com código `0` (não erro)

**Tooling**

- [ ] `pyproject.toml` configura `[tool.ruff]` com `line-length = 100` e `target-version = "py311"`
- [ ] `pyproject.toml` configura `[tool.pytest.ini_options]` com `testpaths = ["tests"]` e `asyncio_mode = "auto"`
- [ ] `ruff check polaris tests` retorna exit code `0` no estado inicial (sem violações)
- [ ] `pytest` executa sem erro (zero testes coletados é aceitável neste momento)

---

## Fora do Escopo

- Carregamento de `.env` e definição da classe `Settings` — feature [`01_dotenv_loading`](../01_dotenv_loading/spec.md).
- `Dockerfile`, `docker-compose.yml`, instalação de `lnav`/`poppler-utils` no container — feature [`02_dockerfile_system_deps`](../02_dockerfile_system_deps/spec.md).
- Modelos SQLAlchemy e Alembic — feature [`03_db_models_alembic`](../03_db_models_alembic/spec.md).
- Helper de upsert — feature [`04_upsert_helper`](../04_upsert_helper/spec.md).
- Configuração do `loguru` e redação — feature [`05_logging_redaction`](../05_logging_redaction/spec.md).
- Auto-migrate e backup pré-migrate — feature [`06_startup_migration_backup`](../06_startup_migration_backup/spec.md).
- Subcomandos da CLI (`users`, `llm`, `locale`, `stats`, `logs`, `db`, `market`) — features dos blocos correspondentes (`15_cli_users`, `16_cli_llm_config`, `42_i18n_locale`, `67_cli_stats`, `68_cli_logs`, `69_cli_db`, `66_market_rate_table_tools`).
