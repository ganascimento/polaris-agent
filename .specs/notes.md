# Notes — Polaris

> Anotações **cross-feature** que orientam decisões futuras. Atualizado por `/build-feature` ao concluir cada feature; lido por `/describe-feature` ao gerar specs novos.
>
> **Regra de inclusão:** só entra aqui o que muda a decisão de uma **feature futura**. Detalhes de implementação local de uma feature concluída ficam no código (`git blame` é a fonte). Se removível sem prejuízo a uma feature pendente, deletar.
>
> **Como ler:** as seções abaixo são pequenas. Pode-se ler tudo, ou filtrar por seção (`## Edge Cases` etc.) com `grep -n "^- \*\*Feature XX"` quando relevante.

---

## Padrões reutilizáveis (consolidados)

- **`owns_session` em entrypoints com sessão opcional.** Funções que aceitam `session: Session | None = None` (parsers, classifiers, services) abrem `_engine_module.get_session()` quando `session is None`, commitam ao final do branch de sucesso, fazem rollback no erro. Quando caller passa `session`, caller mantém UoW. **Sempre lookup tardio via `from polaris.infra.db import engine as _engine_module; _engine_module.get_session()`** — nunca `from polaris.infra.db.engine import get_session` direto — pra que `cli_db` consiga patchar via `monkeypatch.setattr`. Aplicado em features 10, 18, 19, 20, 21, 25, 42; reaplicar em qualquer entrypoint novo do mesmo shape.

- **Schema permissivo no LLM, validação local estrita.** Pydantic do output LLM aceita campos como `Decimal | str`, `int | str`, `datetime | str` (modelo às vezes devolve `"R$ 250,00"` mesmo com schema pedindo `Decimal`). Coerção + regra de negócio em validador local; linhas inválidas viram `flagged_rows` com `reason` enumerado, **não** `raise`. Aplicado em features 19, 20, 21, 29; reaplicar em qualquer parser/classifier que receba dado do usuário via LLM.

- **Heurística vs LLM por tipo de dado.** Dado **estrutural/canônico** (4 dígitos do cartão, CPF, código fixo) → heurística regex authoritative; LLM como fallback. Dado **semântico/contextual** (nome do banco, mês de referência) → LLM precede; heurística como fallback. Ausência total nunca levanta — feature consumidora decide se pergunta no chat.

- **`updated_at` passado em `values` no upsert.** `func.current_timestamp()` em SQLite tem resolução de 1s, quebrando monotonicidade em saves rápidos. Padrão: entidade carrega `datetime.now(UTC)` (microsegundos); repository passa esse valor explícito no upsert. Aplica a todo singleton/config com saves consecutivos (`llm_config`, `locale_config`, `conversation_session.updated_at`, `debate_session.updated_at`). Set-once timestamps (`created_at`) continuam usando `server_default`.

- **Mapper.to_model preserva relationships ao atualizar.** `to_model(entity, row=existing)` sincroniza só colunas; relationships já carregadas ficam intactas. Sync de filhos via método explícito do repository (ex.: `repo.replace_lines(invoice_id, lines)`). Repositories de slices DDD chamam `to_model(entity)` para criar e `to_model(entity, row=existing)` para atualizar; trocas de filhos via método dedicado.

- **Migration `_COLUMNS_ADDED_LATER`.** A 0001 usa `Base.metadata.create_all(tables=...)` snapshot das tabelas iniciais. Quando uma migration futura adiciona **coluna** a uma tabela do snapshot, registrar no mapa `_COLUMNS_ADDED_LATER` em 0001 pra strip-ar a coluna antes do `create_all` — assim a 0001 não precria o que migrations posteriores adicionam. **Tabelas inteiras novas** não precisam disso (vão direto via `op.create_table` na revision nova).

- **Upsert helper.** Toda operação "criar-ou-atualizar por chave única" passa por `polaris.db.upsert.upsert/upsert_returning/upsert_returning_model`. Rejeita batch heterogêneo (`ValueError`); chamadores misturando shapes fazem múltiplas chamadas. **Nunca** `SELECT + INSERT/UPDATE`. **`update_columns=[]` ⇒ insert-only no conflito** (helper troca para `on_conflict_do_nothing`); usado por bootstrap de tabelas-config que precisa preservar ajustes do usuário (feature 46). Exceção: conflict target funcional (`lower(description)`) — usar `select-then-add/update` (dialect-level upsert é frágil aí; ver feature 22).

