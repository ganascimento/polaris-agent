# State — Polaris

> Roadmap de implementação. Cada feature mapeia para `.specs/features/XX_nome/` com `spec.md` (gerado por `/describe-feature`) e `tasks.md`.
>
> **Status:** `pendente` | `tdd_phase1` | `tdd_rejected` | `em_desenvolvimento` | `concluida`
>
> **Convenção:** features são numeradas sequencialmente (00-75). Dependências apontam outras features pelo número (não obriga ordem numérica de execução — `/build-feature` escolhe a próxima `pendente` com dependências `concluida`). Bloco refere a [`tasks.md`](./tasks.md). Use cases referem a seções de [`use_cases.md`](./use_cases.md).
>
> Última feature concluída: 75 (`package_restructure`).

---

## Bloco 1.0 — Infra base

| #   | Feature                  | Status    | Depende | Use cases | Notes                                                               |
| --- | ------------------------ | --------- | ------- | --------- | ------------------------------------------------------------------- |
| 00  | project_skeleton         | concluida | —       | —         | `pyproject.toml` + estrutura de módulos + entrypoint CLI `polaris`  |
| 01  | dotenv_loading           | concluida | 00      | §1, §11   | `.env.example` versionado; `python-dotenv` em dev local             |
| 02  | dockerfile_system_deps   | concluida | 00      | §11       | `Dockerfile` + `docker-compose.yml` + `lnav` + `poppler-utils`      |
| 03  | db_models_alembic        | concluida | 00, 01  | §11       | SQLAlchemy 2.x + todas as tabelas de `schema.md` + migration 0001   |
| 04  | upsert_helper            | concluida | 03      | §11       | `insert().on_conflict_do_update()` por chave única                  |
| 05  | logging_redaction        | concluida | 01      | §11       | `loguru` + rotação diária + redaction de keys/tokens/PII            |
| 06  | startup_migration_backup | concluida | 03, 05  | §1, §11   | `alembic upgrade head` no startup + backup pré-migrate (10 últimos) |

---

## Bloco 1.1 — Telegram + LLM básico

| #   | Feature                    | Status    | Depende            | Use cases | Notes                                                                              |
| --- | -------------------------- | --------- | ------------------ | --------- | ---------------------------------------------------------------------------------- |
| 07  | telegram_long_polling      | concluida | 00, 05, 06         | §1, §11   | Bot via `python-telegram-bot` long-polling, base handler                           |
| 08  | auth_gateway_bootstrap     | concluida | 07                 | §1, §11   | Gateway por `telegram_user_id`; modo bootstrap loga ID se vazio                    |
| 09  | llm_config_persistence     | concluida | 03, 04             | §1, §9    | Tabela `llm_config` (singleton) + load/save                                        |
| 10  | llm_wrapper_multi_provider | concluida | 09                 | §6        | `get_llm()` cobrindo OpenAI / Anthropic / Gemini via LangChain                     |
| 11  | llm_pricing_table          | concluida | 03                 | §10       | Tabela `(provider, model)` → preço in/out → `cost_estimate`                        |
| 12  | llm_usage_table            | concluida | 03, 10, 11         | §10       | Registra cada chamada (sucesso/falha) com tokens, latência, custo                  |
| 13  | llm_budget_gate            | concluida | 12                 | §10       | Cache em memória do gasto mensal + bloqueio quando excede `LLM_MONTHLY_BUDGET_USD` |
| 14  | structured_output_retry    | concluida | 13                 | §11       | `with_structured_output` + 2 retries com re-prompt do erro de schema               |
| 15  | cli_users                  | concluida | 03, 04, 08         | §1, §9    | `polaris users add/remove/list`                                                    |
| 16  | cli_llm_config             | concluida | 09, 11, 13, 14, 15 | §9        | `polaris llm show/set-provider/set-model/set-key/test` + `polaris config show`     |
| 17  | setup_readme               | concluida | 08, 15, 16         | §1        | Documentação inicial: `@BotFather` → token, modo bootstrap → ID                    |

---

## Bloco 1.2 — Ingestão de dados

