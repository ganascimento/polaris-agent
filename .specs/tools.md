# Tools — Catálogo e estratégia de carregamento

> Catálogo das funções (tools) que o LLM orquestrador pode invocar via function calling, e a estratégia de carregamento que evita explodir tokens.
>
> Referenciado pelo [PRD §5.6.1](./prd.md#561-linguagem-natural--function-calling).

---

## 1. Princípios

1. **Schemas em inglês.** Nomes de tools, parâmetros, valores de enum — tudo em inglês ([§5.6.4](./prd.md#564-localização-i18n)). Tradução pro idioma do usuário acontece na camada de apresentação.
2. **Pydantic como fonte de schema.** Cada tool é definida por um modelo Pydantic — schema e validação no mesmo lugar.
3. **Read vs. write explícito.** Cada tool é marcada como `read` ou `write`. Tools `write` que afetam dados sensíveis (remover cartão, deletar template, etc.) **confirmam no chat** antes de executar.
4. **Erros estruturados de volta pro LLM.** Quando a chamada falha (args inválidos, recurso não encontrado), retorna JSON estruturado que o LLM pode usar pra corrigir e tentar de novo. Limite de **3 tentativas** por turno do orquestrador antes de desistir e responder ao usuário com mensagem amigável.
5. **Toda chamada loga em [`llm_usage`](./schema.md#llm_usage).**

---

## 2. Estratégia de carregamento — lazy loading por grupos

**Problema:** mandar 50+ funções no system prompt em todo turno custa caro (centenas de tokens por função × todo turno) e confunde o modelo.

**Solução:** carregamento em **dois turnos**, com classificação prévia de intenção.

### Turno 1 — classificação leve

O orquestrador recebe uma **tool list mínima** com apenas ~6-8 "meta-tools" representando os grupos disponíveis. O LLM escolhe qual grupo precisa pra responder à intenção do usuário.

**Custo:** poucas centenas de tokens. Praticamente fixo independentemente do tamanho do catálogo total.

### Turno 2 — operação real

A tool list é montada com **apenas as funções do grupo escolhido** (5-15 funções por grupo). O LLM executa a operação (uma ou mais chamadas) e formata a resposta.

**Custo:** proporcional ao subset, não ao catálogo total.

### Quando NÃO usar 2 turnos

- Mensagens triviais ("oi", "ajuda") — orquestrador responde direto sem chamar tool.
- Intenção óbvia + grupo único (ex.: comandos curtos com palavras-chave conhecidas) — pode pular pro Turno 2 com cache de classificação.
- Re-chamadas em sequência dentro do mesmo grupo (memória curta) — não reclassifica.

### Cache de classificação

Resultado da classificação (input do usuário → grupo) é cacheado por **N turnos** (default a definir) na `conversation_session.state_payload`. Evita reclassificar follow-ups óbvios.

---

## 3. Grupos

Seis grupos no MVP. Cada grupo é um arquivo Python expondo as tools dele.

| Grupo       | Cobre                                                                            | Cardinalidade estimada |
| ----------- | -------------------------------------------------------------------------------- | ---------------------- |
| `expenses`  | Listar/marcar/editar gastos fixos (templates + entries) + transações + agregações por categoria | ~13 tools              |
| `cards`     | Gerenciar cartões, listar faturas, ver compras parceladas                        | ~8 tools               |
| `forecasts` | Projeção de fechamento, liberação futura, padrões/insights de gastos             | ~6 tools               |
| `alerts`    | Listar/ativar/desativar alertas, ajustar thresholds                              | ~6 tools               |
| `analysis`  | Disparar debate multi-agente (avaliação de compra, decisão financeira)           | ~3 tools               |
| `system`    | Config (locale, modelo LLM), status, custos LLM, taxas macro, exportar dados     | ~10 tools              |

Meta-tools do Turno 1 são exatamente esses 6 nomes — o LLM escolhe um e o sistema carrega o subset.

---

## 4. Tratamento de erro

Toda tool retorna um envelope padronizado. O LLM consome o envelope e decide se tenta de novo, escala pro usuário, ou aborta.

```json
{
  "ok": true | false,
  "data": { ... },          // presente se ok = true
  "error": {                // presente se ok = false
    "code": "invalid_args" | "not_found" | "permission_denied" | "internal" | "external_dependency",
    "message": "human-readable explanation for the LLM",
    "retry_hint": "what to do differently if retrying"
  }
}
```

**Códigos de erro:**

- `invalid_args` — args não passaram na validação Pydantic. `retry_hint` traz a mensagem do validator.
- `not_found` — recurso referenciado não existe (ex.: alerta com nome inexistente).
- `permission_denied` — tool requer confirmação do usuário e ela ainda não foi dada.
- `internal` — erro inesperado (DB, lógica). LLM não deve retentar — escala pro usuário.
- `external_dependency` — falha em integração externa (Telegram, LLM provider). Retentável com backoff.

**Limite de tentativas por turno:** 3. Atingido → orquestrador desiste e responde ao usuário com mensagem traduzida ("Não consegui executar essa ação, motivo: X").

---

## 5. Confirmação para tools `write` destrutivas

Tools que **deletam ou alteram irreversivelmente** (`fixed_expense_template_disable`, `credit_card_remove`, `db_restore`, etc.) seguem o protocolo:

1. Tool é chamada com `confirm = false` (default) → retorna `permission_denied` com a descrição do que vai acontecer.
2. Orquestrador formata a confirmação em prosa pro usuário no chat.
3. Usuário confirma → orquestrador re-chama a tool com `confirm = true`.

Tools `read` e `write` aditivas (criar template, marcar como pago) não exigem confirmação.

---

## 6. Catálogo

> **Status:** esqueleto — preencher conforme cada grupo é implementado.

### 6.1. Grupo `expenses`

_(a preencher)_

Tools previstas:

- `list_expenses` (read) — lista entries do mês corrente ou de um mês específico.
- `mark_expense_paid` (write) — marca uma entry como paga.
- `update_expense_value` (write) — sobrescreve o `value` de uma entry específica do mês.
- `add_expense_template` (write) — cria template novo.
- `update_expense_template` (write) — atualiza `default_value`, `due_day`, `category`.
- `disable_expense_template` (write, destrutiva) — marca `active = false`.
- `add_one_shot_expense` (write) — cria entry pontual sem template.
- `list_expense_templates` (read) — lista master list.
- `get_expense_history` (read) — histórico mensal de uma descrição (todas entries de um template).
- `get_transactions` (read) — lista `bank_transaction` filtrado por data (single ou range), categoria, valor mín/máx, com paginação. Cobre `"detalha gastos do dia 12/04"` ([§9.3](./prd.md#93-pergunta-cotidiana--consulta-direta-sem-debate)).
- `get_spend_by_category` (read) — agregação por categoria em um período (mês corrente, mês específico, últimos N meses). Cobre `"quanto gastei em alimentação esse mês?"`.
- `correct_transaction_category` (write) — atualiza a categoria de uma transação específica (`bank_transaction` ou `credit_card_invoice_line`, discriminada por `source_type`). Atualiza também [`transaction_category_cache`](./schema.md#transaction_category_cache) com `source = user_correction` pra alimentar few-shot futuro. Ver [§9.7](./prd.md#97-correção-de-classificação--feedback-loop-pro-classificador).

### 6.2. Grupo `cards`

_(a preencher)_

Tools previstas:

- `list_cards` (read)
- `add_card` (write)
- `disable_card` (write, destrutiva)
- `list_invoices` (read) — faturas de um cartão / mês
- `list_purchases_active` (read) — compras com parcelas ainda em curso
- `get_purchase_history` (read) — todas as parcelas de uma compra
- `get_invoice_total` (read) — total da fatura de um mês

### 6.3. Grupo `forecasts`

_(a preencher)_

Tools previstas:

- `forecast_month_close` (read) — projeção do saldo no fim do mês corrente
- `forecast_card_freed` (read) — quanto vai liberar nos próximos N meses
- `get_active_commitments` (read) — long_term_commitments ativos com remaining
- `compare_months` (read) — comparativo entre meses
- `get_pattern_insights` (read) — surfaca os 3 padrões de [§5.3](./prd.md#53-detecção-de-padrões) (categoria acima da média, concentração no fim do mês, subida sustentada) pro período pedido. Pura SQL, sem LLM.

### 6.4. Grupo `alerts`

_(a preencher)_

Tools previstas:

- `list_alerts` (read) — todos os alertas com status (ativo/inativo) e thresholds
- `enable_alert` / `disable_alert` (write)
- `update_alert_threshold` (write)
- `list_recent_triggers` (read) — alertas que dispararam recentemente

### 6.5. Grupo `analysis`

_(a preencher)_

Tools previstas:

- `evaluate_purchase` (write — dispara debate, custa LLM) — entrada: descrição + valor; saída: recomendação multi-agente sintetizada
- `evaluate_decision` (write — generic) — qualquer decisão financeira aberta
- `get_recent_decisions` (read) — histórico de decisões avaliadas

### 6.6. Grupo `system`

_(a preencher)_

Tools previstas:

- `get_locale` / `set_locale` (read/write)
- `get_llm_config` (read) — provider, model ativos (sem expor key)
- `get_llm_stats` (read) — uso/custo do mês (espelha CLI `stats`)
- `get_system_status` (read) — saúde geral, último alerta, último ciclo mensal
- `get_market_rates` (read) — todas as entradas de [`market_rate`](./schema.md#market_rate) (CDI, Selic, inflação, benchmark). Usado pelo agente Investimentos e por consultas do usuário.
- `update_market_rate` (write) — atualiza uma taxa específica (`key`, `value`). Cobre `"CDI agora é 13"` no chat. Espelhada pelo comando CLI `polaris market set`.
- `export_data` (write) — gera dump pra download
