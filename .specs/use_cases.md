# Use Cases — Polaris

> Inventário de cenários do ponto de vista do usuário/operador. **Marca confirma cobertura nas [tasks](./tasks.md).** Itens sem marca são gaps que precisam de task explícita.
>
> Granularidade: cenário concreto que produz valor visível. Detalhes de implementação ficam nas tasks.
>
> **Áudio == chat:** todo caso de uso conversacional listado abaixo funciona via **texto OU áudio** automaticamente. O STT é uma camada de entrada antes do orquestrador ([§5.6.2](./prd.md#562-entrada-por-áudio)) — não há código específico por feature. Por isso a maioria dos itens não menciona áudio explicitamente; está implícito.

---

## 1. Setup inicial

- [x] Criar bot no `@BotFather` e obter `TELEGRAM_BOT_TOKEN` (documentado na [1.1](./tasks.md#11-telegram--llm-básico))
- [x] Descobrir `telegram_user_id` via **modo bootstrap** (gateway loga ID quando lista vazia)
- [x] Configurar `LLM_API_KEY`, `LLM_PROVIDER` via env no bootstrap
- [x] Configurar `LOCALE` (`pt-BR` default ou `en-US`) via env
- [x] Configurar `LLM_MONTHLY_BUDGET_USD` (default `5`) via env
- [x] Auto-migrate no startup com backup pré-migrate
- [x] Dev local com `.env` + `python-dotenv`
- [x] Adicionar 2º device autorizado via CLI (`polaris users add`)

## 2. Cadastro inicial de dados

- [x] Upload da **planilha de gastos fixos** pela primeira vez (bootstrap do `fixed_expense_template`)
- [x] Adicionar gasto fixo via chat (`"aluguel 2500 vence dia 10"`)
- [x] Adicionar gasto fixo via **áudio** (transcrição local → mesmo fluxo do texto)
- [x] Adicionar **gasto pontual** via chat (`"vou pagar IPVA 850 dia 25"` → entry sem template)
- [x] Bootstrap pré-popula `market_rate` com defaults (CDI, Selic, inflação, benchmark)
- [x] Bootstrap pré-popula `alert_config` com 1 linha por alerta do catálogo
- [x] Cadastrar cartão **direto via chat** (`"tenho um Nubank final 1234"`) via tool no grupo de gestão de estado

## 3. Ingestão recorrente

- [x] Upload de **fatura de cartão** (PDF do app do banco)
- [x] Upload de **extrato bancário** (CSV/PDF do app do banco)
- [x] **Auto-detecção do cartão** pelos últimos 4 dígitos
- [x] Fallback: bot pergunta no chat com texto livre se cartão não detectado
- [x] **Auto-identificação do banco** no extrato; fallback no chat se não identificar
- [x] Rejeição amigável de **PDF-imagem** (heurística via `pdftotext`)
- [x] Fatura nasce como `draft`; **auto-fechamento** pelo job diário quando `closing_date <= today`
- [x] Re-upload de fatura `draft` consolida (merge + dedup)
- [x] Fatura `closed` ainda aceita merge retroativo (estornos, lançamentos atrasados)
- [x] **Carga delta** da planilha (criar / atualizar / marcar inativo) via embeddings semânticos
- [x] **Matching de parcelas de fatura** → `credit_card_purchase` (normalização + embeddings; ambíguo → pergunta)
- [x] Match automático de **débito do extrato** → `fixed_expense_entry` em aberto → marca `paid_at`
- [x] Materialização mensal (`fixed_expense_template` → `fixed_expense_entry`) no dia 1
- [x] Confirmação no chat de itens ambíguos (botões inline)
- [x] Registro em `ingestion_log` com status e métricas

## 4. Classificação automática

- [x] Classificação de transação por LLM com structured output
- [x] **Cache hit**: descrição já vista → categoria sem LLM
- [x] **Correção do usuário** (`"isso é transporte, não lazer"`) atualiza categoria + cache
- [x] **Few-shot** a partir das últimas K correções injetadas no prompt do classificador
- [x] Atribuição de `subscription_subcategory` (streaming, gym, saas, news, app_subscription, other)
- [x] Categoria ambígua → pergunta no chat (princípio §5.6)

## 5. Conversação cotidiana

- [x] `"qual meu saldo projetado?"` (consulta sem debate)
- [x] `"quais alertas ativos?"`
- [x] `"detalha gastos do dia 12/04"`
- [x] `"quanto gastei em alimentação esse mês?"`
- [x] `"quais contas vencem essa semana?"`
- [x] `"paguei o aluguel"` → marca `paid_at` no entry
- [x] `"esse mês a escola subiu pra 1300, mês que vem volta"` → atualiza só a entry
- [x] `"agora a escola é 1300 todo mês"` → atualiza o template
- [x] `"remove a academia"` → marca template como inativo
- [x] `"quitei o financiamento"` → marca template `long_term` como inativo
- [x] Pergunta via **áudio** (mesma rota do texto após transcrição)
- [x] **Em transcrição de baixa confiança**, bot confirma o que entendeu antes de agir
- [x] `"quanto gastei de LLM esse mês?"` via chat (tool dedicada no grupo de consulta financeira, mesma fonte do `polaris stats`)

## 6. Decisões importantes (3 agentes + juiz determinístico)

- [x] `"posso comprar X em Y parcelas?"` → snapshot + R1 + R2 + juiz determinístico
- [x] R1 paralela (3 agentes isolados)
- [x] R2 sequencial com `responds_to` (Conservador → QoL → Investimentos)
- [x] R3 condicional (mudança de stance + refute)
- [x] Juiz determinístico com limiares parametrizáveis (sem 4º agente LLM decisor)
- [x] Contrato mínimo do snapshot: fluxo de caixa, reserva, padrões de gasto, parcelas futuras, taxas de mercado e qualidade dos dados
- [x] `confidence` obrigatório por agente e no veredito final
- [x] Stance `conditional` (resolvível com snapshot) vs. `need_info` (precisa input do usuário)
- [x] Pausa do debate em `need_info` agregado por ≥ 2 agentes; pergunta no chat
- [x] **Retomada do debate horas depois** (LangGraph checkpointer + SQLite)
- [x] **Deadline global 150s por operação de chat**, com timeouts menores por chamada de agente; falha amigável direta se estourar
- [x] Casos degenerados (snapshot pobre, todos concordam em R1, agente malformado)
- [x] Formatter final reformata a decisão em prosa amigável sem alterar `recommendation`, `confidence`, `weights_applied` ou `caveats`

## 7. Alertas proativos

- [x] Job das **08h** (contas do dia, projeção do mês)
- [x] Job das **20h** (consolidação, padrões, transações do dia)
- [x] **Job diário de fechamento** de fatura (`status = draft` e `closing_date <= today` → `closed`)
- [x] **Job de cleanup das sessões expiradas** (a cada 5min) — varre `conversation_session` e `debate_session`, notifica usuário sobre estado pendente e reseta state ou marca debate como `abandoned`
- [x] Catálogo: contas vencendo hoje
- [x] Catálogo: projeção de fechamento do mês
- [x] Catálogo: conta vencida e não paga
- [x] Catálogo: fatura acima da média
- [x] Catálogo: categoria estourando o padrão
- [x] Catálogo: lazer zerado há N semanas
- [x] Catálogo: assinatura nova detectada
- [x] Catálogo: excesso de assinaturas em uma subcategoria (UNION template + purchase)
- [x] Catálogo: parcela termina neste mês → liberação no próximo
- [x] Catálogo: sobra consistente há N meses
- [x] Catálogo: compromisso de longo prazo terminando
- [x] Catálogo: fatura fechou
- [x] Persistência em `alert_history` com `dedup_key` (impede repetição entre janelas)
- [x] **Formatter LLM opcional** pra texto natural amigável
- [x] Ligar/desligar alerta via chat (`"desativa o alerta de lazer zerado"`)
- [x] Ajustar threshold de alerta via chat

## 8. Detecção de padrões

- [x] Insight: **categoria acima da média** (>30% sobre últimos 3 meses)
- [x] Insight: **concentração no fim do mês** (>60% após dia 20)
- [x] Insight: **subida sustentada** (3 meses seguidos crescendo)

## 9. Administração via CLI

- [x] `polaris users add/remove/list`
- [x] `polaris llm show/set-provider/set-model/set-key/test`
- [x] `polaris locale show/set`
- [x] `polaris config show`
- [x] `polaris stats` (sumário, `--month`, `--by-role`, `--by-model`, `budget`, `errors`)
- [x] `polaris logs view/tail/path` (TUI via `lnav`)
- [x] `polaris db migrate/rollback/backup/restore`
- [x] `polaris market set <key> <value>` (taxas macro do agente Investimentos)

## 10. Observabilidade & controle de custo

- [x] Toda chamada LLM gera linha em `llm_usage` (sucesso ou falha)
- [x] **Cache em memória** do gasto mensal acumulado (TTL 1h, atualização incremental)
- [x] **Gate de orçamento** bloqueia chamada se cache > teto
- [x] Mensagem amigável ao usuário quando bloqueado (informa teto, gasto, reset)
- [x] Operações sem LLM (CLI, leitura de banco, jobs determinísticos) continuam funcionando
- [x] Override do orçamento via env + restart
- [x] CI falha se algum teste tentar chamar LLM de verdade (respx strict)

## 11. Robustez

- [x] **Long-polling outbound** (zero portas expostas, sem URL pública)
- [x] Gateway de autorização rejeita outsider sem custo de token
- [x] Auto-migrate no startup + backup pré-migrate (10 mais recentes)
- [x] Restore manual de backup via CLI
- [x] `loguru` com rotação diária + redação de segredos
- [x] Helper de **upsert** (`on_conflict_do_update`) padrão em "criar-ou-atualizar"
- [x] Falha de provider LLM → linha em `llm_usage.error` + falha amigável
- [x] Validação de schema em structured output → 2 retries com re-prompt → falha registrada
- [x] Gate vs. comportamento desconectado: jobs determinísticos rodam mesmo sem LLM disponível

## 12. Localização (i18n)

- [x] Default `pt-BR`; alternativa `en-US`
- [x] Strings traduzíveis em camadas: nomes de categoria + templates de alerta + mensagens canônicas
- [x] Logs, prompts do LLM e output da CLI **não traduzidos** (hardcoded)
- [x] Texto dinâmico do debate gerado em pt-BR; formatter i18n vira identidade quando `LOCALE = pt-BR`

---

> **Status:** todos os cenários cobertos pelas tasks atuais. Use cases novos que aparecerem durante a implementação entram aqui pra cruzar com as tasks.
