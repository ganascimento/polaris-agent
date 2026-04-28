# Tasks — Feature 04: upsert_helper

## Antes de Começar

Leia antes de escrever qualquer linha:

- `.specs/features/04_upsert_helper/spec.md`
- `CLAUDE.md` — convenção "upsert é regra" e camada Repository (helper é consumido a partir de `<slice>/repository.py`, nunca direto em service)
- `.specs/schema.md` [§ Chaves únicas (constraints)](../../schema.md#chaves-únicas-constraints) — fonte do padrão e contexto sobre quais features vão consumir o helper
- Modelos da feature 03 (`polaris/db/models/`) — sufixo `Model` por convenção (ex.: `AlertConfigModel`); `__table__` acessível em cada
- Documentação SQLAlchemy 2.x sobre `sqlalchemy.dialects.sqlite.insert(...).on_conflict_do_update(...)` — semântica exata
- `.specs/state.md` — confirma deps `03_db_models_alembic`

---

## Plano de Execução

TDD aplica — helper tem comportamento determinístico e bem-definido. Dois grupos sequenciais:

- **Grupo 1 — testes** (sequencial, pausa para aprovação): `tests/integration/db/test_upsert_helper.py`. Pausa.
- **Grupo 2 — implementação** (após aprovação): `polaris/db/upsert.py` + re-export.

Sem paralelismo útil — escopo é pequeno e contido em dois arquivos.

---

### Grupo 1 — Testes (um agente)

**Tarefa:** escrever `tests/integration/db/test_upsert_helper.py` cobrindo cada critério comportamental do `spec.md`. Não implementar o helper ainda.

1. Importar a fixture `integration_db_session` da feature 03 (vem por `conftest.py`).

2. Casos a cobrir (um teste por caso, usando ORM Models reais do `polaris/db/models/`, sufixo `Model`):
   - `test_upsert_inserts_new_row` — DB vazio, upsert em `AlertConfigModel` por `alert_id` cria linha.
   - `test_upsert_updates_on_conflict` — segunda chamada com mesmo `alert_id` atualiza; `count(*) == 1`.
   - `test_upsert_with_explicit_update_columns` — `update_columns=["enabled"]` atualiza só `enabled`, mantém `thresholds`.
   - `test_upsert_default_update_columns_excludes_conflict_columns` — chamada sem `update_columns` atualiza tudo de `values` exceto colunas de `conflict_columns`.
   - `test_upsert_batch_inserts_multiple_rows` — `values` como lista de 3 dicts, todas inseridas.
   - `test_upsert_composite_unique_key` — usa `CreditCardInvoiceModel` por `(card_id, reference_month)` (precisa criar um `CreditCardModel` antes para satisfazer FK).
   - `test_upsert_partial_unique_external_id` — em `BankTransactionModel`, dois upserts com `external_id=None` criam linhas separadas; segundo com mesmo `external_id` não-null atualiza; as chamadas passam `conflict_where=text("external_id IS NOT NULL")`.
   - `test_upsert_user_correction_overrides_llm` — em `TransactionCategoryCacheModel`, primeiro upsert com `source="llm"`, segundo com `source="user_correction"` e `update_columns=["category", "source", "updated_at"]` resulta em `source == "user_correction"`. Assertiva é sobre o comportamento explícito do chamador (a precedência **não** é regra do helper).
   - `test_upsert_returning_returns_record` — `upsert_returning(...)` retorna objeto/Row com todos os campos preenchidos.
   - `test_upsert_empty_values_raises_value_error` — `values={}` ou `values=[]` → `ValueError`.
   - `test_upsert_empty_conflict_columns_raises_value_error`.
   - `test_upsert_unknown_conflict_column_raises_key_error`.
   - `test_upsert_unknown_update_column_raises_key_error`.
   - `test_upsert_does_not_commit` — após upsert, `session.in_transaction()` ainda é `True`; rollback subsequente reverte a linha (proves o helper não chama `commit`).

3. Convenções:
   - `pytest`, sem `pytest-asyncio` (helper é sync).
   - Para modelos com FK obrigatória (ex.: `CreditCardInvoiceModel.card_id`), criar o pai (`CreditCardModel`) inline no setup do teste.
   - Imports via `from polaris.db.models import AlertConfigModel, CreditCardInvoiceModel, ...`.
   - Asserts sobre número de linhas via `session.scalar(select(func.count()).select_from(Model))`.

4. **Parar após criar testes.** Aguardar aprovação.

---

### Grupo 2 — Implementação (um agente, após aprovação)

**Tarefa:** implementar o helper até todos os testes do Grupo 1 passarem.

1. Criar `polaris/db/upsert.py`:
   ```python
   from typing import Any, Sequence
   from sqlalchemy import inspect
   from sqlalchemy.dialects.sqlite import insert as sqlite_insert
   from sqlalchemy.orm import Session
   from polaris.db.base import Base
   ```
   - Definir `def upsert(session: Session, model: type[Base], *, conflict_columns: Sequence[str], values: dict[str, Any] | list[dict[str, Any]], update_columns: Sequence[str] | None = None, conflict_where: Any | None = None) -> None`.
   - Validar argumentos (raise `ValueError` / `KeyError` conforme spec).
   - Resolver `table = model.__table__`.
   - Normalizar `values` em lista (se dict, embrulhar em `[values]`).
   - Computar `update_columns` default: todas as colunas presentes no primeiro dict de `values` exceto as `conflict_columns`.
   - Construir `stmt = sqlite_insert(table).values(values)`.
   - `set_dict = {col: stmt.excluded[col] for col in update_columns}` — referencia o `EXCLUDED` do SQLite.
   - `stmt = stmt.on_conflict_do_update(index_elements=list(conflict_columns), index_where=conflict_where, set_=set_dict)`.
   - `session.execute(stmt)`.
   - Sem `session.commit()`.

2. Definir `def upsert_returning(...) -> Any`:
   - Mesma assinatura mas `values` aceita apenas dict (raise `ValueError` se for lista).
   - Constrói o stmt como acima e adiciona `.returning(*table.columns)`.
   - Executa e retorna `session.execute(stmt).one()._mapping` (ou `Row` direto — escolher o que casa com asserts dos testes do Grupo 1).

3. Modificar `polaris/db/__init__.py`:
   - `from polaris.db.upsert import upsert, upsert_returning`
   - Adicionar nomes ao `__all__`.

4. Validar:
   - `pytest tests/integration/db -v` — todos os testes do Grupo 1 passam.
   - `ruff check polaris tests` passa.

**Convenções obrigatórias:**

- Usar `sqlalchemy.dialects.sqlite.insert` — anotar em uma linha de docstring por que (nota de `schema.md`).
- Sem catch de `IntegrityError` dentro do helper — propagar.
- Sem comentários inline — código + asserts dos testes contam a história.

---

## Condição de Conclusão

- Todos os critérios de aceitação do `spec.md` satisfeitos.
- `pytest tests/integration/db` (incluindo testes da feature 03 + helper) passa.
- `ruff check polaris tests` passa.
- Atualizar `.specs/state.md`: setar `04_upsert_helper` para `concluida`.
