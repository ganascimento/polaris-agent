# Polaris — Guia para o Claude

> Contexto e convenções do projeto. Carregado automaticamente em cada sessão. Mantenha conciso — detalhes canônicos vivem em [`.specs/`](./.specs/).

---

## Visão geral

Polaris é um **assistente financeiro pessoal single-user, self-hosted**, operado inteiramente via Telegram (texto ou áudio). Três agentes LLM debatem decisões financeiras importantes; um juiz determinístico produz veredito auditável. Roda em **um único container Docker**.

### Onde olhar quando tiver dúvida

| Pergunta                                                            | Arquivo                                        |
| ------------------------------------------------------------------- | ---------------------------------------------- |
| Comportamento esperado, decisão de produto, motivo de algo existir  | [`.specs/prd.md`](./.specs/prd.md)             |
| Quais tools (funções) o orquestrador pode invocar e seus contratos  | [`.specs/tools.md`](./.specs/tools.md)         |
| Schema do banco, tabelas, índices                                   | [`.specs/schema.md`](./.specs/schema.md)       |
| Casos de uso e fluxos                                               | [`.specs/use_cases.md`](./.specs/use_cases.md) |
| Roadmap por feature, status atual                                   | [`.specs/state.md`](./.specs/state.md)         |
| Backlog detalhado / tarefas por feature                             | [`.specs/tasks.md`](./.specs/tasks.md)         |
| Decisões de implementação acumuladas, edge cases conhecidos, dívida | [`.specs/notes.md`](./.specs/notes.md)         |

**Regra geral:** comportamento de produto → `prd.md`. Catálogo de função → `tools.md`. Antes de inventar, leia.

---

## Estrutura de pastas desejada

> Algumas slices abaixo ainda não existem no repo (marcadas com `‡`); criar sob demanda quando a feature exigir, seguindo o layout de slice DDD descrito mais abaixo.

```
polaris-agent/
├── polaris/                       # Pacote principal
│   ├── entrypoints/               # Pontos de entrada do processo
│   │   ├── bot/                   # Telegram I/O (handlers, gateway, send_message)
│   │   ├── cli/                   # Typer app + subcomandos administrativos
│   │   └── scheduler/             # APScheduler in-process
│   │       ├── registry.py        # Instância + decorator @scheduled(cron=...)
│   │       ├── runner.py          # start/stop — chamado pelo `polaris run`
│   │       └── jobs/              # 1 arquivo por cron job (controllers finos)
│   ├── infra/                     # Adapters de sistemas externos / cross-cutting
│   │   ├── audio/                 # faster-whisper (STT local)
│   │   ├── config/                # Settings (BaseSettings) + get_settings()
│   │   ├── db/                    # Persistência (infrastructure)
│   │   │   ├── base.py            # DeclarativeBase + naming convention
│   │   │   ├── engine.py          # get_engine()/get_session() lazy
│   │   │   ├── enums.py           # Enums Python centralizados
│   │   │   ├── upsert.py          # upsert / upsert_returning helpers
│   │   │   ├── mapper.py          # Mapper genérico ORM ↔ entidade de domínio
│   │   │   ├── startup.py         # auto-migrate + backup pré-migrate
│   │   │   └── models/            # ORM anêmico — 1 arquivo por tabela, sufixo `Model`
│   │   ├── i18n/                  # Camada de tradução (pt-BR / en-US)
│   │   ├── integrations/          # Adapters para serviços externos (Google Calendar/Drive/Gmail) — vazio por enquanto
│   │   ├── llm/                   # Wrapper get_llm(), structured_output, budget gate, llm_usage, prompt cache
│   │   └── observability/         # Logging (loguru) + redaction
│   ├── alerts/                    # Catálogo determinístico (12 alertas) + formatter LLM + dispatch
│   ├── cards/         ‡           # Slice DDD: cartões + faturas + compras parceladas
│   ├── classification/            # LLM classifier + cache + few-shot (sem persist próprio)
│   ├── conversation/              # Máquina de estado da sessão + orchestrator do turno LLM
│   ├── debate/                    # Snapshot, agentes, juiz determinístico, formatter
│   ├── expenses/      ‡           # Slice DDD: gastos fixos (templates + entries) + transações
│   ├── forecasts/     ‡           # Slice DDD: projeções + padrões + compromissos de longo prazo
│   ├── ingestion/                 # Parsers (planilha, fatura, extrato) + matching + persist
│   ├── market/                    # Slice CRUD: taxas de mercado (CDI, Selic, inflação)
│   ├── profile/                   # Slice CRUD: perfil/contexto do usuário
│   ├── schemas/       ‡           # Pydantic schemas cross-cutting (debate, parsers, tools)
│   ├── tools/                     # Function calling: 1 arquivo por grupo (expenses, cards, ...)
│   └── users/                     # Slice CRUD: usuários autorizados do Telegram
├── migrations/                    # Alembic — fora do pacote (padrão Alembic)
├── tests/
│   ├── unit/                      # Sem DB, sem LLM
│   └── integration/               # SQLite efêmero + LLM mockado via respx
├── alembic.ini                    # No root; copiado para /app no Dockerfile
├── pyproject.toml
├── Dockerfile
├── docker-compose.yml
└── .specs/                        # PRD, schema, tools, use cases, state, tasks, notes
```

