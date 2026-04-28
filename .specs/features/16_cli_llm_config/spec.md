# Feature 16 — cli_llm_config

## Objetivo

Implementar o conjunto de subcomandos administrativos do LLM ([§7.5.6.2](../../prd.md#7562-configuração-do-llm)) e o `polaris config show` ([§7.5.6.6](../../prd.md#7566-manutenção)) — entregando ao usuário o caminho oficial pra **trocar provider/modelo/key em runtime sem restart** e auditar configuração ativa, conforme a precedência **DB > env > default** ([§7.5.6.7](../../prd.md#7567-persistência-e-precedência-de-configuração)).

A feature consome as features anteriores diretamente:

- `LLMConfigService.load_or_default()` / `save(...)` (feature [`09_llm_config_persistence`](../09_llm_config_persistence/spec.md))
- `default_model_for(provider)` (feature 09)
- `is_known(provider, model)` (feature [`11_llm_pricing_table`](../11_llm_pricing_table/spec.md)) — `set-model` warna se modelo não tem pricing
- `get_llm("cli_test")` + `structured_output(...)` + `BudgetExceededError` (features [`10`](../10_llm_wrapper_multi_provider/spec.md), [`14`](../14_structured_output_retry/spec.md), [`13`](../13_llm_budget_gate/spec.md)) — `llm test` faz uma chamada real consumindo orçamento

E expõe:

- `polaris llm show` — provider, model ativos; status da key (`set` / `not set`); modelo conhecido pela tabela de pricing? (com nota `unknown — cost will be $0`)
- `polaris llm set-provider <openai|anthropic|gemini>` — troca provider; **se modelo atual não bate com novo provider** (provavelmente o caso), atualiza para o `default_model_for(novo_provider)` automaticamente e avisa
- `polaris llm set-model <model_id>` — troca modelo (string livre); warna se desconhecido
- `polaris llm set-key` — prompt interativo (sem flag pra valor — evita vazar em histórico do shell); confirma com `***` ao final
- `polaris llm test` — healthcheck: pequeno prompt via `get_llm("cli_test")` + `structured_output(MinimalSchema, ...)`; reporta `provider/model`, latência observada, tokens, custo. Em falha, imprime motivo
- `polaris config show` — view consolidada (sem expor secrets): provider/model/key-status, locale, data_dir, log_level, timezone, monthly budget, lista de IDs autorizados (count + amostra), número de templates ativos, etc. Vista agregada **read-only**

Tudo em **inglês** (output CLI hardcoded; sem i18n).

Destrava: feature [`17_setup_readme`](../17_setup_readme/spec.md) (instrui o caminho de configuração inicial via CLI), e fluxo do PRD §7.5.6 completo.

---

## Referência nos Specs

- CLAUDE.md:
  - "Camadas — controller / service / domain / repository" — CLI controller; abre sessão e comita
  - "Convenções de código" — output CLI **em inglês**, sem i18n
  - "Convenções de código / LLM" — `llm test` passa pelo wrapper (budget gate, usage record, structured output retry — todas as 3 já cabeadas em `get_llm`)
- prd.md: [§7.5.6.2 Configuração do LLM](../../prd.md#7562-configuração-do-llm) (commands canônicos), [§7.5.6.6 Manutenção](../../prd.md#7566-manutenção) (`config show`), [§7.5.6.7 Persistência e precedência](../../prd.md#7567-persistência-e-precedência-de-configuração), [§7.4 Integrações externas](../../prd.md#74-integrações-externas) (validação de structured output por provider — `llm test` é onde isso é exercitado)
- schema.md: [`llm_config`](../../schema.md#llm_config), [`authorized_user`](../../schema.md#authorized_user) (criada pela feature 15 — `config show` mostra count)
- tools.md: — (esta feature implementa CLI; `get_llm_config` em `system` group é feature 39, espelha esta CLI)
- use_cases.md: §1 (configurar `LLM_API_KEY`/`LLM_PROVIDER` via env no bootstrap), §9 (administração via CLI: `polaris llm show/set-provider/set-model/set-key/test`, `polaris config show`)

---

## Arquivos Envolvidos

**Criar:**

- `polaris/cli/llm.py` — `llm_app = typer.Typer(...)` com 5 comandos: `show`, `set-provider`, `set-model`, `set-key`, `test`
- `polaris/cli/config.py` — `@app.command("config")` ou `config_app = typer.Typer(...)` com 1 comando: `show`. Decisão: para alinhar com `polaris config show`, usar `config_app = typer.Typer()` e registrar `app.add_typer(config_app, name="config")`
- `tests/integration/cli/test_cli_llm.py` — invocação dos 5 subcomandos via `CliRunner`
- `tests/integration/cli/test_cli_config.py` — `polaris config show` cobertura

**Modificar:**

- `polaris/cli/main.py` — `app.add_typer(llm_app, name="llm")` e `app.add_typer(config_app, name="config")`. Documentar gating (não dispara migrate)

---

## Critérios de Aceitação

**`polaris llm show`**

- [ ] Read-only — abre sessão, chama `LLMConfigService.load_or_default()`, fecha
- [ ] Output (formato fixo, em inglês):
  ```
  provider: anthropic
  model: claude-sonnet-4-6
  api_key: set (ends with: ...xyzw)
  pricing: known
  ```
  - `api_key: set` se key não-vazia; `not set` se vazia. **Nunca** mostra a key. Mostrar últimos 4 chars (`ends with: ...xyzw`) ajuda a confirmar visualmente que a key correta foi carregada
  - `pricing: known` se `is_known(provider, model)`; `pricing: unknown — calls will be billed at $0 (update polaris/llm/pricing.py to add it)` caso contrário
- [ ] Exit code 0 sempre que load_or_default não falhar; em falha de DB, exit 1 com mensagem em stderr

**`polaris llm set-provider <provider>`**

- [ ] Argumento posicional `provider` validado contra `Literal["openai", "anthropic", "gemini"]` (Typer aplica via type hint `Choice` ou `Enum`)
- [ ] Lê config atual via `load_or_default`; se `provider == config.provider`: imprime `"provider already set to {provider} — no change"` e exit 0
- [ ] Caso contrário: chama `service.save(provider=novo_provider, model=default_model_for(novo_provider), api_key=config.api_key)`; comita
- [ ] **Modelo é trocado automaticamente** para o default do novo provider (PRD §7.5.6.2 implica isso porque o modelo do antigo não funciona no novo); aviso na saída:
  ```
  provider switched to {novo}; model auto-set to {default_model}
  remember to update LLM api_key with: polaris llm set-key
  ```
- [ ] Não chama LLM real (apenas DB)
- [ ] Provider inválido: Typer rejeita com exit code != 0 e mensagem (`Invalid value for ...`)

**`polaris llm set-model <model_id>`**

- [ ] `model_id: str` posicional; sem valor: Typer pede
- [ ] Lê config atual; chama `service.save(provider=config.provider, model=model_id, api_key=config.api_key)`; comita
- [ ] Se `is_known(provider, model_id)`: imprime `"model set to {model_id}"`
- [ ] Se desconhecido: imprime `"model set to {model_id} (warning: not in pricing table — calls will be billed at $0)"`. Não impede a operação — usuário pode usar modelos não cobertos por `pricing.py`

**`polaris llm set-key`**

- [ ] **Prompt interativo** (sem aceitar key como argumento posicional). Usar `typer.prompt("API key", hide_input=True, confirmation_prompt=True)`
- [ ] Validar que valor não é vazio: prompt re-pergunta se vazio (Typer `confirmation_prompt=True` já cobre confirmação; vazio é tratado por validador)
- [ ] Lê config atual; chama `service.save(provider=config.provider, model=config.model, api_key=nova_key)`; comita
- [ ] Output: `"api_key updated (ends with: ...xyzw)"` — **nunca** ecoa a key
- [ ] Smoke: `polaris llm set-key < /dev/null` (sem entrada interativa) deve falhar amigavelmente — sem crash

**`polaris llm test`**

- [ ] Lê config atual via `load_or_default`; constrói `chat = get_llm("cli_test", session=session)`
- [ ] Define schema interno `class _MinimalReply(BaseModel): ok: bool; greeting: str` (parâmetros mínimos)
- [ ] Constrói prompt simples: `[SystemMessage("You are a healthcheck."), HumanMessage("Reply with ok=true and greeting='hello world'")]`
- [ ] Mede latência local (`time.perf_counter()` antes e depois). Chama `structured_output(chat, _MinimalReply, messages, max_retries=0)` (sem retry pra healthcheck — ou retry=0 documenta intenção)
- [ ] Em sucesso: imprime
  ```
  llm test ok: provider={provider} model={model} latency={latency}ms greeting={greeting}
  ```
- [ ] Em `BudgetExceededError`: exit 1 com `"llm test failed: budget exceeded (current={spend} budget={budget})"`
- [ ] Em `StructuredOutputError`: exit 1 com `"llm test failed: structured output validation ({last_error})"`
- [ ] Em outras falhas (rede, key inválida): exit 1 com `"llm test failed: {exc.__class__.__name__}: {exc}"`
- [ ] Cada chamada é registrada em `llm_usage` (callback automático de feature 12) — verificável com query após o comando
- [ ] **CI mocka** este comando — testes não chamam LLM real (respx strict)

**`polaris config show`**

- [ ] Read-only; agrega:
  - LLM: `provider`, `model`, `api_key` status, pricing known
  - Locale: `Settings.locale` (env, ou — quando feature 42 entregar — DB)
  - Storage: `data_dir`, `database_url` (sanitizado — sem path absoluto privado), `timezone`
  - Logging: `log_level`
  - Budget: `llm_monthly_budget_usd`, `BudgetGate.snapshot()` (`current_spend`, `cache_age_seconds`)
  - Auth: `len(AuthorizedUserService.list_ids())`, primeiros 3 IDs (com `...` se mais), source (`db` ou `env`)
  - STT: `stt_model_size`
- [ ] Output em formato chave: valor (uma linha por chave, agrupado por header). Exemplo:
  ```
  [LLM]
  provider: anthropic
  model: claude-sonnet-4-6
  api_key: set
  pricing: known

  [Locale & I18N]
  locale: pt-BR

  [Storage]
  data_dir: /data
  timezone: America/Sao_Paulo

  [Logging]
  level: INFO

  [Budget]
  monthly_budget_usd: 5
  current_spend: 1.234567
  cache_age_seconds: 3421

  [Auth]
  source: db (3 entries)
  sample: 123, 456, 789

  [STT]
  model_size: small
  ```
- [ ] **Nunca** imprime `api_key`, `telegram_bot_token`, `llm_api_key` em valor cru
- [ ] Read-only — sem commits

**Tests — `polaris llm show`**

- [ ] `test_llm_show_with_config_present` — pré-popular config; `runner.invoke(app, ["llm", "show"])`; exit 0; output contém `"provider: anthropic"`, `"model: claude-sonnet-4-6"`, `"api_key: set"`, `"pricing: known"`
- [ ] `test_llm_show_unknown_pricing_warns` — pré-popular config com modelo desconhecido; output contém `"pricing: unknown"`
- [ ] `test_llm_show_loads_default_when_db_empty` — DB vazio + env preenchido; show carrega + persiste; output como esperado

**Tests — `polaris llm set-provider`**

- [ ] `test_set_provider_changes_provider_and_default_model` — pré-popular `(openai, gpt-4o-mini)`; `runner.invoke(["llm", "set-provider", "anthropic"])`; exit 0; output contém `"provider switched to anthropic"` e `"claude-sonnet-4-6"`; query DB confirma
- [ ] `test_set_provider_same_provider_no_change` — pré-popular anthropic; `set-provider anthropic`; exit 0; output `"already set"`
- [ ] `test_set_provider_invalid_value` — `set-provider mistral`; Typer exit != 0
- [ ] `test_set_provider_does_not_call_llm` — patchar `polaris.llm.factory.get_llm` como spy; comando; spy não chamado

**Tests — `polaris llm set-model`**

- [ ] `test_set_model_known` — `set-model gpt-4o`; output `"model set to gpt-4o"`; sem warning
- [ ] `test_set_model_unknown_warns` — `set-model gpt-99`; output contém `"warning: not in pricing table"`
- [ ] `test_set_model_persists_via_service` — query DB confirma

**Tests — `polaris llm set-key`**

- [ ] `test_set_key_via_runner_input` — `runner.invoke(app, ["llm", "set-key"], input="newkey-1234567890\nnewkey-1234567890\n")` (entrada + confirmação); exit 0; output contém `"...7890"` e não contém `"newkey-1234567890"`
- [ ] `test_set_key_persists` — query DB confirma key atualizada
- [ ] `test_set_key_does_not_log_value` — sink loguru; após comando, nenhuma linha contém substring da key

**Tests — `polaris llm test`**

- [ ] `test_llm_test_success_path` — pré-popular config + mockar `polaris.llm.structured.structured_output` para retornar `_MinimalReply(ok=True, greeting="hello")`; `runner.invoke(["llm", "test"])`; exit 0; output contém `"llm test ok"`, `"latency="`, `"greeting=hello"`
- [ ] `test_llm_test_budget_exceeded` — patchar `structured_output` para `side_effect=BudgetExceededError(current_spend=Decimal("6"), budget=Decimal("5"), month=date(2026,4,1), reset_date=date(2026,5,1))`; runner; exit 1; stderr contém `"budget exceeded"` e `"6"` e `"5"`
- [ ] `test_llm_test_structured_output_error` — patchar para `side_effect=StructuredOutputError("...", attempts=3, last_error=ValidationError(...), schema=_MinimalReply)`; exit 1; stderr contém `"structured output validation"`
- [ ] `test_llm_test_other_failure` — patchar para `side_effect=httpx.NetworkError("dns")`; exit 1; stderr contém `"NetworkError"`
- [ ] `test_llm_test_records_usage` — patchar `structured_output` para sucesso; spy em `LLMUsageRepository.record`; após comando, spy chamado >= 1 (pelo callback). Alternativa: query `llm_usage` count >= 1
- [ ] `test_llm_test_does_not_hit_real_provider` — `respx_mock` strict; comando não dispara nenhum HTTP real

**Tests — `polaris config show`**

- [ ] `test_config_show_includes_all_sections` — output contém headers `"[LLM]"`, `"[Storage]"`, `"[Auth]"`, `"[Budget]"`, `"[Locale"`, `"[Logging]"`, `"[STT]"`
- [ ] `test_config_show_does_not_leak_secrets` — pré-popular config com `api_key="sk-secretvalue"`; runner; output **não** contém `"sk-secretvalue"`. Idem para `TELEGRAM_BOT_TOKEN`
- [ ] `test_config_show_auth_source_db` — pré-popular `authorized_user` com 3 IDs; output `"source: db (3 entries)"` + sample
- [ ] `test_config_show_auth_source_env_when_db_empty` — DB vazio + `setenv("AUTHORIZED_TELEGRAM_IDS","100,200")`; output `"source: env (2 entries)"`
- [ ] `test_config_show_budget_snapshot` — pré-popular `llm_usage` com cost = 1.234567; budget gate refresh; runner; output `"current_spend: 1.234567"`
- [ ] `test_config_show_does_not_call_llm` — patchar `get_llm` spy; comando; spy não invocado

**Convenções e cobertura**

- [ ] `pytest tests/integration/cli` passa
- [ ] `ruff check polaris tests` passa
- [ ] **Sem hit em LLM real** — `respx` strict + `structured_output` mockado
- [ ] Subcomandos `llm` e `config` **não** disparam `run_startup_migrations()` (gating consistente com feature 06/15)
- [ ] Mensagens de output em inglês, hardcoded
- [ ] Toda chamada de `service.save(...)` é seguida de `session.commit()` no escopo do entrypoint CLI

---

## Fora do Escopo

- **CLI `polaris locale show/set`** — feature [`42_i18n_locale`](../../state.md). `config show` consome `Settings.locale` por enquanto; quando 42 entrar com tabela própria, `config show` lê de lá.
- **CLI `polaris stats`** — feature [`67_cli_stats`](../../state.md). `config show` mostra **snapshot** do orçamento; agregações por mês/role ficam na 67.
- **CLI `polaris logs view/tail/path`** — feature [`68_cli_logs`](../../state.md).
- **CLI `polaris db migrate/rollback/backup/restore`** — feature [`69_cli_db`](../../state.md).
- **CLI `polaris market set <key> <value>`** — feature [`66_market_rate_table_tools`](../../state.md).
- **`polaris llm set-key` aceitando argumento** — explicitamente recusado pelo PRD §7.5.6.2 ("Prompt interativo — não aceita como argumento para não vazar no histórico do shell").
- **`polaris llm test --provider <p> --model <m>`** (testar sem persistir) — fora; usuário troca via `set-provider`/`set-model`, depois testa.
- **Anotação de modelo recomendado** (ex.: "use gpt-4o-mini para economia") — fora; usuário decide.
- **Validação `polaris llm test` por provider** (verificar tool use + structured output em cada um) — coberto **opcional pela própria CLI rodando** com cada provider; não automatizamos no MVP.
- **Tools `system.get_llm_config` / `system.set_locale` etc.** — feature [`39_tools_system`](../../state.md). Esta feature 16 entrega só CLI.
- **Cripto da `api_key`** — fora do MVP por [§7.5.8](../../prd.md#758-modelo-de-segurança).