| #   | Feature                       | Status    | Depende        | Use cases | Notes                                                                                                                                                                             |
| --- | ----------------------------- | --------- | -------------- | --------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 18  | file_classifier               | concluida | 10, 14         | §3        | LLM classifier (planilha/fatura/extrato/desconhecido) + heurística `pdftotext` < 20 chars/página = imagem                                                                         |
| 19  | parser_spreadsheet            | concluida | 10, 14         | §2, §3    | Parser CSV/XLSX/ODS de gastos fixos com structured output                                                                                                                         |
| 20  | parser_invoice                | concluida | 10, 14         | §3        | Parser PDF de fatura: linhas com `description`, `value`, `installment_current/total`, `last_installment_month`; extrai `closing_date` e popula `credit_card.closing_day` se vazio |
| 21  | parser_statement              | concluida | 10, 14         | §3        | Parser PDF/CSV de extrato; preenche `00:00` quando só data                                                                                                                        |
| 22  | delta_sync_spreadsheet        | concluida | 19, 04         | §3        | Embeddings semânticos contra `fixed_expense_template`; ambíguo → pergunta no chat                                                                                                 |
| 23  | invoice_purchase_matching     | concluida | 20, 22, 04     | §3        | `(card_id, lower(description), installments_total, first_installment_month)` + fallback embeddings + ambíguo → pergunta                                                           |
| 24  | statement_entry_matching      | concluida | 21, 22, 04     | §3        | Match débito → `fixed_expense_entry` em aberto (marca `paid_at`); dedup `bank_transaction` por `external_id` ou `(occurred_at, value, description)`                               |
| 25  | ingestion_inline_confirmation | concluida | 08, 22, 23, 24 | §3        | Botões inline pra match/duplicata/categoria; usuário confirma antes de persistir                                                                                                  |
| 26  | ingestion_log                 | concluida | 03, 09, 25     | §3        | Registro com `parsed_count`, `flagged_count`, `validation_status`                                                                                                                 |
| 27  | monthly_materialization       | concluida | 04, 24         | §3        | Função idempotente `template → entry` no dia 1 (registro no scheduler é parte de `49`)                                                                                            |

---

## Bloco 1.3 — Classificação automática

| #   | Feature                     | Status   | Depende    | Use cases | Notes                                                                                   |
| --- | --------------------------- | -------- | ---------- | --------- | --------------------------------------------------------------------------------------- |
| 28  | taxonomy_enum               | concluida | 03         | §4        | Categorias de §5.2.1 como enum/tabela                                                   |
| 29  | transaction_classifier      | concluida | 10, 14, 28 | §4        | LLM com structured output → categoria                                                   |
| 30  | classification_cache        | concluida | 03, 04, 28 | §4        | `transaction_category_cache` (descrição normalizada → categoria + source)               |
| 31  | few_shot_corrections        | concluida | 30, 29     | §4        | Últimas K linhas com `source = user_correction` injetadas no prompt                     |
| 32  | subscription_subcategorizer | concluida | 29         | §4        | Atribui `subscription_subcategory` em `fixed_expense_template` / `credit_card_purchase` |

---

## Bloco 1.4 — Interface conversacional + tools

| #   | Feature                    | Status   | Depende        | Use cases | Notes                                                                                                                                           |
| --- | -------------------------- | -------- | -------------- | --------- | ----------------------------------------------------------------------------------------------------------------------------------------------- |
| 33  | tool_loader_dispatcher     | concluida | 10, 14, 41, 42 | §5        | Function calling + 2-turn lazy loading (classifica grupo → carrega subset)                                                                      |
| 34  | tools_expenses             | concluida | 03, 33         | §5        | `list_expenses`, `mark_expense_paid`, `update_expense_value`, `get_transactions`, `get_spend_by_category`, `correct_transaction_category`, etc. |
| 35  | tools_cards                | concluida | 03, 33         | §5        | `list_cards`, `add_card`, `list_invoices`, `list_purchases_active`, etc.                                                                        |
| 36  | tools_forecasts            | concluida | 03, 33         | §5, §8    | `forecast_month_close`, `forecast_card_freed`, `get_pattern_insights`                                                                           |
| 37  | tools_alerts               | concluida | 33, 46         | §5, §7    | `list_alerts`, `enable_alert`, `disable_alert`, `update_alert_threshold`                                                                        |
| 38  | tools_analysis             | concluida | 33, 65         | §6        | `evaluate_purchase` (dispatch debate), `get_recent_decisions` (cross-block: depende do debate completo)                                         |
| 39  | tools_system               | concluida | 33, 09, 16, 66 | §5, §10   | `get/set_locale`, `get_llm_config`, `get_llm_stats`, `get_market_rates`, `update_market_rate`                                                   |
| 40  | conversation_session_state | concluida | 03, 04         | §5        | Máquina de estado + sliding window (`recent_exchanges`); TTLs                                                                                   |
| 41  | tool_group_cache           | concluida | 40             | §5        | Cache do grupo classificado em `state_payload`; reset ao `idle` ou TTL 30min                                                                    |
| 42  | i18n_locale                | concluida | 03  | §12       | JSONs `pt-BR.json` / `en-US.json` (camadas 1+2 de §5.6.4) + CLI `polaris locale show/set`                                                       |