**Por que três níveis** (`entrypoints/`, `infra/`, slices flat):

- **`entrypoints/`** = quem inicia trabalho (Telegram, CLI, cron). Trocar transporte (ex.: API HTTP futura → `entrypoints/api/`) mexe só aqui.
- **`infra/`** = adapters de sistemas externos / preocupações cross-cutting que slices consomem. Integrações futuras (Google Calendar/Drive/Gmail) vão sob `infra/integrations/<provider>/`.
- **Slices flat** (`alerts/`, `cards/`, `expenses/`, ...) = bounded contexts de domínio. Cada um carrega seu `domain/`, `service.py`, `repository.py`, `mapper.py` internamente. Não vão sob `polaris/domain/` — `polaris/expenses/` já é um bounded context.
- **`tools/` flat** (não em entrypoints/, não em infra/) = API que o LLM consome **dentro do mesmo processo** durante o tool-use loop. Não é entrypoint (ninguém de fora bate ali); não é infra (não wrappa sistema externo). Mantém flat ao lado dos slices, livre pra importar de qualquer um deles.
- **`schemas/` flat** = Pydantic DTOs cross-cutting. Não é infra nem domínio; fica flat.

### Layout interno de uma slice (DDD)

**Regra:** slices com regra de negócio própria (`debate/`, `cards/`, `expenses/`, `forecasts/`) seguem o layout completo abaixo. Slices que são **application/adapter** ou **orchestrator** (`ingestion/`, `classification/`, `conversation/`, `alerts/` parcialmente) só criam `domain/services/` quando houver regra cross-entidade real. Se persistem algo, ainda têm `domain/<entity>.py` com dataclass mínima + `repository.py` + `mapper.py` (preserva a invariante "Model não vaza"). Se não persistem, ficam só com `service.py` (+ `handler.py` se tiverem entrypoint próprio). Não force `domain/services/` vazio.

```
polaris/debate/                 # exemplo de slice com domain rico
├── domain/
│   ├── debate_session.py       # Aggregate root (entidade pura, dataclass)
│   ├── agent_message.py        # Entidade
│   ├── snapshot.py             # Value object (frozen)
│   ├── stance.py               # Value object — enum + transições válidas
│   ├── verdict.py              # Value object
│   ├── exceptions.py           # Exceções de domínio (sufixo `Error`)
│   └── services/               # Domain services — regras cross-entidade
│       ├── judge.py            # Pondera 3 mensagens → Verdict (puro)
│       └── need_info_aggregator.py
├── repository.py               # Mapeia ORM (Model) ↔ entidade de domínio
├── service.py                  # Application service: orquestra domain + repository
├── mapper.py                   # DebateSessionMapper(Mapper[DebateSessionModel, DebateSession]) — concretos da slice
└── handler.py                  # Opcional — só se a slice tiver entrypoint próprio
```

### Regras de organização de arquivos

