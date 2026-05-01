# Tasks — Feature 43: faster_whisper_integration

## Antes de Começar

Ler antes de escrever qualquer código:

- `CLAUDE.md` — convenções de Polaris (Pydantic v2, Python puro em domain, loguru, sem `print`, sem comentários óbvios, código em inglês).
- `.specs/features/43_faster_whisper_integration/spec.md` — contrato e critérios de aceitação.
- `.specs/prd.md` §5.6.2 (Entrada por áudio), §7.4 (Speech-to-Text local), §7.5.2 (env var `STT_MODEL_SIZE`).
- `polaris/config/settings.py` — campo `stt_model_size` já existe; verificar shape antes de adicionar `stt_model_dir`.
- `polaris/audio/__init__.py` — atualmente vazio (1 linha); slice ainda não tem código.
- `pyproject.toml` linha 27 — `faster-whisper` já está em `dependencies`.
- Documentação de `faster-whisper` (apenas referência mental): `WhisperModel(model_size, device, compute_type, download_root)` e `model.transcribe(path, language=None, beam_size=5)` retorna `(segments_iter, info)` onde cada `Segment` tem `text`, `start`, `end`, `avg_logprob`, e `info` tem `language`, `duration`.

---

## Plano de Execução

3 grupos sequenciais. **TDD aplica** (lógica testável: agregação de segmentos, normalização de `confidence`, singleton, propagação de exceções).

- **Grupo 1 (sequencial):** testes unitários cobrindo `transcribe()`, `_get_model()` e `Transcription`. **Pausa para aprovação.**
- **Grupo 2 (sequencial após aprovação):** implementação do módulo `polaris/audio/`.
- **Grupo 3 (sequencial após Grupo 2):** ajustes em `Settings` e `Dockerfile` para cache de modelos no volume.

---

### Grupo 1 — Testes (one agent)

**Tarefa:** Escrever os testes unitários antes da implementação.

1. Criar `tests/unit/audio/__init__.py` (vazio) e `tests/unit/audio/test_transcriber.py` cobrindo:
   - `test_transcribe_returns_transcription_with_text_confidence_language_duration`: mock de `WhisperModel.transcribe` retornando `iter([FakeSegment(text=" oi ", avg_logprob=-0.1, start=0.0, end=2.0)])` + `FakeInfo(language="pt", duration=2.0)`. Esperado: `text == "oi"`, `language == "pt"`, `duration_seconds == 2.0`, `confidence == pytest.approx(math.exp(-0.1), rel=1e-3)`.
   - `test_transcribe_aggregates_multiple_segments`: 2 segmentos com texts `"olá"` e `"mundo"`, `avg_logprob` distintos e durações distintas → texto final `"olá mundo"`, confidence ponderada por duração.
   - `test_transcribe_raises_audio_file_not_found_when_path_missing`: `transcribe(Path("/nonexistent.ogg"))` levanta `AudioFileNotFoundError`. Não chama `_get_model` (assert via mock spy).
   - `test_transcribe_wraps_model_exception_as_transcription_failed`: model `transcribe` levanta `RuntimeError("invalid format")` → caller pega `AudioTranscriptionFailedError` com `__cause__` igual ao `RuntimeError`.
   - `test_transcribe_handles_segments_without_avg_logprob`: segmentos com `avg_logprob=None` → `confidence == 0.0`.
   - `test_transcribe_with_explicit_language_passes_through`: chamada `transcribe(path, language="pt")` repassa `language="pt"` ao `model.transcribe`.
2. Criar `tests/unit/audio/test_model_loader.py` cobrindo:
   - `test_get_model_returns_singleton`: 3 chamadas a `_get_model()` retornam o mesmo `id()`. `WhisperModel` mock instanciado **uma vez** (assert via `mock.call_count == 1`).
   - `test_get_model_uses_settings_size_and_dir`: `Settings(stt_model_size="medium", stt_model_dir=Path("/tmp/x"))` → `WhisperModel` chamado com `"medium"`, `download_root="/tmp/x"`, `device="cpu"`, `compute_type="int8"`.
   - `test_get_model_logs_loading_only_on_first_call`: usa `caplog` (loguru→caplog via `propagate=True` ou helper já presente em `tests/unit/conftest.py` se houver) — primeira chamada produz `"loading faster-whisper model"`; segunda não.
   - Cada teste reseta o singleton via `polaris.audio.model_loader._reset_for_tests()` (helper a expor) ou `monkeypatch.setattr(model_loader, "_MODEL", None)`.
3. Criar `tests/unit/audio/test_schemas.py` cobrindo:
   - `Transcription` válido (text/language/confidence/duration_seconds).
   - `confidence > 1.0` ou `< 0.0` levanta `ValidationError`.
   - `duration_seconds < 0` levanta `ValidationError`.
   - `Transcription` é frozen (atribuição em campo levanta).
4. Mockar `faster_whisper.WhisperModel` via `pytest-mock`'s `mocker.patch("polaris.audio.model_loader.WhisperModel")` — **nunca** instanciar real (CI sem modelo). Confirmar que `respx` strict mode não pega chamadas outbound (não há HTTP nesta feature, mas manter consistência).
5. Rodar `pytest tests/unit/audio/ -v`. Esperado: **todos vermelhos** (módulo ainda não existe).

**Parar após criar os testes. Não implementar a lógica de produção. Aguardar aprovação do usuário.**

---

### Grupo 2 — Implementação do módulo audio (one agent)

**Tarefa:** Implementar `polaris/audio/` para passar todos os testes.

