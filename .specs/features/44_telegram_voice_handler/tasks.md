# Tasks — Feature 44: telegram_voice_handler

## Antes de Começar

Ler antes de escrever qualquer código:

- `CLAUDE.md` — convenções do projeto.
- `.specs/features/44_telegram_voice_handler/spec.md` — contrato e critérios.
- `.specs/features/43_faster_whisper_integration/spec.md` — interface da camada STT (`transcribe(path) -> Transcription`).
- `.specs/prd.md` §5.6.2 (Entrada por áudio), §9.8 (Fluxo voz), §7.5.3 (Gateway de autorização).
- `polaris/bot/handlers/__init__.py` — `register_handlers` e `handle_message` atuais; ordem dos handlers importa.
- `polaris/bot/handlers/file_handler.py` — padrão de `download_to_drive` + cleanup já estabelecido em ingestão (feature 25); reusar a mesma abordagem.
- `polaris/bot/gateway.py` — `authorize_or_log(update)`.
- `polaris/conversation/orchestrator.py::run_orchestrator` (linhas 81-150) e `_resume_confirmation` (linha 319) — onde plugar a branch `audio_confirmation`.
- `polaris/db/enums.py` — `ConversationState` (reusar `awaiting_confirmation`, sem enum novo).
- `polaris/conversation/service.py` — métodos `set_awaiting_confirmation` / `reset_to_idle` ou similares (verificar API exata antes de chamar).
- `polaris/i18n/locales/pt-BR.json` — padrão de chaves `bot.*` e formatters de placeholder (`{text}`).

---

## Plano de Execução

4 grupos. **TDD aplica.**

- **Grupo 1 (sequencial):** testes do handler de voz e da branch `audio_confirmation` no orquestrador. **Pausa para aprovação.**
- **Grupo 2 (sequencial após aprovação):** implementação do handler `voice_handler.py` + registro em `register_handlers` + chaves i18n + settings novos.
- **Grupo 3 (paralelizável com 2 — independente):** implementação da branch `audio_confirmation` em `run_orchestrator`. Pode rodar em paralelo com Grupo 2 porque os arquivos não se sobrepõem; coordenação só na fronteira do `state_payload.kind`.
- **Grupo 4 (sequencial após 2 e 3):** integration test do fluxo §9.8 ponta-a-ponta.

---

### Grupo 1 — Testes (one agent)

**Tarefa:** Escrever testes unitários e o esqueleto do integration test.

1. Criar `tests/unit/bot/test_voice_handler.py`:
   - Helper local `_make_voice_update(uid, file_id, duration, file_size)` retornando `Update` com `effective_user.id == uid`, `effective_message.voice = MagicMock(file_id=..., duration=..., file_size=...)`, `effective_message.audio = None`, `effective_chat.id == uid`. `reply_text` async mock.
   - `test_handle_voice_unauthorized_does_not_download`: `authorize_or_log` mock retorna `False` → `bot.get_file` não é chamado, `reply_text` não é chamado.
   - `test_handle_voice_rejects_long_audio`: `duration=400` → `reply_text` chamado com mensagem i18n `bot.audio_too_long`, `bot.get_file` não chamado.
   - `test_handle_voice_rejects_large_file`: `file_size=21*1024*1024` → `reply_text` com `bot.audio_too_large`.
   - `test_handle_voice_high_confidence_calls_orchestrator_directly`:
     - mock `polaris.audio.transcribe` retornando `Transcription(text="qual meu saldo", language="pt", confidence=0.9, duration_seconds=2.0)`.
     - mock `polaris.bot.handlers.voice_handler.run_orchestrator` retornando `"saldo: R$ X"`.
     - Esperado: `run_orchestrator` chamado com `("qual meu saldo", uid)`, `reply_text` chamado com `"saldo: R$ X"`.
   - `test_handle_voice_low_confidence_persists_state_and_asks_confirmation`:
     - `Transcription(text="paguei o aluguel", confidence=0.4, ...)`.
     - mock de `ConversationSessionService.set_awaiting_audio_confirmation(uid, transcript=...)` (método novo a criar — declarar como expectativa do teste; service real implementa em Grupo 3).
     - Esperado: `run_orchestrator` **não** chamado; `reply_text` chamado com mensagem contendo `"paguei o aluguel"`.
   - `test_handle_voice_deletes_temp_file_in_finally`:
     - mock de `download_to_drive` cria arquivo real em `tmp_path`; `transcribe` levanta `AudioTranscriptionFailedError`.
     - Esperado: handler responde `bot.audio_transcription_failed`; arquivo não existe mais ao retornar (assert via `tmp_path.exists() is False`).
   - `test_handle_voice_logs_without_transcript_text`: usar `caplog` (loguru→stdlib propagation se configurado em conftest, ou helper). Verificar que nenhuma linha de log contém o texto da transcrição. Só `confidence`, `language`, `duration`.
