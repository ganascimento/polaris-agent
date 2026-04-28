# Tasks — Feature 02: dockerfile_system_deps

## Antes de Começar

Leia antes de escrever qualquer linha:

- `.specs/features/02_dockerfile_system_deps/spec.md`
- `CLAUDE.md` — stack canônica (cobertura mínima do que a imagem precisa) e seção "Setup de desenvolvimento"
- `.specs/prd.md` [§7.5.1 Distribuição via imagem Docker](../../prd.md#751-distribuição-via-imagem-docker) — fonte do quickstart e do que precisa estar dentro da imagem
- `.specs/prd.md` [§7.5.4 Persistência e migrations](../../prd.md#754-persistência-e-migrations) — define o layout do volume `/data` que esta feature precisa expor
- `.specs/prd.md` [§5.1.6 Classificação e roteamento do arquivo recebido](../../prd.md#516-classificação-e-roteamento-do-arquivo-recebido) — explica por que `pdftotext` é runtime obrigatório
- `pyproject.toml` (criado na feature 00) — confirma a lista de dependências runtime
- `.specs/state.md` — confirma deps `00_project_skeleton` (precisa do `pyproject.toml`)

---

## Plano de Execução

Feature de scaffolding de container. **TDD não se aplica** — não há lógica Python, só infra de imagem. Verificação acontece via `docker build` + smoke commands listados nos critérios de aceitação. Um único grupo sequencial.

---

### Grupo 1 — Imagem e compose (um agente)

**Tarefa:** criar `Dockerfile`, `docker-compose.yml` e `.dockerignore` que satisfaçam todos os critérios de aceitação do `spec.md`.

1. Criar `.dockerignore` na raiz do repo com:
   ```
   .git
   .gitignore
   __pycache__
   **/*.egg-info
   .pytest_cache
   .ruff_cache
   dist
   build
   tests/
   .specs/
   .claude/
   .env
   data/
   *.sqlite
   Dockerfile
   docker-compose.yml
   ```

2. Criar `Dockerfile` multi-stage:
   - **Stage `builder`**: `FROM python:3.11-slim AS builder`
     - `RUN apt-get update && apt-get install -y --no-install-recommends build-essential pkg-config libpoppler-cpp-dev && rm -rf /var/lib/apt/lists/*`
     - Cria `/install` como prefixo isolado: `ENV PIP_PREFIX=/install`, `ENV PYTHONPATH=/install/lib/python3.11/site-packages`
     - `WORKDIR /app`
     - `COPY pyproject.toml ./`
     - `COPY polaris ./polaris`
     - `RUN pip install --no-cache-dir --prefix=/install .` (instala apenas runtime — sem `[dev]`)
   - **Stage final**: `FROM python:3.11-slim`
     - `RUN apt-get update && apt-get install -y --no-install-recommends lnav poppler-utils libpoppler-cpp0v5 && apt-get clean && rm -rf /var/lib/apt/lists/*`
     - `COPY --from=builder /install /usr/local`
     - `WORKDIR /app`
     - `COPY polaris ./polaris`
     - `ENV PYTHONUNBUFFERED=1`
     - `ENV DATA_DIR=/data`
     - `VOLUME ["/data"]`
     - `ENTRYPOINT ["polaris"]`
     - **Sem `EXPOSE`.**
     - **Sem `CMD`** (deixa Typer mostrar help quando `docker run` sem args).

3. Criar `docker-compose.yml` na raiz:
   ```yaml
   services:
     polaris-agent:
       build: .
       image: polaris-agent:dev
       container_name: polaris-agent
       restart: unless-stopped
       env_file:
         - path: .env
           required: false
       volumes:
         - ./data:/data
   ```
   - Não declarar `ports:`.
   - Não usar `version:` (depreciado em compose v2).

4. Adicionar `data/` ao `.gitignore` (se ainda não estiver coberto pela entrada `/data/` da feature 00 — se já estiver, no-op).

5. Validar todos os critérios localmente:
   - `docker build -t polaris-agent:dev .`
   - `docker run --rm polaris-agent:dev --version` → `polaris 0.1.0`
   - `docker run --rm polaris-agent:dev` (sem args, com `--entrypoint sh -c 'which lnav pdftotext'`) — confirmar binários presentes
   - `docker compose config` — valida YAML
   - `docker images polaris-agent:dev` — checar tamanho < 1.5 GB
   - Confirmar que `tests/` e `.specs/` não foram copiados: `docker run --rm --entrypoint sh polaris-agent:dev -c 'ls /app'` deve listar apenas `polaris/`.

**Convenções obrigatórias:**

- Sem comentários no `Dockerfile` salvo onde uma escolha não é óbvia (ex.: explicar por que `libpoppler-cpp-dev` é só no builder e `libpoppler-cpp0v5` é runtime — uma linha).
- Versionar imagens base por família (`python:3.11-slim`), não por `:latest`.
- Não rodar como root é desejável mas **fora de escopo** desta feature; se decidir adicionar `USER`, registre como decisão em `.specs/notes.md`.
- Não baixar modelo `faster-whisper` no build (download lazy fica na feature 43).

---

## Condição de Conclusão

- Todos os critérios de aceitação do `spec.md` satisfeitos via `docker build` + comandos smoke.
- `docker compose up -d` sobe o serviço; `docker compose down` desce limpo.
- Atualizar `.specs/state.md`: setar `02_dockerfile_system_deps` para `concluida`.

TDD não se aplica nesta feature.
