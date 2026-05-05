# Feature 73 — judge_unit_tests

## Objetivo

Garantir cobertura unit completa do **juiz determinístico** (PRD §6.3) — função pura que recebe mensagens dos agentes e produz veredito ponderado. A feature 63 já implementou o juiz com 25 unit tests em `tests/unit/debate/test_deterministic_judge.py`. Esta feature **audita** a cobertura existente contra os 5 eixos canônicos e **completa** o que faltar.

Eixos canônicos (de tasks.md Bloco 1.7 + PRD §6.3):

1. **Pesos aplicados** por stance/confidence/agente — conforme parametrização em `polaris/debate/domain/services/judge.py` (limiares iniciais).
2. **Limiares parametrizáveis** — `recommendation = favorable | against | conditional` deriva de soma ponderada vs. limites; mudança de threshold muda o resultado de forma esperada.
3. **Descarte de mensagens sem `data_used`** — PRD §6.3 explícito: agente sem `data_used` é descartado pelo juiz (não conta no peso, mas gera caveat).
4. **Resolução de `conditional`** — quando majority é `conditional`, juiz unifica `conditions` dos agentes; `recommendation = conditional`.
5. **Geração de caveats** — caveats vêm de: (a) snapshot data_quality, (b) agentes descartados, (c) timeouts, (d) `need_info` não respondido completamente.

A feature **não** muda código de produção. **Não** introduz testes em outros módulos.

A entrega:

1. Auditoria documentada em `tests/unit/debate/_judge_coverage.md`: tabela mostrando cada eixo coberto por qual(is) `test_…` em `test_deterministic_judge.py`.
2. Para eixos com cobertura PARCIAL ou FALTANDO, escrever testes adicionais no mesmo arquivo (não criar novo) — manter `test_deterministic_judge.py` como repositório único.
3. Verificar via `pytest --cov=polaris/debate/domain/services/judge.py` que cobertura é **100% das linhas** do `judge.py` (esta meta é específica deste módulo, não da suíte).

Destrava: feature 74 (CI) — confiança de que a peça mais sensível do veredito (o juiz) tem cobertura unit ampla e auditável.

---

## Referência nos Specs

- CLAUDE.md:
  - "Glossário curto" — `Juiz determinístico`
  - "Convenções de código / Testes" — Unit: sem DB, sem LLM
- prd.md:
  - [§6.3 Juiz determinístico, síntese e ponderação](../../prd.md#63-juiz-determinístico-síntese-e-ponderação) (linhas 632-674)
  - [§6.4.1 Mensagem estruturada](../../prd.md#641-mensagem-estruturada-json-com-schema) (linhas 705-745) — `data_used`, `confidence`, `conditions`, `missing_info`
- schema.md: `debate_session.verdict_data` — payload persistido
- tools.md: — (não aplica)
- use_cases.md: §6 (debate)

---

## Arquivos Envolvidos

**Auditar (não modificar a menos que falte cobertura):**

- `tests/unit/debate/test_deterministic_judge.py` (25 testes existentes)
- `polaris/debate/domain/services/judge.py` (módulo de produção)
- `polaris/debate/domain/verdict.py` (value object retornado pelo juiz)

**Criar:**

- `tests/unit/debate/_judge_coverage.md` — auditoria por eixo.
- (Possivelmente) testes adicionais ao mesmo `test_deterministic_judge.py`.

**Modificar (mínimo):**

- Apenas `tests/unit/debate/test_deterministic_judge.py` se faltar cobertura.

---

## Critérios de Aceitação

**Auditoria documentada**

- [ ] `tests/unit/debate/_judge_coverage.md` existe e mapeia cada eixo canônico (1-5 acima) para `test_…` no `test_deterministic_judge.py`. Marca `OK` ou `gap`.

**Eixo 1 — Pesos aplicados**

- [ ] Pelo menos 1 teste cobre cada combinação:
  - `stance=favorable, confidence=high` produz peso esperado;
  - `stance=against, confidence=low` produz peso esperado;
  - `stance=conditional` produz peso esperado;
  - 3 agentes (Conservador, QoL, Investimentos) com pesos diferentes derivam veredito esperado.

**Eixo 2 — Limiares parametrizáveis**

- [ ] Pelo menos 1 teste cobre que mudar o threshold (via parâmetro do construtor do juiz, se houver) muda a recommendation.
- [ ] Casos de borda: somatório exatamente em threshold → comportamento documentado (ex.: `>=` vs. `>`).

**Eixo 3 — Descarte sem `data_used`**

- [ ] Pelo menos 1 teste fornece 3 mensagens onde 1 não tem `data_used` (lista vazia ou ausente). Juiz descarta esse agente:
  - Não entra no peso.
  - `caveats` final contém entrada explícita ("agente X descartado: sem data_used").

**Eixo 4 — Resolução de `conditional`**

- [ ] Teste cobre majority `conditional`:
  - 2 ou 3 agentes em `conditional` → `recommendation = conditional`.
  - `verdict.conditions` é a **união determinística** das conditions dos agentes (sem duplicatas, ordem estável).
- [ ] Teste cobre 1 `conditional` + 2 outros stances (`favorable`/`against`):
  - Recommendation segue regra de pesos; conditional agrega caveat ("um agente foi conditional").

**Eixo 5 — Geração de caveats**

- [ ] Teste cobre cada origem de caveat:
  - `snapshot.data_quality.caveats` populado → veredito contém esses caveats.
  - Agente descartado por timeout → caveat com motivo timeout (entrada padronizada).
  - `need_info` não respondido completamente → caveat menciona missing_info.
  - Múltiplos caveats de origens distintas → todos presentes, sem deduplicação acidental.

**Cobertura de código**

- [ ] `pytest --cov=polaris.debate.domain.services.judge tests/unit/debate/test_deterministic_judge.py --cov-report=term-missing` reporta **100%** das linhas em `judge.py`. Branches não obrigatórios mas desejáveis.

**Convenções**

- [ ] Testes são **unit** (sem DB, sem LLM, sem session).
- [ ] Inputs construídos via factories simples (dataclass) ou helpers em `_factories.py` mas sem usar `integration_db`.
- [ ] `pytest tests/unit/debate -v` passa.
- [ ] `pytest` (suíte completa) passa sem regressão.

---

## Fora do Escopo

- **Property-based testing (`hypothesis`)** com inputs aleatórios — fora; pode ser feature pós-MVP.
- **Cobertura branch 100%** — meta é cobertura de linha; branches ficam best-effort.
- **Refactor do `judge.py`** — fora; testes são adicionados sem mexer na produção. Se cobertura 100% não for atingível porque há branch morto, abrir issue separado.
- **Cobertura unit do `MissingInfoAggregator`** — fora; já tem `tests/unit/debate/test_missing_info_aggregator.py`. Esta feature foca **só** no juiz.
- **Cobertura unit do `StanceChange`** — fora; já tem `test_stance_change.py`.
- **Cobertura integration do juiz** — fora; já coberta em `test_round_*.py` e na feature 72 (matrix).
