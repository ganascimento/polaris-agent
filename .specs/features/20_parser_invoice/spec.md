# Feature 20 — parser_invoice

## Objetivo

Entregar o parser de fatura de cartão de crédito (PDF) que produz, a partir do texto extraído, uma lista normalizada de linhas com `description`, `value`, `installment_current`, `installments_total`, `last_installment_month` — e os metadados de cabeçalho da fatura: `closing_date`, `due_date`, `last_four_digits` (quando presente), `total_value`, `reference_month`. Esta feature é o **alimentador da feature 23** (`invoice_purchase_matching`), que decide o destino real (criar/atualizar `credit_card_purchase` + `credit_card_invoice_line`).

Pipeline conforme [PRD §5.1.5](../../prd.md#515-fatura-do-cartão-de-crédito):

1. **Extração de texto** via `pdftotext` usando o helper compartilhado `polaris/ingestion/_pdf.py` (criar/extrair aqui se ainda não existir).
2. **LLM com structured output** lê o texto e devolve cabeçalho + linhas. O system prompt explicita os 5 campos por linha, marcadores típicos de parcela (`3/12`, `_PARC 03/12`), distinção entre item da fatura e linhas de subtotal/encargos.
3. **Validações locais** rejeitam (= flagged) linhas com `installment_current > installments_total`, `value <= 0`, `last_installment_month` inconsistente com `installment_current/total`, descrição vazia.

**Auto-detecção do cartão (parcial):** quando o texto contém `r"\b(?:final|nº)\s*(\d{4})\b"` (ou `r"\*{4,}\s*(\d{4})"`), o parser inclui esse `last_four_digits` no resultado. **A feature não consulta** `credit_card` no DB — apenas reporta o que viu. **Persistência e fallback de pergunta no chat** ficam com a feature 23.

**Populamento de `credit_card.closing_day` na 1ª ingestão:** está fora desta feature 20; é trabalho da feature 23 ao persistir, usando `closing_date` extraído aqui.

Esta feature **não persiste**, **não casa** linhas contra `credit_card_purchase` e **não decide** se cria/atualiza fatura. Entrega: `path → InvoiceParseResult`.

Destrava: feature 23.

---

## Referência nos Specs

- CLAUDE.md: "Convenções de código / Pydantic v2", "Decimal pra monetários", "DDD incremental"
- prd.md: [§5.1.5 Fatura do cartão de crédito](../../prd.md#515-fatura-do-cartão-de-crédito) — fonte primária; campos extraídos, validações obrigatórias; [§5.1.6](../../prd.md#516-classificação-e-roteamento-do-arquivo-recebido) — entrada do parser
- schema.md: [`credit_card_invoice`](../../schema.md#credit_card_invoice) (cabeçalho destino), [`credit_card_purchase`](../../schema.md#credit_card_purchase) (chave de matching), [`credit_card_invoice_line`](../../schema.md#credit_card_invoice_line) (linha de destino), [`credit_card`](../../schema.md#credit_card) (`closing_day`, `last_four_digits`); [`llm_usage.function_role = "parser_invoice"`]
- tools.md: — (não expõe tool)
- use_cases.md: §3 ("Upload de fatura de cartão", "Auto-detecção do cartão pelos últimos 4 dígitos", "Re-upload de fatura draft consolida")

---

## Arquivos Envolvidos

**Criar:**

- `polaris/ingestion/parsers/invoice.py`:
  - `class ParsedInvoiceLine(BaseModel)`: `description`, `value: Decimal`, `installment_current: int`, `installments_total: int`, `last_installment_month: str (YYYY-MM)`, `raw_description: str`
  - `class ParsedInvoiceHeader(BaseModel)`: `last_four_digits: str | None`, `reference_month: str (YYYY-MM)`, `closing_date: date | None`, `due_date: date | None`, `total_value: Decimal | None`
  - `class InvoiceParseResult(BaseModel)`: `header: ParsedInvoiceHeader`, `lines: list[ParsedInvoiceLine]`, `flagged: list[dict]` (`reason`/`field`/`raw_line`), `total_input_lines: int`
  - `class InvoiceParseError(Exception)` — falha estrutural (PDF ilegível mesmo após pdftotext)
  - `def parse_invoice(*, path: Path, original_name: str | None, session: Session | None = None) -> InvoiceParseResult`
- `polaris/ingestion/parsers/_invoice_llm.py`:
  - `class _LLMInvoiceLine(BaseModel)`: aceita `value: Decimal | str`, `installment_current/total: int | str`
  - `class _LLMInvoiceHeader(BaseModel)`: aceita strings que serão coagidas a date
  - `class _LLMInvoiceOutput(BaseModel)`: `header: _LLMInvoiceHeader`, `lines: list[_LLMInvoiceLine]`
  - `def llm_parse_invoice(*, pdf_text: str, original_name: str | None, session: Session) -> _LLMInvoiceOutput`
- `polaris/ingestion/parsers/_invoice_heuristics.py`:
  - `def detect_last_four_digits(text: str) -> str | None`: regex `r"\b(?:final|nº)\s*(\d{4})\b"` e `r"\*{4,}\s*(\d{4})"`
  - `def detect_reference_month(text: str) -> str | None`: heurística complementar caso LLM falhe (ex.: regex `r"(?:vencimento|fecha[a-z]*)\s+\d{2}/(\d{2})/(\d{4})"`)
- `polaris/ingestion/parsers/_value_coerce.py`:
  - `def coerce_decimal(raw) -> Decimal | None` — helper reutilizável para os parsers tabulares/PDF; se já houver coerção local no parser de planilha, refatorar para consumir este módulo
  - `def coerce_date(raw) -> date | None` — aceita `dd/mm/yyyy`, `yyyy-mm-dd`, datetime ISO; retorna `None` em falha
  - `def coerce_year_month(raw) -> str | None` — produz `YYYY-MM`; aceita `mm/yyyy`, `yyyy-mm`, `mm-yyyy`
- `tests/integration/ingestion/test_parser_invoice.py`
- `tests/integration/ingestion/parser_fixtures/invoice_*.txt` — saídas pré-extraídas do `pdftotext` (mockadas; não comitamos PDFs binários)

**Modificar:**

- `polaris/ingestion/parsers/__init__.py` — re-exportar `parse_invoice`, `ParsedInvoiceLine`, `ParsedInvoiceHeader`, `InvoiceParseResult`, `InvoiceParseError`
- `polaris/ingestion/parsers/_spreadsheet_llm.py` (se já existir) — refatorar `_coerce_value` para usar `_value_coerce.coerce_decimal` (DRY)

---

## Critérios de Aceitação

**Extração de texto**

- [ ] `parse_invoice` chama `polaris.ingestion._pdf.extract_pdf_text(path)`; falha vira `InvoiceParseError(f"pdftotext failed: {exc}") from exc`
- [ ] PDF imagem **não** é tratado aqui — o classifier filtra quando o fluxo completo roda. Caso contrário, o LLM receberá texto vazio e produzirá `lines=[]` (válido)

**Heurística de cabeçalho**

- [ ] `detect_last_four_digits` retorna 4 dígitos quando achar pelo menos um dos padrões; `None` quando não achar; em múltiplos matches inconsistentes, retorna o **primeiro** mas loga `warning("multiple last_four candidates: {}", candidates)`
- [ ] Resultado da heurística entra em `ParsedInvoiceHeader.last_four_digits` **independentemente** do que o LLM disse; LLM tem precedência apenas se heurística retornou `None`

**LLM parse**

- [ ] System prompt em inglês instrui:
  - Extrair cabeçalho: `last_four_digits` (4 dígitos), `reference_month` (`YYYY-MM`), `closing_date` (`YYYY-MM-DD`), `due_date` (`YYYY-MM-DD`), `total_value` (decimal)
  - Para cada linha de compra:
    - `description` (string normalizada)
    - `value` (decimal positivo da parcela atual)
    - `installment_current`/`installments_total` (inteiros; se à vista, `1/1`)
    - `last_installment_month` (`YYYY-MM`)
    - `raw_description` (texto bruto, antes de normalização)
  - Pular: subtotais, taxas e encargos como linhas separadas (vão para `total_value` se aplicável), pagamentos/estornos
  - Marcadores de parcela típicos: `3/12`, `_PARC 3/12`, `(3 de 12)`
- [ ] Limita `pdf_text` enviado ao LLM a 30 000 chars (header + 1ª e 2ª páginas é onde estão os dados; faturas raramente excedem 10 páginas legíveis); truncar com `... [truncated]`
- [ ] `function_role = "parser_invoice"`; `structured_output(... max_retries=2)`
- [ ] `StructuredOutputError` propaga; `BudgetExceededError` propaga

**Validação local pós-LLM**

- [ ] `value` coagido por `coerce_decimal` (aceita `R$ 250,00`, `250.00`, etc.); falha → flagged `invalid_value`; `<= 0` → flagged `invalid_value`
- [ ] `installment_current` int em `[1, installments_total]`; fora → flagged `invalid_installment`
- [ ] `installments_total` int `>= 1`; `< 1` → flagged `invalid_installments_total`
- [ ] `last_installment_month` validado contra `reference_month + (installments_total - installment_current)` meses. Tolerância **0** — inconsistência → flagged `inconsistent_last_installment`. Quando heurística do `reference_month` é `None` no header, **não** validar (LLM-only — passar adiante)
- [ ] `description` strip; vazio → flagged `empty_description`
- [ ] `raw_description` preservado mesmo em flagged
- [ ] `header.reference_month` é obrigatório no LLM output; ausência → `header.reference_month` recebe heurística da `detect_reference_month`; se ainda `None`, **não fail** — apenas reporta `header` com `reference_month=None` e a feature 23 lida (reduce surface). Logar `warning`
- [ ] `header.closing_date` e `header.due_date` coagidos via `coerce_date`; ilegíveis → `None` (não flagged — o LLM pode ter perdido em PDFs ruins; feature 23 decide o que fazer)

**Contrato `parse_invoice`**

- [ ] Assinatura: `parse_invoice(*, path: Path, original_name: str | None, session: Session | None = None) -> InvoiceParseResult`
- [ ] Pipeline: `extract_pdf_text` → `detect_last_four_digits` (heurística) → `llm_parse_invoice` (LLM) → merge heurística+LLM no header → validação local em todas as linhas → empacota
- [ ] Logs:
  - `info("parser_invoice: extracted {} chars across {} pages from {}", chars, pages, original_name)`
  - `info("parser_invoice: parsed header (card={}, ref={}) and {} lines ({} flagged)", last4, ref, n_lines, n_flagged)`
  - `warning("parser_invoice: line flagged: reason={} field={} raw={}", reason, field, raw_desc)`
- [ ] Padrão `owns_session` (feature 10)

**Tests (integration)**

- [ ] `test_parse_invoice_minimal_via_llm`:
  ```python
  pdf_text = "FATURA NUBANK final 1234\nVencimento 15/05/2026 Fechamento 08/05/2026\nNOTEBOOK 03/12 R$ 250,00\nTotal R$ 250,00"
  with patch("polaris.ingestion._pdf.extract_pdf_text", return_value=(pdf_text, 1)):
      with patch("polaris.ingestion.parsers._invoice_llm.llm_parse_invoice", return_value=...):
          result = parse_invoice(path=Path("/x.pdf"), original_name="fatura.pdf")
  assert result.header.last_four_digits == "1234"
  assert result.header.reference_month == "2026-05"
  assert len(result.lines) == 1
  assert result.lines[0].installment_current == 3
  assert result.lines[0].installments_total == 12
  ```
- [ ] `test_parse_invoice_last_four_digits_via_heuristic_only` — LLM mock devolve `last_four_digits=None`; heurística pega; resultado tem `last_four_digits` da heurística
- [ ] `test_parse_invoice_last_four_digits_heuristic_overrides_llm_when_heuristic_present` — divergência heurística vs. LLM → heurística vence (loga warning)
- [ ] `test_parse_invoice_last_four_digits_no_match` — texto sem padrão → `header.last_four_digits = None`
- [ ] `test_parse_invoice_at_sight_purchase_normalizes_to_1_of_1` — LLM devolve `installment_current=1`, `installments_total=1`, `last_installment_month=reference_month`; passa validação
- [ ] `test_parse_invoice_invalid_installment_current_flags_line` — LLM devolve `3/2` → flagged `invalid_installment`
- [ ] `test_parse_invoice_invalid_installments_total_flags_line` — `installments_total=0` → flagged
- [ ] `test_parse_invoice_inconsistent_last_installment_flags_line` — `reference_month=2026-05`, `installment_current=3`, `installments_total=12`, `last_installment_month=2030-01` → flagged `inconsistent_last_installment`
- [ ] `test_parse_invoice_value_with_currency_prefix_coerced` — `value="R$ 250,00"` → `Decimal("250.00")`
- [ ] `test_parse_invoice_negative_value_flags_line`
- [ ] `test_parse_invoice_empty_description_flags_line`
- [ ] `test_parse_invoice_empty_lines_returns_zero_lines` — LLM mock devolve `lines=[]`; resultado válido com `lines=[]`, `header` populado se possível
- [ ] `test_parse_invoice_pdftotext_failure_raises` — `extract_pdf_text` levanta `RuntimeError` → `InvoiceParseError("pdftotext failed: ...")`
- [ ] `test_parse_invoice_llm_propagates_structured_output_error`
- [ ] `test_parse_invoice_llm_propagates_budget_exceeded`
- [ ] `test_parse_invoice_truncates_long_pdf_text` — gerar texto com 50000 chars; verificar que human prompt enviado ao LLM tem ≤ 30000 chars + `[truncated]`
- [ ] `test_parse_invoice_session_owned_locally_when_not_passed`
- [ ] `test_detect_last_four_digits_multiple_candidates_logs_warning` — texto com `final 1234` E `**** 5678` → retorna `1234`, sink loguru captura `warning`
- [ ] `test_detect_last_four_digits_no_match_returns_none`
- [ ] `test_coerce_decimal_handles_pt_br_format` — `2.500,00` → `Decimal("2500.00")`
- [ ] `test_coerce_decimal_handles_en_us_format` — `2,500.00` → `Decimal("2500.00")`
- [ ] `test_coerce_date_handles_dd_mm_yyyy` — `15/05/2026` → `date(2026,5,15)`
- [ ] `test_coerce_year_month_handles_multiple_formats` — `05/2026`, `2026-05`, `2026/05` → `"2026-05"`
- [ ] `pytest tests/integration/ingestion/test_parser_invoice.py` passa
- [ ] `ruff check polaris tests` passa

**Convenções**

- [ ] Pydantic v2; `Decimal` em valores; `date` em datas; `str` em `YYYY-MM` (decisão: schema do banco é `char(7)`; manter como string para serialização limpa)
- [ ] **Heurística tem precedência sobre LLM em `last_four_digits`** — número é determinístico e PDFs costumam tê-lo num padrão específico; LLM tende a alucinar dígitos
- [ ] LLM mockado em testes
- [ ] Code em inglês; system prompt em inglês

---

## Fora do Escopo

- **Persistência em DB** — feature [`23_invoice_purchase_matching`](../23_invoice_purchase_matching/spec.md). Aqui só extraímos.
- **Matching contra `credit_card_purchase`** — feature 23. O parser entrega tudo o que viu; quem decide se é nova compra ou parcela existente é o matcher.
- **Detecção do `card_id`** (resolução de `last_four_digits` → `credit_card.id`) — feature 23. Aqui reportamos só os 4 dígitos.
- **Pergunta no chat por cartão não detectado** — feature [`25_ingestion_inline_confirmation`](../25_ingestion_inline_confirmation/spec.md).
- **Populamento de `credit_card.closing_day`** — feature 23 (1ª ingestão).
- **Job diário de fechamento de fatura** — feature [`50_invoice_closing_job`](../../state.md). Não tem nada a ver com parser.
- **Classificação de categoria de cada linha** — feature 29.
- **OCR de PDF imagem** — o classifier rejeita no fluxo completo. Fora do MVP.
- **Suporte a OFX/QFX de cartão** — fora; PRD especifica PDF.
