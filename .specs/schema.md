# Schema do banco — Polaris

> Fonte de verdade do modelo de dados. Toda alteração de schema é refletida **aqui** e em uma migration Alembic correspondente.
>
> Referenciado pelo [PRD §7.3](./prd.md#73-modelo-de-dados).

O modelo segue o padrão **master + materialização**: a "lista mestra" de gastos fixos vive em `fixed_expense_template` (durável, atualizada por planilha/chat). Um **job mensal** materializa essa lista em `fixed_expense_entry` (uma linha por gasto por mês, com status de pagamento). Compromissos multi-mês (financiamentos, escola) têm metadados em `long_term_commitment`. Faturas e compras de cartão têm modelo separado, agregando parcelas por compra original (chave da previsão de liberação de custo).

Todos os campos monetários usam o nome **`value`** (e variações como `default_value`, `total_value`, `monthly_value`) — em vez do mais genérico `amount`.

---

## Visão geral das entidades

| Entidade                                                              | Tipo            | Propósito                                                              |
| --------------------------------------------------------------------- | --------------- | ---------------------------------------------------------------------- |
| [`fixed_expense_template`](#fixed_expense_template)                   | Persistente     | Lista mestra de gastos fixos (carga da planilha + edição via chat)     |
| [`fixed_expense_entry`](#fixed_expense_entry)                         | Mensal          | Materialização mensal de cada gasto fixo, com status de pagamento      |
| [`long_term_commitment`](#long_term_commitment)                       | Persistente     | Compromisso multi-mês (financiamento, escola, etc.) — metadados        |
| [`ingestion_log`](#ingestion_log)                                     | Auditoria       | Histórico de execuções do parser LLM                                   |
| [`credit_card`](#credit_card)                                         | Persistente     | Cartões cadastrados                                                    |
| [`credit_card_invoice`](#credit_card_invoice)                         | Mensal          | Cabeçalho de fatura ingerida                                           |
| [`credit_card_purchase`](#credit_card_purchase)                       | Persistente     | Compra original (agrega parcelas — chave da previsão futura)           |
| [`credit_card_invoice_line`](#credit_card_invoice_line)               | Mensal          | Linha de fatura ligada a uma compra                                    |
| [`conversation_session`](#conversation_session)                       | Efêmero         | Estado da conversa no Telegram (sliding window, máquina de estado)     |
| [`authorized_user`](#authorized_user)                                 | Persistente     | Lista de `telegram_user_id` autorizados via CLI                         |
| [`debate_session`](#debate_session)                                   | Durável         | Estado de debate em andamento ou pausado aguardando resposta           |
| [`bank_transaction`](#bank_transaction)                               | Persistente     | Movimentações da conta bancária (linhas do extrato)                    |
| [`alert_config`](#alert_config)                                       | Persistente     | Configuração por alerta do catálogo (liga/desliga + thresholds)        |
| [`alert_history`](#alert_history)                                     | Auditoria       | Histórico de alertas disparados (dedup + log de notificação)           |
| [`transaction_category_cache`](#transaction_category_cache)           | Persistente     | Cache descrição → categoria (LLM e correções do usuário, unificadas)   |
| [`market_rate`](#market_rate)                                         | Persistente     | Taxas macro estáticas (CDI, Selic, inflação) usadas pelo agente Investimentos |
| [`llm_config`](#llm_config)                                           | Persistente     | Singleton — provider/modelo/API key ativos                             |
| [`llm_usage`](#llm_usage)                                             | Auditoria       | Registro de cada chamada LLM (tokens, custo, latência) — observabilidade |

---

## Tabelas

### `fixed_expense_template`

**Lista mestra de gastos fixos.** Carga da planilha de gastos fixos cai aqui; edição via chat também atua aqui. Existe pra sempre — não é recriada a cada mês.

| Campo            | Tipo      | Descrição                                                                 |
| ---------------- | --------- | ------------------------------------------------------------------------- |
| `id`             | uuid      | PK                                                                        |
| `description`    | string    | Nome do gasto (ex.: "Aluguel", "Financiamento apto", "Internet")          |
| `category`       | string    | Categoria da taxonomia ([§5.2.1](./prd.md#521-taxonomia))                 |
| `due_day`        | int       | Dia do vencimento mensal (1-31)                                           |
| `default_value`  | decimal   | Valor base. Usado como padrão na materialização mensal                    |
| `kind`           | enum      | `recurring` \| `long_term`                                                |
| `subscription_subcategory` | enum | `streaming` \| `gym` \| `saas` \| `news` \| `app_subscription` \| `other` (nullable; non-null marca o template como assinatura) |
| `commitment_id`  | uuid      | FK → [`long_term_commitment`](#long_term_commitment) (nullable, só se `kind = long_term`) |
| `active`         | boolean   | `true` = template gera entries mensais; `false` = desativado              |
| `created_at`     | timestamp | Quando o template foi cadastrado                                          |
| `disabled_at`    | timestamp | Nullable — quando foi desativado                                          |
| `ingestion_id`   | uuid      | FK → [`ingestion_log`](#ingestion_log) (nullable se criado via chat)      |

### `fixed_expense_entry`

Materialização mensal de cada gasto fixo. **Gerada por job no dia 1 de cada mês**, lendo `fixed_expense_template` com `active = true`. Também aceita **entries pontuais** (sem template) — gastos únicos que não se repetem.

| Campo             | Tipo      | Descrição                                                                                |
| ----------------- | --------- | ---------------------------------------------------------------------------------------- |
| `id`              | uuid      | PK                                                                                       |
| `template_id`     | uuid      | FK → [`fixed_expense_template`](#fixed_expense_template) — **nullable** (entries pontuais sem template) |
| `reference_month` | char(7)   | `YYYY-MM`                                                                                |
| `description`     | string    | Descrição (cópia do template no momento da geração; preenchida diretamente em pontuais)  |
| `category`        | string    | Categoria (cópia do template; preenchida diretamente em pontuais)                        |
| `due_date`        | date      | Vencimento desse mês (computado: primeiro dia do `reference_month` + `template.due_day`) |
| `value`           | decimal   | Valor desse mês (inicializa com `template.default_value`, mas pode ser sobrescrito)      |
| `paid`            | boolean   | Status de pagamento desse mês                                                            |
| `paid_at`         | timestamp | Quando foi marcado como pago (nullable)                                                  |

> **Por que `description` e `category` são denormalizados na entry:** preserva a verdade histórica. Se o template "Aluguel" muda nome ou categoria depois, as entries antigas mantêm o que era na época da geração.

### `long_term_commitment`

Compromisso multi-mês (financiamento, escola, faculdade). **Existe independente do mês** e do template — é metadado adicional consultado quando o template tem `kind = long_term`.

| Campo                    | Tipo    | Descrição                                                |
| ------------------------ | ------- | -------------------------------------------------------- |
| `id`                     | uuid    | PK                                                       |
| `description`            | string  | Ex.: "Financiamento apto", "Faculdade de X"              |
| `category`               | enum    | `financing` \| `education` \| `installment` \| `other`   |
| `total_value`            | decimal | Valor total do compromisso (nullable — nem sempre existe)|
| `monthly_value`          | decimal | Parcela mensal esperada (referência)                     |
| `start_date`             | date    | Início                                                   |
| `end_date`               | date    | Fim previsto (nullable — ex.: escola sem data fixa)      |
| `total_installments`     | int     | Total de parcelas (nullable)                             |
| `remaining_installments` | int     | Parcelas restantes (calculado dinamicamente — não armazenar incrementalmente; ver invariantes) |

### `ingestion_log`

Auditoria de cada execução de parser por LLM (planilha, fatura, extrato).

| Campo               | Tipo      | Descrição                                     |
| ------------------- | --------- | --------------------------------------------- |
| `id`                | uuid      | PK                                            |
| `uploaded_file_ref` | string    | Caminho/URI do arquivo original               |
| `uploaded_at`       | timestamp |                                               |
| `llm_model`         | string    | Modelo usado (ex.: `claude-sonnet-4-6`)       |
| `raw_llm_response`  | text      | Resposta bruta do LLM                         |
| `parsed_count`      | int       | Quantas linhas foram normalizadas com sucesso |
| `flagged_count`     | int       | Quantas foram sinalizadas para revisão manual |
| `validation_status` | enum      | `ok` \| `partial` \| `failed`                 |

### `credit_card`

Cadastro dos cartões do usuário. Existe independente de faturas e compras.

| Campo              | Tipo    | Descrição                                                                                |
| ------------------ | ------- | ---------------------------------------------------------------------------------------- |
| `id`               | uuid    | PK                                                                                       |
| `nickname`         | string  | Apelido dado pelo usuário (ex.: "Nubank", "Itaú Black")                                  |
| `last_four_digits` | char(4) | Últimos 4 dígitos (nullable — ajuda na detecção automática)                              |
| `brand`            | enum    | `visa` \| `mastercard` \| `amex` \| `elo` \| `other`                                     |
| `closing_day`      | int     | Dia do mês em que a fatura fecha (1-31, nullable — preenchido na 1ª ingestão de fatura)  |
| `active`           | boolean | Se o cartão ainda está em uso                                                            |

### `credit_card_invoice`

Cabeçalho de uma fatura ingerida. **Cada fatura pertence a um cartão específico.**

| Campo             | Tipo      | Descrição                                                                  |
| ----------------- | --------- | -------------------------------------------------------------------------- |
| `id`              | uuid      | PK                                                                         |
| `card_id`         | uuid      | FK → [`credit_card`](#credit_card)                                         |
| `reference_month` | char(7)   | Mês de referência da fatura (`YYYY-MM`)                                    |
| `closing_date`    | date      | Data em que a fatura fecha (último dia do ciclo de cobrança)               |
| `due_date`        | date      | Vencimento                                                                 |
| `total_value`     | decimal   | Valor total da fatura                                                      |
| `status`          | enum      | `draft` \| `closed` (default `draft`); ver [PRD §5.1.5](./prd.md#515-fatura-do-cartão-de-crédito) |
| `ingestion_id`    | uuid      | FK → [`ingestion_log`](#ingestion_log)                                     |
| `ingested_at`     | timestamp |                                                                            |

### `credit_card_purchase`

Representa a **compra original** — existe independente da fatura e agrega todas as parcelas daquela compra ao longo do tempo. É a entidade-chave para prever liberação de custo futuro. **Toda compra pertence a um cartão específico.**

| Campo                     | Tipo    | Descrição                                                |
| ------------------------- | ------- | -------------------------------------------------------- |
| `id`                      | uuid    | PK                                                       |
| `card_id`                 | uuid    | FK → [`credit_card`](#credit_card)                       |
| `description`             | string  | Descrição normalizada (ex.: "Notebook Dell XPS")         |
| `purchase_date`           | date    | Data da compra (inferida ou da primeira fatura)          |
| `total_value`             | decimal | Valor total da compra (soma de todas as parcelas)        |
| `monthly_value`           | decimal | Valor da parcela mensal                                  |
| `installments_total`      | int     | Total de parcelas (`1` se à vista)                       |
| `first_installment_month` | char(7) | `YYYY-MM` — primeira parcela                             |
| `last_installment_month`  | char(7) | `YYYY-MM` — última parcela (chave da previsão futura)    |
| `subscription_subcategory`| enum    | `streaming` \| `gym` \| `saas` \| `news` \| `app_subscription` \| `other` (nullable; non-null marca a compra como assinatura recorrente cobrada no cartão) |

### `credit_card_invoice_line`

Cada item de uma fatura, ligado à compra correspondente.

| Campo                | Tipo    | Descrição                                                  |
| -------------------- | ------- | ---------------------------------------------------------- |
| `id`                 | uuid    | PK                                                         |
| `invoice_id`         | uuid    | FK → [`credit_card_invoice`](#credit_card_invoice)         |
| `purchase_id`        | uuid    | FK → [`credit_card_purchase`](#credit_card_purchase)       |
| `installment_number` | int     | Qual parcela é essa (ex.: `3` em "3/12")                   |
| `value`              | decimal | Valor dessa parcela nessa fatura                           |
| `raw_description`    | string  | Texto original da linha (antes da normalização)            |

### `conversation_session`

Estado efêmero da conversa no Telegram — uma linha por usuário. Ver [PRD §5.6.5](./prd.md#565-estado-da-conversa-e-continuidade).

| Campo                | Tipo      | Descrição                                                                                         |
| -------------------- | --------- | ------------------------------------------------------------------------------------------------- |
| `telegram_user_id`   | bigint    | PK                                                                                                |
| `state`              | enum      | `idle` \| `awaiting_debate_answer` \| `awaiting_confirmation` \| `awaiting_file_classification`   |
| `state_payload`      | JSON      | Contexto específico do estado (ex.: `{"debate_id": "..."}`)                                       |
| `recent_exchanges`   | JSON      | Janela deslizante das últimas N interações (default N=10)                                         |
| `state_updated_at`   | timestamp | Usado para TTL de `state` / `state_payload` (default 30 min)                                      |
| `last_message_at`    | timestamp | Usado para TTL de `recent_exchanges` (default 2h)                                                 |

### `authorized_user`

Lista persistente de usuários do Telegram autorizados a falar com esta instância. Criada pela feature `15_cli_users`; quando há pelo menos uma linha, tem precedência sobre `AUTHORIZED_TELEGRAM_IDS` do `.env` ([PRD §7.5.6.7](./prd.md#7567-persistência-e-precedência-de-configuração)).

| Campo              | Tipo      | Descrição                                            |
| ------------------ | --------- | ---------------------------------------------------- |
| `id`               | int       | PK auto-incremental                                  |
| `telegram_user_id` | bigint    | UNIQUE NOT NULL — ID do usuário no Telegram          |
| `label`            | string    | Nullable — rótulo amigável (`phone`, `tablet`, etc.) |
| `created_at`       | timestamp | Quando o ID foi autorizado                           |

### `debate_session`

Estado durável de um debate em andamento (ou pausado aguardando resposta do usuário). Ver [PRD §6.4.5](./prd.md#645-pergunta-ao-usuário-entre-rodadas).

| Campo              | Tipo      | Descrição                                                                          |
| ------------------ | --------- | ---------------------------------------------------------------------------------- |
| `id`               | uuid      | PK                                                                                 |
| `telegram_user_id` | bigint    | FK lógica para [`conversation_session`](#conversation_session)                     |
| `snapshot_data`    | JSON      | Snapshot de dados congelado no início do debate                                    |
| `r1_messages`      | JSON      | Mensagens R1 dos 3 agentes                                                         |
| `r2_messages`      | JSON      | Mensagens R2 já produzidas (pode estar parcial se pausado)                         |
| `pending_question` | JSON      | Pergunta enviada ao usuário + contexto (quando `status = paused_awaiting_user`)    |
| `status`           | enum      | `running` \| `paused_awaiting_user` \| `completed` \| `abandoned`                  |
| `created_at`       | timestamp |                                                                                    |
| `updated_at`       | timestamp |                                                                                    |

### `bank_transaction`

Cada movimentação na conta bancária do usuário — débito de gasto fixo, depósito de salário, PIX, transferência, taxa, gasto pontual no débito etc. Registro canônico de dinheiro entrando e saindo da conta. Populada pelo parser de extrato ([PRD §5.1.4](./prd.md#514-extrato-bancário)).

| Campo             | Tipo      | Descrição                                                                                                  |
| ----------------- | --------- | ---------------------------------------------------------------------------------------------------------- |
| `id`              | uuid      | PK                                                                                                         |
| `occurred_at`     | timestamp | Data/hora da movimentação conforme o extrato — fallback `00:00` quando só data ([PRD §5.1.4](./prd.md#514-extrato-bancário)) |
| `value`           | decimal   | Valor com sinal: positivo = entrada, negativo = saída                                                      |
| `description`     | string    | Descrição normalizada                                                                                      |
| `raw_description` | string    | Texto original do extrato (pré-normalização)                                                               |
| `category`        | string    | Categoria da taxonomia ([§5.2.1](./prd.md#521-taxonomia)) — preenchida pelo classificador                 |
| `external_id`     | string    | Identificador da transação fornecido pelo banco (nullable) — usado em dedup quando disponível              |
| `entry_id`        | uuid      | FK → [`fixed_expense_entry`](#fixed_expense_entry) — nullable, preenchido quando o débito casa com um gasto fixo em aberto |
| `ingestion_id`    | uuid      | FK → [`ingestion_log`](#ingestion_log)                                                                     |

### `alert_config`

Configuração por alerta do catálogo ([PRD §5.4.2](./prd.md#542-catálogo-de-alertas)). Pré-populada no bootstrap com os defaults do catálogo; ajustada via chat ou CLI em runtime.

| Campo        | Tipo      | Descrição                                                                                                          |
| ------------ | --------- | ------------------------------------------------------------------------------------------------------------------ |
| `alert_id`   | string    | PK — identificador do alerta no catálogo (ex.: `low_balance`, `subscription_overlimit`, `idle_personal_spending`)  |
| `enabled`    | boolean   | Liga/desliga o alerta                                                                                              |
| `thresholds` | JSON      | Parâmetros específicos do alerta (ex.: `{"min_balance": 500}` ou `{"max_per_subcategory": 100}`)                    |
| `updated_at` | timestamp | Última alteração feita pelo usuário                                                                                |

> O schema concreto de `thresholds` é específico por `alert_id` e definido junto com cada alerta no catálogo §5.4.2.

### `alert_history`

Histórico de alertas disparados pelos jobs ([PRD §5.4.1](./prd.md#541-arquitetura-baseada-em-jobs-agendados)). Serve a dois propósitos:

1. **Dedup entre execuções** — evita disparar o mesmo alerta repetidamente na próxima janela do scheduler (08h/20h).
2. **Auditoria** — log do que foi notificado ao usuário e quando.

| Campo          | Tipo      | Descrição                                                                                       |
| -------------- | --------- | ----------------------------------------------------------------------------------------------- |
| `id`           | uuid      | PK                                                                                              |
| `alert_id`     | string    | FK lógica → [`alert_config.alert_id`](#alert_config) (qual alerta do catálogo disparou)         |
| `triggered_at` | timestamp | Quando o job avaliou as regras e disparou                                                       |
| `dedup_key`    | string    | Chave de evento pra evitar repetição (ex.: `2026-04:card_xxx` pra alerta de fatura mensal)      |
| `payload`      | JSON      | Contexto determinístico do alerta (valores, IDs referenciados, metadados pro formatter)         |
| `notified_at`  | timestamp | Nullable — quando a notificação foi enviada ao usuário (null se ainda não enviou ou falhou)     |

### `transaction_category_cache`

Cache de classificação de descrição → categoria. Unifica dois sinais:
1. **LLM**: classificações persistidas pra evitar re-chamar o modelo em descrições já vistas.
2. **Correções do usuário**: têm precedência sobre LLM em conflito. Servem também de **few-shot** pro prompt do classificador (recentes K correções injetadas como exemplos).

Ver [PRD §5.2.2](./prd.md#522-notas-de-design).

| Campo                    | Tipo      | Descrição                                                                                |
| ------------------------ | --------- | ---------------------------------------------------------------------------------------- |
| `description_normalized` | string    | PK — descrição lowercased + trim + strip de marcadores de parcela (`\d+/\d+`)            |
| `category`               | string    | Categoria da taxonomia ([§5.2.1](./prd.md#521-taxonomia))                                |
| `source`                 | enum      | `llm` \| `user_correction` (correção tem precedência em upsert)                          |
| `hit_count`              | int       | Quantas vezes essa descrição foi vista (telemetria leve)                                 |
| `created_at`             | timestamp |                                                                                          |
| `updated_at`             | timestamp |                                                                                          |

### `market_rate`

Taxas macro / financeiras estáticas configuradas pelo usuário pra alimentar o agente de Investimentos ([PRD §6.2.3](./prd.md#623-investimentos--mercado)). MVP **não** consulta APIs externas.

| Campo        | Tipo      | Descrição                                                                                              |
| ------------ | --------- | ------------------------------------------------------------------------------------------------------ |
| `key`        | string    | PK — `cdi_yearly`, `selic_yearly`, `inflation_yearly`, `user_benchmark_pct_of_cdi`, etc.               |
| `value`      | decimal   | Valor numérico (ex.: `12.5` pra CDI 12,5% a.a.)                                                       |
| `unit`       | string    | Unidade da chave (`%/year`, `pct_of_cdi`, etc.) — interpretado pelo consumidor                         |
| `updated_at` | timestamp | Última atualização                                                                                     |

### `llm_config`

Configuração ativa do provider/modelo/API key do LLM. **Singleton** — sempre uma única linha. Atualizada via CLI (`polaris llm set-*`) ou via env no bootstrap ([§7.5.6.7](./prd.md#7567-persistência-e-precedência-de-configuração)).

| Campo        | Tipo      | Descrição                                                            |
| ------------ | --------- | -------------------------------------------------------------------- |
| `id`         | int       | PK fixo (sempre `1`) — enforce singleton via constraint              |
| `provider`   | enum      | `openai` \| `anthropic` \| `gemini`                                  |
| `model`      | string    | Identificador do modelo ativo                                        |
| `api_key`    | string    | API key em texto puro (cripto at-rest fora de escopo do MVP)          |
| `updated_at` | timestamp |                                                                      |

### `llm_usage`

Registro de cada chamada de LLM. Base para monitoramento de custo, observabilidade e detecção de regressões. Ver [PRD §8](./prd.md#8-requisitos-não-funcionais) e [§7.5.6.5](./prd.md#7565-stats--observabilidade).

| Campo            | Tipo      | Descrição                                                                                  |
| ---------------- | --------- | ------------------------------------------------------------------------------------------ |
| `id`             | uuid      | PK                                                                                         |
| `timestamp`      | timestamp | Quando a chamada ocorreu                                                                   |
| `function_role`  | string    | Contexto que disparou: `orchestrator`, `parser_spreadsheet`, `parser_invoice`, `parser_statement`, `file_classifier`, `transaction_classifier`, `agent_conservative`, `agent_quality_of_life`, `agent_investments`, `i18n_formatter`, `alert_formatter`, `subscription_subcategorizer`, etc. |
| `provider`       | enum      | `openai` \| `anthropic` \| `gemini`                                                        |
| `model`          | string    | Identificador do modelo (ex.: `gpt-4o-mini`, `claude-sonnet-4-6`)                          |
| `input_tokens`   | int       | Tokens enviados                                                                            |
| `output_tokens`  | int       | Tokens recebidos                                                                           |
| `latency_ms`     | int       | Latência da chamada                                                                        |
| `cost_estimate`  | decimal   | Custo estimado em USD (calculado a partir da tabela de preços do provider/modelo)          |
| `error`          | string    | Nullable — mensagem de erro se a chamada falhou                                            |

---

## Relacionamentos

```
ingestion_log         1 ─── N  fixed_expense_template       (carga da planilha cria/atualiza)
fixed_expense_template 1 ─── N  fixed_expense_entry         (template_id; nullable em pontuais)
long_term_commitment  1 ─── 1  fixed_expense_template       (commitment_id, nullable; só se kind=long_term)

credit_card           1 ─── N  credit_card_invoice
credit_card           1 ─── N  credit_card_purchase
ingestion_log         1 ─── 1  credit_card_invoice
credit_card_invoice   1 ─── N  credit_card_invoice_line
credit_card_purchase  1 ─── N  credit_card_invoice_line

telegram_user_id      1 ─── 1  conversation_session
telegram_user_id      1 ─── N  debate_session  (no máximo 1 com status=paused_awaiting_user)

ingestion_log         1 ─── N  bank_transaction
fixed_expense_entry   1 ─── 0..1  bank_transaction   (entry_id, nullable; preenchido quando débito casa com entry em aberto)
```

---

## Chaves únicas (constraints)

Além das PKs, as seguintes restrições de unicidade são aplicadas no banco para impedir inserções duplicadas. Quando indicadas como `lower(description)`, a comparação é case-insensitive (e idealmente após normalização de espaços/acentos no nível da aplicação).

| Tabela                       | Constraint                                                                              | Função                                                                         |
| ---------------------------- | --------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------ |
| `fixed_expense_template`     | UNIQUE `(lower(description))`                                                           | Delta sync casa por descrição — evita duplicar template entre cargas           |
| `fixed_expense_entry`        | UNIQUE `(template_id, reference_month)` WHERE `template_id IS NOT NULL`                 | Job mensal é idempotente — re-rodar não duplica entries                        |
| `long_term_commitment`       | UNIQUE `(lower(description))`                                                           | Evita 2 commitments pro mesmo financiamento                                    |
| `credit_card`                | UNIQUE `(nickname)`<br>UNIQUE `(last_four_digits)` WHERE `last_four_digits IS NOT NULL` | Apelido único por cartão; 4 dígitos reforçam unicidade quando disponíveis      |
| `credit_card_invoice`        | UNIQUE `(card_id, reference_month)`                                                     | Uma fatura por mês por cartão                                                  |
| `credit_card_purchase`       | UNIQUE `(card_id, lower(description), installments_total, first_installment_month)`     | Evita múltiplas compras representando a mesma compra real (matching robusto)   |
| `credit_card_invoice_line`   | UNIQUE `(invoice_id, purchase_id, installment_number)`                                  | Mesma parcela não pode ser duplicada na mesma fatura                           |
| `debate_session`             | UNIQUE `(telegram_user_id)` WHERE `status = 'paused_awaiting_user'`                     | Reforça invariante "no máximo 1 debate pendente por usuário"                   |
| `bank_transaction`           | UNIQUE `(external_id)` WHERE `external_id IS NOT NULL`                                  | Quando o banco fornece ID, garante dedup no extrato                            |
| `alert_history`              | UNIQUE `(alert_id, dedup_key)`                                                          | Impede o mesmo evento ser notificado duas vezes em janelas seguidas do job     |

**Não precisam de unique constraint adicional** (PK já basta):

- `ingestion_log` — auditoria, cada execução é distinta por design.
- `conversation_session` — PK `telegram_user_id` já garante unicidade.

> **Nota sobre normalização de descrição:** o `lower(description)` é o **piso mínimo** garantido pelo banco. A camada de aplicação normaliza mais agressivamente antes de inserir/comparar — pipeline em [PRD §5.1.1](./prd.md#511-entrada-de-gastos-fixos--lista-mestra) (planilha) e [§5.1.5](./prd.md#515-fatura-do-cartão-de-crédito) (fatura).

> **Padrão de persistência por chave única:** sempre que a operação for "criar se não existe, atualizar se existe" sobre uma das chaves únicas acima, usar **upsert nativo do SQLAlchemy** (`insert(...).on_conflict_do_update(...)` no SQLite via `sqlalchemy.dialects.sqlite.insert`) em vez do padrão `SELECT → INSERT/UPDATE`. Operação atômica, uma viagem ao banco. Aplica-se especialmente em:
>
> - Carga delta da planilha → `fixed_expense_template`
> - Materialização mensal → `fixed_expense_entry`
> - Matching de parcelas de fatura → `credit_card_purchase`
> - Bootstrap/atualização de `alert_config`

---

## Invariantes

### Templates e entries

- **`fixed_expense_template.kind = long_term` implica `commitment_id` preenchido.** Recurring nunca tem commitment.
- **Templates desativados (`active = false`) não geram novas entries.** O job mensal ignora templates inativos. Entries antigas geradas a partir deles permanecem intactas (verdade histórica).
- **Uma `fixed_expense_entry` por (`template_id`, `reference_month`).** O job é idempotente — re-rodá-lo no mesmo mês não duplica entries.
- **Entries com `template_id = NULL` são pontuais.** Devem ter `description` e `category` próprios.
- **`description` e `category` da entry são denormalizados do template** no momento da geração. Mudanças posteriores no template **não retroagem** sobre entries antigas.
- **Mudanças de status (`paid` → `true`)** atualizam `paid_at` e não geram novo registro — é update in-place.
- **`value` da entry pode divergir do `default_value` do template.** Útil quando a mensalidade subiu naquele mês específico ou quando o usuário paga valor diferente do esperado.

### Carga delta de planilha

- **Match de templates na carga** usa embeddings semânticos sobre descrição ([PRD §5.1.1](./prd.md#511-entrada-de-gastos-fixos--lista-mestra)); ambíguo → pergunta no chat.
- Template existente que **continua na planilha** → mantém `active = true`, atualiza `default_value` se mudou.
- Template existente que **sumiu da planilha** → marca `active = false`, `disabled_at = now()`.
- Linha **nova na planilha** → cria template com `active = true`.

### Compromissos de longo prazo

- **`remaining_installments` é calculado dinamicamente** a partir de `total_installments - count(entries pagas)`. Não armazenar valor incremental (evita desincronizar).
- **Quitação antecipada (MVP simples):** ao receber sinal do usuário ("quitei o financiamento"), o template ligado é marcado `active = false`. Manejo mais elaborado (campo `closed_at` no commitment, limpeza de entries futuras já materializadas) fica fora do MVP.

### Cartões e faturas

- **Toda `credit_card_invoice` e toda `credit_card_purchase` pertence a exatamente um `credit_card`.** Ingestões sem cartão identificado são sinalizadas para o usuário antes de persistir.
- **Toda `credit_card_invoice_line` pertence a uma `credit_card_purchase`.** Compras à vista viram uma purchase com `installments_total = 1` — nenhum caso especial no schema.
- **`credit_card_purchase.card_id` deve ser igual ao `card_id` de todas as `credit_card_invoice` que contêm linhas dessa compra.** Uma compra não migra entre cartões.
- **`credit_card_purchase.last_installment_month`** é a chave para a previsão de liberação de custo futuro (ver nota em [PRD §5.1.5](./prd.md#515-fatura-do-cartão-de-crédito)).
- **Parcelamentos de cartão **não** vão para `long_term_commitment`.** Eles vivem em `credit_card_purchase`. `long_term_commitment` é exclusivo de compromissos não-cartão (boleto, débito direto, escola).
- **Toda `credit_card_invoice` nasce com `status = draft`.** Transição pra `closed` acontece (a) por job diário quando `closing_date <= today` ou (b) implicitamente quando o usuário sobe a fatura oficial cuja data já passou do fechamento.
- **Faturas com `status = closed` ainda aceitam merge/dedup** — estornos e lançamentos retroativos do banco são raros mas reais.
- **`closing_date` é populado na 1ª ingestão de fatura** do cartão; nesse mesmo momento, `credit_card.closing_day` é populado se ainda for `NULL`.

### Conversa e debate

- **Uma `conversation_session` por `telegram_user_id`** (PK). `state = idle` é o estado de repouso; qualquer outro estado implica `state_payload` preenchido.
- **No máximo uma `debate_session` com `status = paused_awaiting_user` por `telegram_user_id`** em qualquer momento. Ao pausar um novo debate com outro pendente, o anterior vira `abandoned`.
- **Transição de `state` para `idle` por TTL dispara notificação ao usuário no Telegram** — exceto quando a transição é puramente expiração de `recent_exchanges` (memória passiva, sem ação pendente). Aplica-se a `awaiting_debate_answer`, `awaiting_confirmation`, `awaiting_file_classification`, e ao auto-`abandoned` de `debate_session`. Implementado pelo cleanup job ([PRD §5.4.1](./prd.md#541-arquitetura-baseada-em-jobs-agendados)).

### Bank transactions

- **Toda `bank_transaction` é gerada pelo parser de extrato.** Não há entrada manual via chat — gastos pontuais que o usuário menciona em texto livre viram `fixed_expense_entry` pontual (sem template).
- **`value` carrega sinal:** entradas são positivas, saídas negativas. Soma direta dá movimentação líquida do período.
- **Saldo projetado** = soma de `bank_transaction` no período + `fixed_expense_entry` em aberto até a data alvo + parcelas de cartão a vencer.
- **Match com `fixed_expense_entry`** é operação atômica: preenche `bank_transaction.entry_id` E seta `fixed_expense_entry.paid = true` + `paid_at = now()`. Match por `(value, occurred_at proximate, description compatível)`.
- **Dedup** preferencialmente por `external_id`; fallback `(occurred_at, value, description_normalizada)`.

### Alertas

- **Bootstrap inicial** popula `alert_config` com 1 linha por alerta do catálogo §5.4.2: `enabled = true` e `thresholds = defaults do catálogo`.
- **Scheduler nunca usa defaults hardcoded em runtime** — sempre lê de `alert_config`. Isso garante que ajustes do usuário valem na próxima execução do job.
- **Alerta novo no catálogo** vira uma migration Alembic que insere a linha correspondente em `alert_config`.
- **`updated_at`** é atualizado a cada alteração via chat ou CLI; serve de auditoria leve.

### LLM usage

- **Toda chamada LLM gera uma linha em `llm_usage`** — sucesso ou falha. Falhas têm `error` preenchido e `output_tokens = 0`.
- **`cost_estimate` é snapshot do momento da chamada**, calculado a partir de uma tabela de preços por `(provider, model)` mantida na aplicação. Não é fonte de verdade de billing — só estimativa pra observabilidade.