2. Criar `tests/unit/conversation/test_audio_confirmation_branch.py`:
   - `test_orchestrator_with_audio_confirmation_state_yes_invokes_with_cached_transcript`:
     - DB session efêmera (ou mock do service); pré-popula `conversation_session(state=awaiting_confirmation, state_payload={"kind": "audio_confirmation", "transcript": "paguei o aluguel"})`.
     - Chama `await run_orchestrator("sim", uid)`.
     - Mock interno: assert que o caminho normal de execução (carregamento de tools) é chamado com `message="paguei o aluguel"`, não `"sim"`. Estado pós-execução: `idle`.
   - `test_orchestrator_with_audio_confirmation_state_no_resets_and_replies_canceled`:
     - mesmo setup; `await run_orchestrator("não", uid)` → estado `idle`, resposta `bot.audio_canceled`.
   - `test_orchestrator_with_audio_confirmation_state_ambiguous_keeps_state`:
     - `await run_orchestrator("talvez", uid)` → estado permanece `awaiting_confirmation`, resposta `bot.confirm_yes_or_no`.
3. Criar esqueleto de `tests/integration/bot/test_voice_flow.py` (full content em Grupo 4) — definir fixtures e marcadores; deixar testes `xfail` placeholder.
4. Rodar `pytest tests/unit/bot/test_voice_handler.py tests/unit/conversation/test_audio_confirmation_branch.py -v` — todos vermelhos (handler não existe; branch não existe).

**Parar após criar os testes. Não implementar a lógica de produção. Aguardar aprovação do usuário.**

---

### Grupo 2 — Handler de voz + i18n + settings (one agent, em paralelo com Grupo 3)

**Tarefa:** Implementar `voice_handler.py`, registrar em `register_handlers`, adicionar chaves i18n e settings novos.

1. Em `polaris/config/settings.py`, adicionar:
   - `audio_confidence_threshold: float = Field(default=0.6, ge=0.0, le=1.0)`.
   - `audio_max_duration_seconds: int = Field(default=300, ge=1)`.
   - `audio_max_size_bytes: int = Field(default=20 * 1024 * 1024, ge=1)`.
   - Atualizar `.env.example` com as 3 envs comentadas + descrição.
2. Adicionar 5 chaves em `polaris/i18n/locales/pt-BR.json` e `polaris/i18n/locales/en-US.json`:
   - `bot.audio_too_long`: `"O áudio é muito longo (máx {max}s). Pode reenviar mais curto?"` / `"Audio is too long (max {max}s). Send a shorter one?"`.
   - `bot.audio_too_large`: `"O arquivo de áudio é muito grande (máx {max_mb} MB)."` / `"Audio file is too large (max {max_mb} MB)."`.
   - `bot.audio_transcription_failed`: `"Não consegui transcrever o áudio. Pode reenviar ou digitar?"` / `"I couldn't transcribe the audio. Resend or type?"`.
   - `bot.audio_low_confidence`: `"Entendi: '{text}'. Confirma? (sim / não)"` / `"I heard: '{text}'. Confirm? (yes / no)"`.
   - `bot.audio_canceled`: `"Tudo bem, descartei o áudio. Pode tentar de novo."` / `"OK, discarded the audio. You can try again."`.
