# Polaris — Especificação Técnica

> PRD / Especificação técnica do projeto. Este documento é a fonte única de verdade sobre **o que** será construído, **por que** e **como**.

---

## 1. Visão geral

**Nome do projeto:** Polaris
**Status:** Rascunho / Em definição

### 1.1. Resumo executivo

Sistema multiagente de IA aplicado a finanças pessoais, operado **inteiramente via chatbot** (Telegram). O usuário fornece dados financeiros reais (planilhas, extratos, faturas) e recebe análises, alertas e recomendações geradas por agentes que **otimizam funções objetivas distintas** e **debatem entre si** antes de chegar a uma decisão agregada.

**Sem interface gráfica, sem web.** Toda interação acontece via chat (texto ou áudio), com o LLM interpretando linguagem natural e executando as ações apropriadas via function calling. É um **assistente pessoal single-user, self-hosted** — cada instalação serve um único usuário (tipicamente o dono da VPS).

### 1.2. Motivação

Projeto de estudo em IA com foco em:

- Arquitetura **multi-agente** (tema atual e relevante)
- IA aplicada a **problema real** (finanças pessoais)
- Integração com **dados reais** (planilhas + extratos)
- **Explicabilidade** — agentes debatendo e justificando decisões

### 1.3. Diferencial

O valor do projeto não está em "ter N agentes com personalidades", e sim em **como os agentes raciocinam, se informam e chegam a uma conclusão em conjunto** — de forma objetiva, baseada em dados e funções de utilidade.

Nenhum agente tem **posição fixa**. Eles investigam o contexto antes de se posicionar, e podem mudar de ideia ao longo do debate conforme novos dados aparecem.

---

## 2. Problema

### 2.1. Problema do conceito ingênuo

Um design baseado apenas em personalidades — "Conservador diz não gaste", "Qualidade de vida diz gaste", "Juiz equilibra" — fica **superficial** e não agrega valor real ao usuário.

### 2.2. Problema que queremos resolver

Sistemas de conselho financeiro automatizados tendem a cair em um de dois extremos:

1. **Regras rígidas e enviesadas** — "não gaste mais que X%", "sempre invista Y%" — que ignoram o contexto de vida do usuário.
2. **Agentes com personalidades caricatas** — um que sempre nega, outro que sempre aprova, um juiz que equilibra no meio. Superficial e previsível.

O sistema proposto ataca esse gap: um time de agentes **sem posição fixa**, que **investiga o contexto, discute entre si e chega a uma recomendação fundamentada em dados**.

**Exemplo concreto:**

> "Sobraram R$ 1.000 no mês. Compro um celular novo?"

- **Qualidade de vida** não responde "sim" automaticamente. Ele investiga: o celular atual ainda funciona bem? Há uma necessidade real ou é impulso? Existem planos futuros (viagem, mudança) que usariam melhor esse valor?
- **Conservador** não responde "não" automaticamente. Ele entende que às vezes é saudável aliviar, viajar, investir na própria pessoa — e avalia se este é um desses momentos, dada a saúde financeira atual.
- **Investimentos** traz a perspectiva de mercado: qual a rentabilidade esperada desses R$ 1.000 se aplicados? Quanto valeriam em 1, 5, 10 anos? Há oportunidades de mercado relevantes agora?

A partir dessa investigação conjunta, um **juiz determinístico** pondera as recomendações por regras auditáveis e compõe o veredito estruturado. O texto final pode ser formatado por LLM, mas a decisão em si não é tomada por uma quarta LLM.

---

## 3. Objetivos

- Ingerir dados financeiros reais (CSV, Excel, extratos bancários, faturas de cartão).
- Classificar e normalizar transações automaticamente.
- Detectar padrões e gerar alertas proativos.
- Avaliar decisões financeiras sob múltiplas óticas (risco, satisfação, longo prazo).
- Produzir **explicações textuais ricas** via LLM, fundamentadas em cálculos objetivos.

---

## 4. Usuários e personas

**Sistema single-user, self-hosted.** Cada instância do bot atende **uma única pessoa** — o dono da instalação. Não é um produto multi-tenant.

**Perfil do usuário-alvo:**

- Pessoa física que já organiza suas finanças (mantém planilha, controla gastos manualmente).
- Confortável em subir um serviço em máquina própria ou VPS.
- Quer assistência inteligente sem abrir mão da privacidade dos dados.

**Modelo operacional:**

