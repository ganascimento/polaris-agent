# Tasks — Feature 00: project_skeleton

## Antes de Começar

Leia antes de escrever qualquer linha:

- `.specs/features/00_project_skeleton/spec.md` — esta feature
- `CLAUDE.md` — fonte autoritativa sobre arquitetura (DDD, layers, naming, organização). Esta feature cria os shells iniciais dos pacotes que existem hoje no layout descrito; **não** cria slices marcadas com `‡` (`expenses/`, `cards/`, `forecasts/`, `scheduler/`, `schemas/`) — essas nascem sob demanda nas features que as requerem
- `.specs/prd.md` [§7.2 Stack técnica](../../prd.md#72-stack-técnica) — lista exaustiva de dependências
- `.specs/prd.md` [§7.5.1 Distribuição via imagem Docker](../../prd.md#751-distribuição-via-imagem-docker) — confirma o nome do entrypoint `polaris`
- `.specs/state.md` — confirma que feature 00 é a base sem dependências

---

## Plano de Execução

Feature de scaffolding pura. **TDD não se aplica** — não há lógica testável além do smoke test do entrypoint, que é coberto pelos critérios de aceitação. Execução em **um único grupo sequencial** porque as etapas são pequenas e dependentes (`pyproject.toml` precisa existir antes do `pip install -e .` que valida o resto).

---

### Grupo 1 — Esqueleto do projeto (um agente)

**Tarefa:** criar `pyproject.toml`, estrutura de pacotes Python e CLI raiz que satisfaçam todos os critérios de aceitação do spec.

1. Criar `pyproject.toml` no repo raiz:
   - `[build-system]` usando `setuptools>=68` e `wheel` como build-backend.
   - `[project]` com `name = "polaris-agent"`, `version = "0.1.0"`, `requires-python = ">=3.11"`.
   - `dependencies` cobrindo runtime listado no spec: `langchain`, `langchain-openai`, `langchain-anthropic`, `langchain-google-genai`, `langgraph`, `pandas`, `sqlalchemy>=2.0`, `alembic`, `python-telegram-bot>=20`, `apscheduler`, `pydantic>=2`, `pydantic-settings`, `typer`, `loguru`, `python-dotenv`, `faster-whisper`, `pdftotext`. Não pinar versões além do mínimo necessário.
   - `[project.optional-dependencies]` grupo `dev` com `pytest`, `pytest-asyncio`, `pytest-mock`, `respx`, `ruff`.
   - `[project.scripts]` com `polaris = "polaris.cli.main:app"`.
   - `[tool.setuptools.packages.find]` apontando para `polaris*` (ou listar manualmente os pacotes).
   - `[tool.ruff]` com `line-length = 100`, `target-version = "py311"`.
   - `[tool.ruff.lint]` com select padrão (`E`, `F`, `I`).
   - `[tool.pytest.ini_options]` com `testpaths = ["tests"]`, `asyncio_mode = "auto"`.

2. Criar `polaris/__init__.py` exportando `__version__ = "0.1.0"` (string literal, não importar de pacote externo).

3. Criar os pacotes vazios listados em "Arquivos Envolvidos" do spec — todos com `__init__.py` vazio:
   - `polaris/{cli,bot,llm,db,ingestion,classification,conversation,tools,debate,alerts,audio,i18n,observability,config}/__init__.py`
   - `tests/__init__.py`, `tests/unit/__init__.py`, `tests/integration/__init__.py`

4. Criar `polaris/cli/main.py`:
   - Importar `typer` e instanciar `app = typer.Typer(no_args_is_help=True, add_completion=False)`.
   - Implementar callback `--version` usando `typer.Option(callback=...)` que imprime `polaris {__version__}` e sai com `typer.Exit()`.
   - Não declarar nenhum subcomando — só o app raiz com `--version`.

5. Atualizar `.gitignore` para incluir (se ausentes): `__pycache__/`, `*.egg-info/`, `.pytest_cache/`, `.ruff_cache/`, `dist/`, `build/`, `*.sqlite`, `/data/`.

6. Validar localmente:
   - `pip install -e .[dev]` deve completar sem erro.
   - `polaris --help`, `polaris --version`, `python -c "import polaris; print(polaris.__version__)"`, `ruff check polaris tests`, `pytest` — todos devem passar conforme critérios de aceitação.

**Convenções obrigatórias:**

- Código em inglês (módulos, funções, variáveis). Nenhum identificador em pt-BR.
- Sem comentários nos `__init__.py` vazios — arquivo vazio é o suficiente.
- Sem docstrings em `polaris/cli/main.py` além das que o Typer realmente exibe (o `help` do `--version` cabe via `typer.Option(help=...)`, não via docstring).
- Não criar `README.md`, `LICENSE`, `CHANGELOG.md`, `setup.py`, `setup.cfg` — são fora de escopo (README mora na feature `17_setup_readme`).

---

## Condição de Conclusão

Todos os critérios de aceitação do `spec.md` satisfeitos:

- `pip install -e .[dev]` instala sem erro.
- `polaris --help`, `polaris --version`, `python -c "import polaris"` rodam.
- `ruff check polaris tests` e `pytest` passam.
- Todos os pacotes esperados existem e são importáveis.

Atualizar `.specs/state.md`: setar `00_project_skeleton` para `concluida`.

TDD não se aplica nesta feature (scaffolding puro).
