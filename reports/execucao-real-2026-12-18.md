# Execução real do orquestrador — 2026-12-18

> Projeto educacional (bootcamp DIO), dados 100% sintéticos. Não é produto oficial do Bradesco.

## Resultado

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

## Opções para uma nova tentativa (cada uma exige autorização explícita)

1. Repetir a mesma configuração em outro horário.
2. Permitir retry com espera para 503/429 dentro do teto de 8 chamadas por execução (o cliente já implementa espera de 5, 15 e 45 s, hoje desligada quando há teto).
3. Usar outro modelo estável da documentação oficial, como `gemini-3.6-flash`.
