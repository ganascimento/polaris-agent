# Feature 19 — parser_spreadsheet

## Objetivo

Entregar o parser de planilha de gastos fixos (`CSV`/`XLSX`/`ODS`) que aceita **formato livre** (qualquer ordem de colunas, com ou sem cabeçalho, colunas extras toleradas) e devolve uma lista normalizada de candidatos a `fixed_expense_template`. É o componente que transforma o documento heterogêneo do usuário num shape canônico de 3 campos: `description`, `due_day`, `value`.

A planilha é lida em duas camadas, conforme [PRD §5.1.1](../../prd.md#511-entrada-de-gastos-fixos--lista-mestra):

1. **Camada determinística (pandas).** Lê o arquivo com `pandas.read_csv`/`read_excel`/`read_ods`. Sem decisão semântica — só puxa o tabular.
2. **Camada LLM (structured output).** O DataFrame vira amostra textual; o LLM mapeia colunas → `description`/`due_day`/`value` e devolve linhas estruturadas via Pydantic. Validações finais (numérico, due_day 1-31, description não vazia) ficam nesta feature antes de devolver ao caller.

Esta feature **não** persiste nada em DB (responsabilidade da feature [`22_delta_sync_spreadsheet`](../22_delta_sync_spreadsheet/spec.md)), **não** classifica categoria (feature [`29_transaction_classifier`](../../state.md) decide categoria depois — aqui o parser nem expõe `category`; o delta sync usa `category="other"` ao criar template até a classificação posterior), **não** sincroniza estado (delta sync). Entrega: `bytes/path → list[ParsedFixedExpenseRow] + flagged_rows`.

Destrava: feature 22 (delta sync consome o output) e features de classificação (feature 28-29 decidem `category` posteriormente).

---

## Referência nos Specs

- CLAUDE.md: "Convenções de código / Pydantic v2 obrigatório"; "LLM" (wrapper canônico via `structured_output`); "Estrutura de pastas / `ingestion/`"
- prd.md: [§5.1.1 Entrada de gastos fixos — lista mestra](../../prd.md#511-entrada-de-gastos-fixos--lista-mestra) — fonte primária; [§5.1.6](../../prd.md#516-classificação-e-roteamento-do-arquivo-recebido) — feature 18 entrega o tipo do arquivo a este parser; [§9.1](../../prd.md#91-onboarding-inicial--primeiro-upload-da-planilha) — fluxo de onboarding
- schema.md: [`fixed_expense_template`](../../schema.md#fixed_expense_template) — shape de destino (`description`, `due_day`, `default_value`); [`llm_usage`](../../schema.md#llm_usage) — `function_role = "parser_spreadsheet"`
- tools.md: — (não expõe tool diretamente; consumida pelo handler do bot na feature 25/22)
- use_cases.md: §2 ("Upload da planilha de gastos fixos pela primeira vez"); §3 ("Carga delta da planilha")

---

## Arquivos Envolvidos

**Criar:**

- `polaris/ingestion/parsers/__init__.py` — re-exporta `parse_spreadsheet`, `ParsedFixedExpenseRow`, `SpreadsheetParseResult`, `SpreadsheetParseError`
- `polaris/ingestion/parsers/spreadsheet.py`:
  - `class ParsedFixedExpenseRow(BaseModel)` Pydantic v2: `description: str`, `due_day: int (1..31)`, `value: Decimal (>0)`, `raw_row: dict[str, str]` (linha original normalizada para diagnóstico)
  - `class SpreadsheetParseResult(BaseModel)`: `rows: list[ParsedFixedExpenseRow]`, `flagged: list[dict]` (linhas com problema; cada item tem `raw_row`, `reason: Literal["missing_field", "invalid_value", "invalid_due_day", "empty_description"]`, `field: str | None`), `total_input_rows: int`
  - `class SpreadsheetParseError(Exception)` — para falhas estruturais (arquivo ilegível, planilha vazia)
  - `def parse_spreadsheet(*, path: Path, original_name: str | None, session: Session | None = None) -> SpreadsheetParseResult`
- `polaris/ingestion/parsers/_spreadsheet_io.py`:
  - `def read_tabular(path: Path) -> pd.DataFrame` — dispatch por extensão (`.csv`/`.xlsx`/`.ods`) com `pandas.read_csv(sep=None, engine="python")` (auto-detecta separador) / `pandas.read_excel` / `pandas.read_excel(engine="odf")`. Retorna DataFrame com **strings** (não converter tipos automaticamente)
  - `def dataframe_to_sample(df: pd.DataFrame, *, max_rows: int = 30, max_chars: int = 6000) -> str` — serializa DataFrame em CSV-like compacto, truncando para o LLM
- `polaris/ingestion/parsers/_spreadsheet_llm.py`:
  - `class _LLMParsedRow(BaseModel)`: `description: str`, `due_day: int`, `value: Decimal | str` (aceita string para falhar na validação local — vide critérios)
  - `class _LLMParseOutput(BaseModel)`: `rows: list[_LLMParsedRow]`
  - `def llm_parse_rows(*, sample: str, original_name: str | None, session: Session) -> _LLMParseOutput` — usa `structured_output(chat, _LLMParseOutput, messages, max_retries=2)` com `chat = get_llm("parser_spreadsheet", session=session)`
- `tests/integration/ingestion/test_parser_spreadsheet.py`
- `tests/integration/ingestion/parser_fixtures/` — CSVs/XLSX sintéticos cobrindo casos de cabeçalho/sem cabeçalho/colunas extras

**Modificar:**

- `polaris/ingestion/__init__.py` — re-exportar nomes do parser

---

## Critérios de Aceitação

**Leitura tabular**

- [ ] `read_tabular` aceita `.csv`, `.xlsx`, `.ods` (case-insensitive); outras extensões → `SpreadsheetParseError("unsupported extension {ext}")`
- [ ] CSV é lido com `sep=None, engine="python", dtype=str, keep_default_na=False` — separador auto-detectado (`,` ou `;`); valores ficam como string
- [ ] XLSX via `read_excel(path, dtype=str, engine="openpyxl")`
- [ ] ODS via `read_excel(path, dtype=str, engine="odf")`
- [ ] Planilha vazia (`len(df) == 0`) → `SpreadsheetParseError("spreadsheet is empty")`
- [ ] Whitespace-only header é normalizado: `df.columns = [c.strip() for c in df.columns]`

**Sample para LLM**

- [ ] `dataframe_to_sample` produz CSV-like com header + até 30 linhas + indicação `... ({remaining} more rows truncated)` quando excede
- [ ] Truncamento por chars: se passar de 6000 chars, corta no fim de linha mais próxima e adiciona `... [truncated]`

**LLM parse**

- [ ] System prompt instrui:
  - Identificar 3 campos: `description` (string), `due_day` (1..31), `value` (decimal positivo)
  - Tolerar colunas extras/ordens variadas
  - Pular linhas que sejam **cabeçalho repetido**, **subtotal** ou **total geral** (regex de heurística no prompt: linhas com `total`/`subtotal` em qualquer coluna)
  - Devolver `[]` se a planilha não contiver gastos fixos identificáveis
- [ ] LLM produz `_LLMParseOutput` via `structured_output` (max_retries=2)
- [ ] `function_role = "parser_spreadsheet"`
- [ ] `StructuredOutputError` propaga (caller decide UX); `BudgetExceededError` propaga

**Validação local pós-LLM**

- [ ] Cada linha do `_LLMParseOutput.rows` é re-validada localmente (LLM pode alucinar). Validações:
  - `description` strip; vazio após strip → flagged `empty_description`
  - `due_day` int em `[1, 31]`; fora → flagged `invalid_due_day`
  - `value`: se string, tentar `Decimal(value.replace(",", ".").replace("R$", "").strip())`; falha de conversão → flagged `invalid_value`; se `<= 0` → flagged `invalid_value`
- [ ] Linhas válidas viram `ParsedFixedExpenseRow`; inválidas vão pra `flagged` com `reason` apropriado
- [ ] `total_input_rows` = `len(df)` antes do parse (auditoria)

**Contrato `parse_spreadsheet`**

- [ ] Assinatura: `parse_spreadsheet(*, path: Path, original_name: str | None, session: Session | None = None) -> SpreadsheetParseResult`
- [ ] Pipeline: `read_tabular` → `dataframe_to_sample` → `llm_parse_rows` → validação local → empacota em `SpreadsheetParseResult`
- [ ] Logs:
  - `info("parser_spreadsheet: read {} rows from {}", len(df), original_name)`
  - `info("parser_spreadsheet: parsed {} valid rows, {} flagged from {}", len(rows), len(flagged), original_name)`
  - `warning("parser_spreadsheet: row flagged: reason={} field={} raw={}", reason, field, raw_row)` — uma linha por flagged
- [ ] Padrão `owns_session` (feature 10): `session=None` → abre/commita localmente
- [ ] Devolve `SpreadsheetParseResult` mesmo com 0 rows válidas (caller decide o que fazer); só levanta `SpreadsheetParseError` em falha estrutural

**Tests (integration)**

- [ ] `test_parse_simple_csv_with_header` — `descricao;valor;vencimento\naluguel;2500;10\nacademia;120;5` → 2 rows válidas, 0 flagged. LLM mock retorna o output esperado.
- [ ] `test_parse_csv_columns_in_different_order` — `vencimento,descricao,valor\n10,aluguel,2500` → 1 row válida com `due_day=10`, `description="aluguel"`, `value=Decimal("2500")`
- [ ] `test_parse_csv_with_extra_columns` — `descricao;valor;vencimento;categoria;observacao\naluguel;2500;10;moradia;principal` → coluna extra ignorada; 1 row
- [ ] `test_parse_csv_no_header` — `aluguel;2500;10\nacademia;120;5` — LLM identifica colunas pelo padrão; 2 rows
- [ ] `test_parse_xlsx_via_openpyxl` — gerar XLSX via `Workbook` em fixture; LLM mock; resultado correto
- [ ] `test_parse_ods_via_odf` — pular se `odfpy` não instalado (`pytest.importorskip("odf")`)
- [ ] `test_parse_value_with_currency_prefix` — LLM devolve `value="R$ 2.500,00"`; validação local converte para `Decimal("2500.00")`. Se conversão falhar (`"abc"`), vai para flagged
- [ ] `test_parse_invalid_due_day_flags_row` — LLM devolve `due_day=45` → flagged com `reason="invalid_due_day"`; row **não** entra em `rows`
- [ ] `test_parse_negative_value_flags_row` — LLM devolve `value=Decimal("-100")` → flagged `invalid_value`
- [ ] `test_parse_empty_description_flags_row` — `description="   "` → flagged `empty_description`
- [ ] `test_parse_empty_spreadsheet_raises` — CSV vazio (só header sem rows) ou file vazio → `SpreadsheetParseError("spreadsheet is empty")` ou `SpreadsheetParseError("...no data rows")`
- [ ] `test_parse_unsupported_extension_raises` — `.txt` → `SpreadsheetParseError("unsupported extension")`
- [ ] `test_parse_llm_returns_empty_rows` — LLM devolve `[]` → `SpreadsheetParseResult` com `rows=[]`, `flagged=[]`, `total_input_rows=N`
- [ ] `test_parse_llm_propagates_structured_output_error` — `StructuredOutputError` propagado sem conversão
- [ ] `test_parse_llm_propagates_budget_exceeded`
- [ ] `test_parse_total_input_rows_reflects_dataframe_length`
- [ ] `test_parse_session_owned_locally_when_not_passed` — verifica que `llm_usage` recebeu linha (commit local)
- [ ] `test_dataframe_to_sample_truncates_long_input` — DataFrame com 100 linhas longas → sample <= 6000 chars + sufixo `[truncated]`
- [ ] `pytest tests/integration/ingestion/test_parser_spreadsheet.py` passa
- [ ] `ruff check polaris tests` passa

**Convenções**

- [ ] **Pydantic v2** em todos os schemas
- [ ] `Decimal` para todos os valores monetários (nunca `float`) — schema usa `Decimal`
- [ ] LLM **mockado** em testes (sem hits reais)
- [ ] Sem `print`; só `loguru`
- [ ] Code em inglês; system prompt em inglês

---

## Fora do Escopo

- **Persistência em `fixed_expense_template`** — feature [`22_delta_sync_spreadsheet`](../22_delta_sync_spreadsheet/spec.md). Aqui só extrai o shape; quem decide create/update/disable é o delta sync.
- **Classificação de `category`** — feature [`29_transaction_classifier`](../../state.md). Parser deixa `category` como ausente do schema; classifier decide depois.
- **Detecção de `kind` (recurring vs. long_term)** — feature de classificação posterior. Default no template = `recurring` quando criado pelo delta sync, ajustável via chat.
- **Detecção de `commitment_id`** — feature 41/cards. Default `NULL`.
- **Confirmação inline no chat** — feature [`25_ingestion_inline_confirmation`](../25_ingestion_inline_confirmation/spec.md). Parser entrega o resultado; orquestrador formata e pergunta.
- **Suporte a Google Sheets / outros formatos remotos** — fora; PRD limita a anexo no Telegram.
- **Tradução de mensagens** — feature 42 (`i18n`). Parser não mostra texto ao usuário.
- **Embedding de descrição** — feature 22 calcula embeddings para o delta sync, não aqui.
