# Tasks — Feature 53: debate_snapshot

## Antes de Começar

Ler antes de escrever qualquer código:

- `CLAUDE.md` — convenções gerais. Ler especificamente:
  - "Layout interno de uma slice (DDD)" — `polaris/debate/` é slice rica em regra. Layout completo: `domain/<entity>.py`, `domain/services/`, `repository.py`, `service.py`, `mapper.py`.
  - "Camadas — controller / service / domain / repository" — `SnapshotBuilder` é **domain service** (Python puro, sem I/O); `SnapshotService` é **application service** (orquestra repositories).
  - "Pydantic não é domínio" — entidades do snapshot são frozen dataclasses, **não** Pydantic. Pydantic só na fronteira (LLM, tool args), não aqui.
  - "Convenções de código" — Pydantic v2 onde aplicável (não aqui), SQLAlchemy 2.x `Mapped[T]`, `Decimal` em monetários, sem comentários óbvios, código em inglês.
- `.specs/features/53_debate_snapshot/spec.md` — contrato e critérios.
- `.specs/prd.md` §6.4 (linhas 675–685), §6.4.contrato (686–704), §6.2.1/§6.2.2/§6.2.3 (591–631 — o que cada agente lê do snapshot).
- `.specs/schema.md` — `debate_session` (`snapshot_data` JSON), `bank_transaction`, `fixed_expense_entry`, `credit_card_purchase`, `market_rate`, `long_term_commitment`. Invariantes em "Conversa e debate".
- `polaris/db/models/debate_session.py` — `DebateSessionModel` já existe.
- `polaris/db/enums.py` — `DebateStatus`.
- `polaris/db/mapper.py` — `Mapper[ModelT, EntityT]` genérico.
- `polaris/forecasts/service.py` — `ForecastsService` (consumir métodos existentes para `cashflow_projection`).
- `polaris/expenses/repository.py` — `BankTransactionRepository.total_balance_until`, `aggregate_outflows_by_month_and_category`; `FixedExpenseEntryRepository.list_for_reference_month`, `list_by_month`. **Reusar — não duplicar SQL.**
- `polaris/cards/repository.py` — `CreditCardPurchaseRepository.list_active`/`list_by_card`, `CreditCardRepository.list_all`, `InvoiceRepository.list_by_filter`.
- `polaris/db/models/market_rate.py` + (se já existir) `polaris/<slice>/repository.py` para `MarketRate` — **se ainda não houver `MarketRateRepository`, criar um stub mínimo nesta feature** (`list_all() -> list[MarketRate]`); a feature 66 expande com upsert/CLI/tools.
- `tests/integration/conftest.py` — `integration_db_session` fixture já preparada com Alembic upgrade head.
- `.specs/notes.md` — seções "Padrões reutilizáveis" e "Edge Cases Conhecidos". Especialmente: `updated_at` passado em `values` (não `func.current_timestamp()`); decimais via `Numeric(precision, scale)`.

---

## Plano de Execução

3 grupos. **TDD aplica** — domain puro (`SnapshotBuilder`) e mapper são totalmente testáveis sem I/O; service é testado com `integration_db_session`.

- **Grupo 1 (sequencial):** testes do domain + mapper + service. **Pausa para aprovação.**
- **Grupo 2 (paralelo, 3 sub-grupos):** (2a) value objects + `Snapshot` + `with_user_context`; (2b) `SnapshotBuilder` + caveat logic; (2c) `SnapshotMapper` + `DebateSessionMapper`.
- **Grupo 3 (sequencial após 2):** `SnapshotService.materialize` + `DebateSessionRepository` + entidade `DebateSession` + re-exports + lint.

---

### Grupo 1 — Testes (one agent)

**Tarefa:** Escrever testes antes da implementação para domain, mapper e application service.

