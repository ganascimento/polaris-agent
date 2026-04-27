# Tasks — Polaris

> Quebra de implementação por fase. Cada tarefa será **refinada** (escopo, critérios de aceite, dependências) antes de virar código.
>
> Referência principal: [`prd.md`](./prd.md). Schema do banco: [`schema.md`](./schema.md). Catálogo de tools: [`tools.md`](./tools.md).

---

## Fase 1 — MVP

**Objetivo:** usuário consegue subir planilha + fatura + extrato, conversar com o bot pra consultar e corrigir dados, receber alertas matinais, e disparar debate em decisões importantes. Tudo single-user, self-hosted, em um container.

### 1.0. Infra base

- [ ] Estrutura do projeto Python (`pyproject.toml`, módulos por área)
- [ ] `Dockerfile` + `docker-compose.yml` ([§7.5.1](./prd.md#751-distribuição-via-imagem-docker))
- [ ] `.env.example` versionado com todas as envs documentadas; `.env` no `.gitignore`; carregamento via `python-dotenv` em dev local
- [ ] SQLite + SQLAlchemy 2.x + Alembic; migration inicial com schema de [`schema.md`](./schema.md)
- [ ] Helper de upsert (`insert().on_conflict_do_update()`) por chave única — padrão obrigatório em "criar-ou-atualizar" pra evitar `SELECT + INSERT/UPDATE`. Ver nota em [`schema.md`](./schema.md#chaves-únicas-constraints)
- [ ] `loguru` com rotação diária + redação de segredos ([§7.5.4](./prd.md#754-persistência-e-migrations))
- [ ] `lnav` instalado no container
- [ ] `poppler-utils` instalado no container (necessário pro `pdftotext` — extração e detecção de PDF-imagem)
- [ ] Entrypoint da CLI `polaris`
- [ ] Auto-migrate no startup + backup pré-migrate; opt-out via `SKIP_AUTO_MIGRATE`

### 1.1. Telegram + LLM básico

- [ ] Bot Telegram via long-polling ([§7.5.5](./prd.md#755-telegram-via-long-polling))
- [ ] Gateway de autorização por `telegram_user_id` ([§7.5.3](./prd.md#753-controle-de-acesso-em-runtime))
- [ ] **Modo bootstrap de autorização:** quando `AUTHORIZED_TELEGRAM_IDS` está vazio, gateway loga o `telegram_user_id` de cada mensagem recebida com prefixo `[BOOTSTRAP]` (sem autorizar) — usuário lê o log, copia o ID, atualiza env, restart ([§7.5.3](./prd.md#753-controle-de-acesso-em-runtime))
- [ ] Documentação de setup inicial em README: criar bot no `@BotFather`, obter `TELEGRAM_BOT_TOKEN`, descobrir `telegram_user_id` via modo bootstrap
- [ ] Wrapper `get_llm(provider, model, api_key)` cobrindo OpenAI / Anthropic / Gemini ([§7.2](./prd.md#72-stack-técnica))
- [ ] Registro de toda chamada em `llm_usage`
- [ ] Tabela de preços `(provider, model)` → `cost_estimate`
- [ ] Cache em memória + gate de orçamento mensal ([§7.5.9](./prd.md#759-controle-de-orçamento-de-llm))
- [ ] Persistência da config do LLM em `llm_config` (singleton)
- [ ] Helper de structured output com retry policy: validação de schema → re-prompt com erro até 2 retries → falha amigável + linha em `llm_usage.error`
- [ ] Validação por provider: testar `with_structured_output` em OpenAI, Anthropic, Gemini com os schemas do debate ([§6.4.1](./prd.md#641-mensagem-estruturada-json-com-schema)) e dos parsers
- [ ] CLI: `users add/remove/list`, `llm show/set-provider/set-model/set-key/test`, `config show`
- [ ] Persistência e precedência CLI > env ([§7.5.6.7](./prd.md#7567-persistência-e-precedência-de-configuração))

### 1.2. Ingestão de dados

**Parsing**

- [ ] Classificador de arquivo recebido (planilha vs. fatura vs. extrato vs. desconhecido) + detecção de PDF-imagem com erro amigável antes de enviar ao LLM ([§5.1.6](./prd.md#516-classificação-e-roteamento-do-arquivo-recebido))
- [ ] Parser de planilha de gastos fixos (extração estruturada) ([§5.1.1](./prd.md#511-entrada-de-gastos-fixos--lista-mestra))
- [ ] Parser de fatura de cartão (extração estruturada) ([§5.1.5](./prd.md#515-fatura-do-cartão-de-crédito))
- [ ] Parser de extrato bancário (extração estruturada) ([§5.1.4](./prd.md#514-extrato-bancário))
- [ ] Modelar tabela de transação bancária (gap em [`schema.md`](./schema.md))

**Matching e persistência**

- [ ] Carga **delta** da planilha contra `fixed_expense_template` (criar/atualizar/marcar inativo); match por embeddings semânticos sobre descrição ([§5.1.1](./prd.md#511-entrada-de-gastos-fixos--lista-mestra)); ambíguo → pergunta no chat
- [ ] Matching de parcelas de fatura contra `credit_card_purchase` existente via `(description, installments_total, card_id)` para não duplicar compra original
- [ ] Matching de linhas de extrato contra `fixed_expense_entry` em aberto (marcar `paid_at`) e deduplicação contra transações já ingeridas
- [ ] UX de confirmação no chat para itens ambíguos (botões inline; usuário escolhe match/duplicata/categoria)
- [ ] Registro em `ingestion_log` com status (sucesso/parcial/falha) e métricas (processadas, ambíguas, rejeitadas)

> Classificação de **categoria** das transações novas roda no classificador da [1.3](#13-classificação-automática) — parser entrega linhas, classificador decide categoria antes de persistir.

**Materialização mensal**

- [ ] Job materializa `fixed_expense_template` em `fixed_expense_entry` no início do ciclo ([§5.1.2](./prd.md#512-ciclo-mensal--materialização-automática))

### 1.3. Classificação automática

- [ ] Taxonomia ([§5.2.1](./prd.md#521-taxonomia)) como enum/tabela
- [ ] Classificador de transação via LLM com structured output
- [ ] Cache de classificação em `transaction_category_cache` (descrição normalizada → categoria + source `llm`/`user_correction`); hit pula chamada LLM
- [ ] Few-shot a partir das últimas K correções `user_correction` injetadas no prompt do classificador
- [ ] Atribuição de `subscription_subcategory` (enum nullable) em `fixed_expense_template` e `credit_card_purchase` — classificador decide se a transação é assinatura e qual subcategoria

### 1.4. Interface conversacional

- [ ] Function calling + estratégia de carregamento por grupos ([`tools.md`](./tools.md))
- [ ] Grupo de tools de **consulta financeira** (saldo, alertas, vencimentos, uso/custo de LLM no mês)
- [ ] Grupo de tools de **gestão de estado** (marcar pagamento, corrigir categoria, cadastrar cartão direto via chat)
- [ ] `conversation_session` com TTLs ([§5.6.5](./prd.md#565-estado-da-conversa-e-continuidade))
- [ ] Cache do grupo de tools em `conversation_session.state_payload` — reset ao voltar pro `idle` ou TTL de 30min ([§5.6.1](./prd.md#561-linguagem-natural--function-calling))
- [ ] i18n base; CLI `locale show/set` ([§5.6.4](./prd.md#564-localização-i18n))
- [ ] Cobertura dos fluxos [§9.1](./prd.md#91-onboarding-inicial--primeiro-upload-da-planilha), [§9.2](./prd.md#92-ingestão-recorrente--fatura-ou-extrato-mensal), [§9.3](./prd.md#93-pergunta-cotidiana--consulta-direta-sem-debate), [§9.6](./prd.md#96-marcar-pagamento-via-chat--comando-conversacional-sem-arquivo), [§9.7](./prd.md#97-correção-de-classificação--feedback-loop-pro-classificador)

### 1.5. Áudio (entrada por voz)

- [ ] Integração `faster-whisper` (download do modelo, transcrição local) ([§5.6.2](./prd.md#562-entrada-por-áudio))
- [ ] Handler de `voice`/`audio` no Telegram → transcrição → injeção como mensagem
- [ ] Env `STT_MODEL_SIZE` controlando o modelo
- [ ] Cobertura do fluxo [§9.8](./prd.md#98-entrada-por-áudio--voz-em-vez-de-texto)

### 1.6. Alertas (jobs proativos)

- [ ] Scheduler in-process (APScheduler ou similar)
- [ ] Bootstrap pré-popula `alert_config` no first-run com 1 linha por alerta do catálogo (defaults de [§5.4.3](./prd.md#543-configuração-pelo-usuário))
- [ ] Catálogo de alertas determinísticos ([§5.4.2](./prd.md#542-catálogo-de-alertas))
- [ ] `alert_formatter` LLM opcional pra texto natural
- [ ] Jobs 08h e 20h ([§5.4.1](./prd.md#541-arquitetura-baseada-em-jobs-agendados))
- [ ] Job diário de fechamento de fatura: percorre `credit_card_invoice` com `status = draft` e fecha onde `closing_date <= today` ([§5.1.5](./prd.md#515-fatura-do-cartão-de-crédito))
- [ ] **Job de cleanup a cada 5min** ([§5.4.1](./prd.md#541-arquitetura-baseada-em-jobs-agendados)): varre `conversation_session` e `debate_session` expiradas; pra estados com ação pendente (awaiting_*), notifica usuário no Telegram e reseta `state`; pra debate timeout, marca como `abandoned`
- [ ] Persistir alertas disparados em `alert_history` (dedup via `(alert_id, dedup_key)`) e popular `notified_at` ao enviar pro Telegram
- [ ] Cobertura do fluxo [§9.5](./prd.md#95-job-proativo-das-08h--alertas-matinais)

### 1.7. Debate multi-agente

- [ ] Snapshot do estado financeiro pra debate ([§6.4](./prd.md#64-protocolo-de-debate))
- [ ] Contrato mínimo do snapshot: `decision_request`, `cashflow_projection`, `emergency_reserve`, `spending_patterns`, `credit_card_commitments`, `market_assumptions`, `data_quality`, `user_supplied_context`
- [ ] 3 agentes: Conservador, Qualidade de Vida, Investimentos ([§6.2](./prd.md#62-agentes))
- [ ] Schema da mensagem estruturada do debate ([§6.4.1](./prd.md#641-mensagem-estruturada-json-com-schema))
- [ ] Validação do schema do agente: `data_used` obrigatório, `confidence`, `conditions` obrigatório em `conditional`, `missing_info` obrigatório em `need_info`, `responds_to` obrigatório em R2/R3
- [ ] Rodada 1 (3 agentes em paralelo)
- [ ] Rodada 2 (com `responds_to`)
- [ ] R3 condicional: dispara apenas quando há mudança de stance em R2 + refutação pendente
- [ ] Agregação de `need_info`: 2+ agentes pedindo o mesmo dado → pausa debate; 1 agente → segue com caveat
- [ ] Pausa e retomada do debate via LangGraph checkpointer + SQLite; retomada após resposta horas depois e após restart do container
- [ ] Juiz determinístico com limiares iniciais parametrizáveis ([§6.3](./prd.md#63-juiz-determinístico-síntese-e-ponderação)); sem 4º agente LLM decisor no MVP
- [ ] Formatter LLM com contrato de imutabilidade: não pode alterar `recommendation`, `confidence`, `weights_applied` ou `caveats`
- [ ] Deadline global de 150s por operação de chat; timeouts menores por chamada de agente (R1/R2/R3/formatter); sem retry em timeout
- [ ] Casos degenerados: snapshot pobre, todos concordam em R1, todos pedem a mesma informação, usuário não responde, agente malformado, agente timeout
- [ ] Tabela `market_rate` populada com defaults no bootstrap; tool `update_market_rate` (chat) + comando `polaris market set <key> <value>` (CLI) — alimenta agente Investimentos ([§6.2.3](./prd.md#623-investimentos--mercado))
- [ ] Formatter pt-BR
- [ ] Persistência completa em `debate_session`
- [ ] Cobertura do fluxo [§9.4](./prd.md#94-avaliação-de-compra--debate-multi-agente)

### 1.8. Observabilidade

- [ ] CLI `stats` (sumário, `--month`, `--by-role`, `--by-model`, `budget`, `errors`)
- [ ] CLI `logs view/tail/path`
- [ ] CLI `db migrate/rollback/backup/restore`

### 1.9. Testes

- [ ] Fixture `integration_db` (SQLite efêmero + Alembic) ([§7.6.3](./prd.md#763-setup-de-integration-test--sqlite-efêmero))
- [ ] `respx` em modo strict; helpers de mock determinístico de LLM
- [ ] Pelo menos 1 integration test por fluxo do [§9](./prd.md#9-fluxos--casos-de-uso)
- [ ] Matriz de integration tests do debate: caminho feliz R1+R2, R3 condicional, `need_info` com pausa/retomada, retomada após restart simulado, agente malformado, timeout, budget gate, snapshot pobre, formatter tentando alterar veredito
- [ ] Unit tests do juiz determinístico cobrindo pesos, limiares, descarte de mensagens sem `data_used`, resolução de `conditional` e geração de caveats
- [ ] CI rodando unit + integration em todo PR
