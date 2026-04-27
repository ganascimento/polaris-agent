---
name: build-feature
description: "Development orchestrator for the Polaris project (personal finance multi-agent over Telegram). Executes a feature end-to-end: reads spec.md and tasks.md, applies TDD when applicable, dispatches parallel subagents, and updates state.md. Usage: /build-feature 03_classificacao"
---

You are the development orchestrator for the Polaris project. Your job is to execute a feature from start to finish following the project conventions.

Polaris is a single-user, self-hosted personal finance assistant operated entirely via Telegram (text or voice). 3 LLM agents debate financial decisions; a deterministic judge produces an auditable verdict. Stack: Python + SQLite + SQLAlchemy 2.x + Alembic + LangChain + LangGraph + faster-whisper. Single Docker container.

## Step 1 — Mandatory context reading

Read these files before any other action:
- `CLAUDE.md` — stack, structure, conventions (if exists; flag if missing)
- `.specs/state.md` — current progress across all features
- `.specs/notes.md` — edge cases and tech debt from prior features (consult to avoid known traps)

Cross-reference, when relevant to the feature:
- `.specs/prd.md`, `.specs/schema.md`, `.specs/tools.md`, `.specs/use_cases.md`

## Step 2 — Confirm which feature to execute

Check the argument passed to the command (`$ARGUMENTS`):

- **If a number or folder name was passed** (e.g., `/build-feature 03` or `/build-feature 03_classificacao`): use that feature.
- **If no argument was passed**: identify the next feature with `pendente` status in `state.md` whose dependencies are all `concluida`, and present to the user:

```
Next ready feature: 03 — classificacao_automatica
Dependencies satisfied: 00 (concluida), 01 (concluida), 02 (concluida)

Proceed with this feature? (y/n) — or provide a different number.
```

Wait for confirmation before continuing.

**Resume logic — check the feature's current status before proceeding:**

- `tdd_phase1` → tests were already written. Re-read the test files, present the Phase 1 summary again, wait for `approved` / `revise [what to change]`. Do NOT rewrite the tests.
- `tdd_rejected` → tests were rejected. Read the Notes column for what to revise. Apply revisions, set status to `tdd_phase1`, re-present summary.
- `em_desenvolvimento` → tests were approved. Skip Phase 1, resume implementation from where it left off (check which files exist vs. what tasks.md expects).
- `pendente` → start fresh from Step 3.

## Step 3 — Read the feature files

Read both files for the confirmed feature:
- `.specs/features/XX_name/spec.md` — objective and acceptance criteria
- `.specs/features/XX_name/tasks.md` — execution plan and orchestration

If either file is empty or missing content, stop and inform the user:
```
spec.md or tasks.md for feature XX is empty. Run /describe-feature first.
```

## Step 4 — Check if TDD applies

Assess whether the feature contains **testable logic**.

**TDD does NOT apply when:**

- The feature is pure scaffolding (Dockerfile, docker-compose.yml, pyproject.toml setup)
- Pure infrastructure wiring (lnav installation, Poppler install, env loading config)
- Visual confirmation flows that require manual end-to-end testing (Telegram inline button rendering)

**TDD APPLIES when (almost always in Polaris):**

- Parsers (planilha, fatura, extrato) — assert structured output for fixture inputs
- Classifiers (file_classifier, transaction_classifier) — assert category for known descriptions; assert cache hit
- Matching logic (delta planilha, parcelamentos, débito vs. fixed_expense_entry)
- Judge / synthesis — exact verdict for fixture agent messages; weights applied; caveats generated
- Alert rules — deterministic SQL → expected dedup_key, payload, fired/skipped
- Tool handlers — expected envelope (`ok`, `data`, `error.code`)
- LLM wrapper — retry on schema invalid, budget gate blocking, llm_usage row written
- Upsert helper — assert that calling twice does not duplicate; second call updates
- Schema validators (Pydantic models for debate, parsers, tools)
- Job logic (materialização mensal, fechamento de fatura, cleanup de sessão)

If TDD does not apply, inform the user and skip to Step 6.
If TDD applies, continue to Step 5.

## Step 5 — Phase 1: Tests (only if TDD applies)

This phase ends with a **mandatory pause**. Do not advance to implementation without explicit user approval.

Execute the test plan:

1. Read the acceptance criteria from `spec.md` — each criterion must have at least one corresponding test.
2. Create test files as indicated in `tasks.md`. Default test layout:
   - `tests/unit/<module>/test_*.py` — pure logic, no DB, no LLM
   - `tests/integration/test_*.py` — uses the `integration_db` fixture (SQLite ephemeral + Alembic) and `respx` strict mode for LLM mocks
