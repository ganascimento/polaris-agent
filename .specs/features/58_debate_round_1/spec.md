# Feature 58 — debate_round_1

## Objetivo

Implementar a **R1 (paralela)** do protocolo de debate ([PRD §6.4.2](../../prd.md#642-ordem-das-rodadas)): dispatcher que recebe os 3 agentes (`ConservativeAgent`, `QualityOfLifeAgent`, `InvestmentsAgent`), o `Snapshot` materializado e produz **3 `AgentMessage`** (uma por agente, todas em `round=1`) executadas **em paralelo, isoladas** — nenhum agente vê a resposta dos outros em R1.

Tratamento robusto de casos degenerados ([PRD §6.4.6](../../prd.md#646-casos-degenerados-comportamento-esperado)): mensagem malformada (raise `AgentMessageInvalidError`) ou exceção arbitrária por agente é **descartada com log `WARNING`**, não propaga; R1 retorna apenas as mensagens válidas (mínimo 0, máximo 3). O orquestrador de turno (escopo da feature 65) decide se prossegue ou aborta com base no caller.

Persiste o resultado em `debate_session.r1_messages` via `DebateSessionRepository.save`. Esta feature **destrava** features 59 (R2 sequencial) e 61 (need_info aggregation por R1).

---

## Referência nos Specs

- prd.md: §6.4.1 (schema da mensagem, 705–745), §6.4.2 (R1 paralela — "evita ancoragem", 746–766), §6.4.3 (visibilidade R1 = só snapshot, 767–776), §6.4.6 (mensagem malformada → descarta; agente timeout → mesmo tratamento; **sem retry**, 799–809)
- schema.md: `debate_session.r1_messages` (JSON array de dicts produzidos por `AgentMessageMapper.to_json`)
- tools.md: nenhuma — R1 é interna do orquestrador, não invocável por LLM
- use_cases.md: §6 ("R1 paralela (3 agentes isolados)", "Casos degenerados — agente malformado")

---

## Arquivos Envolvidos

**Criar:**

- `polaris/debate/domain/services/round_1.py`:
  - `@dataclass(frozen=True) class Round1Result`: `messages: tuple[AgentMessage, ...]`, `failures: tuple[Round1Failure, ...]`.
  - `@dataclass(frozen=True) class Round1Failure`: `agent: AgentName`, `reason: Literal["invalid", "exception"]`, `detail: str`.
  - `class Round1Runner` (domain service):
    - `__init__(self, *, agents: tuple[BaseAgent, ...])` — valida que `len(agents) == 3` e que os `agent_name` cobrem `{conservative, quality_of_life, investments}` (raise `Round1ConfigError` em outro caso). **Não** valida ordem (R1 é paralela).
    - `run(self, *, snapshot: Snapshot, deadline_s: float = 45.0) -> Round1Result` — dispara as 3 chamadas concorrentemente via `concurrent.futures.ThreadPoolExecutor(max_workers=3)`, cada uma com `AgentVisibility(round=1)`. Coleta resultados; agente que levantar `AgentMessageInvalidError` ou `Exception` vira `Round1Failure` (loga `WARNING` com `agent_name` + `reason`); demais retornam `AgentMessage`. **Sem retry**.
- `polaris/debate/domain/exceptions.py` (modificar): adicionar `Round1ConfigError(Exception)`.
- `polaris/debate/service.py` (modificar): adicionar `class DebateService` (ou estender existente — escopo é o que a service expõe pra controller; ver Tasks):
  - `class DebateService` com `__init__(self, session: Session)` instanciando `DebateSessionRepository`.
  - `run_round_1(self, *, debate_id: str, agents: tuple[BaseAgent, ...]) -> Round1Result` — carrega `DebateSession` via repository, instancia `Round1Runner(agents=agents)`, executa `runner.run(snapshot=debate.snapshot)`, persiste `result.messages` (serialize via `AgentMessageMapper.to_json`) em `debate.r1_messages` e salva. Retorna `Round1Result` (mensagens domínio + failures pra caller).
- `tests/integration/debate/test_round_1.py` — cobertura conforme critérios abaixo.

**Modificar:**

- `polaris/debate/__init__.py` — re-exportar `Round1Runner`, `Round1Result`, `Round1Failure`, `Round1ConfigError`, `DebateService`.
- `polaris/debate/domain/services/__init__.py` (se existir) — sem mudança obrigatória.

---

## Critérios de Aceitação

**Round1Runner — domain:**

- [ ] `Round1Runner.__init__` levanta `Round1ConfigError` quando `len(agents) != 3` ou quando os `agent_name` não cobrem exatamente `{conservative, quality_of_life, investments}` (sem duplicatas).
- [ ] `Round1Runner.run` chama `agent.decide(snapshot=..., visibility=AgentVisibility(round=1), deadline_s=...)` para cada agente. Visibility é `AgentVisibility(round=1)` puro — `r1_messages = ()`, `r2_messages = ()`, `r2_partial_in_round = ()`.
- [ ] Execução é **concorrente** — verifica via fixture: 3 agentes `time.sleep(0.5)` no `decide`; `Round1Runner.run` total < 1.0s (paralelo, não 1.5s sequencial).
- [ ] Agente que levanta `AgentMessageInvalidError` produz `Round1Failure(agent=..., reason="invalid", detail=str(exc))`; demais agentes ainda retornam mensagens válidas.
- [ ] Agente que levanta `Exception` qualquer (ex.: `RuntimeError`) produz `Round1Failure(reason="exception")`; **nenhuma exceção propaga**.
- [ ] Cada falha emite log `WARNING` com `agent_name` + `reason` + `detail`. Sucessos não logam (silêncio é o caminho feliz).
- [ ] **Sem retry** em falha — uma chamada lenta já ameaça o teto de 150s ([§6.4.6](../../prd.md#646-casos-degenerados-comportamento-esperado)).
- [ ] Ordem das mensagens em `Round1Result.messages` é **estável** (alfabética por `agent.value`: `conservative`, `investments`, `quality_of_life`) — independe da ordem de retorno do executor. Justificativa: persistência reproduzível, comparação determinística em testes.

**DebateService.run_round_1 — application:**

- [ ] Carrega `DebateSession` via `DebateSessionRepository.load`; raise `ValueError` se não encontrar.
- [ ] Persiste `result.messages` em `debate.r1_messages` como `list[dict]` via `AgentMessageMapper.to_json`. Não escreve `r1_messages = []` quando todos os 3 falharem — escreve `[]` mesmo (lista vazia, JSON `[]`); caller decide o que fazer.
- [ ] **Não** chama `session.commit()` — convenção DDD (commit fica no entrypoint).
- [ ] **Não** instancia agentes internamente — recebe via parâmetro `agents` (testabilidade + DI).
- [ ] `failures` é retornado mas não persistido em `debate_session` no MVP (caveat de "resposta parcial" é responsabilidade do juiz determinístico, feature 63).

**Persistência:**

- [ ] Após `run_round_1`, `debate.r1_messages` round-trips via `repository.load` → `Snapshot/AgentMessageMapper.from_json` reconstrói `AgentMessage` com igualdade estrutural (3 campos `agent`, `round`, `stance` preservados; `data_used` preservado).
- [ ] `debate.updated_at` é atualizado via `repository.save`.

**Testes (LLM mockado conforme pattern de `notes.md`):**

- [ ] `test_runs_three_agents_in_parallel` — verifica concorrência (3 sleeps de 0.5s; total < 1.0s).
- [ ] `test_returns_messages_in_alphabetical_agent_order`.
- [ ] `test_invalid_message_becomes_failure_not_propagated` — `ConservativeAgent.decide` levanta `AgentMessageInvalidError`; result tem 2 messages + 1 failure(reason="invalid"); WARNING logado.
- [ ] `test_arbitrary_exception_becomes_failure_not_propagated` — `RuntimeError` no agente; failure(reason="exception").
- [ ] `test_all_three_failing_returns_empty_messages_with_three_failures`.
- [ ] `test_visibility_is_round_1_with_no_prior_messages` — fake agent grava `visibility` recebida; assert `visibility.round == 1` e `r1_messages == ()`, `r2_messages == ()`, `r2_partial_in_round == ()`.
- [ ] `test_config_error_when_wrong_agent_count` — `Round1Runner(agents=(c, q))` → `Round1ConfigError`.
- [ ] `test_config_error_on_duplicate_agents` — passa 2 ConservativeAgent → `Round1ConfigError`.
- [ ] `test_no_retry_on_invalid` — fake agente que conta chamadas; mock retorna inválido; `decide` chamado **uma única vez**.
- [ ] `test_run_round_1_persists_to_debate_session` — cria debate via fixture, dispara `run_round_1`, recarrega, verifica `r1_messages` tem 3 dicts com `agent`/`round`/`stance` esperados.
- [ ] `test_run_round_1_persists_empty_when_all_fail`.
- [ ] LLM **nunca** chamado de verdade — `BaseAgent.decide` é fakeado via subclasse de teste (não patch de `structured_output` aqui — testes de R1 testam o **runner**, não o agente).

---

## Fora do Escopo

- R2 sequencial (Conservador → QoL → Investimentos) — feature 59.
- R3 condicional (mudança de stance + refute) — feature 60.
- `need_info` aggregation entre rodadas (pausa do debate, pergunta no chat) — feature 61.
- Checkpointer LangGraph + retomada após restart — feature 62.
- Juiz determinístico (consome `r1_messages` + `r2_messages` para gerar veredito) — feature 63.
- Formatter LLM — feature 64.
- Deadline global de 150s + timeouts por chamada — feature 65 (esta feature aceita `deadline_s` mas não enforça).
- Caveat de "resposta parcial" no veredito quando há failures em R1 — feature 63.
- Persistência de `failures` em coluna nova de `debate_session` — fora do MVP; basta o log `WARNING`.
- Escolha do executor (ThreadPoolExecutor vs asyncio) — fixado em ThreadPoolExecutor por simplicidade; `BaseAgent.decide` é síncrono.