---

## Bloco 1.5 — Áudio (entrada por voz)

| #   | Feature                    | Status   | Depende    | Use cases | Notes                                                                      |
| --- | -------------------------- | -------- | ---------- | --------- | -------------------------------------------------------------------------- |
| 43  | faster_whisper_integration | concluida | 00         | §5        | Download do modelo (`STT_MODEL_SIZE`, default `small`) + transcrição local |
| 44  | telegram_voice_handler     | concluida | 07, 33, 43 | §5        | Recebe `voice`/`audio` → STT → injeta como mensagem texto no orquestrador  |

---

## Bloco 1.6 — Alertas (jobs proativos)

| #   | Feature                | Status   | Depende        | Use cases | Notes                                                                                                   |
| --- | ---------------------- | -------- | -------------- | --------- | ------------------------------------------------------------------------------------------------------- |
| 45  | alerts_scheduler       | concluida | 00             | §7        | APScheduler in-process; registry pattern pra cron jobs                                                  |
| 46  | alert_config_bootstrap | concluida | 03, 04         | §2, §7    | Pré-popula `alert_config` no first-run com 1 linha por alerta do catálogo (defaults de §5.4.3)          |
| 47  | alert_catalog_rules    | concluida | 03, 46         | §7        | Regras determinísticas dos 12 alertas (SQL); produz `(alert_id, dedup_key, payload)`                    |
| 48  | alert_formatter_llm    | concluida | 10, 47         | §7        | LLM opcional pra texto natural amigável; pode ser desabilitado                                          |
| 49  | morning_evening_jobs   | concluida | 45, 47, 48, 27 | §7        | Jobs 08h e 20h (registra também a função de `27` no cron diário)                                        |
| 50  | invoice_closing_job    | concluida | 03, 45         | §3, §7    | Diário: percorre `credit_card_invoice` `status = draft` e fecha onde `closing_date <= today`            |
| 51  | session_cleanup_job    | concluida | 40, 45, 07     | §7        | A cada 5min: varre sessões expiradas, notifica usuário, reseta `state` ou marca debate como `abandoned` |
| 52  | alert_history_dedup    | concluida | 03, 04, 47, 49 | §7        | Persiste em `alert_history` com UNIQUE `(alert_id, dedup_key)`; popula `notified_at` ao enviar          |

---

## Bloco 1.7 — Debate multi-agente

| #   | Feature                 | Status   | Depende            | Use cases  | Notes                                                                                                                                                                                                              |
| --- | ----------------------- | -------- | ------------------ | ---------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| 53  | debate_snapshot         | concluida | 03                 | §6         | Materializa os 8 campos do contrato: `decision_request`, `cashflow_projection`, `emergency_reserve`, `spending_patterns`, `credit_card_commitments`, `market_assumptions`, `data_quality`, `user_supplied_context` |
| 54  | agent_message_schema    | concluida | 14                 | §6         | Pydantic v2 schema da mensagem do agente (`stance`, `confidence`, `data_used`, `responds_to`, `conditions`, `missing_info`)                                                                                        |
| 55  | agent_conservative      | concluida | 10, 14, 53, 54     | §6         | System prompt + função objetiva (minimizar risco)                                                                                                                                                                  |
| 56  | agent_quality_of_life   | concluida | 10, 14, 53, 54     | §6         | System prompt + função objetiva (maximizar bem-estar)                                                                                                                                                              |
| 57  | agent_investments       | concluida | 10, 14, 53, 54, 66 | §6         | System prompt + função objetiva (maximizar retorno); consome `market_rate`                                                                                                                                         |
| 58  | debate_round_1          | concluida | 55, 56, 57         | §6         | R1 paralela: 3 agentes isolados emitem stance + confidence                                                                                                                                                         |
| 59  | debate_round_2          | concluida | 58                 | §6         | R2 sequencial (Conservador → QoL → Investimentos) com `responds_to` obrigatório                                                                                                                                    |
| 60  | debate_round_3          | concluida | 59                 | §6         | R3 condicional: dispara só com mudança de stance em R2 + refute pendente                                                                                                                                           |
| 61  | need_info_aggregation   | concluida | 58, 40, 07         | §6         | 2+ agentes pedindo mesmo dado → pausa + pergunta no chat; 1 agente → caveat                                                                                                                                        |
| 62  | debate_checkpointer     | concluida | 03, 61             | §6         | LangGraph checkpointer + SQLite; retomada após resposta horas depois e após restart                                                                                                                                |
| 63  | deterministic_judge     | concluida | 54, 59             | §6         | Pesos, limiares parametrizáveis, descarte sem `data_used`, resolução de `conditional`, geração de caveats; produz veredito estruturado                                                                             |
| 64  | debate_formatter        | concluida | 10, 63, 42         | §6         | Reformata em prosa amigável **sem alterar** `recommendation`, `confidence`, `weights_applied` ou `caveats`                                                                                                         |
| 65  | debate_timeouts         | concluida | 58, 59, 60, 64     | §6         | Deadline global 150s + timeouts menores por chamada (R1 45s, R2/R3 25s/agente, formatter 10s); sem retry                                                                                                           |
| 66  | market_rate_table_tools | concluida | 03, 04, 33         | §2, §6, §9 | Tabela `market_rate` + bootstrap defaults + tool `update_market_rate` (chat) + `polaris market set` (CLI)                                                                                                          |

