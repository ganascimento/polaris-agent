# Feature 18 — file_classifier

## Objetivo

Entregar o classificador de arquivos recebidos via Telegram que decide entre `fixed_expenses_spreadsheet | bank_statement | credit_card_invoice | unknown` e rejeita PDFs-imagem antes de qualquer chamada LLM. É o **roteador de entrada da ingestão** — sem ele, os parsers (`19`, `20`, `21`) não sabem qual rota seguir e o sistema gasta token tentando classificar conteúdo que sequer tem texto extraível.

Pipeline em três etapas, conforme [PRD §5.1.6](../../prd.md#516-classificação-e-roteamento-do-arquivo-recebido):

1. **Verificação prévia para PDF** via `pdftotext` (Poppler): se média de chars/página < 20, rejeita amigavelmente como imagem/scan. Sem chamada LLM, sem custo.
2. **Heurística rápida** (sem LLM): cabeçalhos óbvios de CSV/XLSX (`descricao;valor;vencimento` → planilha; `data;histórico;valor;saldo` → extrato) decidem direto.
3. **Fallback LLM** com structured output: amostra do conteúdo (cabeçalho + 1ª página) → LLM devolve uma das 4 categorias.

Esta feature **não** persiste no DB, **não** consome o conteúdo (parsing é responsabilidade das features `19/20/21`), e **não** dispara confirmação inline no chat (responsabilidade da feature `25`). Entrega apenas: dado um arquivo + bytes/path, devolva a categoria + razão da decisão para o orquestrador rotear.

Destrava: features 19, 20, 21 (consomem o roteamento) e 25 (confirmação inline usa a categoria + razão).

---

## Referência nos Specs

- CLAUDE.md: "Estrutura de pastas / `ingestion/`", "Convenções de código / LLM" (wrapper canônico via `structured_output`), "DDD incremental — orchestration/adapter slice (`ingestion/`) só ganha service.py + entidade mínima"
- prd.md: [§5.1.6 Classificação e roteamento do arquivo recebido](../../prd.md#516-classificação-e-roteamento-do-arquivo-recebido) — fonte primária; [§5.1.1](../../prd.md#511-entrada-de-gastos-fixos--lista-mestra), [§5.1.4](../../prd.md#514-extrato-bancário), [§5.1.5](../../prd.md#515-fatura-do-cartão-de-crédito) — categorias de destino; [§9.1](../../prd.md#91-onboarding-inicial--primeiro-upload-da-planilha) e [§9.2](../../prd.md#92-ingestão-recorrente--fatura-ou-extrato-mensal) — fluxos que invocam o classifier
- schema.md: [`llm_usage`](../../schema.md#llm_usage) — `function_role = "file_classifier"` é o role canônico usado pelos callbacks
- tools.md: — (esta feature não expõe tool; consumidor é o handler do bot, feature 25 + bloco 1.4)
- use_cases.md: §3 ("Rejeição amigável de PDF-imagem", "Auto-identificação do banco no extrato", "Classifica planilha vs. fatura vs. extrato")

---

## Arquivos Envolvidos

**Criar:**

- `polaris/ingestion/__init__.py` — re-exporta `classify_file`, `FileCategory`, `FileClassificationResult`, `PdfImageError`, `UnknownFileError`
- `polaris/ingestion/file_classifier.py`:
  - `class FileCategory(str, Enum)` com valores `fixed_expenses_spreadsheet | bank_statement | credit_card_invoice | unknown`
  - `class FileClassificationResult(BaseModel)` Pydantic v2 com `category: FileCategory`, `reason: Literal["pdf_image_rejected" | "heuristic_match" | "llm_decision"]`, `confidence: Literal["low" | "medium" | "high"]` (`high` para heurística e PDF imagem; LLM define o seu)
  - `class PdfImageError(Exception)` — mensagem amigável pt-BR/en-US delegada ao i18n na fronteira (caller, feature 25); aqui a exceção carrega `chars_per_page: float`, `pages: int`
  - `class UnknownFileError(Exception)` — sem categoria detectada
  - `def classify_file(*, path: Path, mime_type: str | None, original_name: str | None, session: Session | None = None) -> FileClassificationResult`
- `polaris/ingestion/_pdf.py`:
  - `def extract_pdf_text(path: Path) -> tuple[str, int]` — retorna `(texto, num_páginas)`. Wrapper `pdftotext` via `subprocess.run(["pdftotext", "-layout", path, "-"], capture_output=True, check=True, timeout=15)`. Caches são responsabilidade do caller.
  - `def is_pdf_image(path: Path, *, threshold_chars_per_page: int = 20) -> tuple[bool, float, int]` — retorna `(is_image, chars_per_page, pages)`
- `polaris/ingestion/_heuristics.py`:
  - `def heuristic_classify(*, path: Path, mime_type: str | None, original_name: str | None) -> FileCategory | None` — match por extensão + cabeçalho (CSV via `csv.Sniffer` + 1ª linha; XLSX/ODS via `openpyxl`/`odf` ler 1ª planilha). Retorna `None` quando heurística não decide
- `polaris/ingestion/_llm_classifier.py`:
  - `class _LLMClassifierOutput(BaseModel)` — `category`, `confidence`
  - `def llm_classify(*, sample_text: str, original_name: str | None, session: Session) -> _LLMClassifierOutput` — usa `structured_output` (feature 14) com `chat = get_llm("file_classifier", session=session)`
- `tests/integration/ingestion/test_file_classifier.py` — cobertura completa
- `tests/integration/ingestion/fixtures/` — arquivos sintéticos (CSV de gastos, CSV de extrato, PDF de texto fake, PDF imagem fake, XLSX dummy)

**Modificar:**

- `polaris/db/enums.py` — não há alteração; `FileCategory` mora local em `ingestion/` (escopo único)

---

## Critérios de Aceitação

**Verificação de PDF**

- [ ] `is_pdf_image(path)` chama `pdftotext` via `subprocess.run`; **timeout 15s**; falha de subprocess (`CalledProcessError`, `FileNotFoundError`) propaga como `RuntimeError("pdftotext not available or failed: ...")`
- [ ] PDF com **0 páginas** retornadas pelo `pdftotext` → `is_pdf_image = True` (defensivo: trata como imagem)
- [ ] `chars_per_page = len(text.strip()) / max(1, pages)`; threshold default `20`; `< threshold` → `is_pdf_image = True`
- [ ] PDF com `chars_per_page >= 20` segue para heurística/LLM
- [ ] `classify_file` levanta `PdfImageError(chars_per_page=X, pages=N)` quando `is_pdf_image = True` — **antes** de qualquer chamada LLM (token economy)

**Heurística rápida (sem LLM)**

- [ ] CSV com cabeçalho contendo (case-insensitive, qualquer ordem) **2+ de** `{descrição, descricao, description, gasto, valor, value, vencimento, due, dia}` e **0** dos termos bancários → `fixed_expenses_spreadsheet`
- [ ] CSV com cabeçalho contendo (case-insensitive) **2+ de** `{data, date, histórico, historico, history, descrição, valor, saldo, balance, débito, debito, crédito, credito}` → `bank_statement`
- [ ] XLSX/ODS: lê **1ª linha não-vazia da 1ª planilha** via `openpyxl`/`odfpy` e aplica os mesmos critérios acima
- [ ] PDF com texto extraído contendo regex `r"\b(fatura|invoice|cartão|cartao|credit card)\b"` E `r"\d+/\d+"` (marcador de parcela) **simultaneamente** → `credit_card_invoice`
- [ ] PDF com texto contendo `r"\b(extrato|statement|saldo|balance)\b"` E sem matches do anterior → `bank_statement`
- [ ] Nenhuma das condições casa → heurística devolve `None` e cai no LLM
- [ ] Resultado da heurística carrega `confidence = "high"`, `reason = "heuristic_match"`

**LLM fallback**

- [ ] `llm_classify` invoca `structured_output(chat, _LLMClassifierOutput, messages, max_retries=2)` — chat de `get_llm("file_classifier", session=session)`
- [ ] System prompt em inglês (hardcoded). Conteúdo deve instruir explicitamente as 4 categorias canônicas e dar 1 exemplo de cada
- [ ] Human prompt inclui: `original_name` (quando disponível), **primeiros 2000 chars** do `sample_text` (truncado com `"... [truncated]"` no fim)
- [ ] LLM resposta com `category = unknown` → `classify_file` levanta `UnknownFileError`
- [ ] `StructuredOutputError` (após 2 retries do helper) → `UnknownFileError` com `last_error` em `__cause__`. Custo dos 3 attempts já foi gravado em `llm_usage` pelo callback de feature 12; esta feature **não** duplica registro
- [ ] `BudgetExceededError` propaga sem captura — caller decide UX (mensagem amigável de orçamento)

**Contrato `classify_file`**

- [ ] Assinatura: `classify_file(*, path: Path, mime_type: str | None, original_name: str | None, session: Session | None = None) -> FileClassificationResult`
- [ ] `path`: deve apontar para arquivo existente; `FileNotFoundError` propaga
- [ ] Ordem do pipeline:
  1. Se `path.suffix.lower() == ".pdf"` ou `mime_type == "application/pdf"` → `is_pdf_image` → se True, `PdfImageError`
  2. `heuristic_classify(...)` — se devolve categoria, retorna `FileClassificationResult(category=..., reason="heuristic_match", confidence="high")` sem tocar LLM
  3. Caso contrário, monta `sample_text` (lê primeiros 2000 chars de PDF/CSV/XLSX/ODS) e chama `llm_classify`
- [ ] Quando `session=None` e LLM precisa ser chamado, abre `get_session()` localmente e commita ao final do block (mesmo padrão de feature 10 — `owns_session = session is None`)
- [ ] Logs em inglês via `loguru`:
  - `info("file classifier: heuristic decided {} for {}", category, original_name)` em hit heurístico
  - `info("file classifier: LLM decided {} (confidence={}) for {}", category, conf, original_name)` em hit LLM
  - `warning("file classifier: PDF image rejected ({} chars/page across {} pages) for {}", cpp, pages, original_name)`
- [ ] Retorno carrega exatamente um `reason` dentre `pdf_image_rejected | heuristic_match | llm_decision` — `pdf_image_rejected` nunca chega a virar `FileClassificationResult` porque `PdfImageError` é levantada; o valor existe no enum apenas para simetria com testes de exceção

**Tests (integration)**

- [ ] `test_classify_csv_fixed_expenses_via_heuristic` — CSV `descricao;valor;vencimento\naluguel;2500;10` → `category=fixed_expenses_spreadsheet`, `reason=heuristic_match`, `runnable.invoke` **nunca** chamado (assert via mock spy de `get_llm`)
- [ ] `test_classify_csv_bank_statement_via_heuristic` — `data;histórico;valor;saldo\n2026-04-15;PIX;-50;1000`
- [ ] `test_classify_xlsx_fixed_expenses_via_heuristic` — gera XLSX em memória com `openpyxl`; cabeçalho `description, value, due_day`; categoria correta sem LLM
- [ ] `test_classify_pdf_text_invoice_via_heuristic` — PDF fake (mockar `extract_pdf_text` retornando texto com "fatura" e "3/12") → `credit_card_invoice`, sem LLM
- [ ] `test_classify_pdf_text_bank_statement_via_heuristic` — texto com "extrato" e "saldo"
- [ ] `test_classify_pdf_image_raises_pdf_image_error` — `extract_pdf_text` mockado retornando `("", 1)` → `with pytest.raises(PdfImageError) as exc:`; `exc.value.chars_per_page == 0.0`; **LLM não chamado**
- [ ] `test_classify_pdf_image_under_threshold_raises` — texto com 50 chars em 5 páginas (= 10/pg) → `PdfImageError`
- [ ] `test_classify_pdf_image_at_threshold_passes` — 100 chars em 5 páginas (= 20/pg) → segue para heurística
- [ ] `test_classify_unknown_csv_falls_back_to_llm` — CSV com cabeçalho `foo;bar;baz` → heurística devolve `None` → LLM mock retorna `unknown` → `with pytest.raises(UnknownFileError):`
- [ ] `test_classify_ambiguous_csv_falls_back_to_llm` — cabeçalho que casa parcial mas não decide → LLM mock retorna `bank_statement` com `confidence=medium` → `result.category == bank_statement`, `reason == llm_decision`
- [ ] `test_classify_llm_failure_after_retries_raises_unknown` — `structured_output` mockado para levantar `StructuredOutputError` → `with pytest.raises(UnknownFileError) as exc: ...`; `exc.value.__cause__ is StructuredOutputError`
- [ ] `test_classify_llm_propagates_budget_exceeded` — `structured_output` levanta `BudgetExceededError` → propaga sem virar `UnknownFileError`; `runnable.invoke` chamado 1× (não retenta)
- [ ] `test_classify_pdftotext_unavailable` — patch `subprocess.run` para levantar `FileNotFoundError("pdftotext")` → `RuntimeError("pdftotext not available or failed")` ao chamar `classify_file` em PDF
- [ ] `test_classify_pdftotext_timeout` — patch para levantar `subprocess.TimeoutExpired("pdftotext", 15)` → `RuntimeError`
- [ ] `test_classify_session_owned_locally_when_not_passed` — fixture `integration_db_engine`; chamar `classify_file(... session=None)` em arquivo que dispare LLM; checar que linha em `llm_usage` foi commitada (count >= 1) — espelha padrão de feature 10
- [ ] `pytest tests/integration/ingestion/test_file_classifier.py` passa
- [ ] `ruff check polaris tests` passa

**Convenções**

- [ ] `_LLMClassifierOutput` é Pydantic v2 (`BaseModel`, `Field` quando precisar de regex/enum)
- [ ] `FileCategory` é `str, Enum` (string-comparable em logs e structured output)
- [ ] **Sem catch genérico `Exception`** — `pdftotext` falha com tipos específicos; LLM falha já é tratada pelo helper de feature 14
- [ ] Sem `print`; só `loguru`
- [ ] PII: `original_name` pode logar; **não logar** `sample_text` integral (apenas length)

---

## Fora do Escopo

- **Parsing real do conteúdo** — features 19, 20, 21. Aqui é só roteamento.
- **Confirmação no chat** ("identifiquei isso como uma fatura. confirma?") — feature [`25_ingestion_inline_confirmation`](../25_ingestion_inline_confirmation/spec.md). Esta feature 18 retorna a categoria; o orquestrador formata a confirmação.
- **Persistência em `ingestion_log`** — feature [`26_ingestion_log`](../26_ingestion_log/spec.md). O classifier reporta a categoria; quem persiste o log é a etapa que executa o parser.
- **OCR de PDF imagem** — `PdfImageError` é a UX final do MVP. PRD §5.1.6 explicita "OCR fora do MVP".
- **Cache de classificação por arquivo** — não há valor: cada arquivo é único; o cache valioso é de classificação **de transação**, feature 30.
- **Tradução da mensagem de rejeição** (pt-BR/en-US) — feature 42 (`i18n_locale`); aqui só levantamos a exceção, caller traduz na fronteira.
- **Suporte a OFX/OFC** — fora; PRD lista CSV/XLSX/ODS/PDF apenas.
- **Validação de tamanho/limite do arquivo** — Telegram já impõe limite de 50 MB; sanitização adicional no handler do bot, não aqui.