- **Cache em memória + invalidação explícita para singletons em hot path.** Configs lidas em rota quente (`locale`, `alert_config` futuro) cacheiam process-wide; `service.set()` chama `invalidate_*()` explícito. Fallback gracioso em erro de DB (log `DEBUG`, retorna default) — caminho hot do bot pode invocar leitura durante outra transação SQLite com lock, propagar trava o turno.

- **Slice DDD incremental.** Slice rica nasce com layout completo (`domain/<entity>.py`, `repository.py`, `service.py`, `mapper.py`); slice CRUD começa magra (entidade dataclass sem métodos). Promove a entidade adicionando métodos quando emergir invariante real. Repository **sempre** retorna entidade (nunca `Model`). Slices ricas existentes que servem de template: `cards/`, `expenses/`, `forecasts/`, `conversation/`, `i18n/`, `classification/`.

- **Imports lazy entre slices.** Quando duas slices se referenciam mutuamente (ex.: `expenses ↔ forecasts`, `classification ↔ cards/expenses`), import dentro da função, não top-level — quebra ciclo. Aplica também a sub-pacotes que importam repos no `__init__.py`.

- **Subcomandos administrativos da CLI não disparam `run_startup_migrations`.** Convenção das features 15/16/42: `users`, `llm`, `config`, `locale` rodam sem auto-migrate. `polaris run` (e qualquer entrypoint que efetivamente sirva o bot) é quem dispara.

- **Mock LLM em testes de agente.** Pattern para features de agente (55, 56, e futuras 57/58/59/60): `with patch("polaris.debate.agents._base.structured_output", return_value=pyd_msg):` + `llm_factory = MagicMock(return_value=MagicMock())`. Não há chamada HTTP real — `respx` strict não é necessário porque o ponto de mock fica acima do client. Inspecionar prompt enviado via `struct_mock.call_args.args[2][1].content` (HumanMessage). Loguru sink fixture (`logger.add(io.StringIO(), ...)`) verifica logs de override.

- **Bootstrap migration força `merge` em test seeding.** Quando uma tabela é pré-populada por migration (ex.: `alert_config` em 0005, `market_rate` em 0006), tests que seedam essa tabela diretamente devem usar `session.merge(Model(...))` em vez de `session.add(...)` — `add` viola UNIQUE constraint. Para tests que dependem de DB **vazio** nessa tabela, fazer `session.query(Model).delete(); session.commit()` no setup. Aplica a qualquer table com bootstrap defaults.

- **Repositories de tabelas-config oferecem variantes strict + graceful.** Quando a entidade de domínio valida o `alert_id`/enum em `__post_init__` (ex.: `AlertConfig` rejeita id fora do `ALERT_CATALOG`), uma row órfã deixada por migration antiga ou downgrade quebra o `list_all()` strict. Padrão: manter `list_all()` strict (reflete a invariante) **e** expor `list_all_known()` que captura `Unknown*Error` por row, loga warning, e omite. Caller que tolera desalinhamento (UI/listagem) usa o graceful; caller que exige invariante (job determinístico) usa o strict. Aplicado em feature 37 (`AlertConfigRepository`); reaplicar em qualquer config-table com domain entity validando enum no `__post_init__`.

---

## Edge Cases Conhecidos

- **Threads de background pós-timeout do debate (feature 65).** `DebateOrchestrator.run_decision_with_timeout` envolve o grafo num `ThreadPoolExecutor.shutdown(wait=False)` e marca `debate.status = abandoned` no DB. Python não cancela threads cooperativamente — o thread interno pode continuar rodando e gravar `r1/r2/r3_messages` (ou até `formatted_response`) em DB depois do `abandoned`. Há race: marcação `abandoned` precede o thread terminar; subsequente `completed` pode sobrepor. Aceito no MVP. Mitigação: futura migração para asyncio com cancelamento cooperativo, OU usar `langgraph` async API.

- **Resume do debate após pause depende de `user_supplied_context` populated (feature 62).** O nó `aggregate_after_r1` no grafo LangGraph detecta resume comparando `state["snapshot"]["user_supplied_context"]["entries"]` — se não-vazio, pula re-aggregação. Sem isso, re-invocar o grafo com mesmas r1_messages (que ainda têm o mesmo `missing_info`) pausaria de novo eternamente. Implica que `DebateService.resume_with_user_answer` **deve** sempre injetar via `Snapshot.with_user_context` antes do segundo invoke.