---

## Bloco 1.8 — Observabilidade (CLI)

| #   | Feature   | Status   | Depende | Use cases | Notes                                                                               |
| --- | --------- | -------- | ------- | --------- | ----------------------------------------------------------------------------------- |
| 67  | cli_stats | concluida | 12, 13  | §9, §10   | `polaris stats` (sumário, `--month`, `--by-role`, `--by-model`, `budget`, `errors`) |
| 68  | cli_logs  | concluida | 05, 02  | §9        | `polaris logs view/tail/path` (TUI via `lnav`)                                      |
| 69  | cli_db    | concluida | 03, 06  | §9, §11   | `polaris db migrate/rollback/backup/restore`                                        |

---

## Bloco 1.9 — Testes

| #   | Feature                | Status   | Depende | Use cases | Notes                                                                                                                                                                                             |
| --- | ---------------------- | -------- | ------- | --------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 70  | test_infrastructure    | concluida | 03      | §10, §11  | `conftest.py` + fixture `integration_db` (SQLite efêmero + Alembic) + helpers de mock LLM (`respx` strict mode)                                                                                   |
| 71  | flow_integration_tests | concluida | 70      | §1-§8     | Pelo menos 1 integration test por fluxo do PRD §9 (8 fluxos) — auditoria documentada em `tests/integration/_flow_coverage.md`                                                                      |
| 72  | debate_test_matrix     | concluida | 70, 65  | §6        | Matriz M1-M9 documentada em `tests/integration/debate/_matrix_coverage.md`; M7 (budget × debate) era único gap; demais delegam pra testes existentes via `test_matrix.py` |
| 73  | judge_unit_tests       | concluida | 70, 63  | §6        | 25 testes pré-existentes cobrem 5 eixos do PRD §6.3; auditoria documentada em `tests/unit/debate/_judge_coverage.md`                                                                              |
| 74  | ci_pipeline            | concluida | 70      | §10, §11  | `.github/workflows/ci.yml` — checkout → setup-python 3.12 → apt poppler → pip install -e .[dev] → ruff check → ruff format --check → pytest -q --maxfail=1                                       |

---

## Bloco 2.0 — Pós-MVP / Refactors estruturais

| #   | Feature             | Status   | Depende | Use cases | Notes                                                                                                                                                                       |
| --- | ------------------- | -------- | ------- | --------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 75  | package_restructure | concluida | 74      | —         | Reorganiza `polaris/` em `entrypoints/` (bot, cli, scheduler) + `infra/` (audio, config, db, i18n, llm, observability, integrations vazio) + slices flat. `tools/` e `schemas/` permanecem flat. `git mv` + sed em imports; zero mudança de comportamento; suíte passa idêntica. |

---

## Notas cross-block

- **`38_tools_analysis` depende de `65_debate_timeouts`** — debate inteiro pronto antes da tool dispatcher; a tool não pode existir como stub porque o veredito é o retorno principal.
- **`45_alerts_scheduler` destrava todos os jobs** (`27`, `49`, `50`, `51`); a função de `27` pode ser implementada antes, mas o registro no cron mora em `49`.