1. Criar `polaris/audio/exceptions.py`:
   ```python
   class AudioTranscriptionError(Exception):
       """Base for audio errors raised by polaris.audio."""

   class AudioFileNotFoundError(AudioTranscriptionError):
       pass

   class AudioFormatError(AudioTranscriptionError):
       pass

   class AudioTranscriptionFailedError(AudioTranscriptionError):
       pass
   ```
2. Criar `polaris/audio/schemas.py` com `Transcription(BaseModel)`:
   - `model_config = ConfigDict(frozen=True)`
   - `text: str`
   - `language: str`
   - `confidence: float = Field(ge=0.0, le=1.0)`
   - `duration_seconds: float = Field(ge=0.0)`
3. Criar `polaris/audio/model_loader.py`:
   - `_MODEL: WhisperModel | None = None` (module-level).
   - `def _get_model() -> "WhisperModel"`: import lazy `from faster_whisper import WhisperModel` dentro da função; instancia uma vez; loga `INFO` apenas na primeira chamada.
   - `def _reset_for_tests() -> None`: zera `_MODEL` (uso exclusivo de testes; não exportar via `__init__.py`).
   - Lê `polaris.config.get_settings()` para `stt_model_size` e `stt_model_dir`.
4. Criar `polaris/audio/transcriber.py`:
   - `def transcribe(path: Path, *, language: str | None = None) -> Transcription`.
   - Verifica `path.exists()` antes de qualquer outra coisa; se não, levanta `AudioFileNotFoundError(str(path))`.
   - Chama `_get_model().transcribe(str(path), language=language, beam_size=5)`; agrega `segments` em `text` (join por `" "`, strip final), calcula `confidence` ponderada por duração (`(end-start)`) com fallback `0.0` para `avg_logprob is None`.
   - Catch genérico (`Exception`) durante `model.transcribe(...)` → `raise AudioTranscriptionFailedError(...) from e`.
   - Logs: `INFO` no fim com duração, idioma detectado e confidence — **sem** o texto.
5. Criar `polaris/audio/__init__.py` re-exportando `transcribe`, `Transcription`, `AudioTranscriptionError`, `AudioFileNotFoundError`, `AudioFormatError`, `AudioTranscriptionFailedError`. `_get_model` e `_reset_for_tests` ficam internos.
6. Rodar `pytest tests/unit/audio/ -v` — todos verdes.
7. Rodar `ruff check polaris/audio tests/unit/audio` — zero erros.

**Convenções obrigatórias:**

- Código em inglês (variáveis, funções, módulos).
- Pydantic v2 (`BaseModel`, `ConfigDict`, `Field`).
- `loguru` para logging; nunca `print`. Mensagem de log sem PII (`path.name` no máximo).
- Sem docstrings em funções triviais; comentário só pra invariante não-óbvia.
- Sem tratamento defensivo de cenários impossíveis: validação só em fronteira (path do arquivo).
- Import de `faster_whisper` **dentro** de `_get_model()` — top-level deve ser livre para `polaris --version` rodar sem `faster-whisper` instalado em dev minimal.

---

### Grupo 3 — Configuração e Dockerfile (one agent)

**Tarefa:** Adicionar `stt_model_dir` em `Settings` e ajustar `Dockerfile` para cache persistente do modelo.

1. Em `polaris/config/settings.py`:
   - Adicionar campo `stt_model_dir: Path = Path("/data/whisper_models")` logo abaixo de `stt_model_size`. Aceitar override via env `STT_MODEL_DIR`.
   - **Não** mexer em `stt_model_size` (já correto).
2. Atualizar `tests/unit/config/test_settings.py` (se existir; se não, criar caso de teste mínimo):
   - Default de `stt_model_dir` é `Path("/data/whisper_models")`.
   - Override via env `STT_MODEL_DIR=/tmp/x` reflete em `Settings().stt_model_dir`.
3. Em `Dockerfile`:
   - Garantir `mkdir -p ${DATA_DIR}/whisper_models` no estágio runtime (ou usar `VOLUME ${DATA_DIR}` que já cobre).
   - Adicionar `ENV STT_MODEL_DIR=${DATA_DIR}/whisper_models` para que `Settings.stt_model_dir` resolva para o volume persistente sem ter que setar manualmente no `docker-compose.yml`.
   - Não pré-baixar o modelo no `docker build`: download permanece sob demanda no primeiro `transcribe()` em runtime (decisão deliberada — evita imagem com 500 MB extras pra usuários que não usam áudio).
4. Atualizar `.env.example` adicionando `STT_MODEL_DIR=/data/whisper_models` (comentado / opcional, com nota explicando que default já aponta pra volume).
5. Atualizar `.specs/notes.md` em **Dívida Técnica**: o item existente menciona feature 43 — substituir referência "Quando features 18/20/21/43 forem efetivamente exercitadas em dev: `apt install libpoppler-cpp-dev`" por "Quando features 18/20/21 forem efetivamente exercitadas em dev: `apt install libpoppler-cpp-dev`. Feature 43 (faster-whisper) baixa modelo `small` (~500MB) no primeiro uso — `STT_MODEL_DIR` aponta pra volume persistente em produção; em dev local, defaultar pra `~/.cache/polaris-whisper` se quiser evitar rebaixar."
6. Rodar `pytest tests/unit/audio/ tests/unit/config/ -v` + `ruff check polaris tests` — verde.

---

## Condição de Conclusão

- Todos os critérios de aceitação em `spec.md` satisfeitos.
- `pytest tests/unit/audio/ -v` verde.
- `ruff check polaris/audio tests/unit/audio` zero erros.
- `Dockerfile` build não-quebrado: `docker build .` completa.
- Atualizar `.specs/state.md`: feature 43 status `concluida`.
