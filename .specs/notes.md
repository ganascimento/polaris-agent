# Notes — Polaris

> Edge cases conhecidos, decisões de implementação e dívida técnica acumulada durante o desenvolvimento das features. Atualizado por `/build-feature` ao concluir cada feature; lido por `/describe-feature` ao gerar specs novos.

---

## Edge Cases Conhecidos

_(vazio — popular conforme features forem concluídas)_

---

## Decisões de Implementação

- **Feature 01 — `env_ignore_empty=True` no `Settings`.** Pydantic v2 falha ao coagir string vazia em `bool` para `SKIP_AUTO_MIGRATE=`. O comportamento esperado pelo usuário ao deixar a variável vazia no `.env` é "use default", então adicionamos `env_ignore_empty=True` no `model_config`. Isso afeta **todos** os campos: env empty → fallback ao default. **Onde aplicar:** se uma feature futura precisar diferenciar "ausente" de "explicitamente vazio", terá de ler `os.environ` em separado.

- **Feature 02 — `env_file` com `required: false`.** No `docker-compose.yml`, `env_file: [path: .env, required: false]` permite subir o serviço sem `.env` no host (CI, ambiente de teste). É sintaxe moderna do compose v2; `docker compose config` valida limpo. **Onde aplicar:** novos compose files no projeto seguem o mesmo padrão.

- **Feature 02 — `docker build` não validado em dev local.** O build real exige download de ~1.5 GB de deps Python (langchain, faster-whisper) + compilação de `libpoppler-cpp-dev` que demora vários minutos. `docker compose config` foi validado como smoke test estático; o build completo deve ser executado por pipeline CI ou pelo usuário. Critérios de tamanho/binários da imagem (lnav/pdftotext) ficam em backlog de validação manual até CI ser cabeada (feature 74).

- **Feature 03 — `Base.metadata.create_all` na migration 0001.** Em vez de despejar 17 `op.create_table(...)` manualmente (~1000 linhas, alto risco de drift entre `schema.md` e a migration), a migration inicial chama `Base.metadata.create_all(bind=op.get_bind())`. Funciona porque é o snapshot inicial; o `downgrade()` faz `drop_all()`. **Regra para migrations futuras:** alterações de schema usam `op.create_table`, `op.add_column`, `batch_alter_table` etc. (forma canônica do Alembic) — nunca `metadata.create_all` em migrations subsequentes, pois isso atropela o estado.

- **Feature 03 — `server_default` em todos os campos com default.** Inserts via SQL cru (em testes ou bootstrap futuro) precisam que defaults estejam no DDL, não só no Python. Padrão: campos com `default=X` ganham também `server_default=str(X)` (`"1"`/`"0"` para bool, número como string para int/numeric, valor `.value` para enum). **Onde aplicar:** features futuras que adicionem campos com default seguem o mesmo padrão.

- **Engine SQLAlchemy lazy.** `polaris/db/engine.py` expõe `get_engine()` (e `get_session()` que usa internamente), nunca um `engine` global construído no import. Razão: `create_engine(get_settings().database_url, ...)` no top-level força `Settings()` a validar envs no momento do `import polaris.db` — quebraria `polaris --version` e qualquer chamada Alembic em ambiente sem `TELEGRAM_BOT_TOKEN`/`LLM_API_KEY`. **Onde aplicar:** features futuras que precisem de engine usam `from polaris.db import get_engine` — nunca importam um símbolo `engine` direto.

- **`configure_logging()` no callback do CLI, não no import.** A chamada vive em `app.callback()` em `polaris/cli/main.py` para que `polaris --version` e `polaris --help` não criem `${DATA_DIR}/logs/` antes do usuário sequer ter rodado o serviço. **Onde aplicar:** subcomandos administrativos futuros podem confiar que o logger já está configurado pelo callback raiz.

- **`alembic.ini` resolvido pelo `cwd`.** `polaris/db/startup.py` usa `Config("alembic.ini")` (relativo ao cwd). No container, `WORKDIR=/app` + `COPY alembic.ini ./` + `COPY migrations ./migrations` no Dockerfile garantem que o auto-migrate funciona. Em dev, o cwd é a raiz do repo, onde alembic.ini já mora. **Onde aplicar:** se algum dia precisar rodar `polaris run` de outro diretório, embrulhar `alembic.ini` + `migrations/` dentro do pacote `polaris/` e usar `importlib.resources`.

