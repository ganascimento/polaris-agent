# Feature 10 — llm_wrapper_multi_provider

## Objetivo

Entregar a **fachada única** de instanciação de chat models LangChain — `get_llm(role: str) -> BaseChatModel` — cobrindo os 3 providers do MVP (OpenAI, Anthropic, Gemini) conforme [§7.4](../../prd.md#74-integrações-externas) e [§7.2](../../prd.md#72-stack-técnica). A função lê a config ativa via `LLMConfigService.load_or_default()` (feature [`09_llm_config_persistence`](../09_llm_config_persistence/spec.md)) e retorna o `BaseChatModel` correto já parametrizado com `model` e `api_key`.

`get_llm` é o **único caminho oficial** para obter um chat model em todo o projeto. Todas as features que consomem LLM (parsers — bloco 1.2; classificador — bloco 1.3; orchestrator — bloco 1.4; agentes do debate — bloco 1.7; alert formatter — bloco 1.6) chamam `get_llm(role=...)` e nunca instanciam `ChatOpenAI`/`ChatAnthropic`/`ChatGoogleGenerativeAI` direto.

O argumento `role: str` (`function_role`) **acompanha** o chat model como metadata (via `tags`/`metadata` da LangChain) — fica pronto para ser consumido pela feature [`12_llm_usage_table`](../12_llm_usage_table/spec.md) (gravar `function_role` em `llm_usage`) e pela [`13_llm_budget_gate`](../13_llm_budget_gate/spec.md) (atribuir custo). **Esta feature 10 não implementa** budget gate, usage recording ou structured output retry — entrega só o factory limpo.

Destrava: features 12, 13, 14, e tudo que consome LLM.

---

## Referência nos Specs

- CLAUDE.md: "Stack" — LangChain chat models (`ChatOpenAI`, `ChatAnthropic`, `ChatGoogleGenerativeAI`); "Convenções de código / LLM" — toda chamada passa pelo wrapper que checa budget gate, registra `llm_usage` e aplica retry de structured output (esta feature entrega apenas o factory; gate/usage/retry são features subsequentes); `polaris/llm/` é classificado como infrastructure adapter
- prd.md: [§7.2 Stack técnica](../../prd.md#72-stack-técnica), [§7.4 Integrações externas](../../prd.md#74-integrações-externas) (modelos default, especificidades de structured output por provider — informativo, implementação na 14)
- schema.md: [`llm_config`](../../schema.md#llm_config) (consumido via `LLMConfigService`)
- tools.md: — (`get_llm_config` em group `system` é feature [`39_tools_system`](../../state.md))
- use_cases.md: §1 (configurar `LLM_API_KEY`/`LLM_PROVIDER` via env), §10 (toda chamada LLM passa pelo wrapper — completo só com features 12/13/14)

---

## Arquivos Envolvidos

**Criar:**

- `polaris/llm/factory.py` — função `get_llm(role: str) -> BaseChatModel` e helper privado `_build_chat_model(provider, model, api_key, role) -> BaseChatModel` (factory por provider). Lê config via `LLMConfigService.load_or_default()` usando `get_session()` interno (modo "factory standalone") quando chamado fora de uma sessão; aceita injeção opcional de session via parâmetro keyword `session: Session | None = None`
- `tests/integration/llm/test_factory.py` — integration tests cobrindo os 3 providers, a leitura via `LLMConfigService`, e os comportamentos de erro

**Modificar:**

- `polaris/llm/__init__.py` — re-exportar `get_llm`

---

## Critérios de Aceitação

**Assinatura e contrato**

- [ ] `polaris/llm/factory.py::get_llm(role: str, *, session: Session | None = None) -> BaseChatModel`
- [ ] `role` é obrigatório — string com o `function_role` previsto pelo schema [`llm_usage`](../../schema.md#llm_usage). **Sem default**. Validação: `role` não-vazio; chamadores explicitam (`"orchestrator"`, `"parser_invoice"`, `"agent_conservative"`, `"i18n_formatter"`, etc.)
- [ ] `session` é opcional. Quando `None`, abre uma `get_session()` própria, consulta config, e fecha **antes de retornar** o chat model — o chat model não retém referência à sessão. Quando passado, usa a sessão fornecida sem fechá-la (pattern reutilizado por features que já estão em transação)

**Resolução de provider e key**

- [ ] Internamente chama `LLMConfigService(session).load_or_default()` para obter `(provider, model, api_key)`
- [ ] Mapeamento provider → classe LangChain (mapa explícito `dict[LLMProvider, callable]`):
  - `LLMProvider.openai` → `ChatOpenAI(model=..., api_key=..., tags=[role], metadata={"function_role": role})`
  - `LLMProvider.anthropic` → `ChatAnthropic(model=..., api_key=..., tags=[role], metadata={"function_role": role})`
  - `LLMProvider.gemini` → `ChatGoogleGenerativeAI(model=..., google_api_key=..., tags=[role], metadata={"function_role": role})`
- [ ] Imports das classes LangChain são **lazy** (dentro da função/helper) — evita custo de import (`langchain_openai`, `langchain_anthropic`, `langchain_google_genai` carregam ~MB) em chamadas de CLI que não usam LLM
- [ ] Provider não suportado (caso enum cresça no futuro sem cobertura): levanta `ValueError("provider {provider} not supported by get_llm")` — cobertura idêntica ao `default_model_for` da feature 09

**Metadata para futuras features**

- [ ] `tags=[role]` e `metadata={"function_role": role}` são **passados ao construtor** de cada Chat model — feature 12 (usage recording via callback handler) e feature 13 (budget) podem ler essa info no callback `on_llm_start` / `on_llm_end`
- [ ] **Não** vazar `api_key` nas tags/metadata (zero pior que log já redact-protegido pela feature 05 — não criar nova superfície)

**Comportamento determinístico**

- [ ] `get_llm` é idempotente para a mesma config — chamar 2× retorna **2 instâncias diferentes** de `BaseChatModel` (não há cache nesta feature). LangChain construtores são baratos; cache prematuro complica budget gate / config refresh
- [ ] Trocar config via `LLMConfigService.save(...)` e chamar `get_llm` de novo retorna chat model com nova config — verificável por integration test

**Edge cases**

- [ ] Chamar `get_llm("foo")` em ambiente sem `llm_config` no DB **e** sem env vars: `Settings()` levanta `ValidationError` (já garantido pela feature 01). Esta feature **não** repete a checagem
- [ ] `role=""` levanta `ValueError("role must not be empty")` — proteção contra esquecer de passar contexto
- [ ] Levantar `ValueError` é OK; LangChain lazy imports falhando (`ModuleNotFoundError`) é OK e propaga — em ambiente de desenvolvimento sem LangChain instalado, get_llm falha ruidosamente

**Tests (integration, sem hit em LLM real)**

- [ ] `tests/integration/llm/test_factory.py::test_get_llm_openai_returns_chat_openai` — pré-popular `llm_config` com `provider=openai, model="gpt-4o-mini", api_key="sk-fake"`; chamar `get_llm("orchestrator", session=integration_session)`; assertir `isinstance(chat, ChatOpenAI)`; assertir `chat.model_name == "gpt-4o-mini"` (ou atributo equivalente — checar versão `langchain-openai`); assertir `chat.openai_api_key.get_secret_value() == "sk-fake"` (ou via `chat.api_key`); assertir `chat.tags == ["orchestrator"]` ou `chat.metadata["function_role"] == "orchestrator"`
- [ ] `test_get_llm_anthropic_returns_chat_anthropic` — análogo com `ChatAnthropic` e `claude-sonnet-4-6`
- [ ] `test_get_llm_gemini_returns_chat_google_generative_ai` — análogo com `ChatGoogleGenerativeAI` e `gemini-2.5-flash`; verificar que parâmetro `google_api_key` (não `api_key`) recebe a key
- [ ] `test_get_llm_uses_config_service_load_or_default` — patchar `LLMConfigService.load_or_default` para retornar `LLMConfig(...)` mockado; chamar `get_llm`; assertir mock chamado 1×
- [ ] `test_get_llm_reflects_config_change` — pré-popular openai; chamar get_llm → ChatOpenAI; chamar `LLMConfigService.save(LLMProvider.ANTHROPIC, "claude-sonnet-4-6", "k2")`; chamar get_llm de novo → `ChatAnthropic`
- [ ] `test_get_llm_role_empty_raises` — `with pytest.raises(ValueError, match="role"):` `get_llm("")`
- [ ] `test_get_llm_role_required_no_default` — chamar `get_llm()` sem `role` → `TypeError` (signature obriga)
- [ ] `test_get_llm_role_propagated_to_metadata` — `chat = get_llm("agent_conservative", ...)`; assertir `chat.metadata == {"function_role": "agent_conservative"}` ou equivalente
- [ ] `test_get_llm_does_not_call_provider` — patchar `respx` em modo strict (já default no conftest 70); `get_llm("orchestrator")` **não** dispara nenhum HTTP. (Construir o chat model não chama o provider — só `.invoke()` chama.) Garantir que chamar `get_llm` é seguro mesmo sem rede
- [ ] `test_get_llm_lazy_imports_chat_classes` — antes de chamar `get_llm`, `sys.modules` não contém `langchain_openai`, `langchain_anthropic`, `langchain_google_genai`; após chamar com `provider=openai`, `langchain_openai` aparece mas os outros 2 **não** (lazy por provider). Idem para os outros 2 providers
- [ ] `test_get_llm_unsupported_provider_raises` — patchar `LLMConfigService.load_or_default` pra retornar `LLMConfig(provider=Mock(value="future_provider"), ...)`; assertir `ValueError("provider")`. (Ou simular adicionando temporariamente um valor ao enum via `Enum._member_map_`.)
- [ ] `pytest tests/integration/llm` passa
- [ ] `respx` continua em strict mode — nenhum hit real em api da OpenAI/Anthropic/Google nos testes

**Convenções**

- [ ] Sem chamada real ao provider — testes só constroem; CI não consome token
- [ ] `loguru` para qualquer log; mensagem em inglês
- [ ] `polaris/llm/factory.py` **não** importa `LLMConfigModel` — só `LLMConfigService` e a entidade `LLMConfig`
- [ ] `ruff check polaris tests` passa

---

## Fora do Escopo

- **Tabela de preços `(provider, model)` → preço in/out** — feature [`11_llm_pricing_table`](../11_llm_pricing_table/spec.md). Esta feature 10 não calcula custo.
- **Registro em `llm_usage`** — feature [`12_llm_usage_table`](../12_llm_usage_table/spec.md). Esta feature 10 entrega o chat model "cru" — usage recording vem como callback handler / wrapper depois. Tags/metadata aqui são preparação.
- **Cache em memória do gasto mensal + budget gate** — feature [`13_llm_budget_gate`](../13_llm_budget_gate/spec.md). Esta feature 10 **não** intercepta `.invoke()`.
- **`with_structured_output` + retry de re-prompt** — feature [`14_structured_output_retry`](../14_structured_output_retry/spec.md). Esta feature 10 retorna o chat model nu; a 14 adiciona helper `structured_output_with_retry(chat, schema, prompt) -> T`.
- **Healthcheck `polaris llm test`** — feature [`16_cli_llm_config`](../16_cli_llm_config/spec.md). Usa `get_llm` e dispara uma chamada real (mockada em CI).
- **Suporte a Ollama / providers locais** — fora do MVP por [§7.4](../../prd.md#74-integrações-externas). Adicionar entrada nova ao mapping é suficiente — esta feature já está estruturada para isso.
- **Pool/cache de chat models** — explicitamente fora. Cada chamada constrói novo (custo desprezível; futuras features que precisem cachear fazem isso localmente).
- **Async chat models (`AsyncChatOpenAI` etc.)** — LangChain expõe `.ainvoke()` no `BaseChatModel` síncrono; não precisa de classe separada. Se uma feature futura exigir async-only, refatorar pontualmente.
