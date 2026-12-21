# Roteiro de demonstração (5 minutos)

> Projeto educacional (bootcamp DIO), dados 100% sintéticos. Não é produto oficial do Bradesco.

**Objetivo:** mostrar, em 5 minutos, um problema de negócio, um modelo mensurável e uma camada de IA generativa que não inventa fatos.

## Antes de começar (fora do relógio)

- [ ] Terminal na raiz do projeto, com a `.venv` ativa e `data/transacoes.db` existente.
- [ ] API rodando: `python -m uvicorn src.api.app:app --port 8000`, com `API_ACCESS_KEY` no `.env` e `ALLOW_LLM=false`.
- [ ] Abas abertas: o README no GitHub (seção de arquitetura), `reports/metrics.json`, o Swagger em `http://127.0.0.1:8000/docs` e, se publicada, a UI na Vercel. Se a API estiver no Render, abra-a uns 2 min antes: o plano gratuito leva ~1 min para acordar.
- [ ] Plano B sem rede: `python -m src.crew.main --dry-run` e os testes rodam offline.

## 0:00–0:40 · Problema

> "A equipe de prevenção não consegue revisar todas as transações. A pergunta não é 'isto é fraude?', e sim 'o que o analista olha primeiro?'. E qualquer texto gerado por IA tem de ser 100% fiel aos dados: um valor inventado quebra a confiança."

- Mostre o aviso educacional e explique por que os dados são sintéticos: sigilo e LGPD, reprodutibilidade, padrões controlados.

## 0:40–1:40 · Arquitetura (README, seção 3)

- Percorra o diagrama: UI na Vercel → proxy com a chave → FastAPI no Render → ranking determinístico → guardrails.
- Destaque a seta tracejada: o LLM é **opt-in duplo** (`ALLOW_LLM` no servidor e `use_llm` no pedido) e só escreve a narrativa.
- Frase-chave: *"Os fatos vêm do código; o LLM só escreve a narrativa, e a narrativa também é validada."*

## 1:40–2:40 · Modelo e métricas (`reports/metrics.json`)

- Isolation Forest com seis sinais por cliente calculados só com o histórico **anterior** (sem vazamento).
- Corte temporal 80/20: **PR-AUC 0,775** contra 0,357 da regra z-score e 0,03 do aleatório. **Recall@100 = 0,83**: revisando 10% da fila, encontram-se 83% dos casos rotulados.
- Seja transparente sobre a incerteza: IC95 de 0,62 a 0,90 com 30 positivos, e gerador ajustado depois de resultados preliminares. Isto mostra o método, não desempenho real.

## 2:40–3:40 · Ao vivo: relatório determinístico

No Swagger (`/docs`), ou no terminal:

```powershell
$h = @{ 'X-API-Key' = $env:API_ACCESS_KEY }
Invoke-RestMethod -Method Post http://127.0.0.1:8000/analisar -Headers $h `
  -ContentType 'application/json' -Body '{"top_n": 3}' | ConvertTo-Json -Depth 6
```

- Aponte um caso: posição, resumo e os **três fatores** (por exemplo, valor várias vezes a mediana do cliente, cidade nova, conta de destino recente).
- Mostre `degradado: false` e o cabeçalho `X-Request-ID`.
- Mostre os erros: sem chave dá **401**; `{"top_n": 0}` dá **422** com mensagem genérica, sem ecoar a entrada; `{"use_llm": true}` dá **403**, porque o LLM está desligado no servidor.

## 3:40–4:30 · Guardrails e a IA generativa

- Abra `tests/eval/test_factual_fidelity.py`: **10 tipos de alucinação** (número sem fonte, "probabilidade", "fraude confirmada", percentual de fraude, reescrita de casos...), todos rejeitados.
- Rode ao vivo (~10 s):

  ```powershell
  python -m pytest tests/eval -q
  ```

- Conte a história real: a 1ª execução com Gemini deu **504**. O diagnóstico mostrou thinking em `medium`, prazo de 60 s enviado ao servidor e o Redator recopiando ~2 mil tokens. A correção foi montar os casos no código, deixar só a narrativa para o LLM, usar thinking `low` e um teto de 8 chamadas. As execuções seguintes pararam em **503** de demanda do provedor, e o sistema parou dentro do teto, registrando tokens e custo (US$ 0,003).

## 4:30–5:00 · Engenharia e fechamento

- Badges: CI (ruff, mypy, 175 testes, cobertura de 91%), build Docker não-root e smoke test. O deploy no Render só acontece depois do CI verde, com o commit exato testado.
- Fechamento: *"O sistema é útil sem LLM, mensurável contra baselines e, quando usa IA generativa, é seguro por construção. Os próximos passos são avaliar com dados independentes e incorporar o feedback do analista."*

## Se perguntarem durante a demo

| Pergunta rápida | Onde mostrar |
|---|---|
| "Como você sabe que não vaza o futuro?" | `docs/model_card.md`, seção Features (histórico anterior) |
| "E se o LLM cair?" | `reports/execucao-real-2026-12-18.md` e o fallback `degradado` |
| "Onde fica a chave?" | `docs/lovable-prompt.md`, seção do proxy |
| "Quanto custa?" | Log JSON da execução: tokens, chamadas e `custo_estimado_usd` |