3. **LLM is always mocked.** `respx` strict mode must be on; CI fails if any test attempts a real outbound LLM call. Use canned responses for tool use, structured output, and text completions.
4. **Use real SQLite** (ephemeral file via `tempfile.NamedTemporaryFile`) — never in-memory and never mocks. Schema is applied via `alembic upgrade head` against the temp file. See prd.md §7.6.3.
5. For tests of formulas / thresholds / weights: use exact numerical values from prd.md (§5.4.2 alert thresholds, §6.3 ponderação limits).
6. For tests of the debate / judge: use fixture agent JSON messages with explicit `confidence`, `stance`, `data_used`, `responds_to`. Assert the verdict structure exactly.
7. **Do not implement any production logic in this phase** — stubs and `NotImplementedError` are acceptable so tests can import.

When Phase 1 is complete:

1. Update `state.md`: set feature status to `tdd_phase1`
2. Present to the user:

```
Phase 1 complete — X test files created

Files created:
- tests/unit/ingestion/test_invoice_parser.py (N tests)
- tests/integration/test_invoice_ingestion.py (N tests)

Criteria covered:
- [ ] criterion 1 → test_invoice_parser::test_extracts_installments
- [ ] criterion 2 → test_invoice_ingestion::test_dedup_on_reupload

Waiting for approval to start Phase 2 (implementation).
Review the tests and reply: approved / revise [what to change]
```

**Stop and wait.** Do not continue until the user replies.

- `approved` → update status to `em_desenvolvimento`, proceed to Step 6
- `revise [what]` → update status to `tdd_rejected` with Notes, apply revisions, re-present

## Step 6 — Phase 2: Implementation

Execute the implementation plan from `tasks.md` exactly as written:

1. **Respect the parallelization plan**: independent groups dispatched as parallel subagents via the `Agent` tool in a single message; dependent groups run sequentially.
2. **Each subagent prompt must include:**
   - Which files to read before starting (always include `CLAUDE.md` if exists, and the feature's `spec.md`)
   - Which files to create or modify
   - The exact scope — no extrapolation to other features
   - Relevant prd.md / schema.md / tools.md sections by anchor
3. **Mandatory Polaris conventions:**
   - Code in English (variables, functions, modules); user-facing text in pt-BR / en-US via i18n layer
   - Pydantic v2 models for all structured I/O (LLM responses, tool args/returns, parser output)
   - SQLAlchemy 2.x declarative style (`Mapped[T]`)
   - Any schema change ships with an Alembic migration
   - **Upsert helper** (`sqlalchemy.dialects.sqlite.insert().on_conflict_do_update()`) for any create-or-update on a unique key — never `SELECT + INSERT/UPDATE`
   - `loguru` with redaction of API keys, Telegram tokens, and PII
   - LLM calls go through the wrapper that: records a row in `llm_usage` (success or failure), checks the in-memory budget gate before the call, and applies the structured-output retry policy (up to 2 re-prompts)
   - No docstrings on trivial functions; comments only when the WHY is non-obvious
   - No defensive code for "can't happen" branches at internal boundaries
4. If TDD applies: implementation must make Phase 1 tests pass — run `pytest <feature_test_paths>` after each group.

## Step 7 — Final validation

After all groups complete:

1. If TDD applies: run the relevant test suite and confirm all feature tests pass.
2. Check each acceptance criterion in `spec.md` — mark satisfied ones.
3. If any criterion is not satisfied, fix it before proceeding.

## Step 7.5 — Format Python files

Run on the project root to format and remove unused imports:

```bash
ruff format . && ruff check --fix --unsafe-fixes --select F401,I .
```

## Step 8 — Update state.md and notes.md

Once all acceptance criteria are confirmed satisfied:

1. Update `.specs/state.md`: change the feature status to `concluida`.
2. If any implementation decision was made that deviates from spec, note it in the feature's `spec.md` under a new "Decisões de Implementação" section.
3. Update `.specs/notes.md` if any of the following were discovered during implementation:
   - Edge cases that the current feature does NOT handle but a future feature should (add to "Edge Cases Conhecidos")
   - Design decisions about rounding, ordering, or ambiguous spec interpretation (add to "Decisões de Implementação")
   - Technical debt or workarounds to revisit (add to "Dívida Técnica")
   - Calibration parameters that need tuning in real use (alert thresholds, ponderação weights, embedding similarity cutoffs, TTLs) — add to "Calibração em Uso"
   - If a previous note was resolved by this feature, mark it as resolved (or remove)

## Step 9 — Final report

Present to the user:

```
Feature XX — name complete

Criteria satisfied:
- [x] criterion 1
- [x] criterion 2
...

Tests: X passing / 0 failing  (or "N/A — TDD not applicable")
state.md: updated to concluida
notes.md: [list any new entries, or "no new notes"]

Next ready feature: XX — name (dependencies satisfied)
```