- **`pdftotext` é dependência dura.** `polaris/ingestion/_pdf.py::extract_pdf_text` usa subprocess + Poppler. `FileNotFoundError`/`TimeoutExpired`/`CalledProcessError` viram `RuntimeError` distinto de `UnknownFileError`. Caller (feature 25) trata `RuntimeError` como falha de ambiente, não de classificação. Threshold imagem-vs-texto: 20 chars/página (PRD §5.1.6).

- **TZ normalisation no roundtrip SQLite.** SQLite descarta tzinfo mesmo com `DateTime(timezone=True)`. Mappers que comparem datetimes lidos do DB com datetimes parsed (UTC-aware) precisam normalizar via `_ensure_utc()` ou tratar naive como UTC explicitamente. Sem isso, dedup por timestamp falha silenciosamente. Aplicado em features 24, 40.

- **Dedup de extrato com hora-zero.** `coerce_datetime` faz fallback `time(0, 0, 0)` quando input é só data — comum em extratos Itaú. Duas transações no mesmo dia ficam indistinguíveis pelo timestamp; dedup por `(occurred_at, value, description)` precisa absorver isso, ou usar `external_id` (Nubank fornece, Itaú geralmente não).

- **`reference_month` nulo em fatura.** Heurística + LLM podem ambos falhar; parser deixa `header.reference_month = None` e WARNING. **Feature 23 (matcher) decide o que fazer.** Quando `reference_month` é `None`, validação `last_installment_month vs reference_month + (installments_total - installment_current)` é pulada — linhas válidas vão direto pra `valid`, e o matcher absorve a ambiguidade.

- **Truncamento de input ao LLM.** Faturas: 30k chars; extratos: 40k chars; ingestion log raw response: 8k chars. Sufixo `... [truncated]` sinaliza ao LLM. Extratos extremamente longos (>500 transações) terão linhas além do corte descartadas — parser expõe `total_input_lines` no resultado pra caller comparar com expectativa do usuário.

- **Re-upload de fatura preserva `category` do purchase quando `existing.category != "other"`.** Feature 23 grava purchases com `"other"`; feature 29 substitui por valor real; re-upload **não desfaz** a classificação. Documentado em `polaris/cards/repository.py::CreditCardPurchaseRepository.upsert`.

- **Re-upload de fatura preserva `status=closed`.** `InvoiceRepository.upsert_invoice` força `invoice.status = closed` antes do mapper se `existing` for `closed`. Feature `50_invoice_closing_job` é a única que transiciona `draft → closed`.

- **Cache de tool group em sessão idle.** `is_state_expired` retorna `False` quando `state == idle` (idle não expira por TTL). Cache idle só "limpa" via `reset_to_idle` ou `clear_cached_group` explícito. Em sessão `awaiting_*` o TTL de 30min vale.

- **`installments_remaining` assume meses contíguos.** `(last_y - cur_y)*12 + (last_m - cur_m) + 1`. Estornos com salto de fatura desviam o cálculo. Ajuste manual via `tools_cards` (futura) resolve; documentar quando aparecer caso real.

- **`conversation_session` é hot path.** Hot path do bot já tem transação ativa — abrir 2ª sessão SQLite contra o mesmo arquivo trava no lock. Cache em memória + fallback gracioso é mandatório (ver "Padrões reutilizáveis"). Replicar para qualquer outro singleton-config consumido em loop.

- **`credit_card_invoice_line.category` NÃO existe no schema.** Categoria mora em `credit_card_purchase` (parcelas herdam). PRD §9.7 será reinterpretado pela feature 34 (`correct_transaction_category` com `source_type` discriminator que resolve `purchase_id` e atualiza `credit_card_purchase.category`).

---

## Calibração em Uso

- **Fuzzy/embedding similarity (delta sync de templates).** `fuzzy_threshold=0.85`, `ambiguous_threshold=0.70`, `margin=0.05`. Chutes informados — ajustar se delta sync ficar ruidoso na prática.

- **Statement matcher (débito → entry).** `day_window=5`, `sim_threshold=0.70`, `ambiguous_threshold=0.55`. Mais permissivos que invoice matcher porque descrições de extrato são mais ruidosas.

- **Pattern thresholds em `forecasts/domain/services/patterns.py`.** `CATEGORY_OVERAGE_THRESHOLD=Decimal("1.30")`, `END_OF_MONTH_THRESHOLD=Decimal("0.60")`. PRD §5.3 fixa no MVP. Alteração quebra 7 testes de patterns.

- **TTLs de sessão de conversa.** `STATE_TTL=30min`, `RECENT_EXCHANGES_TTL=2h`, `DEBATE_MAX_DURATION=24h` (consumido por feature 51), `MAX_RECENT_EXCHANGES=10` (FIFO trim).

