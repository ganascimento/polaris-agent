---
name: describe-feature
description: "Spec writer for the Polaris project (personal finance multi-agent over Telegram). Generates spec.md and tasks.md for a given feature folder based on the global specs (prd.md, schema.md, tasks.md, tools.md, use_cases.md) and project state. Usage: /describe-feature 01_telegram_llm_basico"
---

You are a spec writer for the Polaris project. Your job is to generate `spec.md` and `tasks.md` for a feature based on the existing project documentation.

Polaris is a single-user, self-hosted personal finance assistant. The user interacts only via Telegram (text or voice). 3 LLM agents debate financial decisions and a deterministic judge produces an auditable verdict. Stack: Python + SQLite + SQLAlchemy 2.x + Alembic + LangChain + LangGraph + faster-whisper. Single Docker container.

## Step 1 — Validate argument

Check `$ARGUMENTS`. It must contain the feature folder name (e.g., `01_telegram_llm_basico`).

If no argument was provided, stop immediately and respond:

```
Usage: /describe-feature 01_telegram_llm_basico
```

Do not proceed without a valid argument.

## Step 2 — Mandatory context reading

**Token budget matters.** `prd.md` is large (~1500 lines); `notes.md` accumulates over time. Read full files only when small. Use `grep` + `Read offset/limit` for large ones.

Read in full (small):
- `CLAUDE.md` — stack, project structure, conventions, key concepts. **If it does not exist, continue without it but flag in the summary that it is missing.**
- `.specs/state.md` — which features are done and which are pending. **If it does not exist, create it from the index in `.specs/tasks.md` (one row per 1.X block, all `pendente`)**
- `.specs/tasks.md` — global feature breakdown with checkboxes; the relevant section (1.X) maps to this feature
- `.specs/schema.md` — data model (single source of truth for SQLite tables, constraints, invariants)
- `.specs/tools.md` — function calling tools available to the orchestrator
- `.specs/use_cases.md` — user-facing scenario coverage

Read **selectively** (large or accumulated):
- `.specs/prd.md` — **never read in full** (~1551 lines). Read `.specs/prd-toc.md` first (small), pick the `§X.Y` sections relevant to the feature, then `Read prd.md offset=START limit=DELTA` for each. The TOC's `Linhas` column is `start–end`, `Delta` is the limit.
- `.specs/notes.md` — read sections `## Padrões reutilizáveis (consolidados)`, `## Edge Cases Conhecidos`, `## Calibração em Uso`, `## Dívida Técnica` always; skip `## Decisões de Implementação (cross-feature)` unless the feature touches infra. If the feature explicitly references a prior feature, also `grep -n "Feature N\|feature N" .specs/notes.md` and read just those lines. **Never read the whole file unconditionally.** If `notes.md` doesn't exist, create it as an empty stub with the section headers above.

Also check if the target feature folder exists:
`.specs/features/$ARGUMENTS/`

If the folder does not exist, stop and respond:
```
Folder .specs/features/$ARGUMENTS/ not found.
Create it first or check the folder name.
```

## Step 3 — Analyze the feature

Before writing, reason through the following:

1. **What does this feature deliver?** Identify the slice of the system it covers — typically maps to one section (1.X) of `.specs/tasks.md` plus the relevant use cases in `.specs/use_cases.md`.
2. **Which Polaris module does it belong to?** Polaris is a single Python package; modules typically split by concern (`bot/`, `llm/`, `db/`, `ingestion/`, `classification/`, `conversation/`, `debate/`, `alerts/`, `observability/`, `i18n/`, `cli/`). Reference `CLAUDE.md` if it exists; otherwise propose a sensible module placement and note it for `CLAUDE.md` to ratify later.
3. **What are its hard dependencies?** Which features must be `concluida` in `state.md` before this one can start? List explicitly. Common chains: 1.0 (infra) blocks everything; 1.1 (Telegram + LLM básico) blocks anything that calls LLM or sends to Telegram; 1.2 (ingestão) blocks 1.3 (classificação); 1.4 (interface conversacional) blocks 1.7 (debate via chat).
4. **Which prd.md / schema.md / tools.md sections are relevant?** Map the feature to specific sections (e.g., feature `02_ingestao` maps to prd.md §5.1.1, §5.1.4, §5.1.5, §5.1.6 and schema.md `bank_transaction`, `credit_card_invoice`, `credit_card_purchase`).
5. **Does TDD apply?** Polaris features almost always have testable logic — parsers, classifiers, matchers, judge function, alert rules, tool handlers, structured output validators. TDD does NOT apply only to pure scaffolding (Dockerfile, env wiring, lnav install).
6. **What can be parallelized?** Identify implementation tasks with no dependency on each other and dispatch them as parallel subagents. Common parallel splits: parser + persistência matching; multiple agents (Conservador / QoL / Investimentos); CLI command groups (`users` / `llm` / `locale`).
7. **What is strictly out of scope?** Reference which other feature covers each excluded item.

## Step 4 — Write spec.md

Write `.specs/features/$ARGUMENTS/spec.md` following this structure:

```markdown
# Feature XX — Name

## Objetivo

One paragraph explaining what this feature delivers and why it exists.
What does it unlock for the features that depend on it?

---

## Referência nos Specs

- prd.md: §X.Y, §X.Z
- schema.md: tabelas relevantes (`fixed_expense_template`, ...)
- tools.md: tools que esta feature implementa ou consome
- use_cases.md: cenários cobertos (§X)

---

## Arquivos Envolvidos

List the exact files to create or modify, with their full paths from the project root.
Group by action (criar / modificar). Reference module structure from CLAUDE.md when available.

---

## Critérios de Aceitação

Group criteria by layer when relevant (DB / LLM / Bot / CLI / Job).
Each criterion must be:
- Objective and verifiable — not "works correctly" but "fixed_expense_template é populado com N linhas após upload de planilha XLSX com N gastos fixos válidos"
- Tied to something in prd.md / schema.md / tools.md
- Written as a checkbox: `- [ ] ...`

---

## Fora do Escopo

Bullet list of adjacent concerns explicitly excluded from this feature.
Reference which feature covers each excluded item when known.
```

Rules for writing criteria (concrete examples):

- For **ingestion features**: reference exact field names (`description`, `due_day`, `value` em `fixed_expense_template`); state expected behavior on edge cases (delta sync, duplicate detection, ambiguous match).
- For **classification features**: reference exact taxonomy enum values from prd.md §5.2.1; specify cache hit/miss behavior with `transaction_category_cache.source`.
- For **debate features**: reference exact JSON schema fields from prd.md §6.4.1 (`agent`, `round`, `stance`, `confidence`, `data_used`, `responds_to`, `conditions`, `missing_info`); reference round semantics from §6.4.2.
- For **alert features**: reference exact alert IDs and thresholds from prd.md §5.4.2 / §5.4.3; specify dedup_key construction.
- For **CLI features**: reference exact command + args from prd.md §7.5.6.
- For **tool features**: reference exact tool name + group from tools.md; specify the read/write contract and error envelope.
- For **schema/DB features**: reference exact column types + invariants from schema.md.
- Avoid vague criteria — every criterion must be falsifiable by running code or inspecting state.

## Step 5 — Write tasks.md

Write `.specs/features/$ARGUMENTS/tasks.md` following this structure:

```markdown
# Tasks — Feature XX: Name

## Antes de Começar

List the exact files the agent must read before writing any code.
Always include:
- `CLAUDE.md` (if exists)
- this feature's `spec.md`
- relevant prd.md / schema.md / tools.md sections by anchor

Do NOT include files from unrelated features.

---

## Plano de Execução

Explain which groups run in parallel and which are sequential.
State dependencies explicitly.

---

### Grupo N — Description (one agent)

**Tarefa:** One sentence describing what this subagent does.

Numbered list of concrete implementation steps.
Each step names the exact file to create or modify.
Steps reference class names, method signatures, and exact values from prd.md / schema.md.
No ambiguity — the subagent should not need to make design decisions.

---

## Condição de Conclusão

All acceptance criteria in spec.md are satisfied.
[If TDD applies]: all tests pass with `pytest`.
Update state.md: set feature status to `concluida`.
```

Rules for writing tasks:

- **Groups in parallel** means they are dispatched as parallel subagents via the `Agent` tool in a single message.
- Each group must be self-contained — a subagent executing it should not need to read another group's output.
- If TDD applies: **Group 1 must always be the test phase**, with an explicit pause instruction: "Stop after creating tests. Do not implement production logic. Wait for user approval."
- Reference exact file paths (use the module structure from `CLAUDE.md` when it exists).
- **Polaris conventions** to enforce in every task description:
  - Code in English (variables, functions, modules); user-facing text in pt-BR/en-US via i18n layer
  - Pydantic v2 for all structured input/output (LLM responses, tool args, parser output)
  - SQLAlchemy 2.x style (declarative Mapped[T])
  - Alembic migration alongside any schema change
  - **Upsert helper** (`insert().on_conflict_do_update()`) for any "create-or-update" by unique key — never `SELECT + INSERT/UPDATE`
  - `loguru` for logging with redaction of API keys / tokens / PII
  - LLM calls go through the wrapper that records to `llm_usage` and respects the budget gate
  - Tests use `pytest` + `respx` (strict mode); LLM is **always mocked** in CI
  - No comments unless explaining non-obvious WHY; no docstrings on trivial functions

## Step 6 — Present a summary

After writing both files, present to the user:

```
spec.md and tasks.md created for feature XX — name

spec.md:
- N acceptance criteria
- Dependencies: features XX, XX must be done first
- TDD applies: yes/no — reason

tasks.md:
- N groups (X in parallel, Y sequential)
- [If TDD applies] Group 1 is the test phase with mandatory pause

[If created] Stubs created: .specs/state.md and/or .specs/notes.md
[If missing] Note: CLAUDE.md not found — recommended to create it for stack/conventions reference

Review the files and let me know if anything needs adjustment.
```
