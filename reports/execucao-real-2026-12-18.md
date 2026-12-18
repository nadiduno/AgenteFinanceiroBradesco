# Execuções reais do orquestrador — 2026-12-18

> Projeto educacional (bootcamp DIO), dados 100% sintéticos. Não é produto oficial do Bradesco.

## Tentativa 1 (sem retry)

**Falhou no provedor: HTTP 503 `UNAVAILABLE`** ("This model is currently experiencing high demand"). Nenhum relatório foi gerado, então não há saída de guardrails para auditar. Conforme a política combinada, não houve retry automático nem nova tentativa manual.

| Item | Valor |
|---|---|
| Início (UTC) | 2026-12-18T17:11:36Z |
| Modelo | `gemini-3.8-flash` (estável na documentação oficial na data) |
| Configuração | `LLM_THINKING_LEVEL=low`, `LLM_TIMEOUT_SECONDS=120`, `LLM_MAX_CALLS_PER_RUN=8`, `LLM_MAX_OUTPUT_TOKENS=4096` |
| Chamadas ao provedor | 2 de no máximo 8 (a 1ª concluída; a 2ª recebeu 503) |
| Etapa da falha | `crew.kickoff()`, ainda na fase dos agentes (antes do Redator) |
| Latência total | 103,8 s (inclui ~31 s de importação e inicialização do servidor MCP) |
| Tokens registrados | 306 de entrada, 178 de saída (somente a chamada concluída) |
| Custo estimado | US$ 0,0009 (preços de US$ 0,75 / US$ 3,75 por milhão de tokens) |
| Guardrails | não executados |

Registro estruturado: [`execucao-real-2026-12-18.json`](execucao-real-2026-12-18.json), copiado da linha de log `src.observability`, acrescido do status HTTP e da mensagem pública do provedor. Nenhuma chave aparece no log (verificado por busca de padrões de chave).

## Leitura

- O **504 `DEADLINE_EXCEEDED`** da execução anterior não se repetiu: a primeira chamada foi concluída dentro do prazo com thinking em `low`. Como a execução parou na segunda chamada, a correção do 504 **não está comprovada** para o fluxo completo.
- O **503** é falta de capacidade do provedor naquele momento, não erro de configuração, de chave ou de contexto. O mesmo tipo de erro já tinha ocorrido numa execução da Fase 4 do bootcamp.
- O teto de chamadas e o log por execução funcionaram como planejado: a falha foi registrada com tipo de erro, número de chamadas, tokens e custo.

## Tentativa 2 (com retry de 429/503 dentro do teto)

Autorizada após ativar, no CLI, a repetição de 429/503 com espera de 5, 15 e 45 s, cada tentativa contando no teto de 8 chamadas.

**Falhou de novo com HTTP 503 `UNAVAILABLE`.** Nenhum relatório.

| Item | Valor |
|---|---|
| Início (UTC) | 2026-12-18T17:24:47Z |
| Configuração | a mesma da tentativa 1, com retry de 429/503 |
| Chamadas ao provedor | 7 de no máximo 8: 2 concluídas e 5 respostas 503 |
| Retries | uma chamada se recuperou após 5 s; a última recebeu 503 em todas as esperas (5, 15 e 45 s) e o cliente desistiu |
| Etapa da falha | `crew.kickoff`, resposta final forçada do agente ao atingir `max_iter` |
| Latência total | 340,1 s |
| Tokens / custo | 1.231 de entrada, 522 de saída / US$ 0,0029 |
| Guardrails | não executados |

Registro estruturado: [`execucao-real-2026-12-18-tentativa-2.json`](execucao-real-2026-12-18-tentativa-2.json). Nenhuma chave no log (busca por padrões de chave).

## Leitura das duas tentativas

- As duas falhas são de capacidade do provedor (503 de alta demanda) ao longo de cerca de 20 minutos, não de configuração, chave, contexto ou prazo. O 504 não se repetiu em nenhuma das três chamadas concluídas (uma na tentativa 1, duas na tentativa 2).
- O retry funcionou como projetado: recuperou uma chamada, respeitou as esperas e o teto e desistiu sem ultrapassar 8 chamadas.
- O fluxo completo (crew + Redator + guardrails) ainda não foi exercitado com o provedor real; o ensaio offline com CrewAI e MCP reais cobre a integração.

## Opções para uma nova tentativa (cada uma exige autorização explícita)

1. Repetir a mesma configuração em outro horário, fora de pico.
2. Usar outro modelo estável da documentação oficial, como `gemini-3.6-flash`.
