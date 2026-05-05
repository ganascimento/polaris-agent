# Feature 64 — debate_formatter

## Objetivo

Implementar o **formatter LLM** ([PRD §6.4.7](../../prd.md#647-encerramento-e-entrega-ao-juiz-determinístico), [§6.3](../../prd.md#63-juiz-determinístico-síntese-e-ponderação)): camada que recebe um `Verdict` (gerado pelo juiz determinístico — feature 63) e produz **prosa amigável** no idioma do usuário (pt-BR ou en-US conforme [§5.6.4](../../prd.md#564-localização-i18n)) **sem alterar a decisão**.

**Contrato de imutabilidade** (validação obrigatória):

- O formatter **não pode alterar** `verdict.recommendation`, `verdict.confidence`, `verdict.weights_applied` nem `verdict.caveats`.
- O formatter **só produz** uma string `formatted_text` em prosa.
- Validação pós-LLM: o veredito retornado ao caller é **o mesmo objeto `Verdict`** que entrou + a string formatada — o caller (graph node `format`) acopla os dois.

A chamada LLM passa pelo wrapper padrão (`structured_output` ou variant) que: respeita budget gate, registra `llm_usage` com `function_role="debate_formatter"`. Em caso de erro/timeout/budget, fallback determinístico produz uma string mínima a partir do `verdict.rationale` + traduções i18n estáticas — formatter LLM é **opcional** (mesmo padrão da feature 48 `alert_formatter_llm`).

Esta feature **destrava** feature 62 (graph node `format` recebe o `formatter_fn` desta feature) e o ciclo completo de decisão por chat.

---

## Referência nos Specs

- prd.md: §5.6.4 (472–513 — i18n, todos os identificadores em inglês trafegam internamente; tradução só na apresentação), §6.3 (632–674 — juiz determinístico), §6.4.7 (810–851 — "formatter LLM apenas reformata em prosa amigável — sem alterar a decisão"), §6.4 (675–685 — princípios contra "talk past")
- schema.md: nada novo. Não persiste; recebe `Verdict` em memória, retorna string.
- tools.md: nada — interna do orquestrador.
- use_cases.md: §6 ("Formatter final reformata a decisão em prosa amigável sem alterar `recommendation`, `confidence`, `weights_applied` ou `caveats`")

---

## Arquivos Envolvidos

**Criar:**

- `polaris/debate/formatter/__init__.py` — re-exports.
- `polaris/debate/formatter/prompt.py`:
  - `_FORMATTER_SYSTEM_PROMPT: str` em **inglês** ASCII-only:
    - Role: você é um formatter — só transforma um veredito estruturado em texto natural amigável.
    - Você **não toma decisões**. Não altera `recommendation`, `confidence`, `weights_applied`, `caveats`.
    - Você **só produz texto** que descreve o veredito em prosa, no idioma alvo.
    - Tom: respeitoso, factual, breve. Sem emojis. Sem ressalvas inventadas.
    - Estrutura: 1) recomendação clara em 1 frase ("Eu recomendaria ..." / "I would recommend ..."); 2) breves justificativas com dados citados; 3) caveats quando existirem.
    - Output schema: `FormattedResponse(text: str)`.
- `polaris/debate/formatter/schema.py`:
  - `class FormattedResponse(BaseModel)` (Pydantic v2):
    - `text: str` (min_length=1).
- `polaris/debate/formatter/service.py`:
  - `class DebateFormatter`:
    - `__init__(self, *, llm_factory: Callable[..., Any], locale: str = "pt-BR")`.
    - `def format(self, verdict: Verdict, *, deadline_s: float = 10.0) -> str`:
      1. Construir prompt user-message: serializar `verdict` em JSON (helper `_verdict_to_prompt_dict(verdict)`) com locale alvo.
      2. Chamar `structured_output(chat, FormattedResponse, [SystemMessage(SYSTEM_PROMPT), HumanMessage(prompt_user)])`.
      3. Em caso de exceção/budget gate/timeout: log WARNING + invocar `_fallback_text(verdict, locale)`.
      4. Validação imutabilidade: o método **não muta** `verdict` (já é frozen — garante por construção); só retorna a string.
      5. Retorna `result.text`.
    - `_fallback_text(self, verdict, locale) -> str` — string determinística construída de templates i18n simples (lookup em `polaris.i18n` para chaves `formatter.fallback.proceed`, `formatter.fallback.reject`, `formatter.fallback.proceed_with_conditions`, `formatter.fallback.no_recommendation`).
- `polaris/debate/formatter/_helpers.py`:
  - `def _verdict_to_prompt_dict(verdict: Verdict, locale: str) -> dict[str, Any]` — serializa o `Verdict` para JSON-friendly dict, mantendo enums como strings (ex.: `recommendation="proceed"`).
- Adicionar chaves i18n em `polaris/i18n/locale_data/pt-BR.json` e `en-US.json`:
  - `formatter.fallback.proceed`
  - `formatter.fallback.reject`
  - `formatter.fallback.proceed_with_conditions`
  - `formatter.fallback.no_recommendation`
  - `formatter.fallback.with_caveats_suffix`