1. Criar `tests/integration/debate/__init__.py`.
2. Criar `tests/integration/debate/test_snapshot_builder.py`. Para cada cenário, montar DTOs de input à mão (sem DB) e asseverar campos do `Snapshot` retornado:
   - Caminho feliz: 12 meses preenchidos, reserva consolidada, market rates completos. Asseverar `data_quality.caveats == ()`.
   - Sem `MarketAssumption` algum (`market_assumptions.rates == ()`) → `data_quality.caveats` contém `("market_assumptions", "missing_rates")`.
   - `EmergencyReserve` ausente (input `None`) → `data_quality.caveats` contém `("emergency_reserve", "missing_data")` e o snapshot ainda materializa com `EmergencyReserve(current_value=0, target_months=3, coverage_months=0, coverage_pct=Decimal("0"))`.
   - `months_of_history < 3` → caveat `("cashflow_projection", "less_than_3_months_history")`.
   - `freed_next_month` = soma exata dos `monthly_value` de purchases com `last_installment_month == today.strftime("%Y-%m")`. Asseverar `Decimal` igualdade exata.
   - Imutabilidade: tentar mutar `snapshot.cashflow_projection.current_balance = Decimal("999")` levanta `dataclasses.FrozenInstanceError`.
3. Criar `tests/integration/debate/test_snapshot_with_user_context.py`:
   - `with_user_context("how much do you spend on hobbies?", "around 200/month")` retorna nova instância; instância antiga continua com `entries == ()`.
   - Acumula corretamente: `s.with_user_context(q1, a1).with_user_context(q2, a2).user_supplied_context.entries == ((q1, a1), (q2, a2))`.
4. Criar `tests/integration/debate/test_snapshot_mapper.py`:
   - Round-trip: `SnapshotMapper.from_json(SnapshotMapper.to_json(s)) == s` para snapshot rico (todos os campos populados) e para snapshot pobre (caveats presentes).
   - `to_json` produz `dict` que `json.dumps(...)` aceita sem `TypeError`. Decimais aparecem como string.
   - `from_json({})` levanta `SnapshotDeserializationError` mencionando ao menos `decision_request`.
   - `from_json({...incluindo "extra_field": "x"})` ignora o extra e retorna `Snapshot` válido.
5. Criar `tests/integration/debate/test_snapshot_service.py` usando `integration_db_session`:
   - Helper `_seed(...)` que insere `BankTransactionModel`, `FixedExpenseEntryModel`, `CreditCardPurchaseModel`, `MarketRateModel` com valores conhecidos.
   - `test_materialize_full_state`: asseverar que `cashflow_projection.current_balance` bate com soma das `bank_transaction`; `credit_card_commitments.total_monthly` bate com soma das purchases ativas; `market_assumptions.rates` tem ao menos as 4 keys padrão.
   - `test_materialize_empty_db`: DB vazio → snapshot materializa, `data_quality.caveats` contém ao menos os 3 caveats automáticos. **Sem exceção.**
   - `test_repository_persists_snapshot_data`: chamar `DebateSessionRepository.create_with_snapshot(...)`, recarregar via `load(id)` e asseverar que o snapshot é igual ao original.
6. Rodar `.venv/bin/pytest tests/integration/debate -v`. Esperado: **vermelho** (nada implementado ainda).

**Convenções obrigatórias:**

- Código em inglês. Sem comentários óbvios.
- `Decimal` em monetários — nunca `float`.
- Testes usam `integration_db_session` fixture; commitar via `session.commit()` antes de `yield` quando popular DB.

**Pausa para aprovação.** Não implementar nada de produção neste grupo. Aguardar usuário.

---

### Grupo 2a — Value objects + Snapshot (one agent)

**Tarefa:** Implementar todos os frozen dataclasses do snapshot.