- **Upsert batch exige chaves uniformes.** `polaris/db/upsert.py` rejeita com `ValueError` lista de dicts onde os rows não compartilham as mesmas chaves — SQLAlchemy não consegue inserir batch heterogêneo (cada coluna ausente sem default explícito quebra o INSERT). **Onde aplicar:** chamadores que precisem misturar shapes fazem múltiplas chamadas, uma por shape.

- **Drift check entre models e migration head.** `tests/integration/db/test_alembic_drift.py` roda `compare_metadata` e exige diff vazio. Cobre o critério "alembic check confirma sincronia" do spec da feature 03. **Limitação conhecida:** SQLite + SQLAlchemy 2.0 não consegue refletir índices baseados em expressão (`func.lower(...)`), então emitidos warnings e a checagem desses índices é feita só pelos testes funcionais (insert duplicado falha com `IntegrityError`).

- **`Mapper.to_model` preserva relationships ao atualizar.** Quando `row` é fornecido, o helper sincroniza apenas colunas; relationships já carregadas ficam intocadas. Razão: replace cego sob `cascade="all, delete-orphan"` causa delete+insert dos mesmos filhos (arriscado, conflito de PK no flush, sem ganho real). Quando `row=None` (criando), relationships são construídas normalmente via Mapper aninhado. Sync de filhos em update é responsabilidade explícita do repository (ex.: `repo.replace_lines(invoice_id, lines)` no futuro). **Onde aplicar:** repositories de slices DDD chamam `to_model(entity)` para criar e `to_model(entity, row=existing)` para atualizar campos; trocas de filhos via método dedicado no repository.

- **Slice DDD exemplar: `polaris/cards/`.** Primeira slice DDD completa do projeto, serve de template para as demais (`expenses/`, `forecasts/`, `debate/`, etc.). Layout entregue: `domain/invoice.py` (Aggregate `Invoice` + value object-like `InvoiceLine`, métodos `close/is_overdue/can_accept_purchase`), `domain/exceptions.py`, `mapper.py` (`InvoiceMapper` + `InvoiceLineMapper` aninhado via `relationships`), `repository.py` (`InvoiceRepository` com `list_draft_due_by` e `save`), `service.py` (`CardsService.close_due_invoices` — caso de uso end-to-end). Testes: 10 unit no domínio (zero DB), 7 integration cobrindo Mapper/repo/service contra SQLite efêmero. **Onde aplicar:** features futuras (35 tools_cards, 50 invoice_closing_job, 38 tools_analysis, 53 debate_snapshot) consomem `polaris/cards/` em vez de criar slice nova; demais slices ricas (`expenses/`, `forecasts/`, `debate/`) seguem o mesmo template.

- **Relationships ORM adicionadas sob demanda.** `CreditCardInvoiceModel.lines` (one-to-many com `cascade="all, delete-orphan"`, `lazy="selectin"`) e contraparte `CreditCardInvoiceLineModel.invoice` foram adicionadas pelo trabalho de `cards/` — não por feature 03 originalmente. Schema não muda (relationships são puramente ORM, sem DDL); drift test continua zero-diff. **Onde aplicar:** próximas slices DDD adicionam `relationship()` nos Models que precisam de aggregate, sem migration nova.

---

## Dívida Técnica

- **Heavy deps no dev local (faster-whisper, pdftotext, langchain).** No ambiente de desenvolvimento atual o `pip install -e .[dev]` foi feito com `--no-deps` + instalação manual das libs leves (typer, pydantic, sqlalchemy, alembic, loguru, etc.) porque `pdftotext` exige `libpoppler-cpp-dev` e `faster-whisper` baixa modelos de centenas de MB. Em produção o `Dockerfile` (feature 02) instala tudo. Ver `.venv/` local. Quando `pdftotext`/`faster-whisper` forem efetivamente consumidos (features 18, 20, 21, 43), pode ser necessário `apt install libpoppler-cpp-dev` no host de dev.