3. Criar `polaris/bot/handlers/voice_handler.py`:
   ```
   async def handle_voice(update, context):
       if update.effective_chat is None: return
       if not authorize_or_log(update): return
       message = update.effective_message
       voice = message.voice or message.audio
       if voice is None: return

       settings = get_settings()
       if voice.duration and voice.duration > settings.audio_max_duration_seconds:
           await message.reply_text(t("bot.audio_too_long", max=...)); return
       if voice.file_size and voice.file_size > settings.audio_max_size_bytes:
           await message.reply_text(t("bot.audio_too_large", max_mb=...)); return

       tmp_path = Path(tempfile.mkdtemp()) / "voice.oga"
       try:
           file = await context.bot.get_file(voice.file_id)
           await file.download_to_drive(custom_path=str(tmp_path))
           try:
               transcription = transcribe(tmp_path, language="pt")
           except AudioTranscriptionError:
               logger.exception("voice transcription failed uid={}", user.id)
               await message.reply_text(t("bot.audio_transcription_failed")); return

           if transcription.confidence < settings.audio_confidence_threshold:
               with _engine_module.get_session() as session:
                   ConversationSessionService(session).set_awaiting_audio_confirmation(
                       telegram_user_id=user.id, transcript=transcription.text
                   )
                   session.commit()
               await message.reply_text(t("bot.audio_low_confidence", text=transcription.text))
               return

           response = await run_orchestrator(transcription.text, user.id)
           await message.reply_text(response)
       finally:
           shutil.rmtree(tmp_path.parent, ignore_errors=True)
   ```
   (Pseudocódigo — implementação real em inglês, sem comentários redundantes, com tipos.)
4. Em `polaris/bot/handlers/__init__.py`:
   - Adicionar `from polaris.bot.handlers.voice_handler import handle_voice`.
   - Em `register_handlers`, adicionar **antes** do TEXT handler e **depois** de `Document.ALL` + `CallbackQueryHandler`:
     ```python
     application.add_handler(MessageHandler(filters.VOICE | filters.AUDIO, handle_voice))
     ```
   - Atualizar `__all__`.
5. Em `polaris/conversation/service.py`, adicionar método `set_awaiting_audio_confirmation(telegram_user_id, transcript)`:
   - Reusa o mecanismo existente de `set_awaiting_confirmation` mas com `state_payload = {"kind": "audio_confirmation", "transcript": transcript}`.
   - Se já houver método mais genérico (`set_state(uid, state, payload)`), usar; senão criar este específico.
6. Rodar `pytest tests/unit/bot/test_voice_handler.py -v` + `ruff check polaris/bot/handlers/voice_handler.py polaris/config polaris/conversation/service.py` — verde.

**Convenções obrigatórias:**

- Código em inglês; texto pro usuário via `i18n.t(key, **kwargs)`.
- `loguru` para logs; nunca `print`. Sem texto da transcrição em logs.
- `tempfile.mkdtemp()` + `shutil.rmtree(..., ignore_errors=True)` no `finally` — garante limpeza mesmo em path quente.
- Pydantic v2 para `Settings` (já é o padrão).
- Sem comentários óbvios. Docstring só se houver invariante surpreendente (provavelmente nenhuma aqui).

---

### Grupo 3 — Branch `audio_confirmation` no orquestrador (one agent, em paralelo com Grupo 2)

**Tarefa:** Adicionar branch em `run_orchestrator` que detecta `state_payload.kind == "audio_confirmation"` e ramifica.

1. Em `polaris/conversation/orchestrator.py`, no início de `run_orchestrator` (após carregar `active_state`), adicionar branch antes do branch atual de `tool_confirmation`:
   ```python
   if (
       active_state is not None
       and active_state.state == ConversationState.awaiting_confirmation
       and active_state.state_payload
       and active_state.state_payload.get("kind") == "audio_confirmation"
   ):
       return await _resume_audio_confirmation(service, telegram_user_id, active_state, message, effective_now)
   ```
