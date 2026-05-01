# Feature 43 — faster_whisper_integration

## Objetivo

Implementar a camada de Speech-to-Text local em `polaris/audio/`, baseada em `faster-whisper`, que recebe um arquivo de áudio (caminho local) e devolve a transcrição em texto + metadados de confiança. É uma **infraestrutura pura** — nenhum acoplamento com Telegram, DB ou orquestrador. A feature destrava o handler de voz (44), que por sua vez habilita **toda a interface conversacional via voz** (princípio do PRD §5.6.2: STT é uma camada de entrada antes do orquestrador, não uma feature por intent). Modelos do `faster-whisper` são baixados sob demanda no primeiro uso e cacheados em disco; tamanho do modelo controlado por `STT_MODEL_SIZE` (já presente em `Settings`).

---

## Referência nos Specs

- prd.md: §5.6.2 (Entrada por áudio), §7.4 (Integrações externas — Speech-to-Text local), §7.5.2 (env var `STT_MODEL_SIZE`)
- schema.md: nenhuma tabela tocada (STT é stateless)
- tools.md: nenhuma tool implementada nesta feature
- use_cases.md: §2 (`Adicionar gasto fixo via áudio`), §5 (`Pergunta via áudio`), §5 (`Em transcrição de baixa confiança, bot confirma o que entendeu antes de agir`) — habilitados em conjunto com a 44

---

## Arquivos Envolvidos

**Criar:**

- `polaris/audio/transcriber.py` — função `transcribe(path: Path, *, language: str | None = None) -> Transcription`; carrega o modelo lazy via `_get_model()`, chama `faster_whisper.WhisperModel.transcribe`, agrega segmentos em texto único + média ponderada de `avg_logprob` → `confidence`.
- `polaris/audio/model_loader.py` — singleton `_get_model()` que cria `WhisperModel(size, device="cpu", compute_type="int8")` na primeira chamada e reutiliza nas próximas; lê `STT_MODEL_SIZE` de `Settings`.
- `polaris/audio/schemas.py` — Pydantic v2 `Transcription` com `text: str`, `language: str`, `confidence: float` (0.0–1.0), `duration_seconds: float`.
- `polaris/audio/exceptions.py` — `AudioTranscriptionError` (raiz), `AudioFileNotFoundError`, `AudioFormatError`, `AudioTranscriptionFailedError`.
- `polaris/audio/__init__.py` — re-exporta `transcribe`, `Transcription`, exceptions públicas.
- `tests/unit/audio/test_transcriber.py` — testes unitários com `faster_whisper.WhisperModel` mockado via `pytest-mock`.
- `tests/unit/audio/test_model_loader.py` — testes do singleton (mock de `WhisperModel` para garantir 1 instância).

**Modificar:**

- `Dockerfile` — adicionar diretório `${DATA_DIR}/whisper_models` e `ENV HF_HOME=${DATA_DIR}/whisper_models` (ou equivalente que aponte o cache do `faster-whisper`/HuggingFace para o volume persistente; sem isso o modelo é re-baixado a cada `docker run`).
- `polaris/config/settings.py` — não altera `stt_model_size` (já existe), mas adicionar (se necessário) `stt_model_dir: Path = Path("/data/whisper_models")` para passar diretório de cache explícito ao `WhisperModel(download_root=...)`. Valor default deriva de `data_dir`.

---

## Critérios de Aceitação

**Módulo / API:**

- [ ] `polaris/audio/transcriber.py::transcribe(path, *, language=None)` retorna `Transcription` com `text` em `str`, `confidence` em `float` no intervalo `[0.0, 1.0]`, `duration_seconds: float >= 0`, `language: str` (ISO-639-1 detectado pelo modelo, ex.: `"pt"`).
- [ ] `transcribe()` aceita `language=None` (auto-detecção) e `language="pt"` (forçar PT-BR conforme PRD §7.4).
- [ ] `transcribe(path)` quando `path` não existe levanta `AudioFileNotFoundError` antes de tocar o modelo (sem importar `faster_whisper`).
- [ ] `transcribe(path)` quando `WhisperModel.transcribe` levanta exceção (formato inválido, arquivo corrompido) propaga como `AudioTranscriptionFailedError` com `__cause__` preservado e log `loguru` em nível `ERROR` (sem PII — só `path.name`, não conteúdo).
- [ ] `Transcription` é `BaseModel` Pydantic v2 (`model_config = {"frozen": True}`); `confidence` é normalizado de `avg_logprob` (segmentos do `faster-whisper`) via `exp(avg_logprob)` clampado em `[0, 1]`, com fallback `0.0` quando `avg_logprob is None`.