1. **Um arquivo por entidade / value object / schema.** Cada entidade de domínio, value object, model SQLAlchemy ou schema Pydantic mora **no seu próprio arquivo**. Não juntar múltiplos. `polaris/infra/db/models/` segue (17 tabelas → 17 arquivos); `<slice>/domain/` segue o mesmo (1 entidade por arquivo).
2. **Exceção: enums** ficam centralizados em `polaris/infra/db/enums.py`. São pequenos, raramente mudam, e ter 1 arquivo por enum gera ruído sem ganhar nada.
3. **Em `polaris/tools/`: 1 arquivo por grupo de tool** (`expenses.py`, `cards.py`, `forecasts.py`, `alerts.py`, `analysis.py`, `system.py`). Não criar subpasta por grupo.
4. **`infra/audio/` separado de `entrypoints/bot/`** — STT é uma camada conceitualmente distinta da I/O do Telegram; mantém aberto pra trocar STT (API externa) sem mexer no bot.
5. **`migrations/` fora do pacote**. `alembic.ini` na raiz. Em produção, o Dockerfile copia ambos pra `/app/` para que `polaris run` (que usa `Config("alembic.ini")` relativo ao cwd) funcione.
6. **`classification/` separado de `ingestion/`**. Fronteira: `ingestion/` = parse + match + persist; `classification/` = LLM classifier + cache + few-shot, **sem persist próprio** (chamadores persistem). Justificativa: o classifier é consumido também por `entrypoints/bot/` (correção de categoria via chat).

---

## Camadas — controller / service / domain / repository

Arquitetura em **DDD**. Cinco categorias de código, cada uma com responsabilidade disjunta:

| Camada                                                   | Responsabilidade                                                                                                                                           | Acessa DB? | Tem regra de negócio?         |
| -------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------- | ---------- | ----------------------------- |
| **Controller / entrypoint** (`entrypoints/bot/`, `entrypoints/cli/`, `tools/`, `entrypoints/scheduler/jobs/`) | Recebe input do mundo exterior. **4 tipos:** mensagem Telegram (`entrypoints/bot/`), comando CLI (`entrypoints/cli/`), tool call do LLM (`tools/`), cron tick (`entrypoints/scheduler/jobs/`). Valida shape, chama service, formata resposta. | Só boundary transacional (abre `Session`, commita ou rollback) | Não                           |
| **Service** (`<slice>/service.py`)                       | Application service. Orquestra `domain` e `repository` pra concluir um caso de uso. Sem regra de negócio direta — delega.                                  | Não — só via repository | Não — delega ao domain        |
| **Domain** (`<slice>/domain/`)                           | Entidades puras (dataclass), value objects (frozen dataclass), exceções de domínio, domain services pra regras cross-entidade. **Sem ORM, sem framework, sem I/O.** | Não        | **Sim — exclusivamente aqui** |
| **Repository** (`<slice>/repository.py`)                 | Mapeia ORM ↔ entidade. Métodos como `list_draft_due_by(today) -> list[Invoice]`. Recebe e retorna **entidades**, nunca `Model`. Internamente usa `Mapper`. | Sim        | Não                           |
| **Infrastructure / adapter** (`infra/db/`, `infra/llm/`, `infra/audio/`, `infra/observability/`, `infra/i18n/`, `infra/config/`) | Wrappers de sistemas externos. Não é nenhuma das 4 acima — é ferramenta que service e repository consomem.                                                   | —          | Não                           |

**Regra de ouro do DDD aqui:** entidade de domínio é **Python puro** (dataclass + métodos). Model SQLAlchemy é **anêmico** (só `Mapped[...]`). Repository converte ORM ↔ entidade via `Mapper` (genérico em `polaris/infra/db/mapper.py`). Service nunca importa `Model`; só vê entidades.

**Fluxo típico de um turno do bot:**

```
Telegram → entrypoints/bot/handler (controller) → conversation/service ─┬→ [domain: regra na entidade]
                                                            └→ [repository → Mapper → ORM → DB]
```

### Convenções de nomenclatura

