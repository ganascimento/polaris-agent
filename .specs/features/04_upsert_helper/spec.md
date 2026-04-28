# Feature 04 — upsert_helper

## Objetivo

Materializar o **padrão obrigatório de "criar-ou-atualizar por chave única"** descrito na nota de [`schema.md`](../../schema.md#chaves-únicas-constraints): toda operação que cria-se-não-existe-atualiza-se-existe sobre uma das chaves únicas usa **`insert(...).on_conflict_do_update(...)`** (dialeto SQLite do SQLAlchemy), não `SELECT + INSERT/UPDATE`. Operação atômica, uma viagem ao banco, sem race condition entre `SELECT` e `INSERT`.

A feature entrega um helper `upsert(session, model, *, conflict_columns, values, update_columns=None, conflict_where=None)` que abstrai o boilerplate de `insert().on_conflict_do_update()` e funciona com qualquer ORM `Model` do `polaris/db/models/`. **Camada de consumo:** o helper é invocado a partir das `repository.py` das slices DDD ([CLAUDE.md](../../../CLAUDE.md) — Camadas / Repository); service não chama `upsert` direto. Casos de uso explícitos no PRD/schema:
- Carga delta da planilha → `fixed_expense_template`
- Materialização mensal → `fixed_expense_entry`
- Matching de parcelas → `credit_card_purchase`
- Bootstrap/atualização de `alert_config`
- Classificação cacheada → `transaction_category_cache` (com regra especial: `user_correction` tem precedência sobre `llm`)

Sem este helper, features de ingestão (`22`, `23`, `24`), classificação (`30`), bootstrap de alertas (`46`) e materialização mensal (`27`) seriam forçadas a duplicar a invocação do dialeto SQLite ou cair no anti-padrão `SELECT + INSERT/UPDATE`.

---

## Referência nos Specs

- CLAUDE.md: "Camadas / Repository" (helper consumido a partir de `<slice>/repository.py`, nunca direto em service), "Upsert é regra" em Convenções de código
- prd.md: [§7.5.4](../../prd.md#754-persistência-e-migrations) (Alembic + SQLite); referências indiretas via fluxos de ingestão e classificação
- schema.md: [Chaves únicas (constraints)](../../schema.md#chaves-únicas-constraints) — fonte do padrão upsert; tabela com TODAS as 10 unique keys do MVP
- tools.md: — (tools `write` aditivas vão consumir este helper indiretamente em features posteriores)
- use_cases.md: §11 (robustez)

---

## Arquivos Envolvidos

**Criar:**

- `polaris/db/upsert.py` — função `upsert(...)` e variante `upsert_returning(...)` (quando o chamador precisa do registro pós-upsert)
- `tests/integration/db/test_upsert_helper.py` — integration test usando a fixture `integration_db` da feature 03

**Modificar:**

- `polaris/db/__init__.py` — re-exportar `upsert`, `upsert_returning`

---

## Critérios de Aceitação

**API**

- [ ] `polaris.db.upsert.upsert(session, model, *, conflict_columns, values, update_columns=None, conflict_where=None) -> None` — assinatura exata
  - `session`: SQLAlchemy `Session`
  - `model`: classe declarativa (subclasse de `Base`, sufixo `Model` por convenção — ex.: `AlertConfigModel`); a tabela é resolvida por `model.__table__`
  - `conflict_columns`: `Sequence[str]` — nomes de colunas que compõem a chave única alvo (PK ou UNIQUE)
  - `values`: `dict[str, Any] | list[dict[str, Any]]` — uma linha ou batch
  - `update_columns`: `Sequence[str] | None` — colunas a atualizar em conflito; default `None` significa "todas as colunas em `values` exceto as de `conflict_columns`"
  - `conflict_where`: expressão SQLAlchemy opcional para índices únicos parciais SQLite (`index_where` do `on_conflict_do_update`)
- [ ] Implementação usa **exclusivamente** `from sqlalchemy.dialects.sqlite import insert as sqlite_insert` — não usar `from sqlalchemy import insert` (dialeto-agnóstico não tem `on_conflict_do_update`)
- [ ] `upsert_returning(session, model, *, conflict_columns, values, update_columns=None, conflict_where=None) -> Any` — variante que executa o mesmo upsert mas retorna o registro pós-operação (via `returning(*model.__table__.columns)`); aceita apenas linha única (não batch)
- [ ] Helper levanta `ValueError` se `values` for `dict` vazio ou lista vazia
- [ ] Helper levanta `ValueError` se `conflict_columns` for vazio
- [ ] Helper levanta `KeyError` se algum `conflict_columns` ou `update_columns` não existir no `model.__table__.columns`
- [ ] Helper **não** chama `session.commit()` — quem chama controla a transação

**Comportamento (validado por integration test)**

- [ ] Insert puro: chamando `upsert(session, AlertConfigModel, conflict_columns=["alert_id"], values={"alert_id": "low_balance", "enabled": True, "thresholds": {"min": 500}})` em DB vazio cria a linha
- [ ] Update por conflito: chamando o mesmo upsert depois com `enabled=False` atualiza a linha existente; ao final há **uma única** linha em `alert_config`
- [ ] `update_columns` explícito: passando `update_columns=["enabled"]` em conflito, atualiza só `enabled` e mantém `thresholds` original
- [ ] Batch: passando `values=[{...}, {...}, {...}]` faz upsert das 3 linhas; conflitos individuais respeitam as regras
- [ ] Funciona com unique composta: `upsert(session, CreditCardInvoiceModel, conflict_columns=["card_id", "reference_month"], values=...)` cria; segundo upsert com mesmos `(card_id, reference_month)` atualiza
- [ ] Funciona com unique parcial: ao chamar com `conflict_columns=["external_id"]` e `conflict_where=text("external_id IS NOT NULL")` em `BankTransactionModel`, conflito só dispara quando `external_id` é não-nulo
- [ ] `transaction_category_cache` com precedência: chamar `upsert(session, TransactionCategoryCacheModel, conflict_columns=["description_normalized"], values={..., "source": "user_correction"}, update_columns=["category", "source", "updated_at"])` sobrescreve fonte `llm` por `user_correction`; o helper **não** implementa lógica de precedência por si — é responsabilidade do chamador escolher quais colunas atualizar (registrar essa decisão na docstring do helper em uma linha)
- [ ] `upsert_returning(session, FixedExpenseTemplateModel, conflict_columns=["id"], values={...})` retorna o registro inserido/atualizado com todos os campos preenchidos pelo banco (incluindo defaults)

**Erros**

- [ ] Tentar upsert violando uma constraint não-relacionada às `conflict_columns` (ex.: violar `UniqueConstraint(nickname)` em `CreditCardModel` enquanto se faz upsert por `id`) propaga `IntegrityError` do SQLAlchemy — o helper **não tenta capturar** esse caso
- [ ] Em SQLite, `on_conflict_do_update` exige que as `conflict_columns` correspondam exatamente a uma constraint única (PK ou UNIQUE) existente; se não, SQLite levanta erro — propagar tal qual

**Convenções**

- [ ] Helper é função pura (sem estado de módulo); thread-safe (a sessão fornecida pelo chamador é a unidade de isolamento)
- [ ] Não toca `loguru` (sem logging dentro do helper); chamadores adicionam log no nível de domínio
- [ ] Documentação inline mínima: docstring de uma linha em cada função explicando _porquê_ o helper existe (referência à nota de `schema.md`); sem exemplos no docstring (testes cobrem isso)

---

## Fora do Escopo

- Lógica de "qual upsert aplicar quando" — cada feature consumidora decide as `conflict_columns` e `update_columns` apropriadas. Esta feature entrega só o helper.
- Estratégia de precedência `user_correction > llm` no `transaction_category_cache` — feature [`30_classification_cache`](../../state.md) implementa essa regra escolhendo `update_columns` adequados.
- Bulk upsert otimizado via `executemany` ou outras micro-otimizações — fica fora do MVP. Se a performance virar gargalo, registrar em `.specs/notes.md`.
- Suporte a Postgres (`from sqlalchemy.dialects.postgresql import insert`) — schema.md menciona portabilidade futura, mas o helper é SQLite-only no MVP. Quando migrar, refatorar pra escolher dialect via inspeção da `engine.dialect.name`.
- Helper de "delete-by-unique" análogo — fora do escopo; deletes são sempre por PK conhecido.
