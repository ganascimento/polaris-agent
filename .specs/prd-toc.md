# PRD — Índice por seção (machine-readable)

> Mapa `seção → linhas` em `.specs/prd.md`. Use com `Read offset=START limit=DELTA` em vez de ler o PRD inteiro (1551 linhas).
>
> **Como usar:** identifique a(s) seção(ões) que a feature referencia (no `spec.md`, em "Referência nos Specs"), pegue o range, e leia só esse trecho. Se precisar de duas seções não-contíguas, faça duas leituras.

| Seção                    | Título                                              | Linhas      | Delta |
| ------------------------ | --------------------------------------------------- | ----------- | ----- |
| §1                       | Visão geral                                         | 7–34        | 28    |
| §1.1                     | Resumo executivo                                    | 12–17       | 6     |
| §1.2                     | Motivação                                           | 18–26       | 9     |
| §1.3                     | Diferencial                                         | 27–34       | 8     |
| §2                       | Problema                                            | 35–61       | 27    |
| §2.1                     | Problema do conceito ingênuo                        | 37–40       | 4     |
| §2.2                     | Problema que queremos resolver                      | 41–61       | 21    |
| §3                       | Objetivos                                           | 62–71       | 10    |
| §4                       | Usuários e personas                                 | 72–90       | 19    |
| §5                       | Requisitos funcionais (header)                      | 91–92       | 2     |
| §5.1                     | Ingestão de dados (header)                          | 93–100      | 8     |
| §5.1.1                   | Entrada de gastos fixos — lista mestra              | 101–143     | 43    |
| §5.1.2                   | Ciclo mensal — materialização automática            | 144–160     | 17    |
| §5.1.3                   | Tipos de gasto fixo                                 | 161–169     | 9     |
| §5.1.4                   | Extrato bancário                                    | 170–194     | 25    |
| §5.1.5                   | Fatura do cartão de crédito                         | 195–250     | 56    |
| §5.1.6                   | Classificação e roteamento do arquivo recebido     | 251–282     | 32    |
| §5.2                     | Classificação automática (header)                   | 283–286     | 4     |
| §5.2.1                   | Taxonomia                                           | 287–302     | 16    |
| §5.2.2                   | Notas de design                                     | 303–311     | 9     |
| §5.3                     | Detecção de padrões                                 | 312–331     | 20    |
| §5.4                     | Alertas (header)                                    | 332–335     | 4     |
| §5.4.1                   | Arquitetura baseada em jobs agendados              | 336–351     | 16    |
| §5.4.2                   | Catálogo de alertas                                 | 352–382     | 31    |
| §5.4.3                   | Configuração pelo usuário                           | 383–408     | 26    |
| §5.5                     | Crítica de decisões financeiras                     | 409–422     | 14    |
| §5.6                     | Interface conversacional (header)                   | 423–426     | 4     |
| §5.6.1                   | Linguagem natural + function calling                | 427–448     | 22    |
| §5.6.2                   | Entrada por áudio                                   | 449–460     | 12    |
| §5.6.3                   | Upload de arquivos via chat                         | 461–471     | 11    |
| §5.6.4                   | Localização (i18n)                                  | 472–513     | 42    |
| §5.6.5                   | Estado da conversa e continuidade                   | 514–578     | 65    |
| §6                       | Arquitetura dos agentes (header)                    | 579–580     | 2     |
| §6.1                     | Princípios de design                                | 581–588     | 8     |
| §6.2                     | Agentes (header)                                    | 589–590     | 2     |
| §6.2.1                   | Conservador                                         | 591–603     | 13    |
| §6.2.2                   | Qualidade de vida                                   | 604–616     | 13    |
| §6.2.3                   | Investimentos / Mercado                             | 617–631     | 15    |
| §6.3                     | Juiz determinístico, síntese e ponderação          | 632–674     | 43    |
| §6.4                     | Protocolo de debate (header)                        | 675–685     | 11    |
| §6.4.contrato            | Contrato do snapshot de debate                      | 686–704     | 19    |
| §6.4.1                   | Mensagem estruturada (JSON com schema)             | 705–745     | 41    |
| §6.4.2                   | Ordem das rodadas                                   | 746–766     | 21    |
| §6.4.3                   | Visibilidade progressiva                            | 767–776     | 10    |
| §6.4.4                   | Critério de parada                                  | 777–784     | 8     |
| §6.4.5                   | Pergunta ao usuário entre rodadas                   | 785–798     | 14    |
| §6.4.6                   | Casos degenerados                                   | 799–809     | 11    |
| §6.4.7                   | Encerramento e entrega ao juiz determinístico      | 810–851     | 42    |
| §7                       | Arquitetura técnica (header)                        | 852–853     | 2     |
| §7.1                     | Componentes                                         | 854–914     | 61    |
| §7.2                     | Stack técnica                                       | 915–939     | 25    |
| §7.3                     | Modelo de dados                                     | 940–967     | 28    |
| §7.4                     | Integrações externas                                | 968–988     | 21    |
| §7.5                     | Implantação e controle de acesso (header)          | 989–998     | 10    |
| §7.5.1                   | Distribuição via imagem Docker                     | 999–1024    | 26    |
| §7.5.2                   | Configuração (env vars)                             | 1025–1040   | 16    |
| §7.5.3                   | Controle de acesso em runtime                       | 1041–1059   | 19    |
| §7.5.4                   | Persistência e migrations                           | 1060–1099   | 40    |
| §7.5.5                   | Telegram via long-polling                           | 1100–1108   | 9     |
| §7.5.6                   | CLI de administração (header)                       | 1109–1118   | 10    |
| §7.5.6.1                 | Gestão de usuários autorizados                     | 1119–1126   | 8     |
| §7.5.6.2                 | Configuração do LLM                                 | 1127–1136   | 10    |
| §7.5.6.3                 | Localização                                         | 1137–1143   | 7     |
| §7.5.6.4                 | Logs                                                | 1144–1161   | 18    |
| §7.5.6.5                 | Stats / observabilidade                             | 1162–1174   | 13    |
| §7.5.6.6                 | Manutenção                                          | 1175–1186   | 12    |
| §7.5.6.7                 | Persistência e precedência de configuração         | 1187–1204   | 18    |
| §7.5.7                   | Por que single-user e não multi-tenant             | 1205–1210   | 6     |
| §7.5.8                   | Modelo de segurança                                 | 1211–1229   | 19    |
| §7.5.9                   | Controle de orçamento de LLM                        | 1230–1263   | 34    |
| §7.6                     | Estratégia de testes (header)                       | 1264–1267   | 4     |
| §7.6.1                   | Tipos de teste                                      | 1268–1274   | 7     |
| §7.6.2                   | Regra do fluxo fechado                              | 1275–1287   | 13    |
| §7.6.3                   | Setup de integration test — SQLite efêmero        | 1288–1321   | 34    |
| §7.6.4                   | LLM e Telegram em testes                            | 1322–1343   | 22    |
| §7.6.5                   | Posicionamento no fluxo de desenvolvimento         | 1344–1356   | 13    |
| §8                       | Requisitos não-funcionais                           | 1357–1372   | 16    |
| §9                       | Fluxos / Casos de uso (header)                      | 1373–1376   | 4     |
| §9.1                     | Onboarding inicial — primeiro upload da planilha   | 1377–1396   | 20    |
| §9.2                     | Ingestão recorrente                                 | 1397–1419   | 23    |
| §9.3                     | Pergunta cotidiana                                  | 1420–1438   | 19    |
| §9.4                     | Avaliação de compra — debate multi-agente         | 1439–1459   | 21    |
| §9.5                     | Job proativo das 08h                                | 1460–1478   | 19    |
| §9.6                     | Marcar pagamento via chat                           | 1479–1496   | 18    |
| §9.7                     | Correção de classificação                           | 1497–1514   | 18    |
| §9.8                     | Entrada por áudio                                   | 1515–1532   | 18    |
| §10                      | Roadmap / Fases                                     | 1533–1540   | 8     |
| §11                      | Riscos e mitigações                                 | 1541–1551   | 11    |

---

## Quando refazer este TOC

Sempre que `prd.md` ganhar/perder seções (ou quando linhas reordenarem). Comando para regenerar (rough):

```bash
grep -n "^## \|^### \|^#### \|^##### " .specs/prd.md
```

Linhas de cada seção: `start = N`, `end = (linha do próximo header) - 1`, `delta = end - start + 1`. Mantenha esta tabela em sincronia ou as leituras com `offset/limit` vão pegar trechos errados.