| Conceito                                  | Nome                          | Exemplo                       |
| ----------------------------------------- | ----------------------------- | ----------------------------- |
| ORM SQLAlchemy (`db/models/`)             | sufixo `Model`                | `CreditCardInvoiceModel`      |
| Aggregate root / entidade (`<slice>/domain/`) | sem sufixo                | `Invoice`, `CreditCard`       |
| Value object                              | sem sufixo, **frozen dataclass** | `Snapshot`, `Verdict`, `Stance` |
| Exceção de domínio                        | sufixo `Error`                | `InvoiceAlreadyClosedError`   |
| Application service                       | sufixo `Service`              | `InvoiceService`              |
| Repository                                | sufixo `Repository`           | `InvoiceRepository`           |
| Mapper                                    | sufixo `Mapper`               | `InvoiceMapper`               |

### Anti-padrões — não fazer

- ❌ Método de regra de negócio em `Model` SQLAlchemy. → Vai pra entidade pura em `<slice>/domain/`.
- ❌ Service importando `Model`, criando `Session` ou usando `session.*` diretamente. → Sessão flui pelo construtor só pra instanciar repositories; toda leitura/escrita passa por método de repository.
- ❌ Repository retornando `Model` em vez de entidade. → Sempre converter via `Mapper` antes de devolver.
- ❌ Repository com `if/else` de regra de negócio. → Mover pra entidade ou domain service.
- ❌ Controller chamando repository direto sem passar por service. → Sempre via service.
- ❌ Função em domain que faz I/O (HTTP, DB, file, LLM). → Não é domain, é service.
- ❌ Service em A importando repository de B. → Service de A chama service de B; cross-slice só conversa por service.
- ❌ Entidade de domínio importando de `polaris.infra.db`, `sqlalchemy`, `langchain`, etc. → Domínio é Python puro.

### Notas práticas DDD

**Transação / Unit of Work.** O **entrypoint** (handler do bot, comando CLI, tool, job do scheduler) abre a sessão, chama o service, commita no fim, faz rollback no erro. **Service não commita.** Repository nem commita nem cria sessão — recebe `Session` no `__init__` e usa pra ler/escrever (`flush()` quando precisa de id atribuído por uma entidade que ainda não persistiu). Convenção: **1 invocação de entrypoint = 1 transação**. Quando um caso de uso coordena múltiplos repositories (ex.: `Invoice.close()` + `CreditCard.last_invoice_id`), o service os instancia todos com a mesma sessão; commit/rollback continua no entrypoint.

> **Service recebe `Session` apenas para construir repositories.** Não chama `session.execute`, `session.query`, `session.add`, `session.commit` ou `session.rollback` direto. Toda leitura/escrita passa por método de repository. Isso preserva a regra "service não acessa DB" mesmo com a sessão fluindo pelo construtor.

```python
# entrypoints/scheduler/jobs/invoice_closing.py — exemplo do contrato
@scheduled(cron="0 1 * * *")
def close_due_invoices() -> None:
    with get_session() as session:
        try:
            CardsService(session).close_due_invoices(today=date.today())
            session.commit()
        except Exception:
            session.rollback()
            raise
```

**Pydantic não é domínio.** Pydantic mora em `polaris/schemas/` (DTOs cross-cutting) ou local a uma slice quando o uso é de **fronteira**: input/output de tool LLM, structured output, args de parser, payload de API. **Entidade de domínio é dataclass pura** — invariantes via `__post_init__`/factory, regra via método. Misturar Pydantic no domínio acopla regra de negócio a serialização e dificulta evolução.

Regra prática por fronteira:
- **LLM / HTTP / arquivo** → Pydantic na fronteira; converte pra entidade dataclass antes de entrar no service.
- **DB** → fronteira é o **repository**, que cruza via ORM `Model`. **`Model` não vaza pra service nem domain** — repository converte pra entidade via `Mapper` antes de retornar, e converte de volta pra `Model` ao persistir. Models só circulam dentro de `repository/` e `db/`.
- **Estado interno com regra própria** → dataclass de domínio.

**DDD incremental — não cerimonialize.** A profundidade do layout depende do que a slice realmente faz:

| Tipo de slice | Layout mínimo | Quando promover |
| --- | --- | --- |
| **Rica em regra** (`debate/`, `cards/`, `expenses/`, `forecasts/`) | Layout completo: `domain/<entity>.py`, `repository.py`, `service.py`, `mapper.py` | Já nasce assim |
| **CRUD simples** | `domain/<entity>.py` (dataclass mínima, sem métodos ricos) + `repository.py` + `service.py` + `mapper.py` | Promove a entidade adicionando métodos quando emergir invariante real (ex.: "valor não pode ser negativo") |
| **Orchestration / adapter** (`ingestion/`, `classification/`, `conversation/`, `alerts/` parcialmente) | `service.py` + (se persistir) `repository.py` + `mapper.py` + entidade mínima | Cria `domain/services/` só se nascer regra cross-entidade (ex.: catálogo dos 12 alertas em `alerts/domain/services/`) |

**Mesmo no CRUD trivial, repository retorna dataclass — nunca `Model`.** A diferença pro caso rico é só que a dataclass é "magra" (sem métodos), não que a entidade vira o próprio `Model`. Isso preserva a invariante de que `Model` não escapa de `repository/`.

Evita os dois extremos: (a) `service.py` god-class fazendo tudo; (b) `Aggregate` + `ValueObject` + `DomainService` cerimoniais pra um CRUD trivial. **Comece simples; promova adicionando método à dataclass quando a regra ficar visível.** Como o repository com mapper já isola persistência, a promoção depois sai barata.

---

## Stack

| Camada            | Escolha                                                                         | Versão mínima |
| ----------------- | ------------------------------------------------------------------------------- | ------------- |
| Linguagem         | Python                                                                          | 3.11+         |
| LLM client        | LangChain chat models (`ChatOpenAI`, `ChatAnthropic`, `ChatGoogleGenerativeAI`) | latest        |
| Multi-agent       | LangGraph                                                                       | latest        |
| ETL               | pandas                                                                          | latest        |
| DB                | SQLite via SQLAlchemy 2.x                                                       | 2.0+          |
| Migrations        | Alembic                                                                         | latest        |
| Bot               | python-telegram-bot (async)                                                     | 20+           |
| Scheduler         | APScheduler in-process                                                          | latest        |
| Settings          | Pydantic + pydantic-settings                                                    | v2 only       |
| Schema validation | Pydantic                                                                        | v2 only       |
| CLI               | Typer                                                                           | latest        |
| Logging           | loguru (stdout + arquivo rotativo)                                              | latest        |
| STT local         | faster-whisper (modelo `small` default)                                         | latest        |
| Testes            | pytest + pytest-asyncio + pytest-mock + respx (strict)                          | latest        |
| Lint/format       | ruff                                                                            | latest        |

---

## Convenções de código

**Estilo:**

- Código (variáveis, funções, módulos, comments) **em inglês**. Texto pro usuário (mensagens do bot, alertas, prompts visíveis) **em pt-BR/en-US via camada `i18n/`**. Logs, prompts internos do LLM e output da CLI ficam **hardcoded em inglês**.
- `snake_case` em módulos/funções/variáveis; `PascalCase` em classes; `SCREAMING_SNAKE_CASE` em constantes.
- Linha máxima 100 chars (`ruff` configurado).
- **Sem docstrings em funções triviais.** Docstring é exceção, não regra. Quando escrever, explique _why_, não _what_ — o código já mostra o what.
- **Sem comentários explicando o óbvio.** Comentário só pra invariantes não-óbvias, decisões surpreendentes, ou workarounds com referência.

**Pydantic v2 obrigatório:**

- `BaseModel`, `field_validator`, `model_config`, `SettingsConfigDict`. **Nunca** `validator` v1, `Config` antigo, `BaseSettings` v1.
- Para listas em env vars com formato CSV, usar `Annotated[list[T], NoDecode]` + `field_validator(mode="before")` (pydantic-settings tenta JSON-decode listas por padrão).

**SQLAlchemy 2.x declarativo:**

- `Mapped[T]` + `mapped_column(...)` em todos os modelos. **Nunca** `Column(...)` legado.
- `Mapped[Decimal]` (não `float`) para colunas `Numeric` — valores monetários **devem ser Decimal**, nunca float.
- Sempre `default=` **e** `server_default=` para campos com default — inserts via SQL cru precisam do server_default.
- Engine sempre via `get_engine()` lazy — nunca criar `engine = create_engine(...)` no top-level (quebra `polaris --version` em ambiente sem envs).
- **Models são anêmicos.** Só `Mapped[...]` + `relationship`. Zero método de regra de negócio. Toda lógica vai pra entidade pura em `<slice>/domain/` e o repository converte via `Mapper`.