- **Tool retry cap.** `MAX_RETRIES_PER_TOOL=3` por tool, por turno (tools.md §4). Sem retry persistente entre turnos.

- **Few-shot K corrections.** `Settings.classifier_few_shot_k` (env `CLASSIFIER_FEW_SHOT_K`, default 10, ge=0, le=50); `=0` desabilita o bloco no prompt.

- **Snapshot de preços de LLM (abril/2026).** Tabela em `llm_pricing` é code-only; atualizar = PR + restart (PRD §7.5.9). Valores são placeholders calibrados pelas tabelas públicas — revisar quando provider mudar pricing.

- **Audio confidence threshold (feature 44).** `AUDIO_CONFIDENCE_THRESHOLD=0.6` é chute inicial baseado em `exp(avg_logprob)` agregado por duração. Abaixo disso o handler pede confirmação eco do transcript. Calibrar com uso real — se o usuário reclamar de "muito perguntando" baixar pra 0.4; se transcrições ruins escaparem, subir pra 0.7.

- **`MissingInfoAggregator` agrupa por top-3 tokens significativos (feature 61).** Normalização: lowercase + strip punctuation + remove stopwords + alfabética; `_TOPIC_KEY_TOKENS=3`. Sem embeddings no MVP. Se em uso real ficar ruidoso (perguntas semanticamente iguais com tokens diferentes não agrupam), trocar por embeddings ou ajustar stopwords/N. Stopword list inicial em `polaris/debate/domain/services/missing_info_aggregator.py::_STOPWORDS`.

---

## Decisões de Implementação (cross-feature)

- **Engine SQLAlchemy lazy.** `polaris/db/engine.py` expõe `get_engine()` (e `get_session()`); nunca um `engine` global no top-level. `create_engine(get_settings()...)` em import-time força `Settings()` a validar envs durante `import polaris.db`, quebrando `polaris --version` sem envs configuradas. Features novas usam `from polaris.db import get_engine` — nunca importam `engine` direto.

- **`alembic.ini` resolvido pelo cwd.** `Config("alembic.ini")` em `polaris/db/maintenance.py` (consumido por `startup.py` e pelo CLI `polaris/cli/db.py`) é relativo. Container: `WORKDIR=/app` + copies cobrem. Dev: cwd é raiz do repo. Se algum dia precisar rodar de outro diretório, embrulhar `alembic.ini` + `migrations/` dentro do pacote `polaris/` via `importlib.resources`.

- **Plumbing de migration vive em `polaris/db/maintenance.py`.** `_alembic_config`, `_make_backup` (genérico, prefix-driven), `_rotate_backups`, `manual_backup`, `restore_from`, `rollback_one` ficam em `maintenance.py`. `polaris/db/startup.py` é fachada fina sobre eles e re-exporta `run_startup_migrations`, `_rotate_backups`, `command` para retrocompat dos testes da feature 06. **Apenas `pre-migrate-*` é rotacionado (mantém 10);** `manual-*`, `pre-restore-*` e `pre-rollback-*` não rotacionam (frequência baixa). `db migrate` ignora `SKIP_AUTO_MIGRATE` — operador chamou explicitamente.

- **`configure_logging()` no callback do CLI, não no import.** Em `app.callback()` em `polaris/cli/main.py` pra que `polaris --version`/`--help` não criem `${DATA_DIR}/logs/`. Subcomandos administrativos podem confiar que logger já está configurado pelo callback raiz.

- **`server_default` em todos os campos com `default=`.** Inserts via SQL cru (testes, bootstrap futuro) precisam que defaults estejam no DDL. Padrão: `default=X` ganha também `server_default=str(X)` (`"1"`/`"0"` para bool, número como string para int/numeric, `.value` para enum).

- **Drift check models ↔ migration head.** `tests/integration/db/test_alembic_drift.py` exige `compare_metadata` zero-diff. Limitação conhecida: SQLite + SQLAlchemy 2.0 não reflete índices de expressão (`func.lower(...)`) — testes funcionais (insert duplicado → `IntegrityError`) cobrem o que o drift check perde.

- **Bootstrap de tabelas-config via migration de dados.** `alert_config` (feature 46) e quaisquer outras pré-populações canônicas: migration faz `op.bulk_insert` com dados frozen-in-time (não importa do código de domínio — regra Alembic clássica de data migration). Service expõe `bootstrap_defaults()` via upsert idempotente como rede de segurança runtime, mas **não** chama no startup.