1. Criar `polaris/debate/domain/__init__.py` (vazio).
2. Criar `polaris/debate/domain/snapshot.py`:
   - Top do arquivo: `from __future__ import annotations`; imports (`dataclass`, `Decimal`, `date`, `datetime`).
   - Definir cada value object como `@dataclass(frozen=True)` com campos exatos do spec. Coleções internas usam `tuple[T, ...]` (não `list`). Defaults `()` quando aplicável (ex.: `UserSuppliedContext.entries`).
   - `Snapshot` aggregate com os 8 campos do contrato.
   - `Snapshot.with_user_context(question: str, answer: str) -> Snapshot`: cria novo `UserSuppliedContext(entries=self.user_supplied_context.entries + ((question, answer),))` e retorna `dataclasses.replace(self, user_supplied_context=new_ctx)`.
3. Criar `polaris/debate/domain/exceptions.py`:
   - `class SnapshotBuilderError(Exception): ...`
   - `class SnapshotDeserializationError(Exception): ...`
4. Atualizar `polaris/debate/__init__.py` para re-exportar `Snapshot` e os value objects principais (`DecisionRequest`, `CashflowProjection`, `EmergencyReserve`, `SpendingPatterns`, `CreditCardCommitments`, `MarketAssumptions`, `DataQuality`, `UserSuppliedContext`).

**Convenções obrigatórias:**

- Frozen dataclasses; `Decimal` em monetários; sem `Pydantic`; sem imports de `polaris.db`/`sqlalchemy`/`langchain`.

---

### Grupo 2b — SnapshotBuilder (one agent)

**Tarefa:** Implementar o domain service puro que monta `Snapshot` a partir de DTOs de input.

1. Criar `polaris/debate/domain/services/__init__.py` (vazio).
2. Criar `polaris/debate/domain/services/snapshot_builder.py`:
   - DTOs de input (frozen dataclasses, Python puro): `_CashflowInput`, `_ReserveInput`, `_PatternsInput`, `_CommitmentsInput`, `_MarketInput`, `_HistoryMeta`. Convenção: prefixo `_` indica que são detalhes de implementação do builder, não exportados externamente.
   - Função/classe `SnapshotBuilder.build(*, decision_request: DecisionRequest, cashflow_input, reserve_input, patterns_input, commitments_input, market_input, history_meta) -> Snapshot`.
   - Lógica determinística:
     - `cashflow_projection`: 12 meses ordenados; faltantes preenchidos com zeros + caveat.
     - `emergency_reserve`: calcular `coverage_pct` com guard contra divisão por zero; se `reserve_input is None`, usar valores neutros + caveat.
     - `market_assumptions`: tupla ordenada por `key`; se `market_input.rates` vazio → caveat.
     - `data_quality`: caveats deterministicamente compostas a partir das flags do `_HistoryMeta`. Ordem fixa: `cashflow_projection` → `emergency_reserve` → `market_assumptions`.
     - `user_supplied_context`: sempre `UserSuppliedContext(entries=())` na criação inicial.
3. **Sem imports de `polaris.db`, `sqlalchemy`, `langchain`, `polaris.llm`.** Apenas stdlib + `polaris.debate.domain.snapshot`.

---

### Grupo 2c — Mapper (one agent)

**Tarefa:** Implementar serialização/desserialização do snapshot e mapper ORM ↔ entidade `DebateSession`.

1. Criar `polaris/debate/domain/debate_session.py`:
   - `@dataclass class DebateSession`: `id: str`, `telegram_user_id: int`, `snapshot: Snapshot`, `status: DebateStatus`, `r1_messages: list[Any] | None`, `r2_messages: list[Any] | None`, `pending_question: dict[str, Any] | None`, `created_at: datetime`, `updated_at: datetime`.
   - Método `inject_user_context(question: str, answer: str) -> None` que atualiza `self.snapshot` via `with_user_context` e `self.updated_at = datetime.now(UTC)`.