**Upsert é regra:**

- Toda operação "criar-ou-atualizar por chave única" passa por `polaris.infra.db.upsert.upsert(...)` ou `upsert_returning(...)`. **Nunca** o anti-padrão `SELECT + INSERT/UPDATE`.
- Para índices únicos parciais (sqlite_where), passar `conflict_where=text("...")` no helper.
- Batch upsert exige rows com **chaves uniformes** — heterogêneas levantam `ValueError`.

**Alembic:**

- Toda alteração de schema ganha migration alongside. **Nunca** `Base.metadata.create_all` em migrations posteriores à 0001 — usar `op.create_table`, `op.add_column`, `batch_alter_table`.
- `render_as_batch=True` no `env.py` (necessário pra SQLite).
- `compare_type=True` no `env.py`.

**LLM:**

- Toda chamada passa pelo wrapper que: (a) checa o gate de orçamento antes; (b) registra linha em `llm_usage` (sucesso ou falha); (c) aplica retry de structured output (até 2 re-prompts).
- **Nunca** chamar provider direto bypassando o wrapper.

**Logging:**

- `loguru` é o único caminho. **Nunca** `print()`, **nunca** `logging` da stdlib.
- Mensagens em inglês. Sem PII/tokens — o filtro de redação é rede de segurança, não desculpa pra logar segredo.

**Testes:**

- `pytest`. Unit: sem DB, sem LLM. Integration: SQLite efêmero + LLM mockado via `respx` strict mode.
- LLM **nunca** é chamado de verdade em testes. CI falha se o respx pegar uma chamada outbound.
- Fixtures de DB em `tests/integration/conftest.py` (`integration_db`, `integration_db_engine`, `integration_db_session`).

**Defensive programming:**

- **Não** adicionar tratamento de erro pra cenários impossíveis em código interno. Validar só em fronteiras (input do usuário, APIs externas).
- **Não** criar feature flags ou shims de backwards-compat. Se mudou, mudou.

---

## Setup de desenvolvimento

```bash
python -m venv .venv
.venv/bin/pip install -e .[dev]
cp .env.example .env  # editar com TELEGRAM_BOT_TOKEN, LLM_API_KEY etc.
.venv/bin/polaris --help
.venv/bin/pytest
.venv/bin/ruff check polaris tests migrations
```

**Nota dev local:** `pdftotext` exige `libpoppler-cpp-dev` no host (`apt install libpoppler-cpp-dev`). `faster-whisper` baixa modelos no primeiro uso (~500 MB). Em CI/produção, o `Dockerfile` cuida disso. Ver [`.specs/notes.md`](./.specs/notes.md) para workarounds.

---

## Glossário curto

**Conceitos de domínio:**

- **Lista mestra**: `fixed_expense_template` — gastos fixos durables editados por planilha/chat.
- **Materialização**: job mensal cria `fixed_expense_entry` (uma linha por gasto/mês com status de pagamento) a partir da lista mestra.
- **Compromisso de longo prazo**: financiamento, escola, faculdade — `long_term_commitment` + template ligado por `commitment_id`.
- **Snapshot do debate**: 8 campos congelados no início do debate (`decision_request`, `cashflow_projection`, `emergency_reserve`, etc.) — fonte de verdade pros 3 agentes na rodada.
- **Stance**: posição de um agente — `proceed` | `reject` | `conditional` | `need_info`.
- **Juiz determinístico**: função que recebe as mensagens dos agentes e produz veredito ponderado (sem LLM no decisor).

**Mecânicas internas:**

- **Tool group**: lazy-loading de function calling — 6 grupos (`expenses`, `cards`, `forecasts`, `alerts`, `analysis`, `system`); orchestrator classifica o grupo e carrega só aquele subset.
- **Cache de classificação**: `transaction_category_cache` — descrição normalizada → categoria, com `source = llm | user_correction` (correção tem precedência).
- **Modo bootstrap**: `AUTHORIZED_TELEGRAM_IDS=` vazio → gateway loga `telegram_user_id` das mensagens com prefixo `[BOOTSTRAP]` (sem autorizar). Usuário descobre o próprio ID e configura.