- `tests/integration/debate/test_debate_formatter.py` — cobertura conforme critérios.

**Modificar:**

- `polaris/debate/__init__.py` — re-exportar `DebateFormatter`, `FormattedResponse`.

---

## Critérios de Aceitação

**Schema:**

- [ ] `FormattedResponse` é Pydantic v2; `text: str` com `min_length=1`.

**System prompt:**

- [ ] `_FORMATTER_SYSTEM_PROMPT` é ASCII-only inglês (`assert all(ord(c) < 128 for c in PROMPT)`).
- [ ] Prompt menciona explicitamente que **não pode alterar** os 4 campos imutáveis (`recommendation`, `confidence`, `weights_applied`, `caveats`).
- [ ] Prompt instrui formato: recomendação clara → justificativas → caveats.
- [ ] Prompt instrui sem emojis, tom factual.

**LLM call:**

- [ ] `format(verdict)` chama `structured_output` com `FormattedResponse` schema.
- [ ] `llm_factory` é chamado com `role="debate_formatter"` (registra em `llm_usage` via wrapper).
- [ ] Locale (`pt-BR` | `en-US`) é incluído no prompt user-message.

**Imutabilidade do veredito:**

- [ ] `format(verdict)` retorna `str` — **não retorna** um novo `Verdict` (caller acopla original + texto).
- [ ] `Verdict` é frozen dataclass — qualquer tentativa interna de modificação levanta `FrozenInstanceError`. O teste valida que pré e pós call, o `verdict` é igual (`==`).

**Fallback determinístico:**

- [ ] Quando `structured_output` levanta `Exception` (timeout, budget gate, validation): log WARNING + retorna `_fallback_text(verdict, locale)`.
- [ ] Fallback usa chaves i18n consistentes: pt-BR para `locale="pt-BR"`, en-US para `locale="en-US"`.
- [ ] Fallback produz string não-vazia mesmo para `Recommendation.no_recommendation`.

**i18n:**

- [ ] Chaves novas em ambos os JSONs (`pt-BR.json` e `en-US.json`).
- [ ] Default locale do `DebateFormatter` é `pt-BR`.

**Testes (LLM mockado via `patch("polaris.debate.formatter.service.structured_output", ...)`):**

- [ ] `test_format_calls_llm_with_correct_role` — `llm_factory.assert_called_once_with(role="debate_formatter")`.
- [ ] `test_format_returns_text_from_llm` — mock retorna `FormattedResponse(text="Recomendo prosseguir...")`; `format(...)` retorna esse exato texto.
- [ ] `test_format_does_not_mutate_verdict` — captura `verdict` antes e após; `verdict == verdict_before`.
- [ ] `test_format_includes_locale_in_prompt` — capturar request body; substring `"pt-BR"` ou `"en-US"` presente.
- [ ] `test_format_includes_recommendation_in_prompt` — substring `verdict.recommendation.value` no prompt.
- [ ] `test_format_includes_caveats_in_prompt` — substring de cada caveat detail no prompt.
- [ ] `test_format_falls_back_on_llm_exception` — mock raise `RuntimeError`; resultado é fallback string com substring conhecida (por locale).
- [ ] `test_format_falls_back_on_validation_error` — mock raise `ValidationError`; mesmo comportamento.
- [ ] `test_fallback_pt_br_includes_localized_proceed_text`.
- [ ] `test_fallback_en_us_includes_localized_proceed_text`.
- [ ] `test_fallback_appends_caveats_suffix_when_caveats_exist`.
- [ ] `test_fallback_no_recommendation_returns_polite_message`.
- [ ] `test_prompt_is_ascii_english`.
- [ ] `test_prompt_mentions_immutable_fields` — substring `"recommendation"`, `"confidence"`, `"weights_applied"`, `"caveats"` no system prompt.
- [ ] LLM **nunca** chamado de verdade — mock pattern consolidado.

---

## Fora do Escopo

- Juiz determinístico (gera o `Verdict`) — feature 63.
- LangGraph wiring (nó `format` consome `formatter_fn`) — feature 62.
- Deadline global de 150s + per-call timeout de 10s — feature 65 (esta feature aceita `deadline_s` mas não enforça).
- Persistência do texto formatado — fora do MVP. Caller (graph node) coloca em `state["formatted_response"]` e envia ao Telegram.
- Validação semântica do output (verificar se o texto realmente reflete a recomendação) — fora do MVP. Princípio de imutabilidade é estrutural (campos não mudam), não semântico (o LLM poderia mentir no texto sem ser detectado). Calibrar em uso real se virar problema; registrar em `notes.md`.
- Tradução completa de `caveats` complexos para texto natural — formatter passa `detail` inglês para o LLM e instrui a traduzir; sem dicionário hardcoded.
- Re-prompts em caso de output mal-formado — `structured_output` da feature 14 já faz 2 retries.
- A11y / formatação rica (markdown bullets, tabelas) — string plain. Telegram bot handler decide se envia como `parse_mode="HTML"` ou plain.