**Carregamento do modelo:**

- [ ] `polaris/audio/model_loader.py::_get_model()` instancia `WhisperModel` **uma única vez por processo** (singleton em variável de módulo). Múltiplas chamadas retornam a mesma instância (assertable via `assert id(_get_model()) == id(_get_model())` em teste mockado).
- [ ] `_get_model()` usa `Settings.stt_model_size` (já existente) e `Settings.stt_model_dir` (`download_root=`); `compute_type="int8"`, `device="cpu"`.
- [ ] Primeira chamada loga em `INFO`: `"loading faster-whisper model size={size} dir={dir}"`. Subsequentes não logam.
- [ ] Log de duração de cada `transcribe`: `"audio transcribed duration={s:.2f}s lang={lang} confidence={c:.2f}"`. **Nunca** logar `text` (PII).

**Configuração / infra:**

- [ ] `Settings.stt_model_size` continua aceitando apenas `Literal["tiny", "base", "small", "medium"]`; default `"small"` (PRD §7.5.2).
- [ ] `Settings.stt_model_dir` default `data_dir / "whisper_models"`, configurável via env `STT_MODEL_DIR`.
- [ ] `Dockerfile` cria o diretório e garante que o cache do modelo persista no volume `${DATA_DIR}` (não baixa toda vez).
- [ ] `import polaris.audio` em ambiente sem `faster-whisper` carregado (lazy) **não** falha — import top-level de `faster_whisper` mora dentro de `_get_model()`.

**Testes:**

- [ ] Unit test: `transcribe()` retorna `Transcription` válido quando `WhisperModel.transcribe` (mocked) devolve `[Segment(text=" oi ", avg_logprob=-0.1)]` + `info.duration=2.0, language="pt"` → `text == "oi"` (trim), `confidence == round(exp(-0.1), 4)`, `language == "pt"`, `duration_seconds == 2.0`.
- [ ] Unit test: `transcribe()` agrega múltiplos segmentos em texto único separado por espaços e calcula confidence ponderada por `duration` de cada segmento.
- [ ] Unit test: `transcribe(Path("/nonexistent.ogg"))` levanta `AudioFileNotFoundError` sem importar `faster_whisper` (mock spy de import — ou simplesmente sem mock do model loader).
- [ ] Unit test: `transcribe()` quando model levanta `RuntimeError("invalid format")` propaga `AudioTranscriptionFailedError` com `__cause__` igual ao `RuntimeError`.
- [ ] Unit test: `_get_model()` chamado 3× retorna mesma instância (mock de `WhisperModel` com `MagicMock` retornando counter).
- [ ] Unit test: `Transcription` rejeita `confidence > 1.0` ou `< 0.0` via Pydantic validator.
- [ ] **CI nunca baixa o modelo real** — todos os testes mockam `WhisperModel`. Se algum teste tentar instanciar de verdade, `respx`/`pytest-mock` falha o build.

---

## Fora do Escopo

- Handler de voz no Telegram (download do áudio + injeção no orquestrador) — **feature 44**.
- Confirmação de baixa confiança no chat ("Entendi: ... Confirma?") — comportamento do **orquestrador (33/40)**, não do STT. A feature 43 só expõe `confidence`; a 44 decide quando pedir confirmação com base no threshold (a calibrar em uso).
- STT via API externa (OpenAI Whisper API, Google STT) — fora do escopo do MVP (PRD §7.4); pode entrar em fase 2 como adapter alternativo.
- Persistência do áudio em disco — PRD §9.8 é explícito: arquivo é deletado após transcrição. Quem delete é a **44**, não a 43.
- Pré-processamento de áudio (resampling, normalização de volume) — `faster-whisper` cuida disso internamente via `ffmpeg`/`av`.
- Tradução do áudio (input em outro idioma → texto em PT-BR) — fora do escopo; usuário fala PT-BR (default `language="pt"` em runtime).
