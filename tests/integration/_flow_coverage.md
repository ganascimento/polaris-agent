# Flow Coverage Matrix — PRD §9

> Mapa explícito de qual integration test cobre cada fluxo. Mantenha em sync ao adicionar fluxos novos. Atualizado pela feature 71 (Bloco 1.9).

| § PRD  | Fluxo                                                              | Test canônico                                                                       | Status | Notas                                                                                                                            |
| ------ | ------------------------------------------------------------------ | ----------------------------------------------------------------------------------- | ------ | -------------------------------------------------------------------------------------------------------------------------------- |
| §9.1   | Onboarding — primeiro upload da planilha                           | `tests/integration/ingestion/test_parser_spreadsheet.py`                            | OK     | Cobre parser + persist `fixed_expense_template`. Camada de bot file_handler coberta em `tests/integration/bot/test_file_handler.py`. |
| §9.2a  | Ingestão recorrente — fatura PDF                                   | `tests/integration/ingestion/test_parser_invoice.py` + `tests/integration/cards/test_apply_invoice_parse.py` | OK     | Parser → match → persist em `credit_card_purchase` + `credit_card_invoice_line` (15 testes em apply_invoice_parse).                |
| §9.2b  | Ingestão recorrente — extrato bancário                             | `tests/integration/ingestion/test_parser_statement.py`                              | OK     | Cobre parser. Matching contra `fixed_expense_entry` em `tests/integration/expenses/`.                                              |
| §9.3   | Pergunta cotidiana — consulta sem debate                           | `tests/integration/conversation/test_orchestrator_smoke.py::test_orchestrator_happy_path_cache_miss` + `test_orchestrator_cache_hit_skips_turn1` | OK     | Cobre `chat → dispatcher → tool → resposta`. Tool layer per-grupo em `tests/integration/tools/test_tools_*.py`.                    |
| §9.4   | Avaliação de compra — debate multi-agente                          | (delegado para feature 72 — `tests/integration/debate/test_matrix.py`)              | OK     | Cobertura dedicada em `tests/integration/debate/test_round_*.py`, `test_debate_graph.py`, `test_debate_service_pause_resume.py`.   |
| §9.5   | Job proativo das 08h — alertas matinais                            | `tests/integration/scheduler/test_morning_evening_jobs.py` + `tests/integration/alerts/test_alert_history_dedup.py` | OK     | Job tick → catalog rules → `alert_history` dedup → `bot.send_message` capturado. 15 testes de dedup.                                |
| §9.6   | Marcar pagamento via chat                                          | `tests/integration/tools/test_tools_expenses.py` (24 testes incluindo `mark_expense_paid`) + `test_orchestrator_smoke.py` | OK     | Tool layer ponta-a-ponta com persist + envelope.                                                                                  |
| §9.7   | Correção de classificação                                          | `tests/integration/tools/test_correct_transaction_category.py` (8 testes)            | OK     | Tool layer + `transaction_category_cache` com `source = user_correction`. Cache few-shot em `tests/integration/classification/test_few_shot_classifier.py`. |
| §9.8   | Entrada por áudio                                                  | `tests/unit/bot/test_voice_handler.py` + `tests/integration/conversation/test_orchestrator_audio_confirmation.py` (3 testes) | OK     | STT mockado → texto injetado no orchestrator. faster-whisper coberto unit em `tests/unit/audio/test_transcriber.py`.              |

---

## Notas de design da auditoria

- **Padrão "vá o quão raso for útil"** (PRD §7.6.4) é aplicado consistentemente: integration tests invocam services / handlers diretamente quando a camada de transporte (Update do `python-telegram-bot`) não traz cobertura adicional. Tests específicos da camada bot ficam em `tests/integration/bot/test_*.py`.
- **§9.1 / §9.2** estão divididos em: parser (`tests/integration/ingestion/`), persistência da slice (`tests/integration/cards/`, `tests/integration/expenses/`), bot file dispatch (`tests/integration/bot/test_file_handler.py`). Não há um teste único que percorra `Telegram update → parser → persist` — a decomposição fica equivalente em cobertura porque cada camada é determinística e a fronteira é testada nos dois lados.
- **§9.4** tem matriz dedicada na feature 72 — não duplicamos aqui.
- **`tests/_helpers/`** (feature 70) está disponível pra novos flow tests; nenhum dos legados foi reescrito.

---

## Como manter

- Ao adicionar um fluxo novo ao PRD §9, **adicionar uma linha aqui** identificando o test canônico (existente ou novo).
- Ao remover um teste citado nesta tabela, atualizar a linha ou substituir por outro que cubra o §.
- Auditoria não é frequente — só rever quando PRD §9 mudar ou quando integration tests forem reorganizados.
