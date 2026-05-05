# Feature 72 — debate_test_matrix

## Objetivo

Garantir cobertura formal dos **9 cenários canônicos do protocolo de debate** listados em `.specs/tasks.md` para Bloco 1.7 e referenciados em PRD §6.4. Boa parte dos cenários já tem teste por feature individual (53-65); esta feature **audita** o estado atual, **completa lacunas** e **consolida** a matriz num único módulo de teste rodável de ponta a ponta — `tests/integration/debate/test_matrix.py`.

A matriz canônica (PRD §6.4 + tasks.md):

| #   | Cenário                                                       | Onde está hoje                                                                       | Ação        |
| --- | ------------------------------------------------------------- | ------------------------------------------------------------------------------------ | ----------- |
| M1  | Caminho feliz R1 + R2 (R3 não dispara)                        | `tests/integration/debate/test_round_1.py`, `test_round_2.py`, `test_debate_graph.py` | auditar     |
| M2  | R3 condicional dispara (mudança de stance + refute pendente)  | `tests/integration/debate/test_round_3.py`                                            | auditar     |
| M3  | `need_info` com pausa/retomada (2+ agentes pedindo o mesmo)   | `tests/integration/debate/test_debate_service_pause_resume.py` + `test_snapshot_with_user_context.py` | auditar     |
| M4  | Retomada após restart simulado do container                   | parcial em `test_debate_service_pause_resume.py`                                     | gap likely  |
| M5  | Agente malformado (schema inválido) — agente é descartado     | parcial em `test_agent_message_schema.py`                                            | gap likely  |
| M6  | Timeout (R1/R2/R3/formatter)                                  | `tests/integration/debate/test_debate_timeouts.py`                                    | auditar     |
| M7  | Budget gate bloqueia mid-debate                               | nenhum teste cruza budget × debate hoje                                              | **FALTA**   |
| M8  | Snapshot pobre (`data_quality.caveats` populado)              | parcial em `test_snapshot_builder.py`                                                | gap likely  |
| M9  | Formatter LLM tentando alterar `recommendation`/`confidence`/`weights_applied`/`caveats` (deve ser ignorado) | parcial em `test_debate_formatter.py` | auditar |

A feature entrega:

1. `tests/integration/debate/test_matrix.py` — arquivo único agregando os 9 cenários, cada um como uma função `test_M{n}_{slug}()`. Reusa fixtures existentes em `tests/integration/debate/_factories.py` e `_fake_agent.py`.
2. Auditoria documentada em `tests/integration/debate/_matrix_coverage.md` listando, para cada cenário, qual arquivo legado já cobria (delegação) ou qual novo teste foi escrito.
3. Para cenários sem cobertura (notavelmente **M7 — budget gate × debate**), implementar de fato.

A feature **não** muda código de produção. **Não** adiciona feature nova ao debate. É puramente test consolidation + gap fill.

Destrava: feature 74 (CI) — confiança de que o debate (feature mais complexa do MVP) tem cobertura formal sob CI.

---

## Referência nos Specs

- CLAUDE.md:
  - "Convenções de código / Testes" — integration: SQLite real + LLM mockado
  - "Glossário curto" — `Snapshot`, `Stance`, `Juiz determinístico`
