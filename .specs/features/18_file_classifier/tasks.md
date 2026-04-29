# Tasks — Feature 18: file_classifier

## Antes de Começar

Leia antes de escrever qualquer linha:

- `.specs/features/18_file_classifier/spec.md`
- `CLAUDE.md`:
  - "Estrutura de pastas / `ingestion/`"
  - "DDD incremental — orchestration/adapter slice tem só `service.py` (+ entidade mínima se persistir)" — esta feature **não persiste**, só serviço puro
  - "Convenções de código / LLM" (wrapper canônico)
- `.specs/prd.md` [§5.1.6 Classificação e roteamento](../../prd.md#516-classificação-e-roteamento-do-arquivo-recebido) — fonte primária
- `.specs/prd.md` [§9.1](../../prd.md#91-onboarding-inicial--primeiro-upload-da-planilha) e [§9.2](../../prd.md#92-ingestão-recorrente--fatura-ou-extrato-mensal) — fluxos do consumidor
- `.specs/notes.md` — entrada **Dívida Técnica → "Heavy deps no dev local"** (precisa `apt install libpoppler-cpp-dev` no host antes de rodar tests)
- `polaris/llm/structured.py` (feature 14) — `structured_output`, `StructuredOutputError`
- `polaris/llm/factory.py` (feature 10) — `get_llm("role", session=...)`
- `polaris/llm/budget.py` (feature 13) — `BudgetExceededError`
- `polaris/db/engine.py` (feature 03) — `get_session()` para o caso `session=None`

Não ler:

- Specs 19/20/21 (parsers consomem o roteamento; trabalho deles)
- Specs 22/23/24 (matching; vem depois do parsing)
- Specs do bloco 1.4 (orquestrador; cabeará a feature 25 que chama esta feature 18)

---

## Plano de Execução

TDD aplica. Lógica determinística (heurística + extração de texto) e LLM mockado. Três grupos:

- **Grupo 1 — testes** (sequencial, **pausa para aprovação**): integration tests cobrindo PDF imagem, heurísticas CSV/XLSX/PDF, fallback LLM com mocks, propagação de erro.
- **Grupo 2 — implementação heurística + PDF** (paralelo com Grupo 3): `_pdf.py` + `_heuristics.py` + esqueleto de `file_classifier.py` sem branch LLM.
- **Grupo 3 — implementação LLM** (paralelo com Grupo 2): `_llm_classifier.py` + branch LLM em `file_classifier.py`.

Grupos 2 e 3 podem ser paralelos porque tocam arquivos diferentes; o módulo final integra os dois.

---

### Grupo 1 — Testes (um agente)

**Tarefa:** escrever `tests/integration/ingestion/test_file_classifier.py` cobrindo todos os critérios — sem implementar.

1. Estrutura de fixtures:
   - Criar `tests/integration/ingestion/__init__.py` vazio
   - Criar `tests/integration/ingestion/fixtures/` com:
     - `fixed_expenses.csv` — `descricao;valor;vencimento\naluguel;2500;10\nacademia;120;5`
     - `fixed_expenses.xlsx` — gerar via `openpyxl` em fixture `tmp_path` (não comitar binário; gera em conftest)
     - `bank_statement.csv` — `data;histórico;valor;saldo\n2026-04-15;PIX recebido;100;1000\n2026-04-16;Boleto;-50;950`
     - `unknown.csv` — cabeçalho `foo;bar;baz`
     - Não commitar PDFs reais; PDFs são **sempre mockados** via `patch("polaris.ingestion._pdf.extract_pdf_text", ...)`

2. Imports e helpers:
   ```python
   from pathlib import Path
   from unittest.mock import MagicMock, patch
   from decimal import Decimal
   from datetime import date

   import pytest
   from openpyxl import Workbook

   from polaris.ingestion import (
       FileCategory,
       FileClassificationResult,
       PdfImageError,
       UnknownFileError,
       classify_file,
   )
   from polaris.llm import BudgetExceededError, StructuredOutputError


   @pytest.fixture
   def fixtures_dir() -> Path:
       return Path(__file__).parent / "fixtures"


   @pytest.fixture
   def make_xlsx(tmp_path):
       def _factory(headers: list[str], rows: list[list]) -> Path:
           wb = Workbook()
           ws = wb.active
           ws.append(headers)
           for r in rows:
               ws.append(r)
           p = tmp_path / "test.xlsx"
           wb.save(p)
           return p
       return _factory
   ```

3. Casos a cobrir (cada um vira um `def test_...`):

   - `test_classify_csv_fixed_expenses_via_heuristic`:
     ```python
     with patch("polaris.ingestion._llm_classifier.llm_classify") as llm_mock:
         result = classify_file(path=fixtures_dir / "fixed_expenses.csv", mime_type="text/csv", original_name="gastos.csv")
     assert result.category == FileCategory.fixed_expenses_spreadsheet
     assert result.reason == "heuristic_match"
     assert result.confidence == "high"
     llm_mock.assert_not_called()
     ```

   - `test_classify_csv_bank_statement_via_heuristic` — análogo com `bank_statement.csv`

   - `test_classify_xlsx_fixed_expenses_via_heuristic`:
     ```python
     path = make_xlsx(["description", "value", "due_day"], [["aluguel", 2500, 10]])
     result = classify_file(path=path, mime_type=None, original_name="x.xlsx")
     assert result.category == FileCategory.fixed_expenses_spreadsheet
     ```

   - `test_classify_pdf_text_invoice_via_heuristic`:
     ```python
     with patch("polaris.ingestion._pdf.extract_pdf_text", return_value=("FATURA Nubank... 3/12 R$ 250", 5)):
         result = classify_file(path=Path("/fake.pdf"), mime_type="application/pdf", original_name="fatura.pdf")
     assert result.category == FileCategory.credit_card_invoice
     assert result.reason == "heuristic_match"
     ```

   - `test_classify_pdf_text_bank_statement_via_heuristic` — texto "extrato" + "saldo"

   - `test_classify_pdf_image_raises_pdf_image_error`:
     ```python
     with patch("polaris.ingestion._pdf.extract_pdf_text", return_value=("", 1)):
         with pytest.raises(PdfImageError) as exc:
             classify_file(path=Path("/fake.pdf"), mime_type="application/pdf", original_name="x.pdf")
     assert exc.value.chars_per_page == 0.0
     assert exc.value.pages == 1
     ```
     Verificar com `patch("polaris.ingestion._llm_classifier.llm_classify")` que LLM **não** foi chamada.

   - `test_classify_pdf_image_under_threshold_raises` — `("a" * 50, 5)` → 10 chars/pg → PdfImageError

   - `test_classify_pdf_image_at_threshold_passes` — `("a" * 100, 5)` → 20/pg → não levanta; segue heurística → não casa nada → cai no LLM (mock retorna `unknown` → `UnknownFileError`)

   - `test_classify_unknown_csv_falls_back_to_llm`:
     ```python
     mock_output = MagicMock(category=FileCategory.unknown, confidence="low")
     with patch("polaris.ingestion._llm_classifier.llm_classify", return_value=mock_output):
         with pytest.raises(UnknownFileError):
             classify_file(path=fixtures_dir / "unknown.csv", mime_type="text/csv", original_name="x.csv")
     ```

   - `test_classify_ambiguous_csv_falls_back_to_llm`:
     ```python
     mock_output = MagicMock(category=FileCategory.bank_statement, confidence="medium")
     with patch("polaris.ingestion._llm_classifier.llm_classify", return_value=mock_output):
         result = classify_file(path=fixtures_dir / "unknown.csv", mime_type="text/csv", original_name="x.csv")
     assert result.category == FileCategory.bank_statement
     assert result.reason == "llm_decision"
     assert result.confidence == "medium"
     ```

   - `test_classify_llm_failure_raises_unknown`:
     ```python
     err = StructuredOutputError("x", attempts=3, last_error=None, schema=object)
     with patch("polaris.ingestion._llm_classifier.llm_classify", side_effect=err):
         with pytest.raises(UnknownFileError) as exc:
             classify_file(path=fixtures_dir / "unknown.csv", mime_type="text/csv", original_name="x.csv")
     assert exc.value.__cause__ is err
     ```

   - `test_classify_llm_propagates_budget_exceeded`:
     ```python
     err = BudgetExceededError(current_spend=Decimal("6"), budget=Decimal("5"), month=date(2026,4,1), reset_date=date(2026,5,1))
     with patch("polaris.ingestion._llm_classifier.llm_classify", side_effect=err):
         with pytest.raises(BudgetExceededError):
             classify_file(path=fixtures_dir / "unknown.csv", mime_type="text/csv", original_name="x.csv")
     ```

   - `test_classify_pdftotext_unavailable`:
     ```python
     with patch("polaris.ingestion._pdf.subprocess.run", side_effect=FileNotFoundError("pdftotext")):
         with pytest.raises(RuntimeError, match="pdftotext"):
             classify_file(path=Path("/fake.pdf"), mime_type="application/pdf", original_name="x.pdf")
     ```

   - `test_classify_pdftotext_timeout`:
     ```python
     import subprocess
     with patch("polaris.ingestion._pdf.subprocess.run", side_effect=subprocess.TimeoutExpired("pdftotext", 15)):
         with pytest.raises(RuntimeError, match="pdftotext"):
             classify_file(...)
     ```

   - `test_classify_session_owned_locally_when_not_passed` — usar `integration_db_session` fixture; mockar LLM para forçar branch LLM; após `classify_file(... session=None)` retornar, abrir nova session e checar `select(LLMUsageModel)` — count >= 1 (callback de feature 12 escreveu)

4. Convenções dos testes:
   - Sem hits reais em `pdftotext`: sempre patchar `polaris.ingestion._pdf.extract_pdf_text` ou `subprocess.run`
   - Sem hits reais em LLM: sempre patchar `polaris.ingestion._llm_classifier.llm_classify`
   - Sink loguru autouse para verificar warnings de `pdf image rejected`

5. **Parar após criar testes.** Aguardar aprovação.

---

### Grupo 2 — PDF + Heurística (um agente, paralelo com Grupo 3, após aprovação)

**Tarefa:** implementar `polaris/ingestion/_pdf.py`, `polaris/ingestion/_heuristics.py` e o esqueleto sequencial de `polaris/ingestion/file_classifier.py` (sem branch LLM ainda — placeholder `raise NotImplementedError` para o caso heurística devolver `None`; Grupo 3 substitui).

1. `polaris/ingestion/_pdf.py`:
   ```python
   import subprocess
   from pathlib import Path

   from loguru import logger


   _PDFTOTEXT_TIMEOUT_SEC = 15


   def extract_pdf_text(path: Path) -> tuple[str, int]:
       try:
           result = subprocess.run(
               ["pdftotext", "-layout", str(path), "-"],
               capture_output=True,
               check=True,
               timeout=_PDFTOTEXT_TIMEOUT_SEC,
           )
       except FileNotFoundError as exc:
           raise RuntimeError(f"pdftotext not available or failed: {exc}") from exc
       except subprocess.TimeoutExpired as exc:
           raise RuntimeError(f"pdftotext not available or failed: timeout after {_PDFTOTEXT_TIMEOUT_SEC}s") from exc
       except subprocess.CalledProcessError as exc:
           raise RuntimeError(f"pdftotext not available or failed: {exc.stderr.decode(errors='replace')}") from exc
       text = result.stdout.decode(errors="replace")
       pages = text.count("\f") + 1 if text else 1
       return text, pages


   def is_pdf_image(path: Path, *, threshold_chars_per_page: int = 20) -> tuple[bool, float, int]:
       text, pages = extract_pdf_text(path)
       chars = len(text.strip())
       cpp = chars / max(1, pages)
       return cpp < threshold_chars_per_page, cpp, pages
   ```

2. `polaris/ingestion/_heuristics.py`:
   - Definir 2 sets de termos: `_FIXED_EXPENSE_TERMS = {"descrição", "descricao", "description", "gasto", "valor", "value", "vencimento", "due", "dia"}` e `_BANK_TERMS = {"data", "date", "histórico", "historico", "history", "valor", "saldo", "balance", "débito", "debito", "crédito", "credito"}`
   - `_extract_csv_header(path) -> list[str]`: usa `csv.Sniffer().sniff` + `csv.reader`; pega 1ª linha não-vazia
   - `_extract_xlsx_header(path) -> list[str]`: `openpyxl.load_workbook(path, read_only=True, data_only=True)`; 1ª planilha; 1ª linha não-vazia
   - `_extract_ods_header(path) -> list[str]`: via `odfpy` (`opendocument`) — fallback simples; ou OK degradar para `None` se odfpy não instalado
   - `_classify_by_terms(headers: list[str]) -> FileCategory | None`: lowercased; conta matches em cada set; vence o que tiver mais matches **e** ≥ 2; empate → `None`
   - PDF: `_classify_pdf_text(text: str) -> FileCategory | None` — regex como spec
   - `heuristic_classify(*, path, mime_type, original_name) -> FileCategory | None`: dispatch por extensão (`.csv`, `.xlsx`, `.ods`, `.pdf`); para PDF, chama `extract_pdf_text` (compartilha com is_pdf_image — caller passa o texto já extraído via parameter para evitar dupla extração; ver passo 3)

3. `polaris/ingestion/file_classifier.py` (versão Grupo 2; Grupo 3 estende):
   ```python
   from enum import Enum
   from pathlib import Path
   from typing import Literal

   from loguru import logger
   from pydantic import BaseModel
   from sqlalchemy.orm import Session

   from polaris.db.engine import get_session
   from polaris.ingestion._heuristics import heuristic_classify
   from polaris.ingestion._pdf import extract_pdf_text, is_pdf_image


   class FileCategory(str, Enum):
       fixed_expenses_spreadsheet = "fixed_expenses_spreadsheet"
       bank_statement = "bank_statement"
       credit_card_invoice = "credit_card_invoice"
       unknown = "unknown"


   class FileClassificationResult(BaseModel):
       category: FileCategory
       reason: Literal["pdf_image_rejected", "heuristic_match", "llm_decision"]
       confidence: Literal["low", "medium", "high"]


   class PdfImageError(Exception):
       def __init__(self, *, chars_per_page: float, pages: int) -> None:
           super().__init__(f"PDF appears to be image/scan: {chars_per_page:.1f} chars/page across {pages} pages")
           self.chars_per_page = chars_per_page
           self.pages = pages


   class UnknownFileError(Exception):
       pass


   def classify_file(
       *,
       path: Path,
       mime_type: str | None,
       original_name: str | None,
       session: Session | None = None,
   ) -> FileClassificationResult:
       is_pdf = path.suffix.lower() == ".pdf" or mime_type == "application/pdf"
       pdf_text: str | None = None
       if is_pdf:
           is_img, cpp, pages = is_pdf_image(path)
           if is_img:
               logger.warning(
                   "file classifier: PDF image rejected ({:.1f} chars/page across {} pages) for {}",
                   cpp, pages, original_name,
               )
               raise PdfImageError(chars_per_page=cpp, pages=pages)
           pdf_text, _ = extract_pdf_text(path)

       category = heuristic_classify(
           path=path, mime_type=mime_type, original_name=original_name, pdf_text=pdf_text,
       )
       if category is not None:
           logger.info("file classifier: heuristic decided {} for {}", category.value, original_name)
           return FileClassificationResult(category=category, reason="heuristic_match", confidence="high")

       # Grupo 3 implementa o branch LLM
       raise NotImplementedError("LLM fallback pending — see Group 3")
   ```

4. `polaris/ingestion/__init__.py`:
   ```python
   from polaris.ingestion.file_classifier import (
       FileCategory,
       FileClassificationResult,
       PdfImageError,
       UnknownFileError,
       classify_file,
   )

   __all__ = [
       "FileCategory",
       "FileClassificationResult",
       "PdfImageError",
       "UnknownFileError",
       "classify_file",
   ]
   ```

5. Validação parcial: rodar `pytest -k "heuristic or pdf_image"` — todos os testes que não dependem do LLM passam.

**Convenções:**

- Sem `print`; só `loguru`
- Code em inglês
- `subprocess.run(... timeout=15)` e `check=True` no `pdftotext`

---

### Grupo 3 — LLM Classifier (um agente, paralelo com Grupo 2, após aprovação)

**Tarefa:** implementar `polaris/ingestion/_llm_classifier.py` e o branch LLM em `polaris/ingestion/file_classifier.py`.

1. `polaris/ingestion/_llm_classifier.py`:
   ```python
   from typing import Literal

   from langchain_core.messages import HumanMessage, SystemMessage
   from loguru import logger
   from pydantic import BaseModel
   from sqlalchemy.orm import Session

   from polaris.ingestion.file_classifier import FileCategory  # importação tardia
   from polaris.llm import structured_output
   from polaris.llm.factory import get_llm


   _SYSTEM_PROMPT = """You are a file type classifier for a personal finance assistant.
   Categorize the uploaded file into exactly one of:
   - fixed_expenses_spreadsheet — a spreadsheet listing recurring monthly bills with description, value, due day
   - bank_statement — a checking-account statement with date, description, value, balance
   - credit_card_invoice — a credit-card invoice with installments (e.g., 3/12 markers)
   - unknown — none of the above

   Examples:
   1. "descricao;valor;vencimento\\naluguel;2500;10" → fixed_expenses_spreadsheet
   2. "data;histórico;valor;saldo\\n01/04;PIX;100;1000" → bank_statement
   3. "FATURA NUBANK ... NOTEBOOK 3/12 R$ 250" → credit_card_invoice
   4. random text → unknown
   """

   _SAMPLE_LIMIT = 2000


   class _LLMClassifierOutput(BaseModel):
       category: FileCategory
       confidence: Literal["low", "medium", "high"]


   def _truncate_sample(text: str) -> str:
       if len(text) <= _SAMPLE_LIMIT:
           return text
       return text[:_SAMPLE_LIMIT] + "... [truncated]"


   def llm_classify(
       *, sample_text: str, original_name: str | None, session: Session,
   ) -> _LLMClassifierOutput:
       chat = get_llm("file_classifier", session=session)
       human = (
           f"Original filename: {original_name or '<unknown>'}\n\n"
           f"File sample:\n{_truncate_sample(sample_text)}"
       )
       messages = [SystemMessage(content=_SYSTEM_PROMPT), HumanMessage(content=human)]
       result = structured_output(chat, _LLMClassifierOutput, messages, max_retries=2)
       logger.info(
           "file classifier: LLM decided {} (confidence={}) for {}",
           result.category.value, result.confidence, original_name,
       )
       return result
   ```

2. Helper para obter o `sample_text`:
   - Em `polaris/ingestion/_heuristics.py` ou `_sample.py` (decidir; preferir `_sample.py` para isolar):
     ```python
     def read_sample(path: Path, *, mime_type: str | None, pdf_text: str | None, limit: int = 2000) -> str:
         if pdf_text is not None:
             return pdf_text[:limit]
         suffix = path.suffix.lower()
         if suffix == ".csv":
             return path.read_text(encoding="utf-8", errors="replace")[:limit]
         if suffix in {".xlsx", ".ods"}:
             # Para LLM, preferimos uma visão de cabeçalho + 5 linhas em formato textual
             ...
         return path.read_bytes()[:limit].decode(errors="replace")
     ```

3. Atualizar `polaris/ingestion/file_classifier.py` para usar o branch LLM:
   ```python
   from polaris.ingestion._llm_classifier import llm_classify
   from polaris.ingestion._sample import read_sample
   from polaris.llm import StructuredOutputError


   def classify_file(...) -> FileClassificationResult:
       # ... (Grupo 2 código)

       sample = read_sample(path, mime_type=mime_type, pdf_text=pdf_text)
       owns_session = session is None
       effective_session = session if session is not None else get_session().__enter__()
       try:
           try:
               output = llm_classify(sample_text=sample, original_name=original_name, session=effective_session)
           except StructuredOutputError as exc:
               raise UnknownFileError("LLM exhausted retries") from exc
           if owns_session:
               effective_session.commit()
       except Exception:
           if owns_session:
               effective_session.rollback()
           raise
       finally:
           if owns_session:
               effective_session.close()

       if output.category is FileCategory.unknown:
           raise UnknownFileError(f"LLM categorized as unknown (confidence={output.confidence})")
       return FileClassificationResult(category=output.category, reason="llm_decision", confidence=output.confidence)
   ```
   - Padrão de `owns_session` espelha feature 10. **Não** usar `with get_session() as effective_session:` aqui porque precisamos controlar o commit antes de `raise`. Forma correta: usar contextlib.

4. Validar:
   - `pytest tests/integration/ingestion/test_file_classifier.py -v` — todos os testes passam
   - `pytest` (suíte completa) passa
   - `ruff check polaris tests` passa
   - Smoke manual:
     ```bash
     python -c "from polaris.ingestion import classify_file, FileCategory; print(FileCategory.unknown.value)"
     ```

**Convenções obrigatórias:**

- `_LLMClassifierOutput` é Pydantic v2; `category` é o enum `FileCategory` (LangChain converte automaticamente)
- System prompt em **inglês** (logs/prompts internos)
- **Sample text truncado** a 2000 chars antes de injetar
- `function_role = "file_classifier"` é o role canônico; alinhado com `llm_usage.function_role` em [schema.md](../../schema.md#llm_usage)
- **`StructuredOutputError` vira `UnknownFileError`** com `__cause__` preservado; `BudgetExceededError` propaga sem conversão

---

## Condição de Conclusão

- Todos os critérios de aceitação do `spec.md` satisfeitos.
- `pytest tests/integration/ingestion/test_file_classifier.py` passa.
- `pytest` (suíte completa) passa.
- `ruff check polaris tests` passa.
- `pdftotext --version` funciona no ambiente de teste (CI tem `poppler-utils`; dev local pode requerer `apt install libpoppler-cpp-dev` — ver `notes.md` Dívida Técnica).
- Atualizar `.specs/state.md`: setar `18_file_classifier` para `concluida`.
- Registrar em `.specs/notes.md`:
  - Threshold `20 chars/página` para PDF imagem é o piso do PRD §5.1.6; ajustável via parâmetro `threshold_chars_per_page` (default no helper, não exposto no `classify_file` ainda — recriar caso de uso real surja).
  - `pdftotext` é dependência **dura** (subprocess + Poppler). Falha de ambiente vira `RuntimeError`, não `UnknownFileError` — distinto na UX.
  - Pattern `owns_session` (feature 10) replicado aqui — entrypoints futuros que abrirem session local seguem o mesmo controle de commit/rollback ao redor da chamada LLM.
  - Heurística com 2+ matches e empate → `None` (cai no LLM): preserva precisão da heurística sem chutar.
