# Feature 44 — telegram_voice_handler

## Objetivo

Plugar a camada de áudio (feature 43) no bot do Telegram. Adicionar um `MessageHandler` para mensagens `voice`/`audio`: baixa o arquivo, transcreve via `polaris.audio.transcribe`, descarta o áudio, e injeta o texto transcrito no orquestrador exatamente como uma mensagem de texto. Isso concretiza o princípio do PRD §5.6.2: **áudio é uma camada de entrada, não uma feature** — todo comando conversacional já existente passa a aceitar voz, sem mudança em nenhuma feature consumidora. Inclui também a UX de **confirmação em transcrição de baixa confiança** (PRD §5.6.2 e fluxo §9.8): quando `confidence < threshold`, o bot ecoa o que entendeu e pede confirmação antes de chamar o orquestrador.

---

## Referência nos Specs

- prd.md: §5.6.2 (Entrada por áudio), §9.8 (Fluxo entrada por áudio), §7.5.3 (Controle de acesso — gateway por `telegram_user_id`)
- schema.md: `conversation_session` (já existente — feature 40); novo `state_payload.kind = "audio_confirmation"` na máquina de estado
- tools.md: nenhuma tool nova; o handler reusa o orquestrador (33) que já dispatcha tools
- use_cases.md: §2 (`Adicionar gasto fixo via áudio`), §5 (`Pergunta via áudio`, `Em transcrição de baixa confiança, bot confirma`)

---

## Arquivos Envolvidos

**Criar:**

- `polaris/bot/handlers/voice_handler.py` — `async def handle_voice(update, context)`: gateway → download → STT → confirmação opcional → injeção no orquestrador → `reply_text`.
- `tests/unit/bot/test_voice_handler.py` — testes com `Update`/`Message` mockados via `pytest-mock`; `polaris.audio.transcribe` mockado.
- `tests/integration/bot/test_voice_flow.py` — fluxo completo com SQLite efêmero: voice message → transcrição mockada → orquestrador → resposta. (LLM mockado via `respx` strict.)

**Modificar:**

- `polaris/bot/handlers/__init__.py` — adicionar `MessageHandler(filters.VOICE | filters.AUDIO, handle_voice)` em `register_handlers`. Ordem: depois de `Document.ALL` e `CallbackQueryHandler`, antes do `TEXT` handler.
- `polaris/conversation/orchestrator.py` — extender `_resume_confirmation` (ou adicionar branch novo em `run_orchestrator`) para tratar `state_payload.kind == "audio_confirmation"`: usuário responde `sim`/`não` → confirma transcrição cacheada e chama `run_orchestrator(transcript, telegram_user_id)` recursivamente; `não` → reseta para `idle` e devolve `bot.audio_canceled`.
- `polaris/db/enums.py` — `ConversationState` já tem `awaiting_confirmation`; reutilizar com `state_payload.kind = "audio_confirmation"`. **Não** criar enum novo.
- `polaris/i18n/locales/pt-BR.json` e `en-US.json` — adicionar 5 chaves novas (ver "Critérios").
- `polaris/bot/handlers/__init__.py::handle_message` — nada a alterar; permanece exclusivo para texto.
- `.specs/notes.md` — adicionar entrada em **Calibração em Uso** com o threshold inicial de confidence (0.6).

---

## Critérios de Aceitação

**Handler de voz:**

- [ ] `polaris/bot/handlers/voice_handler.py::handle_voice(update, context)` registrado em `register_handlers` com filter `filters.VOICE | filters.AUDIO`.
- [ ] Handler chama `authorize_or_log(update)` antes de qualquer operação custosa; se não autorizado, retorna sem download (PRD §7.5.3 e padrão das features 07/08).
- [ ] Handler baixa o arquivo via `await bot.get_file(file_id).download_to_drive(...)` para diretório temporário (`tempfile.NamedTemporaryFile(suffix=".oga")` ou `tempfile.mkdtemp()`); arquivo é **deletado** após `transcribe()` (em `try/finally`), independente de sucesso ou falha. Verificar via teste que o path não existe após o handler retornar (PRD §9.8: "o arquivo de áudio não é persistido").
- [ ] Suporta payload `voice` (Telegram OGG/Opus) **e** `audio` (qualquer formato aceito pelo Telegram). `update.effective_message.voice` ou `update.effective_message.audio` resolve o `file_id`.
- [ ] Limite de duração: rejeita áudios com `duration > 300s` antes do download — responde com `bot.audio_too_long` e não invoca STT.
- [ ] Limite de tamanho: rejeita arquivos com `file_size > 20 * 1024 * 1024` (20 MB, alinhado com limite do Telegram Bot API para `getFile`) com `bot.audio_too_large`.
- [ ] Em erro de transcrição (`AudioTranscriptionError`), responde `bot.audio_transcription_failed` e loga em `loguru.exception`. **Não** propaga exception.

**Confirmação de baixa confiança:**

- [ ] Quando `transcription.confidence >= AUDIO_CONFIDENCE_THRESHOLD` (default `0.6`): handler chama `run_orchestrator(transcription.text, telegram_user_id)` direto.
- [ ] Quando `transcription.confidence < AUDIO_CONFIDENCE_THRESHOLD`: handler **não** chama o orquestrador; em vez disso:
  1. Persiste em `conversation_session.state_payload`: `{"kind": "audio_confirmation", "transcript": "<text>"}` com `state = awaiting_confirmation`.
  2. Responde com `bot.audio_low_confidence` (i18n) ecoando `transcription.text` — `"Entendi: '{text}'. Confirma?"` em PT-BR.