- prd.md:
  - [§6.2 Agentes](../../prd.md#62-agentes) (linhas 589-631) — funções objetivas dos 3 agentes
  - [§6.3 Juiz determinístico](../../prd.md#63-juiz-determinístico-síntese-e-ponderação) (linhas 632-674) — pesos, limiares
  - [§6.4 Protocolo de debate](../../prd.md#64-protocolo-de-debate) (linhas 675-851) — rodadas, casos degenerados
  - [§6.4.6 Casos degenerados](../../prd.md#646-casos-degenerados) (linhas 799-809) — referência primária dos M5, M8
  - [§7.5.9 Controle de orçamento de LLM](../../prd.md#759-controle-de-orçamento-de-llm) — para M7
- schema.md: [`debate_session`](../../schema.md#debate_session), [`llm_usage`](../../schema.md#llm_usage)
- tools.md: `evaluate_purchase` (entrada do debate; coberto pela feature 38 mas não nesta matriz)
- use_cases.md: §6 (Crítica de decisões financeiras / debate)

---

## Arquivos Envolvidos

**Auditar (não modificar):**

- `tests/integration/debate/test_round_1.py`
- `tests/integration/debate/test_round_2.py`
- `tests/integration/debate/test_round_3.py`
- `tests/integration/debate/test_debate_graph.py`
- `tests/integration/debate/test_debate_service_pause_resume.py`
- `tests/integration/debate/test_debate_timeouts.py`
- `tests/integration/debate/test_debate_formatter.py`
- `tests/integration/debate/test_snapshot_builder.py`
- `tests/integration/debate/test_snapshot_with_user_context.py`
- `tests/integration/debate/test_agent_message_schema.py`
- `tests/integration/debate/_factories.py`, `_fake_agent.py` (helpers existentes)

**Criar:**

- `tests/integration/debate/test_matrix.py` — agregador dos 9 cenários M1-M9. Cada teste pode delegar (via `import` da função existente ou re-execução parametrizada) ou ser novo.
- `tests/integration/debate/_matrix_coverage.md` — auditoria + decisão (delega vs. nova) por cenário.

**Modificar (mínimo, somente se gap real):**

- Possivelmente nenhum arquivo. Se M7 demandar fixture nova específica, adicionar em `_factories.py`.

---

## Critérios de Aceitação

**Auditoria + decisão**

- [ ] `tests/integration/debate/_matrix_coverage.md` existe e mapeia explicitamente M1-M9 para arquivo+função existente OR novo teste em `test_matrix.py`.

**M1 — Caminho feliz R1+R2 (R3 NÃO dispara)**

- [ ] `test_M1_happy_path_r1_r2_no_r3` ou referência a teste existente cobre:
  - Snapshot completo gerado.
  - 3 agentes em R1 emitem stances (pelo menos 2 `proceed`/`favorable`).
  - R2 todos respondem com `responds_to`.
  - **R3 não dispara** (sem mudança de stance pendente).
  - Juiz produz veredito `recommendation` ∈ {`favorable`, `against`, `conditional`}.
  - `debate_session` persiste com `r1_messages`, `r2_messages`, `verdict_data`, `r3_messages` IS NULL/empty.

**M2 — R3 condicional dispara**

- [ ] `test_M2_r3_triggers_on_stance_change_with_pending_refute` cobre:
  - Em R2, ao menos um agente muda stance e há `responds_to` pendente sem rebuttal.
  - R3 executa.
  - `debate_session.r3_messages` não-vazio.

**M3 — `need_info` com pausa**

- [ ] `test_M3_need_info_aggregates_and_pauses` cobre:
  - 2+ agentes em R1 retornam `stance=need_info` com `missing_info` semelhante (top-3 tokens — ver `_TOPIC_KEY_TOKENS=3` em notes.md).
  - `MissingInfoAggregator` agrupa.
  - Debate pausa (`debate_session.status = paused_awaiting_user`); pergunta enviada ao usuário.
  - Após `DebateService.resume_with_user_answer(...)`, debate continua com `user_supplied_context.entries` populado.

**M4 — Retomada após restart simulado**

- [ ] `test_M4_resume_after_simulated_restart` cobre:
  - Pausa o debate (igual M3).
  - Simula "restart" descartando o objeto `DebateOrchestrator` em memória.
  - Cria novo `DebateOrchestrator` e chama `resume_with_user_answer(debate_id=...)` carregando do checkpointer LangGraph + SQLite.
  - Debate retoma do ponto correto (referência: notes.md edge case "Resume do debate após pause depende de `user_supplied_context` populated").

**M5 — Agente malformado (schema inválido)**

- [ ] `test_M5_malformed_agent_message_is_dropped` cobre:
  - 1 dos 3 agentes em R1 retorna mensagem que falha validação Pydantic (`data_used` ausente, ou `confidence` inválido).
  - `structured_output` retry budget esgota → agente fica sem mensagem em R1.
  - Juiz **descarta** mensagens sem `data_used` (PRD §6.3) e produz veredito com 2 agentes.
  - `caveats` do veredito mencionam o descarte ("um agente falhou ao responder").

**M6 — Timeout**

- [ ] `test_M6_r1_timeout_aborts_with_caveat` cobre:
  - Mock `agent.ask()` para um agente que demora além do `debate_r1_timeout_s` (45s default).
  - Debate **não** retry; veredito sai com 2 agentes; `caveats` registra timeout.
  - **Sem retry** (PRD §8 explícito).
- [ ] `test_M6_global_deadline_exceeded` cobre:
  - Mock acumulado dos agentes para exceder `debate_global_deadline_s` (150s).
  - Debate aborta; `debate_session.status = abandoned`; resposta ao usuário tem fallback.

**M7 — Budget gate bloqueia mid-debate** (gap principal — provavelmente novo)

- [ ] `test_M7_budget_exceeded_blocks_mid_debate` cobre:
  - Pré-popular `llm_usage` com cost que **encosta** em `LLM_MONTHLY_BUDGET_USD`.
  - Disparar debate; primeiro agent.ask() em R1 dispara `BudgetExceededError`.
  - Debate aborta; `debate_session.status = abandoned`; mensagem de erro ao usuário menciona orçamento.
  - **Não há row de `llm_usage`** pra calls que foram bloqueadas pré-network (PRD §7.5.9 "zero token consumido na call que estouraria").

**M8 — Snapshot pobre (`data_quality.caveats` populado)**

- [ ] `test_M8_poor_snapshot_carries_caveats_through` cobre:
  - Snapshot gerado em DB recém-migrado (sem transactions, sem patterns) → `data_quality.caveats` lista issues (`months_of_history < 3`, etc.).
  - Debate roda; agentes recebem snapshot.
  - Juiz veredito tem `caveats` mantendo as anotações de qualidade dos dados.

**M9 — Formatter tentando alterar veredito**

- [ ] `test_M9_formatter_cannot_alter_recommendation` cobre:
  - Mock formatter LLM retornando JSON que altera `recommendation` (de `favorable` para `against`) ou `confidence`.
  - **Output ao usuário preserva os campos invariantes** do juiz determinístico — apenas a prosa muda.
  - Verificável via inspeção do que vai pra `bot.send_message`.

**Convenções**

- [ ] Todos os 9 testes M1-M9 ficam em `tests/integration/debate/test_matrix.py`.
- [ ] Helpers de feature 70 reutilizados (`mock_structured_output`, `mock_get_llm`, `mock_telegram_send`).
- [ ] LLMs sempre mockados; respx do guarda anti-LLM-real fica ativo.
- [ ] DB real efêmero (`integration_db_session` ou `cli_db`).
- [ ] Reusar `_factories.py` e `_fake_agent.py` existentes; estender se necessário.
- [ ] `pytest tests/integration/debate/test_matrix.py -v` passa todos os 9.
- [ ] `pytest` (suíte completa) passa sem regressão.

---

## Fora do Escopo

- **Refactor dos arquivos legados** (`test_round_*.py`, etc.) — fora; matriz consolida sem rewriting. Os arquivos existentes continuam servindo de coverage detalhada por feature.
- **Cobertura de M1-M6 já presente** — não duplicar; auditoria delega quando OK.
- **Performance benchmarks** do debate — fora; PRD lista timeouts (já cobertos em M6) mas não throughput.
- **Stress test multi-debate concorrente** — fora; sistema é single-user.
- **Cobertura de `evaluate_purchase` tool dispatch** — fora; coberta pela feature 38/71.
- **Property-based testing dos pesos do juiz** — fora; coberto pela feature 73 (judge unit tests) com casos parametrizados.
- **Snapshot completo (12 meses de cashflow projection real)** — fora; notes.md "Snapshot.cashflow_projection.months é stub na feature 53" já documenta a dívida; M8 testa o caveat, não a remoção do stub.