2. Criar `polaris/debate/mapper.py`:
   - `class SnapshotMapper`:
     - `@staticmethod to_json(snapshot: Snapshot) -> dict[str, Any]` — converte recursivamente: `Decimal` → `str` via `str(d)`; `datetime` → `d.isoformat()`; `date` → `d.isoformat()`; tuplas → listas; nested dataclasses → dicts.
     - `@staticmethod from_json(payload: dict[str, Any]) -> Snapshot` — inverso. Usa `Decimal(payload[k])` para monetários; tolera campos extra; levanta `SnapshotDeserializationError("missing field: <name>")` em campos obrigatórios faltantes.
   - `class DebateSessionMapper(Mapper[DebateSessionModel, DebateSession])`:
     - `to_entity(model)` — usa `SnapshotMapper.from_json(model.snapshot_data)`.
     - `to_model(entity)` — usa `SnapshotMapper.to_json(entity.snapshot)`; mapeia restantes campos 1:1.
3. Não persistir nada aqui — apenas conversão.

---

### Grupo 3 — Application service + repository + integração (sequencial após 2)

**Tarefa:** Costurar tudo: `SnapshotService` que materializa via repositories existentes, `DebateSessionRepository` para persistir.

1. Criar `polaris/debate/repository.py`:
   - `class DebateSessionRepository`:
     - `__init__(self, session: Session)`.
     - `create_with_snapshot(telegram_user_id: int, snapshot: Snapshot, *, status: DebateStatus = DebateStatus.running) -> DebateSession` — instancia entidade, converte via `DebateSessionMapper.to_model`, `session.add(...)`, `session.flush()` para popular `id`, retorna entidade.
     - `load(debate_id: str) -> DebateSession | None`.
     - `save(debate: DebateSession) -> None` — `session.merge` ou upsert por `id` via `polaris.db.upsert`.
   - Toda escrita atualiza `updated_at` com `datetime.now(UTC)` passado em `values` (ver notes.md sobre resolução de timestamp).
2. Criar `polaris/debate/service.py`:
   - `class SnapshotService`:
     - `__init__(self, session: Session)` — instancia repositories internos (`BankTransactionRepository`, `FixedExpenseEntryRepository`, `FixedExpenseTemplateRepository`, `CreditCardPurchaseRepository`, `CreditCardInvoiceRepository`, `LongTermCommitmentRepository`, `MarketRateRepository`) e `ForecastsService`.
     - `materialize(self, telegram_user_id: int, decision_request: DecisionRequest, *, today: date) -> Snapshot`:
       1. Coleta dados via repositories (delegar `cashflow_projection` ao `ForecastsService` que já agrega).
       2. Monta os DTOs `_*Input` do builder.
       3. Calcula `_HistoryMeta` (`months_of_history`, `has_emergency_reserve_data`, `has_market_rates`).
       4. Chama `SnapshotBuilder.build(...)` e retorna o `Snapshot`.
     - **Não chama** `session.execute / query / add / commit / rollback` direto.
3. Se `MarketRateRepository` ainda não existir, criar `polaris/forecasts/repository.py::MarketRateRepository` (ou local em `polaris/debate/`) com método mínimo `list_all() -> list[MarketRate]` retornando entidades simples (`MarketRate` dataclass com `key`, `value: Decimal`, `unit: str`, `updated_at: datetime`). A feature 66 expande este repository (upsert, get_by_key, etc.).
4. Atualizar `polaris/debate/__init__.py` para exportar `Snapshot`, `SnapshotService`, `DebateSession`, `DebateSessionRepository`.
5. Rodar `.venv/bin/pytest tests/integration/debate -v` → **verde**. Rodar `.venv/bin/ruff check polaris tests` → sem erros.

**Convenções obrigatórias:**

- Service nunca importa `Model` diretamente; só repositories e domain.
- Repository converte ORM ↔ entidade via mapper antes de retornar — `Model` não vaza.
- LLM não é tocado nesta feature. Logging via `loguru` apenas em paths de erro (ex.: snapshot vazio).
- Sem comentários óbvios.

---

## Condição de Conclusão

- Todos os critérios de aceitação em `spec.md` satisfeitos.
- `.venv/bin/pytest tests/integration/debate -v` passa.
- `.venv/bin/ruff check polaris tests` passa.
- Atualizar `.specs/state.md`: feature 53 → `concluida`.
