# Feature 53 — debate_snapshot

## Objetivo

Materializar o **contrato do snapshot de debate** ([PRD §6.4 / Contrato do snapshot](../../prd.md#contrato-do-snapshot-de-debate)): produzir uma estrutura imutável com os 8 campos que servem de única fonte de fatos financeiros para os 3 agentes LLM e o juiz determinístico em uma decisão. O snapshot é congelado antes da R1, persistido em `debate_session.snapshot_data` (JSON) e tratado como imutável durante o debate, exceto pela injeção controlada de `user_supplied_context` quando o orquestrador retoma o debate após resposta a `need_info`.

Esta feature entrega só a **materialização** (snapshot + builder service) — não o ciclo de debate. Destrava: 55 (Conservador), 56 (QoL), 57 (Investimentos), 58 (R1), 63 (juiz).

---

## Referência nos Specs

- prd.md: §6.4 (Protocolo de debate — header), §6.4.contrato (Contrato do snapshot, linhas 686–704), §6.2.1 / §6.2.2 / §6.2.3 (o que cada agente lê do snapshot), §6.3 (juiz consome `data_quality` e `data_used` cruzando snapshot), §9.4 (fluxo de avaliação de compra — passo 3 chama o builder)
- schema.md: `debate_session.snapshot_data` (JSON onde o snapshot é serializado); tabelas-fonte lidas pelo builder — `bank_transaction`, `fixed_expense_entry`, `fixed_expense_template`, `credit_card_purchase`, `credit_card_invoice`, `long_term_commitment`, `market_rate`, `transaction_category_cache`
- tools.md: nenhuma tool implementada nesta feature; o snapshot é consumido internamente pelo orquestrador em `evaluate_purchase` (feature 38, posterior)
- use_cases.md: §6 ("posso comprar X em Y parcelas?" → snapshot + R1 + R2 + juiz determinístico)

---

## Arquivos Envolvidos

**Criar:**

- `polaris/debate/domain/__init__.py` — vazio.
- `polaris/debate/domain/snapshot.py` — entidade central. Define **value objects frozen** (`@dataclass(frozen=True)`):
  - `DecisionRequest` — `description: str`, `total_value: Decimal`, `installments: int`, `installment_value: Decimal | None`, `intended_date: date | None`, `user_intent: str | None`.
  - `MonthlyCashflow` — `reference_month: str` (`YYYY-MM`), `inflows: Decimal`, `fixed_outflows: Decimal`, `card_outflows: Decimal`, `projected_balance_end: Decimal`.
  - `CashflowProjection` — `current_balance: Decimal`, `months: tuple[MonthlyCashflow, ...]` (12 meses, ordenados).
  - `EmergencyReserve` — `current_value: Decimal`, `target_months: int`, `coverage_months: Decimal`, `coverage_pct: Decimal`.
  - `CategoryAverage` — `category: str`, `avg_30d: Decimal`, `avg_90d: Decimal`.
  - `SpendingAnomaly` — `category: str`, `reference_month: str`, `value: Decimal`, `pct_above_avg: Decimal`.
  - `SpendingPatterns` — `categories: tuple[CategoryAverage, ...]`, `personal_30d: Decimal`, `personal_90d: Decimal`, `subscriptions_total_monthly: Decimal`, `recent_anomalies: tuple[SpendingAnomaly, ...]`.
  - `CardCommitment` — `purchase_id: str`, `card_nickname: str`, `description: str`, `monthly_value: Decimal`, `installments_remaining: int`, `last_installment_month: str`.
  - `CreditCardCommitments` — `active: tuple[CardCommitment, ...]`, `total_monthly: Decimal`, `freed_next_month: Decimal`, `freed_in_3_months: Decimal`.
  - `MarketAssumption` — `key: str`, `value: Decimal`, `unit: str`, `updated_at: datetime`.
  - `MarketAssumptions` — `rates: tuple[MarketAssumption, ...]` (sempre inclui `cdi_yearly`, `selic_yearly`, `inflation_yearly`, `user_benchmark_pct_of_cdi` quando presentes).
  - `DataQualityCaveat` — `field: str`, `reason: str` (ex.: `field="cashflow_projection"`, `reason="less_than_3_months_history"`).
  - `DataQuality` — `caveats: tuple[DataQualityCaveat, ...]`, `months_of_history: int`, `has_emergency_reserve_data: bool`, `has_market_rates: bool`.
  - `UserSuppliedContext` — `entries: tuple[tuple[str, str], ...]` (frozen mapping de `(question, answer)` injetado pelo orquestrador entre rodadas; vazio na criação inicial).
  - `Snapshot` — aggregate root frozen com os **8 campos exatos** do contrato: `decision_request: DecisionRequest`, `cashflow_projection: CashflowProjection`, `emergency_reserve: EmergencyReserve`, `spending_patterns: SpendingPatterns`, `credit_card_commitments: CreditCardCommitments`, `market_assumptions: MarketAssumptions`, `data_quality: DataQuality`, `user_supplied_context: UserSuppliedContext`. Inclui `with_user_context(question, answer) -> Snapshot` que retorna nova instância com a tupla acrescida (preserva imutabilidade).
- `polaris/debate/domain/services/__init__.py` — vazio.
- `polaris/debate/domain/services/snapshot_builder.py` — `SnapshotBuilder` é domain service que **recebe entidades já materializadas pelos repositories de outras slices** (não cria sessão, não faz query). Método estático/`@classmethod` `build(decision_request, cashflow_input, reserve_input, patterns_input, commitments_input, market_input, history_meta) -> Snapshot`. Cada `*_input` é um dataclass simples ("DTO de domínio") com listas/agregados pré-calculados. Aplica derivações puras (cálculo de `coverage_pct`, montagem de tuplas, geração de caveats em `data_quality`). **Sem I/O.**
- `polaris/debate/service.py` — `SnapshotService` (application service). Construtor recebe `Session`. Método `materialize(telegram_user_id: int, decision_request: DecisionRequest, *, today: date) -> Snapshot` que:
  1. Consulta repositories existentes (`BankTransactionRepository`, `FixedExpenseEntryRepository`, `FixedExpenseTemplateRepository`, `CreditCardPurchaseRepository`, `CreditCardInvoiceRepository`, `LongTermCommitmentRepository`, `ForecastsService`, `MarketRateRepository`).
  2. Monta os DTOs de input.
  3. Chama `SnapshotBuilder.build(...)` (puro).
  4. Retorna `Snapshot`.
  Não persiste nada. Não chama LLM.
- `polaris/debate/repository.py` — `DebateSessionRepository.create_with_snapshot(telegram_user_id, snapshot, *, status=running) -> DebateSession`. Serializa o `Snapshot` em JSON via `SnapshotMapper.to_json(snapshot)` antes de persistir. Também `load(debate_id) -> DebateSession` e `save(debate_session)` (upsert por `id`).
- `polaris/debate/mapper.py` — duas conversões:
  - `SnapshotMapper.to_json(snapshot: Snapshot) -> dict[str, Any]` — produz JSON-serializável (Decimals como `str`, datetimes ISO 8601, tuplas como listas).
  - `SnapshotMapper.from_json(payload: dict[str, Any]) -> Snapshot` — inverso. Tolera campos extras (forward-compat) mas falha em campos faltantes obrigatórios com `SnapshotDeserializationError`.
  - `DebateSessionMapper(Mapper[DebateSessionModel, DebateSession])` — conversão ORM ↔ entidade `DebateSession` (entidade dataclass mínima com `id`, `telegram_user_id`, `snapshot: Snapshot`, `status: DebateStatus`, `r1_messages`, `r2_messages`, `pending_question`, `created_at`, `updated_at`).
- `polaris/debate/domain/debate_session.py` — entidade `DebateSession` (dataclass), com método `inject_user_context(question: str, answer: str) -> None` que substitui `self.snapshot = self.snapshot.with_user_context(question, answer)` e `self.updated_at = datetime.now(UTC)`.
- `polaris/debate/domain/exceptions.py` — `SnapshotBuilderError`, `SnapshotDeserializationError`.
- `tests/integration/debate/__init__.py` — vazio.
- `tests/integration/debate/test_snapshot_builder.py` — testes do domain service puro (input fixos → output esperado; geração de caveats; imutabilidade).
- `tests/integration/debate/test_snapshot_service.py` — testes do application service contra `integration_db_session` (popula tabelas, materializa, valida campos derivados).
- `tests/integration/debate/test_snapshot_mapper.py` — round-trip `to_json` → `from_json` preserva todos os campos incluindo `user_supplied_context`.

**Modificar:**

- `polaris/debate/__init__.py` — re-exportar `Snapshot`, `SnapshotService`, `DebateSession`, `DebateSessionRepository`.
- `polaris/db/enums.py` — confirmar `DebateStatus` já tem os valores `running | paused_awaiting_user | completed | abandoned` (pode já existir; **não duplicar**).

---

## Critérios de Aceitação

**Estrutura do snapshot (domain):**

- [ ] `Snapshot` é `@dataclass(frozen=True)` com **exatamente** os 8 campos do contrato §6.4.contrato. Nenhum campo a mais nem a menos.
- [ ] Todos os value objects do snapshot são frozen dataclasses (imutáveis). Coleções internas usam `tuple[...]` em vez de `list[...]` (frozen-friendly).
- [ ] `Snapshot.with_user_context(question, answer)` retorna **nova instância** com `user_supplied_context.entries` acrescido em uma tupla; instância original permanece intacta (verificável via `id()` / `==`).
- [ ] Valores monetários em todos os value objects são `Decimal`, nunca `float`.
- [ ] `data_quality.caveats` inclui automaticamente:
  - `("cashflow_projection", "less_than_3_months_history")` quando `months_of_history < 3`.
  - `("emergency_reserve", "missing_data")` quando `has_emergency_reserve_data is False`.
  - `("market_assumptions", "missing_rates")` quando `has_market_rates is False`.
- [ ] `cashflow_projection.months` tem **exatamente 12 itens** ordenados por `reference_month` ASC. Se faltar histórico para algum mês futuro, ele aparece com `inflows=0` e ressalva em `data_quality`.
- [ ] `credit_card_commitments.freed_next_month` = soma de `monthly_value` para purchases cujo `last_installment_month == reference_month_of(today)`. `freed_in_3_months` análogo para `last_installment_month <= today + 3 meses`.
- [ ] `emergency_reserve.coverage_pct = (current_value / (target_months * fixed_monthly_avg)) * 100` arredondado a 2 casas; quando `target_months * fixed_monthly_avg == 0`, retorna `Decimal("0")` sem `ZeroDivisionError`.
- [ ] Construir `Snapshot` com `user_supplied_context.entries = ()` (vazio) é o estado inicial válido. Builder nunca preenche este campo — é responsabilidade do orquestrador via `inject_user_context`.

**Builder service (domain service puro):**

- [ ] `SnapshotBuilder.build(...)` é função pura: dado o mesmo conjunto de DTOs de input, retorna `Snapshot` `==` (tuplas comparáveis por valor).
- [ ] `SnapshotBuilder` **não importa** `polaris.db`, `sqlalchemy`, `langchain`, `polaris.llm` nem qualquer repository — Python puro.

**Application service (cross-slice):**

- [ ] `SnapshotService.materialize(telegram_user_id, decision_request, today=date.today())` retorna `Snapshot` com os 8 campos populados a partir de dados reais do DB.
- [ ] Service consome `Session` apenas para construir repositories no `__init__` — **não chama** `session.execute / query / add / commit / rollback` direto.
- [ ] Reusa `ForecastsService` para `cashflow_projection` (delega projeção mensal), `BankTransactionRepository.aggregate_outflows_by_month_and_category` para `spending_patterns`, `CreditCardPurchaseRepository.list_active` para `credit_card_commitments`, `MarketRateRepository.list_all` para `market_assumptions`. **Sem SQL duplicado.**
- [ ] Quando uma fonte está vazia (ex.: nenhuma `MarketRateModel`), o snapshot ainda materializa: o campo correspondente fica vazio e o caveat correto é registrado em `data_quality.caveats`. Não levanta exceção.

**Persistência (repository + mapper):**

- [ ] `DebateSessionRepository.create_with_snapshot(...)` insere uma linha em `debate_session` com `snapshot_data` populado pelo `SnapshotMapper.to_json(snapshot)`. `status` default = `DebateStatus.running`.
- [ ] `SnapshotMapper.to_json` produz dict JSON-serializável: `Decimal` → `str` (preserva precisão); `datetime` → ISO 8601 com offset; tuplas → listas. `json.dumps(payload)` não levanta `TypeError`.
- [ ] `SnapshotMapper.from_json(SnapshotMapper.to_json(s)) == s` para qualquer `Snapshot` `s` (round-trip preserva igualdade).
- [ ] `SnapshotMapper.from_json` em payload com chave faltante levanta `SnapshotDeserializationError` mencionando o nome exato do campo. Payload com chave **extra** é aceito (forward-compat).
- [ ] `DebateSessionMapper` retorna entidade `DebateSession` com `snapshot` já desserializado para o aggregate; **`Model` nunca vaza** para service/domain.

**Imutabilidade do snapshot durante o debate:**

- [ ] Mutar `snapshot.cashflow_projection.current_balance` levanta `dataclasses.FrozenInstanceError`.
- [ ] `DebateSession.inject_user_context("...?", "...")` produz novo `Snapshot` em `self.snapshot` mas mantém todos os outros campos do snapshot original byte-a-byte iguais (apenas `user_supplied_context.entries` muda).

**Testes:**

- [ ] `tests/integration/debate/test_snapshot_builder.py` — pelo menos 6 cenários: caminho feliz; sem reserva de emergência; sem market rates; menos de 3 meses de histórico; com anomalia em `spending_patterns`; cartão com `last_installment_month == current_month` aparece em `freed_next_month`.
- [ ] `tests/integration/debate/test_snapshot_service.py` — popula DB via fixtures, chama `materialize`, valida que snapshot bate com o estado do DB. Testa snapshot vazio (DB sem nada) → caveats apropriados, sem exceção.
- [ ] `tests/integration/debate/test_snapshot_mapper.py` — round-trip; falha de campo obrigatório; aceitação de campo extra; preservação de `Decimal`.

---

## Fora do Escopo

- Schema da mensagem do agente (`stance`, `confidence`, `data_used`, ...) — feature 54.
- System prompts dos 3 agentes — features 55, 56, 57.
- Lógica de rodadas (R1/R2/R3) — features 58, 59, 60.
- Pausa/retomada do debate por `need_info` (LangGraph checkpointer) — feature 62. Esta feature só fornece `inject_user_context` no aggregate; quem decide chamá-lo é o orquestrador em 62.
- Juiz determinístico — feature 63. O juiz consome `data_quality` deste snapshot mas a lógica de ponderação não é desta feature.
- Bootstrap de `market_rate` — feature 66. Aqui apenas leitura via `MarketRateRepository`.
- Persistência completa de `r1_messages`/`r2_messages` — features 58, 59 escrevem; aqui apenas o cabeçalho da `debate_session` com snapshot é criado.
- Disparo via tool `evaluate_purchase` — feature 38.

---

## Decisões de Implementação

- **`DataQualityCaveat` é `NamedTuple`, não `@dataclass(frozen=True)`.** Os testes assertam `("field", "reason") in snapshot.data_quality.caveats` (membership por tupla bare), o que exige que `DataQualityCaveat` seja `tuple`-equiparável. `NamedTuple` preserva imutabilidade + acesso por atributo (`c.field`, `c.reason`) e satisfaz o contrato de teste. Equivalente semanticamente.

- **`MarketRateRepository` minimal stub criado em `polaris/market/`.** A feature 66 expande (upsert, get, CLI, tools). Aqui só `list_all() -> list[MarketRate]` para o snapshot service ler. Stub assinalado por comentário no arquivo.

- **`cashflow_projection.months` é stub.** Service materializa 12 meses com zeros + `current_balance` constante. Não há projeção real por mês no MVP — `ForecastsService` só faz mês-único. Registrado em `.specs/notes.md` como dívida técnica.

- **`emergency_reserve` materializa com `reserve_input=None` quando não há fonte.** Não há tabela própria de reserva no schema; o builder produz neutros + caveat. Promove quando feature de "reserve tracking" surgir.