2. Implementar `_resume_audio_confirmation(service, uid, state, message, now)`:
   - Normaliza `message` lower/strip.
   - Vocabulário pt-BR + en-US: afirmativo `{"sim", "s", "yes", "y", "ok", "confirma", "confirmo", "isso"}`; negativo `{"não", "nao", "no", "n", "cancela", "cancelar"}`. Mover essas listas para constantes module-level (ou reutilizar se já existirem em `_orchestrator_helpers.py`).
   - Afirmativo: `transcript = state.state_payload["transcript"]`; `service.reset_to_idle(uid)` + commit; `return await run_orchestrator(transcript, uid, now=now)` (recursão segura — estado já é `idle`, branch não dispara de novo).
   - Negativo: `service.reset_to_idle(uid)` + commit; `return t("bot.audio_canceled")`.
   - Ambíguo: estado permanece; `return t("bot.confirm_yes_or_no")` (chave já existe).
3. Garantir que `service.reset_to_idle` e helpers de tradução (`LocaleConfigService.current_static()` + `polaris.i18n.t`) são chamados consistentemente com o resto do orquestrador.
4. Rodar `pytest tests/unit/conversation/test_audio_confirmation_branch.py -v` — verde.
5. Rodar `ruff check polaris/conversation/orchestrator.py` — verde.

---

### Grupo 4 — Integration test ponta-a-ponta (one agent, sequencial após 2 e 3)

**Tarefa:** Implementar `tests/integration/bot/test_voice_flow.py` cobrindo o fluxo §9.8.

1. Fixtures: `integration_db_session`, `respx_mock` (strict mode), `mocked_telegram_bot`.
2. `test_voice_flow_high_confidence_full_orchestrator_path`:
   - Mock `polaris.audio.transcribe` retornando `Transcription(text="qual meu saldo projetado", confidence=0.9, language="pt", duration_seconds=3.0)`.
   - Mock LLM via `respx` retornando structured output coerente para classificação de tool group + execução de tool de leitura (e.g. `forecast_month_close` → resultado simulado).
   - Cria voice update, chama `handle_voice`. Assert `reply_text` chamado com a resposta agregada do orquestrador (texto não-vazio, sem erro).
   - Assert `conversation_session.state == idle` ao final.
   - Assert nenhum arquivo OGG persistiu em `tmp_path` ou em `data_dir`.
3. `test_voice_flow_low_confidence_then_user_confirms`:
   - Mock `transcribe` com `confidence=0.4` e `text="paguei o aluguel"`.
   - 1º turno: voice update → handler. Assert `state == awaiting_confirmation`, `state_payload.kind == "audio_confirmation"`, `state_payload.transcript == "paguei o aluguel"`.
   - 2º turno: text update `"sim"` → `handle_message` → `run_orchestrator`. LLM mock dispatcha tool `mark_expense_paid` (ou stub equivalente). Assert tool foi chamada com transcript cacheado.
   - Assert estado final `idle`.
4. `test_voice_flow_low_confidence_then_user_declines`:
   - mesmo 1º turno; 2º turno `"não"` → `reply_text` com `bot.audio_canceled`. LLM **não** chamado (asserção via `respx` strict — qualquer chamada inesperada falha o teste).
5. Rodar suíte completa: `pytest tests/integration/bot/test_voice_flow.py -v` + `pytest -q` no projeto inteiro pra checar regressão.

---

## Condição de Conclusão

- Todos os critérios de aceitação em `spec.md` satisfeitos.
- `pytest tests/unit/bot tests/unit/conversation tests/integration/bot -v` verde.
- `ruff check polaris tests` zero erros.
- `polaris run` levanta o bot sem erros (smoke local opcional — em CI basta o pytest).
- Atualizar `.specs/state.md`: feature 44 status `concluida`.
- Atualizar `.specs/notes.md` em **Calibração em Uso**: registrar `AUDIO_CONFIDENCE_THRESHOLD=0.6` como chute inicial — ajustar quando aparecer dado real de uso.