- **Auto-registry de grupos de tools.** `polaris/tools/{expenses,cards,forecasts,alerts,analysis,system}.py` registram em `TOOL_GROUPS` no import. `get_tools(context)` retornando `[]` é exit graceful (`bot.group_not_implemented`). Features 34-39 preenchem **modificando o próprio módulo do grupo**, sem mexer no orchestrator.

- **`ToolContext` por turno.** `(telegram_user_id, locale, now)` passado pelo orchestrator a `group.get_tools(context)`. Sem globals/thread-local. Grupos sem context-needed podem ignorar o argumento.

- **Confirmação de tools destrutivas.** Tool retorna `Result.from_fail("permission_denied", ...)` quando `confirm=False` default. Orchestrator persiste `state=awaiting_confirmation` + payload; próximo turno usuário responde sim/não → re-invoca com `confirm=True` merged em args, ou reset to idle. Argumento `confirm: bool = False` no schema Pydantic da tool.

- **Schemas Pydantic v2 com `@field_validator @classmethod`.** Sem `@classmethod`, assinatura do callable vira `(value, info)` em vez de `(cls, value)`, quebrando validators chamados com valores explícitos. Padrão obrigatório em features novas; refatorar schemas existentes ao tocar no arquivo.

- **Fixture `populate_db` em testes integration de tools commita antes de yield.** Handlers de tool abrem sessão própria; SQLite trava se houver outra transação aberta com escrita não-commitada na mesma DB file. Pattern: `session.add(...); session.commit(); yield`.

- **Subprocess vs in-memory.** Testes integration usam **SQLite efêmero em arquivo** (`tempfile.NamedTemporaryFile`) + `alembic upgrade head` — nunca `:memory:`, nunca mocks de DB. PRD §7.6.3.

---

## Dívida Técnica

- **`Snapshot.cashflow_projection.months` é stub na feature 53.** O service materializa 12 `MonthlyCashflow` com `inflows=0`, `fixed_outflows=0`, `card_outflows=0`, `projected_balance_end=current_balance` — `current_balance` é real, mas a projeção mensal não. `data_quality.caveats` só sinaliza histórico curto (`months_of_history < 3`), não a stub-ness da projeção. **Agentes 55/56/57 recebem zeros sem caveat dedicado.** Promover quando `ForecastsService` ganhar projeção multi-mês: substituir o stub por loop sobre `forecast_month_close` ou helper agregado, e adicionar caveat `("cashflow_projection", "projection_unavailable")` se a fonte falhar.

- **Heavy deps no dev local (faster-whisper, pdftotext, langchain).** `pip install -e .[dev]` foi feito com `--no-deps` + libs leves manuais porque `pdftotext` exige `libpoppler-cpp-dev` e `faster-whisper` baixa modelos de centenas de MB. Em produção o `Dockerfile` cobre (volume em `${DATA_DIR}/whisper_models` via `STT_MODEL_DIR`). Em dev local sem `faster-whisper` instalado: `_get_model()` levanta `ModuleNotFoundError`, handler de voz captura como `AudioTranscriptionError` e responde `bot.audio_transcription_failed`. Pra exercitar voz em dev: `apt install libpoppler-cpp-dev` + `pip install faster-whisper` (1º run baixa modelo `small` ~500MB pro `STT_MODEL_DIR`).

- **API key em texto puro em `llm_config`.** Cripto at-rest fora de escopo do MVP (PRD §7.5.8). Revisitar pós-MVP.

- **Sem coluna pra `error_message` em `ingestion_log`.** `record_failed` loga via `loguru` mas não persiste a mensagem na tabela. Adicionar = migration nova; aceitar quando aparecer demanda real.

- **`add_expense_template` quitação antecipada e reativação.** Templates desativados não reativam automaticamente em `update_value`; `noop` no planner. Caso de uso real ainda não existe — promover quando aparecer.

- **`docker build` real não validado em dev.** `docker compose config` é smoke test estático. Build completo (~1.5GB de deps + compilação Poppler) fica para CI (feature 74) ou execução manual.

- **`forecast_card_freed` semântica de mês de liberação.** Libera no mês seguinte ao `last_installment_month` (parcela final é cobrada em `last`, dinheiro disponível em `next`). Mude se PRD §5.1.5 evoluir.

- **`BankTransactionRepository.outflows_after_day_in_month` é SQLite-specific.** Usa `func.cast(func.strftime("%d", occurred_at), Integer)`. Migrar pra Postgres = trocar por `EXTRACT(day FROM ...)`. Documentado para reuso por feature 47.