- [ ] Próximo turno (mensagem texto): `run_orchestrator` detecta `state_payload.kind == "audio_confirmation"` e ramifica:
  - Resposta afirmativa (`sim`/`yes`/aceitação) → reseta payload para `idle`, chama `run_orchestrator(transcript, telegram_user_id)` com o texto cacheado e devolve a resposta.
  - Resposta negativa (`não`/`no`/cancelamento) → reseta para `idle`, devolve `bot.audio_canceled`.
  - Resposta ambígua (qualquer outro texto) → mantém estado, devolve `bot.confirm_yes_or_no` (chave já existe no i18n).

**i18n (chaves novas):**

- [ ] `bot.audio_too_long` em pt-BR / en-US: rejeição por duração.
- [ ] `bot.audio_too_large` em pt-BR / en-US: rejeição por tamanho.
- [ ] `bot.audio_transcription_failed` em pt-BR / en-US: STT falhou.
- [ ] `bot.audio_low_confidence` em pt-BR / en-US: `"Entendi: '{text}'. Confirma?"` / `"I heard: '{text}'. Confirm?"`.
- [ ] `bot.audio_canceled` em pt-BR / en-US: confirmação rejeitada.

**Configuração:**

- [ ] `Settings.audio_confidence_threshold: float = Field(default=0.6, ge=0.0, le=1.0)` adicionado em `polaris/config/settings.py`. Override via env `AUDIO_CONFIDENCE_THRESHOLD`. Documentar em `.env.example`.
- [ ] `Settings.audio_max_duration_seconds: int = 300` (override `AUDIO_MAX_DURATION_SECONDS`).
- [ ] `Settings.audio_max_size_bytes: int = 20 * 1024 * 1024` (override `AUDIO_MAX_SIZE_BYTES`).

**Logs:**

- [ ] Handler loga em `INFO` no início: `"voice received uid={uid} duration={s}s file_size={b}"`.
- [ ] Handler loga em `INFO` ao terminar: `"voice handled uid={uid} confidence={c:.2f} action={direct|confirmation_requested}"`.
- [ ] **Nunca** loga `transcription.text` (PII) — só `confidence` e `language`.

**Integração:**

- [ ] Áudio segue o exato mesmo caminho do texto após a injeção — features futuras de tools (38/39 etc.) não precisam saber se a entrada veio de voz ou texto. Validar via integration test cobrindo §9.6 (`"paguei o aluguel"` por voz → tool `mark_expense_paid` invocada via `evaluate_purchase`-equivalent).
- [ ] Quando `polaris run` está ativo e usuário envia áudio sem `faster-whisper` instalado em dev (cenário improvável em produção mas comum em dev): handler responde `bot.audio_transcription_failed` e loga `ImportError`. **Não** crash do bot.

**Testes:**

- [ ] Unit test: handler baixa arquivo via mock de `bot.get_file`, chama `transcribe` mockado, e `reply_text` com a resposta do orquestrador.
- [ ] Unit test: handler rejeita áudio com `duration=400s` antes de baixar (mock de `bot.get_file` não chamado).
- [ ] Unit test: confidence baixa → `state = awaiting_confirmation`, `state_payload.kind == "audio_confirmation"`, `state_payload.transcript == text`. Orquestrador **não** chamado.
- [ ] Unit test: confidence alta → `state` permanece `idle`, orquestrador chamado com texto.
- [ ] Unit test: arquivo temporário deletado em `finally` mesmo quando `transcribe` levanta.
- [ ] Unit test: usuário não autorizado → handler retorna sem baixar (mock `bot.get_file` não chamado).
- [ ] Integration test (`tests/integration/bot/test_voice_flow.py`): voice update + transcrição mockada (`"qual meu saldo?"` com confidence 0.9) → orquestrador real invocado → tool `forecast_month_close` (ou outra de leitura) chamada → resposta do bot. LLM via `respx` strict.
- [ ] Integration test: confidence baixa (0.4) → bot responde `bot.audio_low_confidence`; próximo turno texto `"sim"` → orquestrador chamado com transcript cacheado.

---

## Fora do Escopo

- Implementação do STT em si — **feature 43**.
- Detecção/rejeição de áudio em outro idioma — `language="pt"` é forçado pelo handler; usuário falando inglês teria transcrição ruim, mas isso é UX, não erro técnico.
- Saída em áudio (TTS / bot respondendo por voz) — fora do MVP. PRD §5.6.2 cobre apenas entrada.
- Suporte a vídeos / `video_note` (círculo do Telegram) — possível extensão; tratar como `voice` é trivial mas fora do escopo do MVP. Adicionar em fase 2 se aparecer pedido.
- Persistência da transcrição como auditoria — fluxo §9.8 é explícito que áudio não é persistido. Texto transcrito flui pra `conversation_session.recent_exchanges` igual a qualquer mensagem texto (feature 40 já cobre).
- Calibração final do threshold de confidence — `0.6` é chute inicial baseado em `exp(avg_logprob)`. Calibrar em uso (registrar em `.specs/notes.md` quando ajustar).
- Re-tentativas de transcrição — STT falhou? usuário re-envia. Sem retry persistente.