- O usuário sobe o serviço em máquina própria (local, VPS, container em serviço próprio).
- Interage com o bot via Telegram — não há login, sessão web ou app instalável.
- A identidade do usuário é o **ID do Telegram**, autorizado no momento do deploy (ver [§7.5](#75-implantação-e-controle-de-acesso)).
- Qualquer outra pessoa que tentar falar com o mesmo bot é bloqueada.

---

## 5. Requisitos funcionais

### 5.1. Ingestão de dados

**Fontes de entrada:**

- Planilha mensal de gastos fixos (formato **livre**, definido pelo usuário)
- Extrato bancário
- Fatura do cartão de crédito

#### 5.1.1. Entrada de gastos fixos — lista mestra

O sistema mantém uma **lista mestra durável** de gastos fixos em [`fixed_expense_template`](./schema.md#fixed_expense_template). Essa lista existe pra sempre — não é recriada a cada mês. Ela é populada e mantida por **três canais convergentes**:

1. **Planilha** (CSV / XLSX) anexada no chat — formato **livre** (colunas em qualquer ordem, com ou sem cabeçalho, colunas extras ignoradas).
2. **Texto** no chat. Ex.:
   > "Adiciona aluguel de 2500 que vence dia 10"
   > "Academia 120 todo dia 5"
3. **Áudio** no chat — transcrito via STT ([§5.6.2](#562-entrada-por-áudio)) e tratado igual a texto.

Todos os canais alimentam a mesma master list. **Não é necessário re-uploadar a planilha todo mês.**

**Campos extraídos (qualquer canal):**

| Campo         | Tipo    | Descrição                                     |
| ------------- | ------- | --------------------------------------------- |
| `description` | string  | Nome do gasto (ex.: "Aluguel")                |
| `due_day`     | int     | Dia do vencimento mensal (1-31)               |
| `value`       | decimal | Valor base (vira `default_value` no template) |

> **Nota:** o status de pagamento **não vem da entrada**. A entrada define **gastos esperados**; o controle de "já foi pago" é estado da [`fixed_expense_entry`](./schema.md#fixed_expense_entry) materializada (ver [§5.1.2](#512-ciclo-mensal--materialização-automática)).

**Carga de planilha — delta sync:**

Cada nova carga **não substitui** a lista mestra. Em vez disso, o sistema faz um **diff contra os templates existentes** usando **matching semântico** via embeddings — robusto a variações de grafia (`Aluguel`, `aluguel apto`, `Aluguel - apto` casam como o mesmo gasto). Quando o match fica abaixo do limiar de confiança ou ambíguo (vários templates próximos), o sistema **pergunta ao usuário no chat** antes de persistir (ver princípio em [§5.6](#56-interface-conversacional)):

- Linha **ainda presente** na planilha → mantém template ativo, atualiza `default_value` se mudou.
- Linha que **sumiu** da planilha → marca template como `active = false` (entries futuras param de ser geradas; histórico permanece).
- Linha **nova** → cria template com `active = true`.

**Edição via chat:**

- "Mudou o aluguel pra 2700" → atualiza `default_value` do template.
- "Remove a academia" → marca template como `active = false`.
- "Adiciona seguro 180 dia 20" → cria template novo.

**Validações obrigatórias sobre a saída do LLM:**

- `value` precisa ser numérico (rejeita "duzentos reais", "R$ —", etc.)
- `due_day` precisa ser inteiro entre 1 e 31
- `description` precisa existir e não ser vazia
- Entradas com campo inválido ou ausente: **planilha** → linha sinalizada para revisão manual; **texto/áudio** → bot pede a informação faltante antes de persistir.

#### 5.1.2. Ciclo mensal — materialização automática

Não precisa de upload mensal. Um **job no dia 1 de cada mês** lê todos os templates com `active = true` e gera as entries do novo mês em [`fixed_expense_entry`](./schema.md#fixed_expense_entry):

- Cria uma entry por template, copiando `description`, `category`, `default_value` (vira `value`) e calculando `due_date` (= primeiro dia do mês + `due_day`).
- Cada entry nasce com `paid = false`.
- O job é **idempotente** — re-rodar não duplica entries (constraint único em `(template_id, reference_month)`).

**Atualizações ao longo do mês:**

- "Paguei o aluguel" → marca `paid = true`, `paid_at = now()` na entry desse mês.
- "Esse mês a escola subiu pra 1300" → atualiza `value` da entry específica (template fica intacto, próximos meses voltam ao `default_value` — a menos que o usuário diga "agora a escola é 1300 todo mês", aí o template é atualizado).

**Verdade histórica:** se o template muda nome ou categoria depois, **entries antigas mantêm o que era na época da geração** (`description` e `category` são denormalizados na entry no momento da materialização).

**Gastos pontuais (não-recorrentes):** o usuário pode registrar um gasto único via chat ("vou pagar IPVA 850 dia 25"). Vira uma entry com `template_id = NULL` — não cria template, não se repete no mês seguinte.

#### 5.1.3. Tipos de gasto fixo

A lista mestra comporta dois tipos conceituais (campo `kind` no template):

- **`recurring`** — contas mensais sem duração definida (aluguel, energia, internet, assinaturas). `commitment_id` fica NULL.
- **`long_term`** — obrigações com duração determinada ou multi-ano (financiamento imobiliário, escola, faculdade). Ligadas a uma entrada em [`long_term_commitment`](./schema.md#long_term_commitment) via `commitment_id`, que carrega metadados extras (total de parcelas, data de fim, etc.).

A diferença permite análises como "quanto do meu gasto mensal é compromisso de longo prazo?" ou "quando esse financiamento termina?".

#### 5.1.4. Extrato bancário

**Origem do arquivo:** o usuário exporta o extrato direto do app do banco e envia pelo Telegram. **Não há template por banco** — o parser é genérico e o LLM interpreta o conteúdo, identificando colunas/campos relevantes e chamando as funções de ingestão apropriadas.

**Identificação do banco:** o sistema **tenta identificar automaticamente** pelo conteúdo do arquivo (cabeçalho, padrões de descrição, marcas no PDF). Se não conseguir, **pergunta ao usuário no chat** com texto livre ("De qual banco é esse extrato?"). A identificação serve como contexto pro LLM-parser, não como gatilho de lógica especializada.

O extrato bancário tem um modelo de ingestão diferente da planilha de gastos fixos:

- **Importações múltiplas no mesmo mês.** O usuário pode importar o extrato quantas vezes quiser ao longo do mês — não precisa esperar o mês fechar. Cada importação **complementa** o escopo mensal existente, não substitui.
- **Escopo mensal.** As transações são sempre vinculadas ao mês em que ocorreram (pela data da transação), independentemente de quando o arquivo foi importado. Um extrato que cobre 15/03 a 15/04 popula **dois meses diferentes**.
- **Deduplicação inteligente.** Cada nova importação é comparada com o que já está armazenado para aquele mês. Transações duplicadas são **descartadas silenciosamente**; só as novas são persistidas.

Uma transação é considerada duplicata de outra já armazenada quando coincidem:

- **Timestamp da transação** (data **e hora** — não apenas a data)
- Valor (com sinal — débito vs. crédito)
- Descrição normalizada (após limpeza de espaços/caixa)
- _(opcional, se disponível)_ identificador único da transação fornecido pelo banco

Se o banco fornece um ID único por transação, ele é o critério primário. Caso contrário, usa-se a combinação **timestamp + valor + descrição**.

**Por que timestamp completo, e não apenas data:** duas transações legitimamente idênticas no mesmo dia (ex.: dois cafés de R$ 10 no mesmo estabelecimento) são distinguidas pela hora. O pressuposto é que o extrato bancário fornece horário com granularidade suficiente; quando a fonte fornece **apenas data**, o parser preenche o horário com `00:00` fictício e transações daquele dia com mesma descrição/valor são tratadas como a mesma entrada (trade-off aceito).

**Transações pendentes → efetivadas:** quando uma transação aparece como "pendente" em uma importação e como "efetivada" em uma importação seguinte, ela é tratada como **atualização do registro existente**, não como nova transação. A chave de correlação é a mesma da deduplicação (ID do banco quando disponível, caso contrário timestamp + valor + descrição); o que muda é apenas o campo de status.

#### 5.1.5. Fatura do cartão de crédito

> **Ponto crítico do projeto.** Faturas parceladas são "dívida futura" que tipicamente somem da visão mensal do usuário. Tratar isso bem é uma das fontes mais concretas de valor do sistema.

**Múltiplos cartões:** o usuário pode ter **vários cartões**, cada um com sua própria fatura. Cada ingestão precisa identificar a qual cartão a fatura pertence. Estratégia em duas etapas:

1. **Auto-detecção pelos últimos 4 dígitos** lidos do PDF, batidos contra [`credit_card.last_four_digits`](./schema.md#credit_card).
2. **Fallback: pergunta no chat com texto livre** — se a auto-detecção falhar (ou for ambígua), o bot pergunta "Qual cartão é esse?" e o usuário responde com nickname ou últimos 4 dígitos. Match case-insensitive contra `credit_card.nickname` ou `last_four_digits`.

As análises do sistema precisam conseguir agregar gastos **por cartão** e **consolidados entre cartões**. Ver entidade [`credit_card`](./schema.md#credit_card).

Cada fatura é analisada por um **agente LLM de ingestão** que extrai, para cada item, os seguintes campos normalizados:

| Campo                    | Tipo    | Descrição                                                       |
| ------------------------ | ------- | --------------------------------------------------------------- |
| `description`            | string  | Descrição do item/compra                                        |
| `value`                  | decimal | Valor da **parcela atual** nessa fatura                         |
| `installment_current`    | int     | Número da parcela na fatura (ex.: 3 em "3/12")                  |
| `installments_total`     | int     | Total de parcelas da compra (ex.: 12 em "3/12"; `1` se à vista) |
| `last_installment_month` | char(7) | `YYYY-MM` — mês/ano em que a última parcela cai                 |

**Agrupamento por compra:** várias linhas em faturas de meses diferentes podem representar a **mesma compra** parcelada. O sistema deve agrupar essas linhas em uma entidade de **compra** (ver [`credit_card_purchase`](./schema.md#credit_card_purchase)), identificando pelo conjunto `(card_id, description, installments_total, first_installment_month)`. Pipeline de matching da descrição:

1. **Normalização determinística**: lowercase + trim + strip de marcadores de parcela (`\d+/\d+`, `_PARC \d+`, etc.) → tenta match exato.
2. **Embeddings semânticos** (mesma infra do [§5.1.1](#511-entrada-de-gastos-fixos--lista-mestra)): se nenhum match exato, compara contra `credit_card_purchase` existentes do mesmo `card_id` + `installments_total`. Match acima do limiar de confiança = mesma compra.
3. **Ambíguo ou abaixo do limiar:** pergunta no chat (princípio [§5.6](#56-interface-conversacional)) — "essa compra de R$ X é parcela 3/12 daquela 'LOJA XYZ' de janeiro?".

**Compras à vista:** tratadas como parcelamento de 1 parcela (`installments_total = 1`, `last_installment_month = mês da fatura`). O modelo é o mesmo, sem caso especial no schema.

> 📌 **Nota — feature futura (não esquecer):** com `last_installment_month` armazenado, o sistema poderá prever a **liberação de custo mensal**. Ex.: "em maio/2027 você vai liberar R$ 850/mês porque 3 parcelamentos terminam em abril/2027". Essa previsão é um dos principais diferenciais planejados para o agente de Investimentos e para a síntese, que podem usar esse "dinheiro futuro liberado" nas recomendações.

**Estado da fatura (`status`):**

A [`credit_card_invoice`](./schema.md#credit_card_invoice) tem dois estados:

- **`draft`** — fatura em formação. Pode estar vazia (nada upado ainda) ou ter dados parciais (usuário enviou um snapshot mid-ciclo do app do banco). Toda invoice nasce nesse estado.
- **`closed`** — fatura oficial pós-fechamento. **Continua aceitando merges/dedups** — estornos e lançamentos retroativos do banco são raros mas reais. Representa a versão de referência pós-`closing_date`.

**Datas de fechamento e vencimento:**

Cada fatura tem `closing_date` (último dia do ciclo de cobrança) e `due_date` (vencimento, tipicamente 7-10 dias depois). Ambas vêm do PDF na 1ª ingestão. O dia do mês fica também em [`credit_card.closing_day`](./schema.md#credit_card) pra inferência futura — não precisa o usuário informar manualmente.

**Job diário de fechamento:**

Job rodando junto com os jobs de alertas ([§5.4.1](#541-arquitetura-baseada-em-jobs-agendados)) percorre `credit_card_invoice` com `status = draft`. Se `closing_date <= today`, transiciona pra `closed`. O sistema fecha sozinho na data certa, sem precisar do usuário re-uploadar.

> 📌 **Nota — feature futura (não esquecer):** com `closing_day` armazenado por cartão, o sistema poderá sugerir **melhor data pra compra parcelada** — ex.: "comprar dia 6 te dá 35 dias de prazo (fecha dia 5, vence dia 15 do mês seguinte); dia 4 te dá só 11 dias". Útil pro agente de Qualidade de Vida e pra síntese ao avaliar compras grandes.

**Validações obrigatórias sobre a saída do LLM:**

- `value` precisa ser numérico
- `installment_current` e `installments_total` precisam ser inteiros com `installment_current ≤ installments_total`
- `last_installment_month` precisa ser consistente com o mês da fatura e o número de parcelas restantes
- `description` precisa existir e não ser vazia
- Linhas inconsistentes são sinalizadas para revisão manual, não descartadas.

#### 5.1.6. Classificação e roteamento do arquivo recebido

Todo arquivo chega via **anexo no Telegram** ([§5.6.3](#563-upload-de-arquivos-via-chat)). O sistema precisa identificar o tipo de documento antes de acionar o parser correto.

**Princípio:** a extensão é um **indício**, não uma decisão definitiva. Quando houver **dúvida** — extensão ausente/ambígua, cabeçalho desconhecido, ou conteúdo que não bate com o que a extensão sugere — o sistema recorre ao **LLM de classificação** para decidir pelo conteúdo. Casos óbvios podem ser roteados por heurística simples, sem LLM.

**Fluxo:**

1. **Verificação prévia (só para PDFs).** Antes de classificar, checar se o PDF tem texto extraível usando **`pdftotext` (Poppler)** — heurística: se a média de caracteres por página for **< ~20**, assume PDF de imagem/scan. A mesma lib é depois reutilizada pelo parser de fatura/extrato pra extrair o texto que vai pro LLM.
   - **PDF vetorial / de texto** — segue para classificação.
   - **PDF de imagem / scan** — **rejeitado.** O bot responde:
     > "Recebi um PDF em formato de imagem. Por favor, envie a versão em texto — geralmente exportada direto do site do banco. Não faço OCR."
     > OCR adicionaria custo, latência e risco de erro significativos. Fora do MVP.

2. **Classificação heurística rápida (resolve o caso óbvio, sem LLM).**
   - CSV/XLSX com cabeçalho que bate claramente com `descricao / valor / vencimento` → planilha de gastos ([§5.1.1](#511-entrada-de-gastos-fixos)).
   - CSV com cabeçalho tipicamente bancário (ex.: `data, histórico, valor, saldo`) → extrato ([§5.1.4](#514-extrato-bancário)).

3. **Classificação por LLM (fallback em caso de dúvida).** Quando a heurística não resolve — extensão desconhecida, cabeçalho ambíguo, conteúdo de PDF, CSV/XLSX que não bate com nenhum padrão conhecido — o LLM recebe uma amostra do arquivo (cabeçalho, primeiras linhas) e devolve uma das categorias:
   - `fixed_expenses_spreadsheet` → [§5.1.1](#511-entrada-de-gastos-fixos)
   - `bank_statement` → [§5.1.4](#514-extrato-bancário)
   - `credit_card_invoice` → [§5.1.5](#515-fatura-do-cartão-de-crédito)
   - `unknown` → rejeita com mensagem explicativa

   A classificação olha para cabeçalho, estrutura e palavras-chave típicas (ex.: "saldo disponível", "fatura", "vencimento", "limite", padrões como `3/12`).

4. **Confirmação ao usuário antes de persistir.** Para qualquer arquivo classificado com sucesso, o bot confirma a interpretação antes de ingerir:

   > "Identifiquei isso como uma fatura do cartão Nubank, mês de referência abril/2026. Confirma para que eu processe?"

   Se o usuário discordar, pode corrigir ("é do Itaú, não do Nubank") e o bot reprocessa com a correção antes de persistir.

### 5.2. Classificação automática

Toda transação ingerida (linha de extrato, item de fatura, linha da planilha de gastos fixos) é classificada em **uma** das categorias abaixo. A classificação é feita por LLM a partir da descrição normalizada e pode ser corrigida pelo usuário — correções ficam armazenadas como sinal de treinamento para futuras classificações.

#### 5.2.1. Taxonomia

| Categoria              | Exemplos                                                                 | Perspectiva principal        |
| ---------------------- | ------------------------------------------------------------------------ | ---------------------------- |
| `housing`              | aluguel, financiamento imobiliário, condomínio, luz, água, gás, internet | Conservador                  |
| `food`                 | mercado, restaurantes, delivery, padaria                                 | Conservador + Qualidade vida |
| `transport`            | combustível, Uber/99, transporte público, manutenção de veículo, IPVA    | Conservador                  |
| `health`               | plano de saúde, farmácia, consultas, exames                              | Conservador                  |
| `education`            | escola, faculdade, cursos, livros, certificações                         | Investimentos (em si mesmo)  |
| `leisure_and_personal` | viagens, bares, cinema, eventos, vestuário, beleza, hobbies              | Qualidade de vida            |
| `subscriptions`        | streaming, academia, SaaS, jornais, apps recorrentes                     | Qualidade de vida            |
| `debt_and_interest`    | juros de rotativo, multas, tarifas bancárias, encargos                   | Conservador                  |
| `income`               | salário, freelance, proventos, reembolsos                                | Todos                        |
| `investments`          | aportes, resgates, rendimentos, aplicações                               | Investimentos                |
| `other`                | fallback — o que não se encaixa claramente                               | —                            |

#### 5.2.2. Notas de design

- **Flat, não hierárquica.** Sem subcategorias no MVP — se a taxonomia crescer, evoluímos para 2 níveis.
- **`debt_and_interest` ≠ parcelamentos.** Parcelamento de uma compra é classificado pela **natureza da compra** (ex.: notebook em 12x → `leisure_and_personal` ou `education`). `debt_and_interest` é reservado para o **custo da dívida em si** (juros, multas, tarifas).
- **Financiamento imobiliário em `housing`.** Apesar de ser tecnicamente uma dívida de longo prazo, classificamos pela finalidade. A separação "compromisso de longo prazo" já existe como dimensão ortogonal no schema (`fixed_expense_template.kind` e `long_term_commitment`).
- **Sinal define despesa vs. entrada.** `income` e `investments` podem ter valor positivo ou negativo (aporte vs. resgate, por exemplo) — a categoria não muda, só o sinal do `value`.
- **`other` deve ser raro.** Se acumular muitas transações em `other`, é sinal de que a taxonomia precisa evoluir.
- **Cache de classificação.** Toda classificação (LLM ou correção do usuário) é persistida em [`transaction_category_cache`](./schema.md#transaction_category_cache), chaveada por descrição normalizada (lower + trim + strip de marcadores de parcela). Hit no cache **pula a chamada LLM** — economia direta de token. Correção do usuário tem precedência sobre cache de LLM e é injetada como **few-shot** (recentes K correções) no prompt do classificador, pra "ensinar" o modelo entre execuções. Sem fine-tuning no MVP.

### 5.3. Detecção de padrões

Análise do histórico de transações pra surfar tendências e anomalias. **Abordagem: SQL determinístico** sobre o banco local — zero custo de LLM no caminho quente. LLM só entra opcionalmente pra **formatar** o insight em texto natural antes de mandar pro chat (mesma filosofia dos alertas em [§5.4](#54-alertas)).

**Padrões cobertos no MVP:**

| Padrão                           | Regra                                                                                          |
| -------------------------------- | ---------------------------------------------------------------------------------------------- |
| **Categoria acima da média**     | Gasto por categoria no mês corrente > **30%** acima da média móvel dos últimos 3 meses         |
| **Concentração no fim do mês**   | > **60%** do gasto total mensal acontece após o dia 20                                         |
| **Subida sustentada**            | Mesma categoria cresce **3 meses seguidos**                                                    |

Limiares (`30%`, `60%`, `3 meses`) são parametrizáveis — ajustáveis em uso conforme calibração.

**Exemplos de insight gerados:**

- "Restaurantes estão **32% acima da média** dos últimos 3 meses"
- "Você concentrou **68% do gasto** depois do dia 20 esse mês"
- "Gasto com `leisure_and_personal` cresce há **3 meses seguidos**"

### 5.4. Alertas

Alertas são um ponto crítico do sistema — precisam ser **úteis, não ruidosos** e **não podem explodir o custo de LLM**.

#### 5.4.1. Arquitetura baseada em jobs agendados

Alertas **não** são avaliados em tempo real a cada evento. Em vez disso, rodam em **jobs agendados**:

- **08:00 (diário)** — contas do dia, projeção do mês.
- **20:00 (diário)** — consolidação, padrões, transações do dia.
- **A cada 5 minutos (cleanup)** — varre `conversation_session` e `debate_session` em busca de estados com ação pendente que excederam TTL ([§5.6.5](#565-estado-da-conversa-e-continuidade)). Pra cada um: **notifica o usuário no Telegram**, depois reseta o `state` (ou marca o debate como `abandoned`). Roda silencioso pra `recent_exchanges` expirando — sem notificação.

Cada execução dos jobs de alerta (08h/20h) segue o pipeline:

1. **Fase determinística (sem LLM).** Queries SQL avaliam regras objetivas sobre os dados já armazenados — é aqui que se decide **se** há alerta.
2. **Fase de LLM (só se disparou).** O LLM é chamado apenas para **formatar e explicar** alertas que já dispararam na fase 1. Sem disparo, sem chamada de LLM.
3. **Agregação.** Múltiplos alertas da mesma execução são consolidados em uma única notificação (não spammar).

Esse desenho mantém o custo de LLM **proporcional aos eventos reais**, não ao número de transações monitoradas.

#### 5.4.2. Catálogo de alertas

Organizados pela perspectiva do agente que mais se beneficia:

**Conservador (risco / estabilidade):**

- **Projeção de fechamento do mês.** Saldo atual + entradas previstas − gastos previstos até o fim do mês. Alerta se o saldo projetado ficar negativo em algum dia.
- **Conta vencida e não paga** — `due_date < hoje` e `paid = false` (atraso).
- **Fatura de cartão acima da média.** Fatura do mês corrente > média dos últimos 3 meses em > X% (ex.: 20%).
- **Categoria estourando o padrão.** Em qualquer ponto do mês, gasto acumulado em uma `categoria` já passou da média mensal dos últimos 3 meses.

**Qualidade de vida:**

- **Gasto com lazer zerado há N semanas.** Sinal de aperto financeiro ou restrição não-intencional — interessa o agente de QoL saber.
- **Assinatura nova detectada.** Cobrança recorrente inédita em `subscriptions` — convém o usuário confirmar que é desejada.
- **Excesso de assinaturas em uma mesma subcategoria.** Detecta quando o usuário tem **múltiplas assinaturas ativas do mesmo tipo** (ex.: 3 plataformas de streaming de vídeo, 2 de música, 4 de SaaS de produtividade). Dispara **no máximo 1x por mês** — não a cada job — pra não virar ruído. Convida o usuário a validar se faz sentido manter todas.
  - **Subcategorização necessária.** Classificar cada `subscriptions` numa subcategoria granular: `streaming_video`, `streaming_music`, `software_saas`, `gym`, `news_media`, `cloud_storage`, `other`. A classificação é feita pelo LLM no momento da ingestão.
  - **Limiar:** ≥ 3 assinaturas ativas na mesma subcategoria (configurável pelo usuário).
  - **Agendamento:** rodar apenas no **primeiro job das 08h de cada mês** (dia 1).

**Investimentos / Longo prazo:**

- **Parcela termina neste mês → liberação no próximo.** Para toda `credit_card_purchase` com `last_installment_month = mês corrente`: "R$ Y/mês ficam livres a partir de [próximo mês]". (É o alerta que conecta com a nota de [§5.1.5](#515-fatura-do-cartão-de-crédito).)
- **Sobra consistente há N meses.** Se o usuário terminou os últimos 3 meses no azul com saldo > X, sugerir avaliar um aporte.
- **Compromisso de longo prazo terminando.** `long_term_commitment.end_date` em < 3 meses — usuário precisa planejar o que fazer com o valor que vai liberar.

**Transversais:**

- **Contas que vencem hoje** — disparado no job das 08h, lista os `fixed_expense_entry` com `due_date = hoje` e `paid = false`. Lembrete operacional sem viés de agente específico.
- **Fatura fechou.** Evento bom pra revisar — o usuário pode conferir antes do vencimento.

#### 5.4.3. Configuração pelo usuário

**Política de defaults:** todos os alertas vêm **ativados por padrão**, com limiares pré-definidos que fazem sentido para o caso geral. O usuário pode:

- **Desativar** qualquer alerta individualmente.
- **Ajustar o limiar** dos alertas que possuem parâmetro configurável.

| Alerta                                           | Default | Parâmetro configurável                       |
| ------------------------------------------------ | ------- | -------------------------------------------- |
| Contas que vencem hoje                           | ligado  | — (sem parâmetro)                            |
| Projeção de fechamento do mês                    | ligado  | saldo crítico (default: `< R$ 0`)            |
| Conta vencida e não paga                         | ligado  | — (sem parâmetro)                            |
| Fatura de cartão acima da média                  | ligado  | % acima da média de 3 meses (default: `20%`) |
| Categoria estourando o padrão                    | ligado  | % da média de 3 meses (default: `100%`)      |
| Gasto com lazer zerado há N semanas              | ligado  | N semanas (default: `3`)                     |
| Assinatura nova detectada                        | ligado  | — (sem parâmetro)                            |
| Excesso de assinaturas em uma mesma subcategoria | ligado  | mínimo na subcategoria (default: `3`)        |
| Parcela termina neste mês → liberação no próximo | ligado  | — (sem parâmetro)                            |
| Sobra consistente há N meses                     | ligado  | N meses (default: `3`)                       |
| Compromisso de longo prazo terminando            | ligado  | antecedência em meses (default: `3`)         |
| Fatura fechou                                    | ligado  | — (sem parâmetro)                            |

Persistência: tabela [`alert_config`](./schema.md#alert_config) (uma linha por alerta do catálogo). Pré-populada no bootstrap com os defaults acima.

> **Onde mora `subscription_subcategory`:** campo enum nullable em [`fixed_expense_template`](./schema.md#fixed_expense_template) e [`credit_card_purchase`](./schema.md#credit_card_purchase) (mesmo enum nas duas). O alerta "excesso de assinaturas" agrega ambas via `UNION` antes de contar por subcategoria.

### 5.5. Crítica de decisões financeiras

**Entrada do usuário:**

> "Quero comprar X por R$ 2000"

**Saída esperada** — cada agente produz sua análise:

- **Conservador:** impacto na reserva, risco financeiro
- **Qualidade de vida:** ganho de satisfação
- **Longo prazo:** valor futuro caso investido

O resultado final é uma **explicação rica e agregada**, não uma resposta binária.

### 5.6. Interface conversacional

> **Princípio: o sistema pergunta em indecisões.** Sempre que houver dúvida razoável — ambiguidade de match, classificação de baixa confiança, identificador (banco/cartão) não detectado, dado faltando, valor divergente do esperado — o sistema **pergunta ao usuário no chat** em vez de chutar e seguir. O custo de uma pergunta extra é menor que o custo de persistir dado errado em silêncio. Esse princípio se aplica em todas as camadas (parser, classificador, matching, debate) e é citado pontualmente onde aparece.

#### 5.6.1. Linguagem natural + function calling

O usuário se comunica em texto livre. O LLM interpreta a intenção e executa a ação correspondente via **function calling** — todas as capacidades descritas neste PRD (ingerir arquivo, listar alertas, configurar alerta, avaliar decisão de compra, consultar gastos, etc.) são expostas como **funções invocáveis pelo modelo**.

**Exemplos de interação:**

> "Quais alertas eu tenho ativos?"
> → modelo chama `list_alerts(status='active')` e formata a resposta em texto.

> "Detalha meus gastos do dia 12/04"
> → modelo chama `get_transactions(date='2026-04-12')` e resume.

> "Sobraram R$ 1.000 esse mês, compro um celular novo?"
> → modelo dispara o fluxo de debate multi-agente (ver [§6.4](#64-protocolo-de-debate)) e retorna a recomendação agregada.

> "Desativa o alerta de categoria estourando o padrão"
> → modelo chama `update_alert_config(alert='category_over_average', enabled=false)`.

O usuário também pode **pedir o menu** explicitamente ("o que você sabe fazer?"), e o bot lista as capacidades — mas o fluxo principal é **texto livre**, não navegação por comandos.

**Cache do grupo de tools** ([`tools.md`](./tools.md)): o grupo classificado pra mensagem fica em [`conversation_session.state_payload`](./schema.md#conversation_session) e é reusado enquanto `state != idle`. Reset do grupo acontece (a) ao voltar pro `idle`, ou (b) quando `state_updated_at` expira o TTL (default 30 min) — o que vier primeiro. Evita re-classificar grupo a cada turno de uma mesma conversa.

#### 5.6.2. Entrada por áudio

> **Princípio:** áudio é uma **camada de entrada**, não uma feature. O Speech-to-Text roda **uma vez** no handler do Telegram, antes do orquestrador. A partir do orquestrador, o fluxo é idêntico ao do texto. Consequência: **toda funcionalidade conversacional do sistema funciona via áudio automaticamente**, sem código específico por feature. Adicionar um novo comando/intent no chat habilita o mesmo comando via voz no mesmo PR.

O usuário pode enviar **mensagens de voz**. O sistema:

1. Recebe o áudio do Telegram.
2. Passa pelo **Speech-to-Text local** (`faster-whisper`, ver [§7.4](#74-integrações-externas)) para transcrever.
3. **Trata o texto transcrito como se fosse uma mensagem de texto normal** — injeta no orquestrador via mesmo handler usado pra mensagens de texto.

Em transcrições de baixa confiança, o orquestrador pode confirmar o que entendeu antes de agir, especialmente em comandos de escrita (marcar pagamento, alterar template, etc.).

#### 5.6.3. Upload de arquivos via chat

Planilhas, extratos e faturas são enviados como **anexos** no chat do Telegram. O bot roteia o arquivo conforme a lógica descrita em [§5.1.6](#516-classificação-e-roteamento-do-arquivo-recebido) — extensão define o caminho inicial; PDFs passam por classificação de conteúdo (extrato vs. fatura) e PDFs de imagem são rejeitados sem OCR.

Fluxo típico:

> _usuário envia arquivo "fatura_nubank_abril.pdf"_
> bot: "Identifiquei uma fatura do cartão Nubank (mês de referência abril/2026). Confirma?"
> usuário: "sim"
> bot: "Ingestão concluída: 32 itens, 3 novos parcelamentos detectados."

#### 5.6.4. Localização (i18n)

**Princípio:** o sistema mantém uma separação rígida entre **representação interna** (sempre em inglês) e **apresentação ao usuário** (no idioma configurado).

**Por que essa separação:**

- **LLM opera melhor em inglês.** Enums, campos de schema, categorias, rótulos de classificação — tudo que atravessa prompts e structured outputs fica em inglês por eficiência e consistência.
- **Usuário fala no idioma dele.** Respostas do bot, menus, explicações da síntese, mensagens de erro — tudo passa por uma camada de tradução antes de chegar ao Telegram.

**O que fica em cada lado:**

| Não traduzido (interno)                                                                             | Traduzido para o idioma do usuário (apresentação) |
| --------------------------------------------------------------------------------------------------- | ------------------------------------------------- |
| Schema do debate ([§6.4.1](#641-mensagem-estruturada-json-com-schema))                              | Respostas do bot no chat                          |
| Taxonomia de categorias ([§5.2.1](#521-taxonomia))                                                  | Nome da categoria ao exibir no chat               |
| Rótulos de classificação de arquivo ([§5.1.6](#516-classificação-e-roteamento-do-arquivo-recebido)) | Confirmação ao usuário sobre o arquivo recebido   |
| Subcategorias de assinaturas ([§5.4.2](#542-catálogo-de-alertas))                                   | Texto do alerta no chat                           |
| Mensagens de log e erros internos                                                                   | Perguntas do bot ("Qual o vencimento?")           |
| **Prompts do LLM**                                                                                  | Texto de respostas do debate/síntese              |
| **Output da CLI** (`polaris stats`, `polaris logs`, etc.)                                           | Mensagens de confirmação de ingestão              |

**Locales suportados (MVP):**

- `pt-BR` — Português (Brasil) — default
- `en-US` — English (United States)

**Configuração:** via env var `LOCALE` no deploy ([§7.5.2](#752-configuração-env-vars)) e via CLI em runtime ([§7.5.6](#756-cli-de-administração)).

**Estratégia de extração de strings (em camadas):**

Não extrair tudo upfront — só o que **realmente muda entre locales**:

| Camada                | O que entra                                                                                 | Onde                                           |
| --------------------- | ------------------------------------------------------------------------------------------- | ---------------------------------------------- |
| **1 — Dados fixos**   | Nomes das categorias da taxonomia + subcategorias de assinatura                             | `i18n/pt-BR.json` e `i18n/en-US.json` (fechado, pequeno) |
| **2 — Templates**     | Templates de alerta, confirmações canônicas do bot, mensagens de erro padrão                | Mesmos JSONs, expandindo conforme aparece     |
| **3 — Não traduz**    | Logs, prompts do LLM, output da CLI                                                         | Hardcoded no código — nunca passa pelo formatter |

**Texto dinâmico do debate / síntese / análises:** os agentes geram a resposta na linguagem natural escolhida; o **formatter i18n final** garante que a saída chegue ao Telegram no `LOCALE` do usuário. Em `pt-BR` (default) o formatter é tipicamente identidade.

**Implementação:** dicionário de strings por locale em `i18n/pt-BR.json` e `i18n/en-US.json`, usado pela camada de apresentação para traduzir identificadores internos (ex.: categoria `housing` → "Moradia" / "Housing") antes de enviar a resposta ao Telegram.

#### 5.6.5. Estado da conversa e continuidade

O sistema precisa lidar com dois tipos distintos de memória conversacional:

**A. Continuidade de diálogo (follow-ups).** Quando o usuário pergunta "gastos do dia 10" e depois "o iFood é recorrente?", o LLM precisa saber o que é "iFood" — informação que só existe na mensagem anterior do bot.

**B. Retomada de debate pausado.** Quando um agente em §6.4 pediu info via `missing_info` e o orquestrador pausou pra perguntar, a resposta do usuário pode chegar **horas depois**. O sistema precisa reconhecer que é continuação daquele debate e retomar o estado exato.

**Solução: máquina de estado conversacional + sliding window.**

Duas tabelas no SQLite (ver [`conversation_session`](./schema.md#conversation_session) e [`debate_session`](./schema.md#debate_session)):

- **`conversation_session`** — efêmera, uma por usuário. Guarda `state` (`idle` | `awaiting_debate_answer` | `awaiting_confirmation` | `awaiting_file_classification`), `state_payload` (contexto do estado), e `recent_exchanges` (janela deslizante das últimas N interações).
- **`debate_session`** — durável, uma por debate em andamento. Guarda snapshot congelado, mensagens R1/R2, pergunta pendente, status.

**Fluxo ao receber mensagem nova:**

```
1. Gateway valida telegram_user_id.
2. Carrega conversation_session do usuário.
3. Ramifica por state:
   - idle → nova intenção (orquestrador + function calling + recent_exchanges como contexto)
   - awaiting_debate_answer → carrega debate_session, injeta resposta, retoma debate
   - awaiting_confirmation → resolve confirmação pendente (ex.: ingestão de arquivo)
4. Atualiza recent_exchanges (append da mensagem + resposta).
5. Atualiza state conforme o resultado.
```

**Sliding window — valores default:**

| Parâmetro                              | Default    | Racional                                      |
| -------------------------------------- | ---------- | --------------------------------------------- |
| Tamanho da janela (`recent_exchanges`) | 10 pares   | Suficiente pra follow-ups; caps token cost    |
| TTL de `state` e `state_payload`       | 30 minutos | Se o usuário não responder à pergunta, reseta |
| TTL de `recent_exchanges`              | 2 horas    | Depois disso, contexto é esquecido            |
| Max duração de `debate_session`        | 24 horas   | Depois abandona debate e avisa usuário        |

**Por que não RAG:** é só histórico de mensagens recentes, não recuperação de documentos por similaridade. RAG seria caminhão de mudança pra caixa de sapatos.

**Por que não Redis:** SQLite embarcado (§7.5.4) resolve perfeitamente — single-user, sem concorrência. Adicionar Redis quebraria a promessa de "docker run e pronto".

**Detecção de fim de conversa:**

- **TTL temporal (default):** 30 min sem atividade → `state` volta pra `idle`.
- **Reset explícito:** usuário diz "esquece", "muda de assunto" → orquestrador detecta e reseta.
- **LLM flag (pós-MVP):** LLM pode anotar respostas com `closes_topic: true` pra reset semântico. Opcional.

**Notificação na expiração:** quando um `state` com **ação pendente** expira por TTL, o sistema **avisa o usuário no Telegram** antes de resetar — pra ele saber que aquela pergunta/confirmação caducou e não ficar perdido na conversa seguinte:

| Estado expirando                        | Notifica?                                      |
| --------------------------------------- | ---------------------------------------------- |
| `awaiting_debate_answer` (30 min)       | ✅ Sim                                         |
| `awaiting_confirmation` (30 min)        | ✅ Sim                                         |
| `awaiting_file_classification` (30 min) | ✅ Sim                                         |
| `debate_session → abandoned` (24h)      | ✅ Sim                                         |
| `recent_exchanges` (2h, silencioso)     | ❌ Não — só memória passiva, sem ação pendente |

Mensagem típica: _"Faz 30 min que aguardo sua resposta sobre [contexto]. Vou encerrar essa pendência — quando quiser retomar, é só pedir."_

A varredura é feita por um cleanup job recorrente (ver [§5.4.1](#541-arquitetura-baseada-em-jobs-agendados)).

**Caso de borda — usuário ignora pergunta do debate:** se `state = awaiting_debate_answer` e o usuário manda uma nova pergunta em vez de responder, o default é **descartar o debate abandonado** e tratar a nova pergunta normalmente (log warning). Opção alternativa — o bot perguntar se quer manter o debate — fica como consideração pós-MVP.

---

## 6. Arquitetura dos agentes

### 6.1. Princípios de design

1. **Nenhum agente tem posição fixa.** Cada agente representa uma **perspectiva de análise**, não uma opinião pré-definida. Ele pode recomendar "gaste", "não gaste" ou "espere" dependendo do contexto.
2. **Cada agente otimiza uma função objetiva.** A perspectiva é definida pela métrica que o agente busca maximizar/minimizar, não por uma personalidade.
3. **Agentes investigam antes de opinar.** Antes de emitir recomendação, o agente consulta os dados disponíveis e, se faltar informação crítica, **pode fazer perguntas** (ao sistema ou ao usuário).
4. **Agentes podem mudar de posição durante o debate.** Se outro agente trouxer um dado relevante, a recomendação é atualizada — não é defesa de posição.
5. **Explicabilidade obrigatória.** Toda recomendação precisa citar os dados e cálculos que a fundamentaram.

### 6.2. Agentes

#### 6.2.1. Conservador

**Função objetiva:** minimizar risco financeiro e preservar estabilidade.

**Olha para:**

- Risco de atraso em contas
- Nível da reserva de emergência
- Uso de juros / crédito rotativo
- Volatilidade dos gastos recentes

**Não é:** um agente que sempre nega. Se a saúde financeira está sólida e o usuário está há muito tempo sem gastar consigo, o Conservador pode **apoiar** um gasto de qualidade de vida ou de investimento pessoal.

#### 6.2.2. Qualidade de vida

**Função objetiva:** maximizar satisfação e bem-estar do usuário ao longo do tempo.

**Olha para:**

- Necessidade real vs. impulso
- Frequência de gastos de lazer / conforto
- Planos futuros do usuário (viagem, mudança, cursos)
- Estado atual do bem em questão (celular quebrado vs. celular atual funcionando)

**Não é:** um agente que sempre aprova. Um gasto impulsivo que desloca um plano maior pode ser **desaconselhado** por ele mesmo.

#### 6.2.3. Investimentos / Mercado

**Função objetiva:** maximizar retorno esperado do capital disponível.

**Olha para:**

- Rentabilidade esperada se o valor for aplicado (renda fixa, variável, etc.)
- Cenário macro / condições de mercado
- Valor futuro do dinheiro (inflação, juros compostos)
- Oportunidades relevantes no momento

**Entrega:** comparativos concretos — "R$ 1.000 hoje ≈ R$ X em 5 anos a Y% ao ano" — para que a decisão considere o custo de oportunidade.

**Fonte de dados (MVP):** taxas **estáticas** configuradas pelo usuário, gravadas em [`market_rate`](./schema.md#market_rate). Sem APIs externas no MVP. Pré-populadas no bootstrap com valores iniciais razoáveis (`cdi_yearly`, `selic_yearly`, `inflation_yearly`, `user_benchmark_pct_of_cdi`). Atualizáveis via CLI (`polaris market set <key> <value>`) ou pelo chat ("CDI agora é 13%" → tool `update_market_rate`).

### 6.3. Juiz determinístico, síntese e ponderação

A decisão final **não é produzida por um agente LLM**. O "Juiz" do Polaris é uma **função determinística de síntese** que agrega as mensagens estruturadas dos agentes ([§6.4](#64-protocolo-de-debate)) em uma recomendação final.

**Decisão de arquitetura:** não há quarto agente LLM decidindo o veredito no MVP. Os 3 agentes LLM discutem; o juiz determinístico aplica regras, pesos e validações. Isso mantém o diferencial multiagente, mas reduz risco de alucinação, inconsistência e custo em uma decisão financeira sensível.

**Por que determinístico em vez de juiz LLM:**

- **Rastreabilidade.** Cada peso aplicado é código que dá pra logar e auditar ("Conservador pesou 0.5 porque saldo projetado ficou abaixo de 20% do gasto médio").
- **Consistência.** Mesmo input produz o mesmo output — sem variação estocástica na decisão.
- **Sem "debate teatro".** Evita o risco de um juiz LLM funcionar como decisor de fato, com os 3 agentes virando conselheiros ignoráveis.
- **Explicabilidade.** [§6.1](#61-princípios-de-design) exige explicabilidade obrigatória — código é mais explicável que outro LLM.

**O que o juiz determinístico faz:**

1. Coleta todas as mensagens JSON dos agentes ao longo das rodadas.
2. Descarta mensagens sem `data_used` preenchido (guard contra overconfidence — ver [§6.4.1](#641-mensagem-estruturada-json-com-schema)).
3. Calcula pesos contextuais por regras explícitas (tabela abaixo).
4. Produz o veredito estruturado: `{ recommendation, confidence, rationale, arguments_by_agent, data_cited, weights_applied, caveats }`.
5. Passa para o formatter LLM, que **apenas reformata** em prosa amigável ao usuário — não altera `recommendation`, `confidence`, `weights_applied` nem `caveats`.

**Regras de ponderação (viram código, não prompt):**

| Condição observada nos dados                | Efeito na ponderação                     |
| ------------------------------------------- | ---------------------------------------- |
| Saldo projetado próximo do limite           | Perspectiva Conservadora ganha peso      |
| Reserva de emergência já consolidada        | Perspectiva Investimentos ganha peso     |
| Baixa frequência de gastos pessoais         | Perspectiva Qualidade de vida ganha peso |
| Decisão com impacto marginal no longo prazo | Peso distribuído mais uniformemente      |

**Limiares iniciais (parametrizáveis):**

| Sinal                                          | Limiar inicial                                                              |
| ---------------------------------------------- | --------------------------------------------------------------------------- |
| Saldo projetado próximo do limite              | < 20% do gasto fixo mensal médio (ou < R$ 500 absoluto, o que for maior)    |
| Reserva de emergência consolidada              | ≥ 3 meses de gasto fixo mensal                                              |
| Baixa frequência de gastos pessoais            | < 1 transação em `leisure_and_personal` em 30 dias                          |
| Decisão com impacto marginal no longo prazo    | < 5% do gasto fixo mensal médio                                             |

Limiares são **parametrizáveis** e calibráveis em uso.

> **Aposta vs. fallback.** O juiz determinístico é a aposta inicial pelos motivos acima. Se em uso real as regras se mostrarem rígidas demais, a expansão aceitável não é trocar o juiz por uma LLM decisora diretamente, e sim adicionar uma etapa LLM de **crítica não vinculante**: ela aponta nuances ou riscos omitidos, mas o veredito final continua sendo calculado pelo juiz determinístico.

### 6.4. Protocolo de debate

O debate é o mecanismo pelo qual os 3 agentes ([§6.2](#62-agentes)) produzem recomendações fundamentadas que o juiz determinístico ([§6.3](#63-juiz-determinístico-síntese-e-ponderação)) depois agrega. O protocolo é projetado explicitamente contra quatro falhas comuns em sistemas multi-agente:

- **Talk-past** — agentes respondendo generalidades, não os argumentos específicos dos outros.
- **Loops infinitos** — A contradiz B, B contradiz A, sem convergir.
- **Consenso prematuro** — agente cede sem argumento bom (ancoragem por quem falou primeiro).
- **Custo explodindo** — sem cap, cada decisão vira 20+ LLM calls.

Cada decisão de design abaixo ataca pelo menos uma dessas falhas.

#### Contrato do snapshot de debate

O snapshot é a única fonte de fatos financeiros disponível aos agentes e ao juiz determinístico durante uma decisão. Ele é materializado antes da R1, persistido em `debate_session.snapshot` e tratado como imutável, exceto quando o usuário responde a uma pergunta de `need_info` e o orquestrador injeta o novo dado como um campo explícito em `user_supplied_context`.

Campos mínimos do snapshot:

| Campo | Conteúdo |
| ----- | -------- |
| `decision_request` | Item, valor total, número de parcelas, valor da parcela, data pretendida e intenção declarada pelo usuário |
| `cashflow_projection` | Saldo atual, saldo projetado por mês, entradas previstas, gastos fixos, faturas e parcelas abertas por 12 meses |
| `emergency_reserve` | Valor atual, alvo em meses de gasto fixo e percentual coberto |
| `spending_patterns` | Médias de 30/90 dias por categoria, lazer/qualidade de vida, assinaturas, anomalias recentes |
| `credit_card_commitments` | Parcelamentos atuais, parcelas futuras, compras terminando e custo mensal que será liberado |
| `market_assumptions` | Taxas em `market_rate` usadas pelo agente de Investimentos |
| `data_quality` | Dados ausentes, baixa confiança de ingestão, meses sem histórico suficiente e ressalvas obrigatórias |
| `user_supplied_context` | Respostas do usuário durante pausas do debate, sem sobrescrever o snapshot original |

Agentes não podem inventar dados fora do snapshot. Quando um dado relevante não existir, devem usar `need_info` ou registrar caveat.

#### 6.4.1. Mensagem estruturada (JSON com schema)

Toda mensagem produzida por um agente segue um **schema fixo**. Texto livre não é aceito — a estrutura força especificidade.

> **Convenção (ver [§5.6.4](#564-localização-i18n)):** todos os identificadores que trafegam em estruturas consumidas/produzidas pelo LLM (nomes de campos, enums, categorias, nomes de agentes) são em **inglês**. A tradução para o idioma do usuário acontece na **camada de apresentação (i18n)**. Essa regra vale também para a taxonomia de categorias ([§5.2.1](#521-taxonomia)), campos extraídos por parsers ([§5.1.1](#511-entrada-de-gastos-fixos), [§5.1.5](#515-fatura-do-cartão-de-crédito)) e rótulos de classificação ([§5.1.6](#516-classificação-e-roteamento-do-arquivo-recebido)).

```json
{
  "agent": "conservative" | "quality_of_life" | "investments",
  "round": 1 | 2 | 3,
  "stance": "favorable" | "against" | "conditional" | "need_info",
  "confidence": "low" | "medium" | "high",
  "key_arguments": ["..."],
  "data_used": ["current_balance", "leisure_spend_90d", "..."],
  "responds_to": [
    {
      "agent": "quality_of_life",
      "argument_idx": 0,
      "type": "refute" | "complement" | "concede"
    }
  ],
  "conditions": ["..."],
  "missing_info": ["..."]
}
```

**Validações obrigatórias:**

- Toda mensagem é validada contra o schema antes de ser aceita. Mensagem inválida é **rejeitada** (opcionalmente com retry do mesmo agente).
- `data_used` **não pode ser vazio** — mensagem sem dado citado é descartada (guard contra overconfidence).
- `responds_to` é **obrigatório em R2 e R3** — ausência é sinal de talk-past; a mensagem é rejeitada.
- `confidence` precisa refletir a qualidade dos dados usados. Snapshot pobre ou `data_quality` com ressalvas críticas não pode gerar `confidence = high`.
- `conditions` é obrigatório quando `stance = conditional`.
- `missing_info` é obrigatório quando `stance = need_info`.
- Validação de `responds_to` no MVP é **estrutural apenas** (verifica que o `agent` + `argument_idx` apontam pra mensagem existente). Validação **semântica** (o agente realmente refuta o argumento citado, não só menciona) fica fora do MVP — adicionar checker LLM entre rodadas se virar problema observado.

**Distinção `conditional` vs. `need_info`:**

- **`conditional`** — recomendação depende de uma condição **resolvível com os dados do snapshot ou cálculo derivado**. O juiz determinístico checa a condição automaticamente (ex.: "favorable se reserva > 6 meses de gasto" → juiz olha o snapshot e decide).
- **`need_info`** — recomendação depende de **input adicional do usuário** que não está no snapshot. Pausa o debate e pergunta no chat ([§6.4.5](#645-pergunta-ao-usuário-entre-rodadas)).

#### 6.4.2. Ordem das rodadas

**R1 — paralela.** Os 3 agentes recebem **apenas o snapshot de dados** e opinam isolados. Nenhum agente vê a resposta do outro em R1.

> **Por que paralela:** evita ancoragem. Se um agente falasse primeiro em sequência, os outros tenderiam a se posicionar em relação a ele e não aos dados brutos.

**R2 — sequencial, ordem fixa.** Conservador → Qualidade de Vida → Investimentos. Cada agente, na sua vez, vê:

- O snapshot (mesmo de R1).
- As 3 mensagens R1.
- As mensagens R2 dos que já falaram nesta rodada.

> **Por que sequencial:** refutação só faz sentido tendo lido o outro. A ordem é fixa e conhecida — não para favorecer ninguém, mas para tornar o jogo previsível e reproduzível.

**R3 — condicional.** Só dispara se **ambas** as condições forem verdadeiras:

1. Algum agente **mudou de stance** entre R1 e R2.
2. Outro agente marcou `responds_to` com `type: refute` ao novo argumento.

Sem esse gatilho duplo, R3 não acontece.

#### 6.4.3. Visibilidade progressiva

| Rodada | O que o agente vê                                                             |
| ------ | ----------------------------------------------------------------------------- |
| R1     | Snapshot de dados + system prompt da sua função objetiva                      |
| R2     | O acima + todas as mensagens R1 + as mensagens R2 que já vieram na ordem fixa |
| R3     | Tudo acumulado                                                                |

Agentes **não veem** debates passados do mesmo usuário. Cada decisão é zero-shot em termos de debate — o histórico entra apenas via `data_used` (padrões de gasto, saldos, etc.).

#### 6.4.4. Critério de parada (triplo — qualquer um encerra)

1. **Cap de rodadas atingido.** Máximo 3 rodadas (R1 + R2 garantidas + R3 condicional).
2. **Stances compatíveis.** Todos `favorable`, ou mix `favorable + conditional` em que a condição já é satisfeita pelos dados.
3. **Sem refutação pendente.** Nenhum `responds_to: refute` em aberto ao final da rodada.

> **Nota de calibração:** começamos com o cap de 2+1 rodadas. Se durante a implementação observarmos convergência insuficiente (decisões ainda incipientes ao fim de R2), revisamos o cap.

#### 6.4.5. Pergunta ao usuário entre rodadas

Agentes **não interrompem** o debate para falar diretamente com o usuário. Em vez disso:

- Preenchem `missing_info` em suas próprias mensagens.
- Ao final de cada rodada, o **orquestrador** ([§7.1](#71-componentes)) agrega os `missing_info`:
  - **2+ agentes** pediram o mesmo dado (ou variações próximas) → orquestrador **pausa** o debate, formula **uma única pergunta** no chat, e retoma com o dado injetado no snapshot.
  - **1 agente só** pediu → segue sem perguntar. A resposta final inclui ressalva ("Conservador opinou com reserva por falta de X").
- **Apenas o orquestrador** conversa com o usuário. Agentes nunca falam direto com humano.

> **Por que só entre rodadas:** 3 agentes disparando perguntas independentes resultaria em UX péssima no Telegram. Concentrar no orquestrador permite **uma pergunta consolidada** por rodada e fluxo coerente no chat.

**Persistência da pausa:** quando o debate é pausado, o estado completo (snapshot, R1, R2 parcial, agente esperando) é gravado na tabela [`debate_session`](./schema.md#debate_session) e o usuário é marcado com `state = awaiting_debate_answer` em [`conversation_session`](./schema.md#conversation_session). Quando a resposta chega — mesmo horas depois, mesmo após restart do container — o sistema recupera o estado exato e retoma. O mecanismo interno é o `interrupt` + `checkpointer` do LangGraph ([§7.2](#72-stack-técnica)), usando SQLite como backend.

#### 6.4.6. Casos degenerados (comportamento esperado)

- **Primeira interação do usuário** (snapshot pobre) — juiz determinístico roda com aviso "sem histórico suficiente, default conservador".
- **Agentes concordam já em R1** — encerra ali, não aciona R2.
- **Todos os agentes pedem a mesma informação em R1** — orquestrador pergunta ao usuário antes de acionar R2, sem debate inútil.
- **Usuário não responde à pergunta** — juiz determinístico roda com os dados existentes + ressalva.
- **Mensagem malformada** (schema inválido) de um agente — descarta; juiz determinístico roda com os 2/3 agentes válidos + aviso de "resposta parcial".
- **Agente timeout** — o debate respeita um **deadline global de 150s** para a operação iniciada no chat ([§8](#8-requisitos-não-funcionais)). Chamadas individuais recebem timeouts menores derivados desse deadline: R1 paralela até 45s, R2/R3 até 25s por agente, formatter até 10s, com margem para persistência e Telegram. Se uma chamada estourar, mesmo tratamento da mensagem malformada. **Sem retry** em timeout — uma chamada lenta já ameaça o teto da operação.

> **Contingência de custo.** O caminho típico usa ~7 LLM calls por decisão (3 agentes × 2 rodadas + formatter), e R3 pode levar o teto a ~10. Se observado em uso real (via `polaris stats`), uma otimização contingente é **cachear o snapshot entre debates próximos no tempo** (ex.: 2 perguntas seguidas do usuário sobre compras diferentes na mesma janela de 10min reusam o mesmo snapshot). Não está no MVP — fica registrada como caminho conhecido se virar gargalo.

#### 6.4.7. Encerramento e entrega ao juiz determinístico

Quando qualquer um dos critérios de parada ([§6.4.4](#644-critério-de-parada-triplo--qualquer-um-encerra)) é atingido, o debate termina e o sistema passa todas as mensagens estruturadas produzidas pelos agentes ao **juiz determinístico** ([§6.3](#63-juiz-determinístico-síntese-e-ponderação)).

O juiz determinístico:

1. Consolida as recomendações em uma decisão única.
2. Aplica a ponderação determinística (regras de §6.3).
3. Produz a estrutura `{ recommendation, confidence, rationale, arguments_by_agent, data_cited, weights_applied, caveats }`.
4. Entrega ao **formatter LLM**, que **apenas traduz** para o idioma do usuário ([§5.6.4](#564-localização-i18n)) e **formata em prosa amigável** — sem alterar a decisão.

**Fluxo completo do ciclo de decisão:**

```
       snapshot de dados
              │
              ▼
       R1 (paralela)
              │
              │  [missing_info agregado ≥ 2 agentes?
              │     → orquestrador pergunta ao usuário
              │     → dado injetado no snapshot]
              ▼
       R2 (sequencial, ordem fixa)
              │
              │  [critério de parada atingido?
              │     → vai direto para síntese]
              ▼
       R3 (condicional: mudança de stance + refute)
              │
              ▼
       Juiz determinístico (síntese)
              │
              ▼
       Formatter LLM (i18n + formatação)
              │
              ▼
       Resposta ao usuário (Telegram)
```

---

## 7. Arquitetura técnica

### 7.1. Componentes

```
┌──────────────────────────────────────────────┐
│  Telegram Bot (texto, áudio, anexos)         │
└─────────────────────┬────────────────────────┘
                      │
┌─────────────────────▼────────────────────────┐
│  Gateway de acesso                           │
│  (valida user_id autorizado, bloqueia outros)│
└─────────────────────┬────────────────────────┘
                      │
┌─────────────────────▼────────────────────────┐
│  Speech-to-Text (quando input é áudio)       │
└─────────────────────┬────────────────────────┘
                      │
┌─────────────────────▼────────────────────────┐
│  LLM orquestrador (function calling)         │
│  — interpreta intenção e aciona capacidades  │
│  — na volta, delega à apresentação           │
└─────┬────────┬──────────────┬────────────┬───┘
      │        │              │            │
      ▼        ▼              ▼            ▼
  ┌──────┐ ┌────────┐ ┌──────────────┐ ┌─────────┐
  │Ingest│ │Queries │ │ Debate multi-│ │ Gestão  │
  │(clas-│ │de dados│ │  agente +    │ │de config│
  │sific.│ │(gastos,│ │ juiz determ. │ │(alerts, │
  │+pars-│ │alertas,│ │              │ │users,   │
  │ing)  │ │histór.)│ │              │ │LLM,     │
  │§5.1  │ │        │ │              │ │locale)  │
  └───┬──┘ └────┬───┘ └──────┬───────┘ └────┬────┘
      │        │             │              │
      ▼        ▼             ▼              ▼
┌──────────────────────────────────────────────┐
│  Camada de dados (SQLite embarcado)          │
│  (snapshots mensais, transações, cartões,    │
│   compras, compromissos, config, alerts)     │
└──────────────────────────────────────────────┘

Camada de apresentação (i18n + formatação) — §5.6.4
  Resposta interna do orquestrador
   → traduz para locale do usuário (pt-BR | en-US)
   → formata em prosa amigável
   → envia via Telegram Bot

Debate multi-agente — §6.4
  snapshot
   → R1 paralela (Conservador | QoL | Investimentos)
   → [missing_info agregado? orquestrador pergunta ao usuário]
   → R2 sequencial (ordem fixa)
   → [critério de parada? ou R3 condicional]
   → Juiz determinístico / síntese — §6.3
   → retorna ao orquestrador

Jobs agendados (cron 08h e 20h) — §5.4.1
  Fase determinística (SQL decide se dispara)
   → Fase LLM (formata — só se algum alerta disparou)
   → Camada de apresentação (i18n)
   → Telegram Bot (notificação)
```

### 7.2. Stack técnica

| Camada                  | Escolha                                                                                                                         |
| ----------------------- | ------------------------------------------------------------------------------------------------------------------------------- |
| **Linguagem**           | Python 3.11+                                                                                                                    |
| **LLM client**          | LangChain chat models (`ChatOpenAI`, `ChatAnthropic`, `ChatGoogleGenerativeAI`). Default: `gpt-4o-mini` (configurável via CLI). |
| **Multi-agent debate**  | LangGraph (restrito ao subsistema de [§6.4](#64-protocolo-de-debate))                                                           |
| **ETL**                 | pandas (planilhas e extratos)                                                                                                   |
| **Banco de dados**      | SQLite embarcado via SQLAlchemy 2.x                                                                                             |
| **Migrations**          | Alembic (auto-run no startup, ver [§7.5.4](#754-persistência-e-migrations))                                                     |
| **Bot Telegram**        | `python-telegram-bot` v20+ (async)                                                                                              |
| **Scheduler**           | APScheduler (in-process)                                                                                                        |
| **Config / env**        | Pydantic + pydantic-settings                                                                                                    |
| **Validação de schema** | Pydantic                                                                                                                        |
| **CLI**                 | Typer                                                                                                                           |
| **Logging**             | loguru (stdout + arquivo rotativo em `/data/logs/`) + lnav como viewer no container                                             |
| **Testes**              | pytest (unit + integration) + pytest-asyncio + pytest-mock + respx — ver [§7.6](#76-estratégia-de-testes)                       |
| **Lint / format**       | ruff                                                                                                                            |

**Por que LangChain chat models em vez de custom adapter:** como já usamos LangGraph (que depende de `langchain-core`), os wrappers oficiais `langchain-openai` / `langchain-anthropic` / `langchain-google-genai` vêm quase de graça — ~20 linhas de código no `get_llm(provider, model, api_key)`. Normalizam tool use, structured output e formato de mensagens entre os 3 providers. Evita 500+ linhas de adapter custom mantido por nós.

**Por que não LiteLLM:** seria uma dependência a mais (~50MB) oferecendo funcionalidade que já temos via LangChain. Só vale a pena se quisermos suportar dezenas de providers, o que não é o caso.

**Por que os 3 providers (OpenAI, Anthropic, Gemini):** cobrem os principais modelos de qualidade com custos distintos, deixando espaço pro usuário escolher conforme orçamento/privacidade. Outros providers (local via Ollama, Mistral, etc.) ficam como expansão futura.

### 7.3. Modelo de dados

> A **fonte de verdade** do schema é [`./schema.md`](./schema.md). Esta seção é apenas o índice das entidades e suas responsabilidades — colunas, tipos e invariantes ficam lá.
>
> Toda alteração de schema é refletida em [`schema.md`](./schema.md) **e** em uma migration Alembic correspondente ([§7.5.4](#754-persistência-e-migrations)).

O modelo segue o padrão **master + materialização**: a lista mestra de gastos fixos é durável, e um job mensal materializa entries por mês com status de pagamento. Compromissos multi-mês (financiamentos, escola) são metadados separados. Faturas e compras de cartão agregam parcelas pela compra original.

**Entidades:**

| Entidade                                                           | Propósito                                                               |
| ------------------------------------------------------------------ | ----------------------------------------------------------------------- |
| [`fixed_expense_template`](./schema.md#fixed_expense_template)     | Lista mestra de gastos fixos (carga da planilha + edição via chat)      |
| [`fixed_expense_entry`](./schema.md#fixed_expense_entry)           | Materialização mensal com status de pagamento (gerada por job no dia 1) |
| [`long_term_commitment`](./schema.md#long_term_commitment)         | Compromisso multi-mês (financiamento, escola, etc.) — metadados         |
| [`ingestion_log`](./schema.md#ingestion_log)                       | Auditoria de execuções do parser LLM                                    |
| [`credit_card`](./schema.md#credit_card)                           | Cartões cadastrados                                                     |
| [`credit_card_invoice`](./schema.md#credit_card_invoice)           | Cabeçalho de fatura ingerida                                            |
| [`credit_card_purchase`](./schema.md#credit_card_purchase)         | Compra original (agrega parcelas — chave da previsão de liberação)      |
| [`credit_card_invoice_line`](./schema.md#credit_card_invoice_line) | Linha de fatura ligada a uma compra                                     |
| [`conversation_session`](./schema.md#conversation_session)         | Estado da conversa no Telegram (efêmero, sliding window)                |
| [`debate_session`](./schema.md#debate_session)                     | Estado durável de debate em andamento ou pausado                        |
| [`bank_transaction`](./schema.md#bank_transaction)                 | Movimentações da conta bancária (linhas do extrato)                     |
| [`alert_config`](./schema.md#alert_config)                         | Config por alerta (liga/desliga + thresholds)                           |
| [`transaction_category_cache`](./schema.md#transaction_category_cache) | Cache descrição → categoria (LLM e correções unificadas)            |
| [`market_rate`](./schema.md#market_rate)                           | Taxas macro estáticas (CDI, Selic, inflação) pro agente Investimentos   |
| [`llm_config`](./schema.md#llm_config)                             | Singleton — provider/modelo/API key ativos                              |

### 7.4. Integrações externas

**Obrigatórias:**

- **Telegram Bot API** — canal único de entrada/saída com o usuário. Long-polling no MVP ([§7.5.5](#755-telegram-via-long-polling)).
- **Speech-to-Text** — **local, exclusivamente** no MVP. Implementado via [`faster-whisper`](https://github.com/SYSTRAN/faster-whisper) (modelos do HuggingFace, runtime CTranslate2). Default: modelo `small` (~500MB, multilingual, sólido em PT-BR, ~1-2s pra transcrever 30s em CPU). Tamanho configurável via `STT_MODEL_SIZE`. Zero custo por chamada, áudio nunca sai do container. APIs externas (OpenAI Whisper, Google STT) ficam fora de escopo do MVP — podem ser adicionadas depois se houver demanda real.
- **LLM** — três providers suportados via LangChain chat models ([§7.2](#72-stack-técnica)):
  - **OpenAI** (`gpt-4o-mini` default, `gpt-4o` para tarefas pesadas)
  - **Anthropic** (`claude-sonnet-4-6`, `claude-opus-4-7`)
  - **Google Gemini** (`gemini-2.0-flash`, `gemini-2.0-pro`)

  Troca em runtime via CLI (`polaris llm set-provider` / `polaris llm set-model` — ver [§7.5.6.2](#7562-configuração-do-llm)).

  **Structured output** (LangChain `with_structured_output`): cobertura varia por provider — OpenAI tem JSON schema mode estrito, Anthropic via tool use forçado, Gemini via response schema. Estratégia comum em todos: validação contra schema → se falhar, **re-prompt** incluindo o erro de validação, **até 2 retries**. Se todos falharem, registra `error` em [`llm_usage`](./schema.md#llm_usage) e propaga falha amigável (em debate, vira "agente timeout"; em parser, vira flagged para revisão manual). Cobertura efetiva por provider é validada durante implementação da [task 1.1](./tasks.md#11-telegram--llm-básico).

**Consideradas, não obrigatórias no MVP:**

- APIs de Open Finance (acesso programático a extratos) — evitaria o upload manual, mas adiciona complexidade e escopo.
- Serviços de cotação de mercado para o agente de Investimentos.
- Providers LLM adicionais (local via Ollama, Mistral, etc.) — expansão trivial adicionando outro wrapper LangChain.

### 7.5. Implantação e controle de acesso

Modelo **single-user, self-hosted**, distribuído como **imagem Docker pronta para uso**. O objetivo é que o usuário final só precise:

1. Puxar a imagem (`docker pull`)
2. Informar algumas variáveis de ambiente (token do bot, IDs autorizados, chave do LLM)
3. Rodar (`docker run` ou `docker-compose up`)

Sem instalar runtime, sem provisionar banco, sem configurar servidor web.

#### 7.5.1. Distribuição via imagem Docker

Imagem única publicada no **Docker Hub** (`<user>/polaris-agent:latest`) contendo:

- A aplicação (código, scheduler in-process para os jobs das 08h e 20h).
- Banco de dados **SQLite embarcado** (ver [§7.5.4](#754-persistência-e-migrations)).
- Listener do Telegram via **long-polling** (ver [§7.5.5](#755-telegram-via-long-polling)) — não exige URL pública.
- CLI de administração embutida (`docker exec ... polaris ...`).
- **`lnav`** — TUI viewer de logs (~1.5 MB) instalado via apt. Permite filtrar por nível, intervalo de data/hora e queries SQL sobre o log. Ver [§7.5.6.4](#7564-logs).
- **`faster-whisper` + modelo `small`** (~500 MB) — transcrição local de áudios sem custo. Tamanho do modelo configurável via `STT_MODEL_SIZE`. Ver [§7.4](#74-integrações-externas).

**Quickstart:**

```bash
docker run -d \
  --name polaris-agent \
  --restart unless-stopped \
  -v /opt/polaris-agent/data:/data \
  -e TELEGRAM_BOT_TOKEN=... \
  -e AUTHORIZED_TELEGRAM_IDS=123456789 \
  -e LLM_API_KEY=... \
  <user>/polaris-agent:latest
```

Alternativa equivalente via `docker-compose.yml` para quem preferir versionar a configuração.

#### 7.5.2. Configuração (env vars)

| Variável                  | Obrigatório | Descrição                                                                                                                  |
| ------------------------- | ----------- | -------------------------------------------------------------------------------------------------------------------------- |
| `TELEGRAM_BOT_TOKEN`      | sim         | Token do bot criado no BotFather                                                                                           |
| `AUTHORIZED_TELEGRAM_IDS` | sim         | Lista de IDs autorizados (CSV, ex.: `123,456`)                                                                             |
| `LLM_API_KEY`             | sim         | Chave do provedor de LLM                                                                                                   |
| `LLM_PROVIDER`            | não         | Provedor de LLM (default: `anthropic`)                                                                                     |
| `LLM_MONTHLY_BUDGET_USD`  | não         | Teto mensal de gasto com LLM em USD (default: `5`). `0` desabilita o gate. Ver [§7.5.9](#759-controle-de-orçamento-de-llm) |
| `STT_MODEL_SIZE`          | não         | Tamanho do modelo `faster-whisper`: `tiny` \| `base` \| `small` (default) \| `medium`                                      |
| `DATA_DIR`                | não         | Caminho do volume de dados (default: `/data`)                                                                              |
| `TIMEZONE`                | não         | Fuso horário dos jobs agendados (default: `America/Sao_Paulo`)                                                             |
| `LOCALE`                  | não         | Idioma de apresentação: `pt-BR` \| `en-US` (default: `pt-BR`). Ver [§5.6.4](#564-localização-i18n)              |
| `SKIP_AUTO_MIGRATE`       | não         | Se `true`, pula `alembic upgrade head` no startup (default: `false`). Ver [§7.5.4](#754-persistência-e-migrations)         |
| `LOG_LEVEL`               | não         | Nível mínimo: `DEBUG` \| `INFO` \| `WARNING` \| `ERROR` (default: `INFO`)                                                  |

#### 7.5.3. Controle de acesso em runtime

Toda mensagem recebida no bot passa por um **gateway** que checa se o `from.id` do Telegram está em `AUTHORIZED_TELEGRAM_IDS`. Se não estiver, a mensagem é ignorada (ou respondida com uma mensagem fixa tipo "bot privado") e **não chega à camada de LLM** — zero custo de token para acessos não autorizados.

**Modo bootstrap (lista vazia).** Quando `AUTHORIZED_TELEGRAM_IDS` está vazio, o gateway **não autoriza ninguém**, mas loga o `telegram_user_id` de cada mensagem recebida em nível `INFO` com prefixo claro:

```
[BOOTSTRAP] mensagem recebida de telegram_user_id=123456789 — adicione esse ID em AUTHORIZED_TELEGRAM_IDS pra autorizar
```

Esse modo dá ao usuário um caminho self-contained pra descobrir o próprio ID no primeiro setup, sem depender de bots externos (`@userinfobot` etc.):

1. Sobe o container com `AUTHORIZED_TELEGRAM_IDS=` vazio.
2. Manda qualquer mensagem ao bot pelo Telegram.
3. Lê o log (`docker logs polaris-agent` ou `polaris logs tail`), copia o ID.
4. Atualiza a env, dá restart no container.

Também serve em runtime: se o usuário quer adicionar um segundo device, manda mensagem do device novo, pega o ID do log, e adiciona via CLI (`polaris users add <id>`) — sem precisar de @userinfobot.

#### 7.5.4. Persistência e migrations

**Layout do volume `/data`:**

```
/data
├── polaris.sqlite          # banco principal
├── backups/                # backups automáticos antes de cada migrate (10 mais recentes)
│   └── pre-migrate-YYYYMMDD-HHMMSS.sqlite
└── logs/
    └── polaris.log         # log atual (stdout duplicado + rotação diária, 7 dias retidos)
```

**Banco de dados:**

- SQLite embarcado, armazenado em volume persistente montado em `/data` (ou `DATA_DIR`).
- Acesso via SQLAlchemy 2.x ([§7.2](#72-stack-técnica)) — mesmas queries funcionam em Postgres no futuro.
- Backup trivial: `cp /data/polaris.sqlite <destino>`.

**Logs:**

- `loguru` escreve simultaneamente em **stdout** (capturado pelo `docker logs`) e em **arquivo rotativo** em `/data/logs/polaris.log`.
- **Rotação:** diária (à meia-noite), mantém 7 dias, comprime os antigos com gzip.
- Nível controlado por `LOG_LEVEL` (default `INFO`).
- Visualização via `lnav` no container — ver [§7.5.6.4](#7564-logs).

**Migrations via Alembic:**

- Schema é versionado em `migrations/versions/` (arquivos numerados).
- No startup do container, **auto-run** de `alembic upgrade head` aplica migrações pendentes antes da aplicação subir. Opt-out com `SKIP_AUTO_MIGRATE=true`.
- Alembic usa `batch_alter_table` para contornar limitações de `ALTER TABLE` do SQLite (dropar coluna, renomear, mudar tipo) de forma transparente.

**Backup automático antes de migrar:**

- Antes de cada `alembic upgrade`, o sistema faz uma cópia do banco em `/data/backups/pre-migrate-YYYYMMDD-HHMMSS.sqlite`.
- **Rotação:** mantém os últimos 10 backups de migração; mais antigos são removidos.
- Se a migration falhar, o container sai com código de erro e log claro — o usuário pode restaurar com `polaris db restore <backup_file>` ([§7.5.6.4](#7564-manutenção)) e subir a versão anterior da imagem enquanto investiga.

**Migração futura para Postgres:** a escolha de SQLAlchemy + Alembic preserva essa opção. A maior parte do código não precisa mudar — apenas a `DATABASE_URL` e eventuais ajustes em queries específicas do SQLite.

#### 7.5.5. Telegram via long-polling

O bot usa **long-polling** para receber mensagens — o container faz chamadas **outbound** para `api.telegram.org`, **sem listener inbound**. Consequências:

- **Zero portas expostas.** Container pode rodar sem mapear nenhuma porta (`docker run` sem `-p`). Sem listener = sem superfície de ataque pela rede.
- **Não precisa** de URL pública, HTTPS, domínio ou reverse proxy.
- Funciona em **qualquer máquina com saída de internet** — home server atrás de NAT, VPS barata, WSL, etc.
- Suporte a webhook pode ser adicionado como opção futura para quem já tem infra pública — não é prioridade do MVP.

#### 7.5.6. CLI de administração

**A CLI é o mecanismo oficial de configuração e administração do sistema em runtime.** Toda operação administrativa — gestão de usuários autorizados, configuração do LLM, manutenção — é feita via CLI dentro do container. Não há painel web, não há config via chat.

**Invocação:**

```bash
docker exec polaris-agent polaris <comando> [args]
```

##### 7.5.6.1. Gestão de usuários autorizados

| Comando                      | Função                               |
| ---------------------------- | ------------------------------------ |
| `users list`                 | Lista IDs autorizados atualmente     |
| `users add <telegram_id>`    | Cadastra um novo ID autorizado       |
| `users remove <telegram_id>` | Remove um ID da lista de autorizados |

##### 7.5.6.2. Configuração do LLM

| Comando                       | Função                                                                                                                            |
| ----------------------------- | --------------------------------------------------------------------------------------------------------------------------------- |
| `llm show`                    | Mostra provedor e modelo ativos; indica se a API key está configurada (sem exibir o valor)                                        |
| `llm set-provider <provider>` | Troca o provedor: `openai` \| `anthropic` \| `gemini`                                                                             |
| `llm set-model <model_id>`    | Troca o modelo ativo (ex.: `gpt-4o-mini`, `claude-sonnet-4-6`, `gemini-2.0-flash`)                                                |
| `llm set-key`                 | Atualiza a API key. **Prompt interativo** — não aceita como argumento para não vazar no histórico do shell                        |
| `llm test`                    | Healthcheck do provider/modelo configurado: executa uma chamada simples com tool use e structured output e reporta o que funciona |

##### 7.5.6.3. Localização

| Comando               | Função                                                                          |
| --------------------- | ------------------------------------------------------------------------------- |
| `locale show`         | Mostra o idioma de apresentação atual                                           |
| `locale set <locale>` | Troca o idioma (`pt-BR`, `en-US`). Ver [§5.6.4](#564-localização-i18n) |

##### 7.5.6.4. Logs

| Comando     | Função                                                                                         |
| ----------- | ---------------------------------------------------------------------------------------------- |
| `logs view` | Abre `lnav /data/logs/polaris.log` (TUI interativo — filtros por nível, data/hora, busca, SQL) |
| `logs tail` | Equivalente a `tail -f /data/logs/polaris.log` (sem TUI, útil pra script)                      |
| `logs path` | Imprime o caminho do log atual                                                                 |

> **Como usar `lnav` (cheat sheet):**
>
> - `e` / `E` — próximo / anterior `ERROR`
> - `w` / `W` — próximo / anterior `WARNING`
> - `:filter-out INFO` — esconde linhas INFO
> - `:filter-in (ERROR|WARNING)` — mostra só ERROR/WARNING (regex)
> - `:hide-lines-before 2026-04-27 14:00` — recorta janela temporal
> - `;SELECT log_time, log_level, log_body FROM polaris_log WHERE log_level = 'ERROR'` — modo SQL
> - `?` — help, `q` — sair

##### 7.5.6.5. Stats / observabilidade

Consulta agregada à tabela [`llm_usage`](./schema.md#llm_usage) — uso de tokens, custo, latência por contexto. Sem chamada de LLM — é tudo SQL local.

| Comando                 | Função                                                                                                                              |
| ----------------------- | ----------------------------------------------------------------------------------------------------------------------------------- |
| `stats`                 | Sumário do mês corrente: total de tokens, custo estimado, **orçamento consumido vs. teto**, top 5 funções mais caras                |
| `stats --month YYYY-MM` | Mesmo sumário pra um mês específico                                                                                                 |
| `stats --by-role`       | Breakdown por `function_role` (orchestrator, parser, agente, formatter)                                                             |
| `stats --by-model`      | Breakdown por modelo (útil pra comparar custo entre providers)                                                                      |
| `stats budget`          | Estado do gate de orçamento: gasto atual / teto / % usado / idade do cache em memória ([§7.5.9](#759-controle-de-orçamento-de-llm)) |
| `stats errors`          | Lista falhas recentes da tabela `llm_usage` (campo `error` preenchido)                                                              |

##### 7.5.6.6. Manutenção

| Comando             | Função                                                                       |
| ------------------- | ---------------------------------------------------------------------------- |
| `config show`       | Mostra toda configuração ativa (sem exibir segredos)                         |
| `db migrate`        | Roda migrações pendentes do Alembic (equivalente a `alembic upgrade head`)   |
| `db rollback`       | Desfaz a última migração (`alembic downgrade -1`)                            |
| `db backup`         | Gera um backup manual do SQLite em `/data/backups/manual-<timestamp>.sqlite` |
| `db restore <file>` | Restaura o banco a partir do arquivo indicado (confirmação interativa)       |

_(a expandir conforme operações administrativas forem sendo identificadas — ex.: reprocessar ingestão, limpar snapshots draft, exportar dados.)_

##### 7.5.6.7. Persistência e precedência de configuração

Valores setados via CLI (`users add`, `llm set-*`, etc.) são **persistidos no volume de dados** e **têm precedência sobre as env vars** no próximo restart.

**Ordem de resolução:**

1. Valor setado via CLI (persistente).
2. Env var do container (bootstrap inicial).
3. Default do sistema, quando existir.

**Por quê:** permite setup inicial rápido via env vars (docker run / compose), **rotação de API key sem restart** via CLI, e **troca de modelo em runtime** para experimentação sem re-deploy.

**Onde fica persistido:**

- **LLM config** (provider, model, api_key): tabela [`llm_config`](./schema.md#llm_config), singleton.
- **Usuários autorizados:** lista derivada (campo na config geral, ou tabela própria — a confirmar na implementação).
- **Locale, alert_config, market_rate:** tabelas próprias respectivas.

#### 7.5.7. Por que single-user e não multi-tenant

- **Privacidade.** Dados financeiros são sensíveis; manter cada instância isolada na máquina do dono elimina a superfície de ataque multi-usuário.
- **Simplicidade.** Sem autenticação web, sem gerenciamento de sessões, sem isolamento entre tenants no banco.
- **Propósito do projeto.** O foco é estudo de IA multi-agente aplicado a finanças pessoais — não é produto SaaS.

#### 7.5.8. Modelo de segurança

Resumo consolidado da postura de segurança do sistema. Aprofundamentos (cripto at-rest, anonimização de PII, hardening contra prompt injection) ficam **fora de escopo do MVP** — serão revisitados depois que o produto estiver de pé.

**O que protegemos:**

| Vetor                         | Controle                                                                                                            |
| ----------------------------- | ------------------------------------------------------------------------------------------------------------------- |
| Acesso remoto via rede        | **Zero portas expostas** ([§7.5.5](#755-telegram-via-long-polling)) — sem listener                                  |
| Outsider falando com o bot    | Gateway valida `telegram_user_id` antes do LLM ([§7.5.3](#753-controle-de-acesso-em-runtime)) — zero custo de token |
| Vazamento de segredos em logs | Redação de API keys, tokens e PII antes de logar ([§8](#8-requisitos-não-funcionais))                               |
| Acesso não autorizado a CLI   | CLI roda só via `docker exec` — quem tem acesso ao host já tem tudo                                                 |

**O que NÃO protegemos (responsabilidade do usuário / fora de escopo):**

- **Segurança da máquina host.** Quem tem root no host enxerga env vars (via `docker inspect`), arquivos do volume `/data` (incluindo SQLite e config) e logs. Recomendação: rodar em máquina dedicada / VPS com acesso restrito.
- **Backup do volume.** Se o usuário copia `/data/polaris.sqlite` pra storage externo, é responsabilidade dele criptografar.
- **Compromisso do provider de LLM ou do Telegram.** Estrutural — fora de escopo do MVP.

#### 7.5.9. Controle de orçamento de LLM

Mecanismo de **rate-limit por custo**: quando o gasto acumulado do mês ultrapassa o orçamento configurado, novas chamadas LLM são bloqueadas até o mês virar.

**Configuração:** env var `LLM_MONTHLY_BUDGET_USD` ([§7.5.2](#752-configuração-env-vars)). Default: `5` USD. Setar `0` desabilita o gate.

**Por que cap duro e não só alerta:** sem teto, um loop de tool-calling defeituoso ou um debate longo pode estourar a conta sem aviso. Bloquear é mais conservador que avisar — preferimos parar e notificar a continuar gastando.

**Estimativa de custo por chamada:** calculada como `input_tokens × price_in + output_tokens × price_out`, a partir de uma tabela de preços por `(provider, model)` mantida no código. É o mesmo valor gravado em [`llm_usage.cost_estimate`](./schema.md#llm_usage) (USD).

##### Cache em memória do gasto mensal

Consultar `SUM(cost_estimate)` no SQLite antes de cada chamada vira gargalo. O sistema mantém um **acumulador em memória** atualizado incrementalmente:

| Evento                                        | Ação no cache                                                                                              |
| --------------------------------------------- | ---------------------------------------------------------------------------------------------------------- |
| **Cold start / TTL expirado / virada de mês** | `SELECT SUM(cost_estimate) FROM llm_usage WHERE month = current_month` → carrega valor, marca TTL = **1h** |
| **Pré-call (toda chamada LLM)**               | Lê do cache (sem ir no banco) e compara com o orçamento. Se exceder → bloqueia                             |
| **Pós-call (toda chamada LLM bem-sucedida)**  | `cache += cost_estimate_da_call`. Sem reler do banco — atualização in-place                                |

**Pontos de design:**

- **Atualização incremental, não invalidação.** Quando uma nova chamada acontece, o cache é **incrementado** com o custo da call — não é descartado. Invalidar a cada call jogaria fora a vantagem do cache (toda call seguinte refaria o `SELECT SUM`).
- **TTL de 1h é seguro contra drift, não fonte de verdade no caminho quente.** A fonte de verdade em runtime é o cache. O TTL existe pra reconciliar contra eventuais discrepâncias (arredondamento, race com path de escrita esquecido) — não é alta frequência.
- **Single-writer.** Como o sistema é single-container e single-user, só um processo escreve em `llm_usage`. A atualização incremental fica trivialmente correta.
- **Virada de mês.** Detectada na hora da leitura via `current_month != cache.month`; força refresh do banco no próximo `pré-call`.

##### Comportamento ao exceder o orçamento

- **Pré-call rejeita a chamada antes de sair pra rede** — zero token consumido na call que estouraria.
- **Mensagem ao usuário** via Telegram explica o teto, o gasto atual e o reset no início do próximo mês.
- **Operações que não dependem de LLM continuam normais:** comandos da CLI, leitura do banco, jobs determinísticos das 08h/20h não disparam o gate.
- **Override:** ajustar `LLM_MONTHLY_BUDGET_USD` requer restart do container — é env var de bootstrap, sem CLI ([§7.5.6.7](#7567-persistência-e-precedência-de-configuração)).

### 7.6. Estratégia de testes

A estratégia segue a pirâmide clássica + uma **regra de fluxo fechado**: nenhum fluxo é considerado "pronto" sem integration test associado.

#### 7.6.1. Tipos de teste

| Tipo            | O que cobre                                                                              | LLM real?           | DB real?                 |
| --------------- | ---------------------------------------------------------------------------------------- | ------------------- | ------------------------ |
| **Unit**        | Funções puras, lógica de negócio, parsers, validações, regras determinísticas da síntese | Não                 | Não                      |
| **Integration** | Cadeia ponta-a-ponta de uma feature (ingestão, debate, alerta, comando do bot)           | **Mockado** (respx) | **SQLite real, efêmero** |

#### 7.6.2. Regra do fluxo fechado

> Quando um fluxo é considerado "fechado" e usável, ele **obrigatoriamente** ganha pelo menos um integration test que cobre o caminho feliz e os principais erros.
>
> **Não há fluxo pronto sem integration test.** Merge é bloqueado até existir.

Exemplos de "fluxo":

- Ingestão de fatura via Telegram → classificação → confirmação → persistência.
- Pergunta "quais alertas ativos?" → orquestrador → query → resposta formatada.
- Debate completo: snapshot → R1 → R2 → juiz determinístico → resposta.
- Job das 08h: regras determinísticas → (opcional) LLM formatador → notificação Telegram.

#### 7.6.3. Setup de integration test — SQLite efêmero

Pytest fixture (escopo de sessão) faz o ciclo completo em todo run:

1. Cria arquivo SQLite temporário via `tempfile.NamedTemporaryFile`.
2. Roda `alembic upgrade head` contra ele (mesma migration que vai pra prod).
3. Disponibiliza a engine/session do SQLAlchemy aos testes.
4. **Teardown deleta o arquivo.**

```python
@pytest.fixture(scope="session")
def integration_db():
    tmp = tempfile.NamedTemporaryFile(suffix=".sqlite", delete=False)
    tmp.close()
    url = f"sqlite:///{tmp.name}"

    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", url)
    command.upgrade(cfg, "head")

    yield url

    os.unlink(tmp.name)
```

**Isolamento por teste** (escopo de função): cada teste roda dentro de uma transação que é revertida no teardown via `SAVEPOINT`. Cada teste começa com banco no estado pós-migration, sem interferência de outros testes.

**Por que SQLite real e não in-memory ou mock:**

- Valida que as **migrations funcionam** — bug em Alembic é pego no teste, não em produção.
- Bate com o ambiente de produção (mesma engine, mesmas pegadinhas).
- Pega bugs específicos do SQLite (limites de `ALTER TABLE`, comportamento de `JSON` columns) cedo.
- O setup todo cabe em segundos — não compensa mockar.

#### 7.6.4. LLM e Telegram em testes

> **Princípio inviolável: testes NUNCA consomem tokens de LLM real.** Toda chamada LLM em testes é **obrigatoriamente mockada**. Custo de teste em CI/local = zero.

**LLM (sempre mockado):**

- **respx** mocka requisições HTTP que os SDKs do LangChain fazem por baixo.
- Para cada chamada esperada de LLM no fluxo, o teste registra a resposta canned (texto, tool calls, structured output).
- Determinístico, gratuito, repetível em CI.
- Casos de teste cobrem **respostas válidas**, **schema inválido**, **timeouts**, **rate limits** — tudo via respx.
- CI **falha** se algum teste tentar uma chamada HTTP real para um endpoint de LLM (respx em modo strict pega isso).

**Telegram — ponto de entrada é flexível:**

Integration tests **não precisam** rodar o bot do Telegram de verdade. O teste escolhe a camada mais rasa que ainda cobre o que ele se propõe a testar:

- **Mais comum:** invocar o handler do orquestrador **diretamente** com uma mensagem simulada (string ou dict, sem `Update` wrapper do `python-telegram-bot`). Mais rápido, mais determinístico, foca a lógica.
- **Quando o teste cobre roteamento do bot:** simular um `Update` real e passá-lo pelo dispatcher da `python-telegram-bot`.
- **Asserts de saída:** mensagens que **seriam enviadas** ao usuário são interceptadas via mock do `bot.send_message` — checa-se tipo, conteúdo e formato.

A regra é: vá o quão raso for útil. Não há obrigação de "começar pelo topo" do bot.

#### 7.6.5. Posicionamento no fluxo de desenvolvimento

Cada fluxo do roadmap (§10) segue:

1. **Implementação mínima** que faz o caminho feliz funcionar.
2. **Unit tests** das funções puras e da lógica.
3. **Integration test** cobrindo o fluxo ponta-a-ponta com SQLite efêmero + LLM mockado.
4. Só então o fluxo é considerado "pronto".

CI roda **unit + integration** em todo PR.

---

## 8. Requisitos não-funcionais

- **Privacidade.** Dados financeiros ficam **na máquina do usuário** (banco local, sem nuvem compartilhada). Chamadas externas obrigatórias: Telegram e LLM. Speech-to-Text roda localmente via `faster-whisper`.
- **Controle de acesso.** Gateway por `telegram_user_id` valida cada mensagem antes de chegar ao LLM — acesso não autorizado não consome token.
- **Explicabilidade.** Toda recomendação precisa ser rastreável a um cálculo objetivo, citando os dados usados.
- **Custo de LLM.** Alertas usam pipeline determinístico primeiro, LLM só quando dispara (ver [§5.4.1](#541-arquitetura-baseada-em-jobs-agendados)). Cap mensal via env `LLM_MONTHLY_BUDGET_USD` (default 5 USD) com gate runtime que bloqueia novas chamadas ao exceder — ver [§7.5.9](#759-controle-de-orçamento-de-llm).
- **Performance.** Teto de **150 segundos** (2min30s) pra qualquer operação iniciada via chat (resposta do bot, ingestão de planilha, debate multi-agente). Acima disso, considera-se regressão. Indicador `chat_action: typing` enviado ao Telegram pra calls que passem de ~3s.
- **Observabilidade.**
  - **Logging:** `loguru` em stdout + arquivo rotativo em `/data/logs/polaris.log` (rotação diária, retenção 7 dias). Nível controlado por `LOG_LEVEL` (default `INFO`). Ver [§7.5.4](#754-persistência-e-migrations).
  - **Visualização:** `lnav` instalado no container — filtros por nível, intervalo temporal e SQL. Acesso via `polaris logs view`. Ver [§7.5.6.4](#7564-logs).
  - **Tracking de LLM:** toda chamada grava uma linha em [`llm_usage`](./schema.md#llm_usage) com modelo, função invocada, tokens (input/output), latência e custo estimado. Erros saem em `WARNING`/`ERROR` no log E ficam registrados na tabela com `error` preenchido. Consulta agregada via CLI (`polaris stats`) ou chat ("quanto gastei de LLM esse mês?"). Ver [§7.5.6.5](#7565-stats--observabilidade).
  - **Langfuse pós-MVP:** integração com Langfuse (dashboards, traces, comparação entre runs) fica como expansão futura — pesado demais pro MVP (Postgres + ClickHouse).
  - **Sem segredos no log.** API keys, tokens do Telegram e conteúdo sensível do usuário (descrições de transações com nomes/CPFs) são redacted antes de logar.

---

## 9. Fluxos / Casos de uso

> Narrativa ponta-a-ponta dos cenários de uso típicos, mostrando como as peças de §5–§7 compõem na visão do usuário. **Não reespecifica nada** — referencia. Cada fluxo serve também de matriz pros integration tests da regra de fluxo fechado ([§7.6.2](#762-regra-do-fluxo-fechado)).

### 9.1. Onboarding inicial — primeiro upload da planilha

**Gatilho:** Usuário envia uma planilha (`.xlsx`/`.csv`/`.ods`) via Telegram com seus gastos fixos.

**Passos:**

1. Gateway valida `telegram_user_id` ([§7.5.3](#753-controle-de-acesso-em-runtime)) → orquestrador.
2. **Classificador de arquivo** ([§5.1.6](#516-classificação-e-roteamento-do-arquivo-recebido)) identifica como planilha de gastos fixos.
3. **Parser** ([§5.1.1](#511-entrada-de-gastos-fixos--lista-mestra)) extrai linhas; LLM normaliza descrições e categorias preliminares (structured output).
4. Sistema detecta `fixed_expense_template` vazio → fluxo de **bootstrap** (não delta).
5. Orquestrador apresenta resumo no chat ("Identifiquei N gastos fixos, total mensal R$ X. Confirma?") com botões inline.
6. Usuário confirma → população em massa do `fixed_expense_template`.
7. Job de materialização passa a popular `fixed_expense_entry` mês a mês a partir do próximo ciclo ([§5.1.2](#512-ciclo-mensal--materialização-automática)).

**Estado persistido:** `ingestion_log` (1 linha), `fixed_expense_template` (N linhas), `llm_usage` (~2-3 linhas).

**Resposta ao usuário:** confirmação textual com top 5 maiores gastos e total mensal projetado. Hint sobre próximos passos ("agora pode subir extrato/faturas").

---

### 9.2. Ingestão recorrente — fatura ou extrato mensal

**Gatilho:** Usuário envia PDF de fatura de cartão (ou CSV/PDF de extrato bancário) via Telegram.

**Passos:**

1. Gateway → orquestrador → classificador identifica tipo (fatura vs. extrato).
2. **Para fatura** ([§5.1.5](#515-fatura-do-cartão-de-crédito)):
   - Parser extrai linhas + identifica cartão pelos últimos 4 dígitos (fallback: pergunta no chat).
   - Pra cada linha: matching contra `credit_card_purchase` existente via `(description, installments_total, card_id)` → se match, vincula como parcela; senão, cria nova compra.
   - Atualiza `last_installment_month` (chave da previsão de liberação de custo, [§5.1.5](#515-fatura-do-cartão-de-crédito)).
3. **Para extrato** ([§5.1.4](#514-extrato-bancário)):
   - Parser extrai linhas; LLM classifica categoria conforme taxonomia de [§5.2.1](#521-taxonomia).
   - Matching contra `fixed_expense_entry` em aberto (marca como pago quando bate); deduplicação contra transações já ingeridas.
4. Orquestrador apresenta resumo + lista de itens ambíguos pra confirmação.
5. Usuário confirma → persistência final.

**Estado persistido:** `ingestion_log`, `credit_card_purchase` e `credit_card_invoice_line` (criadas/atualizadas), atualizações em `fixed_expense_entry.paid_at`, `llm_usage`.

**Resposta ao usuário:** "Importei N transações: X classificadas com confiança alta, Y precisam confirmação." Lista de pendentes com botões.

---

### 9.3. Pergunta cotidiana — consulta direta sem debate

**Gatilho:** "Qual meu saldo projetado pro fim do mês?" / "Quais alertas estão ativos?"

**Passos:**

1. Gateway → orquestrador.
2. Orquestrador classifica como **consulta simples** — não dispara debate.
3. Function calling carrega o **grupo de tools** apropriado ([`tools.md`](./tools.md), [§5.6.1](#561-linguagem-natural--function-calling)) — ex.: grupo de consulta financeira.
4. LLM invoca 1-2 tools (ex.: saldo projetado, alertas ativos) — pura SQL local, sem LLM downstream.
5. Resultado serializado retorna ao mesmo LLM como contexto pra geração da resposta natural.
6. Formatador i18n aplica locale ([§5.6.4](#564-localização-i18n)) → mensagem final.

**Estado persistido:** `conversation_session.recent_exchanges` ganha o par pergunta/resposta; `llm_usage` (1-2 linhas).

**Resposta ao usuário:** texto curto e direto ("Saldo projetado em 30/04: R$ 2.340. 1 alerta: assinatura de streaming acima do teto da subcategoria."), tipicamente 2-5s.

---

### 9.4. Avaliação de compra — debate multi-agente

**Gatilho:** "Quero comprar um notebook de R$ 8.000 em 12x. Posso?"

**Passos:**

1. Gateway → orquestrador.
2. Orquestrador classifica como **decisão importante** → dispara protocolo de debate ([§6.4](#64-protocolo-de-debate)).
3. **Snapshot** materializa estado financeiro relevante: pedido do usuário, saldo projetado, reserva atual, gastos fixos próximos 12 meses, parcelamentos abertos, padrões de gasto, taxas de mercado e qualidade dos dados. Persistido em `debate_session.snapshot`.
4. **Rodada 1 (3 agentes em paralelo):** Conservador, Qualidade de Vida, Investimentos ([§6.2](#62-agentes)). Cada um emite `stance` (`favorable` | `against` | `conditional` | `need_info`) + `confidence` + justificativa baseada no snapshot.
5. **Rodada 2:** cada agente recebe os 2 outros stances e responde a **um** argumento específico (`responds_to` apontando pro id do statement original).
6. **R3 condicional:** só ocorre se houver mudança de stance em R2 e refutação pendente, conforme [§6.4.2](#642-ordem-das-rodadas).
7. **Juiz determinístico** ([§6.3](#63-juiz-determinístico-síntese-e-ponderação)) pondera os stances pelas regras → veredito estruturado.
8. Formatter LLM transforma o veredito em prosa amigável sem alterar `recommendation`, `confidence`, `weights_applied` ou `caveats`.

**Estado persistido:** `debate_session` (1 linha com snapshot + statements de R1/R2/R3 quando houver + veredito); `llm_usage` (~7 linhas no caminho típico — 3 agentes × 2 rodadas + formatter; até ~10 com R3).

**Resposta ao usuário:** recomendação final em destaque + nível de confiança + 2-3 bullets dos argumentos centrais que pesaram + menção do trade-off principal e caveats. Tempo total tipicamente 60-120s, com deadline global de 150s ([§8](#8-requisitos-não-funcionais)).

---

### 9.5. Job proativo das 08h — alertas matinais

**Gatilho:** Scheduler in-process dispara às 08h no `TIMEZONE` configurado ([§5.4.1](#541-arquitetura-baseada-em-jobs-agendados)).

**Passos:**

1. Job lê `fixed_expense_entry` em aberto pra próximos 7 dias → identifica gastos fixos próximos do vencimento.
2. Job avalia regras determinísticas do catálogo de alertas ([§5.4.2](#542-catálogo-de-alertas)) contra estado atual.
3. Pra cada alerta disparado: monta payload determinístico (valores, datas, categorias).
4. **(Opcional)** chama `alert_formatter` (1 LLM call por lote) pra transformar payloads em mensagem natural pt-BR amigável.
5. Envia ao usuário via `bot.send_message` direto — é push, não há resposta esperada.
6. Persiste alertas disparados pra evitar repetição na próxima janela.

**Estado persistido:** linha por alerta em [`alert_history`](./schema.md#alert_history) (com `dedup_key` impedindo repetição); `llm_usage` (0-1 linha — 0 se formatter LLM desabilitado).

**Resposta ao usuário:** notificação Telegram não solicitada com 1-3 itens consolidados ("Bom dia. 2 gastos fixos vencem essa semana: aluguel (R$ 1.800, 28/04) e escola (R$ 950, 30/04). Saldo projetado: R$ 2.340.").

---

### 9.6. Marcar pagamento via chat — comando conversacional sem arquivo

**Gatilho:** "Paguei o aluguel" / "Já quitei a escola desse mês".

**Passos:**

1. Gateway → orquestrador.
2. Orquestrador classifica como **comando de estado** (não é consulta nem decisão importante).
3. Function calling carrega o grupo de tools de gestão de estado ([`tools.md`](./tools.md)); LLM identifica candidato em `fixed_expense_entry` em aberto que case com descrição/categoria mencionada.
4. Se houver ambiguidade (mais de um template com nomes parecidos), pergunta no chat com botões.
5. Tool de escrita atualiza `fixed_expense_entry.paid_at = now()` na linha confirmada.

**Estado persistido:** `fixed_expense_entry.paid_at` (1 linha atualizada); `conversation_session.recent_exchanges`; `llm_usage` (1-2 linhas).

**Resposta ao usuário:** confirmação concisa ("Marcado: aluguel R$ 1.800 pago em 27/04. Restam 2 gastos fixos abertos esse mês.").

---

### 9.7. Correção de classificação — feedback loop pro classificador

**Gatilho:** Após uma ingestão, usuário diz "Aquele Uber de R$ 35 não é lazer, é transporte" / "Mude pra alimentação".

**Passos:**

1. Gateway → orquestrador.
2. Orquestrador classifica como **comando de correção**.
3. Identifica a transação referenciada via `conversation_session.recent_exchanges` (a ingestão que acabou de acontecer) ou pergunta no chat se ambíguo.
4. Tool de escrita atualiza a categoria da linha correspondente (`credit_card_invoice_line.category` ou linha equivalente do extrato).
5. **(Opcional, sinal de aprendizado)** registra `(description_normalizada → categoria_corrigida)` em [`transaction_category_cache`](./schema.md#transaction_category_cache) com `source = user_correction`, que vira few-shot em ingestões futuras com descrições parecidas. Ver [§5.2.2](#522-notas-de-design).

**Estado persistido:** categoria atualizada na linha de transação correspondente; entrada no store de correções (tabela a definir); `llm_usage` (1 linha).

**Resposta ao usuário:** "Atualizado: 'Uber Trip' agora é transporte. Vou usar isso pra classificar próximas Uber automaticamente."

---

### 9.8. Entrada por áudio — voz em vez de texto

**Gatilho:** Usuário envia mensagem de voz (áudio Telegram OGG/Opus) em vez de digitar.

**Passos:**

1. Gateway valida `telegram_user_id` e identifica payload como `voice` ou `audio`.
2. Bot baixa o arquivo via Telegram Bot API.
3. **`faster-whisper` local** ([§5.6.2](#562-entrada-por-áudio)) transcreve o áudio em PT-BR — sem chamada externa, sem consumo de token de LLM.
4. Texto transcrito é tratado como **mensagem normal** e injetado no orquestrador como se tivesse sido digitado.
5. A partir daqui, o fluxo segue como qualquer um dos anteriores ([§9.3](#93-pergunta-cotidiana--consulta-direta-sem-debate), [§9.4](#94-avaliação-de-compra--debate-multi-agente), [§9.6](#96-marcar-pagamento-via-chat--comando-conversacional-sem-arquivo) ou [§9.7](#97-correção-de-classificação--feedback-loop-pro-classificador)) dependendo do conteúdo.

**Estado persistido:** mesmas tabelas do fluxo de texto subjacente; **o arquivo de áudio não é persistido** — é deletado após transcrição.

**Resposta ao usuário:** mesma do fluxo de texto subjacente. Em casos de transcrição com baixa confiança, orquestrador pode confirmar o que entendeu antes de agir ("Entendi: 'paguei o aluguel'. Confirma?").

---

## 10. Roadmap / Fases

Quebra detalhada por fase, com tarefas refinadas, vive em [`tasks.md`](./tasks.md).

- **Fase 1 — MVP:** ingestão (planilha + fatura + extrato), classificação, interface conversacional, áudio, alertas matinais, debate multi-agente. Tudo single-user, self-hosted, em um container.

---

## 11. Riscos e mitigações

| Risco                                                            | Mitigação                                                                                                                                                      |
| ---------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Alucinação do LLM em números** (valores, datas, categorias)    | Structured output com schema; validação determinística pré-persistência; UX de confirmação no chat ([§9.2](#92-ingestão-recorrente--fatura-ou-extrato-mensal)) |
| **Custo de LLM explodindo** (loop de tool-calling, debate longo) | Budget gate hard-block ([§7.5.9](#759-controle-de-orçamento-de-llm)); cap de 2+1 rodadas no debate ([§6.4](#64-protocolo-de-debate))                           |
| **Provider LLM mudando preço, depreciando modelo, ficando fora** | 3 providers suportados; troca em runtime via CLI ([§7.5.6.2](#7562-configuração-do-llm))                                                                       |
| **Regressão silenciosa por update de modelo**                    | Model ID pinned na config; integration tests com mocks determinísticos ([§7.6](#76-estratégia-de-testes))                                                      |
| **Schema de fatura/extrato mudando entre bancos**                | Parser por tipo + UX de confirmação manual; testes contra fixtures reais                                                                                       |
| **Migration quebrando o banco**                                  | Backup automático pré-migrate; `polaris db restore` ([§7.5.4](#754-persistência-e-migrations))                                                                 |
| **Volume de dados degradando perf** (1+ ano de uso)              | Retenção de `llm_usage` / `debate_session` a definir como expansão pós-MVP                                                                                     |
