# Feature 02 — dockerfile_system_deps

## Objetivo

Empacotar Polaris como uma **imagem Docker pronta pra uso** ([§7.5.1](../../prd.md#751-distribuição-via-imagem-docker)) com tudo que o sistema precisa em runtime: Python 3.11+, dependências do `pyproject.toml`, e os binários de sistema `lnav` (TUI viewer de logs — [§7.5.6.4](../../prd.md#7564-logs)) e `poppler-utils` (`pdftotext` para parser de fatura/extrato e detecção de PDF-imagem — [§5.1.6](../../prd.md#516-classificação-e-roteamento-do-arquivo-recebido)). Criar também um `docker-compose.yml` equivalente para quem prefere versionar a configuração.

A imagem **não** expõe portas: o Telegram entra por long-polling outbound ([§7.5.5](../../prd.md#755-telegram-via-long-polling)). O único volume persistente é `/data`, contendo banco SQLite, backups e logs ([§7.5.4](../../prd.md#754-persistência-e-migrations)).

Esta feature destrava o uso de `pdftotext` pelos parsers (features `18_file_classifier`, `20_parser_invoice`, `21_parser_statement`) e do `lnav` pelo `polaris logs view` (`68_cli_logs`).

---

## Referência nos Specs

- CLAUDE.md: "Stack" e "Setup de desenvolvimento" — listas que a imagem precisa cobrir
- prd.md: [§7.5.1 Distribuição via imagem Docker](../../prd.md#751-distribuição-via-imagem-docker), [§7.5.2 Configuração (env vars)](../../prd.md#752-configuração-env-vars), [§7.5.4 Persistência e migrations](../../prd.md#754-persistência-e-migrations), [§7.5.5 Telegram via long-polling](../../prd.md#755-telegram-via-long-polling), [§5.1.6 Classificação e roteamento do arquivo recebido](../../prd.md#516-classificação-e-roteamento-do-arquivo-recebido)
- schema.md: — (não toca DB; o volume `/data` é onde o banco mora, mas a feature 03 cria o schema)
- tools.md: —
- use_cases.md: §11 (robustez — distribuição self-hosted)

---

## Arquivos Envolvidos

**Criar:**

- `Dockerfile` — multi-stage (builder + runtime) baseado em `python:3.11-slim`; instala `lnav`, `poppler-utils`, `libpoppler-cpp-dev` (build-time pra `pdftotext` Python wheel); cria volume `/data`; entrypoint `polaris`
- `docker-compose.yml` — serviço `polaris-agent` apontando pra imagem (build local); volume `/opt/polaris-agent/data:/data`; envs com `${VAR}` lidas do `.env`; `restart: unless-stopped`
- `.dockerignore` — exclui `.git`, `__pycache__`, `*.egg-info`, `.pytest_cache`, `.ruff_cache`, `tests/`, `.specs/`, `.claude/`, `.env`

**Modificar:**

- _(nenhum existente — feature é puramente aditiva)_

---

## Critérios de Aceitação

**Imagem Docker**

- [ ] `docker build -t polaris-agent:dev .` no repo raiz completa sem erro
- [ ] Imagem baseada em `python:3.11-slim` (ou tag mais recente da família `3.11`); não usar `latest`
- [ ] Multi-stage: stage `builder` instala dependências de compilação (`build-essential`, `libpoppler-cpp-dev`, `pkg-config`) e dependências Python; stage final copia só `/usr/local/lib/python*/site-packages` e binários runtime, descartando ferramentas de build
- [ ] Pacotes APT presentes na imagem final: `lnav`, `poppler-utils` (provê `pdftotext`), `libpoppler-cpp0v5` (runtime do binding Python `pdftotext`); `apt-get clean` + remoção de `/var/lib/apt/lists/*` no fim de cada `RUN apt-get install`
- [ ] `docker run --rm polaris-agent:dev polaris --version` imprime `polaris 0.1.0`
- [ ] `docker run --rm polaris-agent:dev which lnav pdftotext` retorna ambos os caminhos (exit 0)
- [ ] `docker run --rm polaris-agent:dev pdftotext -v` imprime versão sem erro
- [ ] `docker run --rm polaris-agent:dev python -c "import pdftotext; print(pdftotext.__name__)"` imprime `pdftotext` (binding Python carrega)
- [ ] `WORKDIR` é `/app`; código copiado para `/app`
- [ ] Volume declarado: `VOLUME ["/data"]`
- [ ] `ENV DATA_DIR=/data` setado por default na imagem
- [ ] `ENV PYTHONUNBUFFERED=1` setado (logs do `loguru` aparecem em tempo real no `docker logs`)
- [ ] `ENTRYPOINT ["polaris"]` configurado (qualquer arg após `docker run polaris-agent` vira subcomando do Typer)
- [ ] Imagem **não** declara `EXPOSE` de porta alguma ([§7.5.5](../../prd.md#755-telegram-via-long-polling))
- [ ] `docker run -d --name polaris-test polaris-agent:dev` com envs mínimas (`TELEGRAM_BOT_TOKEN=fake`, `LLM_API_KEY=fake`, `AUTHORIZED_TELEGRAM_IDS=`) sobe sem crash imediato; `docker logs polaris-test` mostra arranque limpo (sem stack trace) — _lembrar que a feature 06 ainda não rodou auto-migrate, então o critério aqui é só "container sobe e fica vivo até receber sinal"; não é esperado funcionalidade real_

**`docker-compose.yml`**

- [ ] Define serviço `polaris-agent` com `build: .` (build local) e `image: polaris-agent:dev`
- [ ] Mapeia volume `./data:/data` (relativo ao `docker-compose.yml`); pasta `./data` listada no `.gitignore`
- [ ] Não mapeia portas (`ports:` ausente)
- [ ] `restart: unless-stopped`
- [ ] Carrega envs do arquivo `.env` na raiz usando sintaxe compose v2 com `required: false`: `env_file: [{ path: .env, required: false }]`
- [ ] `docker compose config` valida sintaxe sem erro
- [ ] `docker compose up -d` sobe o serviço; `docker compose ps` mostra status `running`; `docker compose down` desce limpo

**`.dockerignore`**

- [ ] Existe `.dockerignore` excluindo: `.git`, `__pycache__`, `**/*.egg-info`, `.pytest_cache`, `.ruff_cache`, `dist`, `build`, `tests/`, `.specs/`, `.claude/`, `.env`, `data/`, `*.sqlite`
- [ ] `docker build` não copia `tests/` nem `.specs/` para a imagem (verificar via `docker run --rm polaris-agent:dev ls -la /app` — não devem aparecer)

**Ergonomia / tamanho**

- [ ] Tamanho da imagem final reportado por `docker images polaris-agent:dev` é **< 1.5 GB** (referência: `python:3.11-slim` ~150 MB + deps Python ~500 MB + `faster-whisper small` ~500 MB + `lnav`/poppler ~30 MB)
- [ ] Modelo do `faster-whisper` **não** é baixado durante o build — download lazy no primeiro uso (escopo da feature `43_faster_whisper_integration`); se isso aumentar muito o tempo do primeiro `docker run`, registrar em `.specs/notes.md` como dívida técnica

---

## Fora do Escopo

- Auto-migrate Alembic e backup pré-migrate no startup — feature [`06_startup_migration_backup`](../06_startup_migration_backup/spec.md). O entrypoint nesta feature roda só `polaris`; o disparo de `alembic upgrade head` ainda não acontece.
- Configuração do `loguru` rotativo gravando em `/data/logs/` — feature [`05_logging_redaction`](../05_logging_redaction/spec.md).
- Modelos `faster-whisper` baixados em build-time — fica fora do MVP por causa do tamanho; download lazy no primeiro uso é responsabilidade da feature [`43_faster_whisper_integration`](../../state.md).
- Publicação no Docker Hub (`<user>/polaris-agent:latest`) ([§7.5.1](../../prd.md#751-distribuição-via-imagem-docker)) — pipeline de publicação fica fora do MVP, ratificado em ops futuro.
- README com instruções de `docker run` / `docker-compose up` — feature [`17_setup_readme`](../../state.md).
- Hardening (rodar como user não-root, `HEALTHCHECK`, `init` para reaping) — fora do MVP, registrar em `.specs/notes.md` como dívida técnica se surgir incidente.
