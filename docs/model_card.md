# Model card — ranking numérico de prioridade de revisão

> Projeto educacional do bootcamp DIO. Não é produto oficial do Bradesco. Dados 100% sintéticos.

## Resumo

| Item | Valor |
|---|---|
| Tarefa | Ordenar transações por prioridade de **revisão humana** (ranking não supervisionado) |
| Modelo | `IsolationForest(n_estimators=200, contamination="auto")`, semente 42 |
| Entrada | Seis features numéricas point-in-time por cliente (abaixo) |
| Saída | Score relativo de anomalia; **não é probabilidade** e não decide nada sozinho |
| Código | `src/ml/transaction_anomaly.py`, `src/crew/tools.py`; avaliação em `src/ml/evaluate.py` |
| Métricas versionadas | `reports/metrics.json` (gerado por `python -m src.ml.evaluate`) |

## Uso pretendido e fora de escopo

- **Pretendido:** demonstrar um fluxo de triagem em que um analista revisa primeiro os casos mais atípicos, com um relatório narrativo validado por guardrails.
- **Fora de escopo:** aprovar ou bloquear transações, tratar qualquer caso como fraude confirmada, uso com dados reais de clientes, calibração de risco.

## Dados

- Base SQLite gerada por `src/utils/db_gen.py` (semente 42): 500 clientes, 5.000 transações, 100 rótulos positivos (2%) em tabela separada `rotulos_fraude`.
- O modelo lê apenas a tabela `transacoes`. Os rótulos não são feature nem critério de ajuste; entram só na avaliação, depois de calculados os scores do teste.
- O gerador foi ajustado depois de observar resultados preliminares; portanto, a avaliação **não é independente** (ver SPEC.md).

## Features

| Feature | Definição |
|---|---|
| `valor_z_cliente` | z-score do valor frente ao histórico **anterior** do cliente (0 com menos de 2 transações) |
| `cidade_nova_cliente` | cidade ainda não vista para o cliente |
| `hora_fora_padrao_cliente` | hora distante do padrão do cliente (exige 5 transações anteriores) |
| `dispositivo_novo` | indicador do próprio registro |
| `idade_conta_destino_dias` | idade da conta de destino (−1 quando ausente) |
| `qtd_transacoes_ultima_hora` | contagem do próprio registro |

A descrição textual não entra no modelo padrão (`USE_TEXT_FEATURES=false`): ela é derivada dos mesmos sinais, tem ruído deliberado e não trouxe ganho consistente.

## Avaliação

Protocolo: divisão temporal 80/20 por `data_hora` (corte 2023-10-21 17:07:36), treino 4.000 e teste 1.000 linhas, 30 positivos no teste (prevalência 3,0%). Intervalo de confiança por bootstrap percentil (1.000 reamostragens, semente 42).

| Métrica (teste) | Isolation Forest | Regra z-score do valor | Aleatório (esperado) |
|---|---:|---:|---:|
| PR-AUC | **0,775** (IC95 0,621–0,897) | 0,357 | 0,030 |
| Precision@50 | 0,46 | 0,20 | 0,03 |
| Precision@100 | 0,25 | 0,12 | 0,03 |
| Recall@100 | 0,83 | 0,40 | 0,10 |
| Recall@200 | 0,93 | 0,43 | 0,20 |

Variação entre cinco sementes do modelo: PR-AUC 0,775 ± 0,005. Essa variação mede só a aleatoriedade do algoritmo; o intervalo bootstrap, bem mais largo, mostra que com 30 positivos a estimativa é instável.

## Limitações e riscos

- **Dados sintéticos:** as métricas não indicam desempenho em fraude real.
- **Poucos positivos:** 30 casos no teste; diferenças de alguns pontos estão dentro do ruído.
- **Histórico curto:** 47 clientes têm menos de cinco transações no treino; z-scores individuais são instáveis (avaliar shrinkage para estatísticas globais).
- **Ranking de produção ≠ avaliação:** a API ajusta o detector na base inteira para ordenar casos; esse uso não é uma medida de desempenho.
- **Explicações:** os "fatores mais influentes" são sensibilidade local heurística, não atribuição causal.

## Reprodução

```powershell
python -m src.utils.db_gen          # só se data/transacoes.db não existir
python -m src.ml.evaluate           # grava reports/metrics.json
```

A saída é determinística para a mesma base e as mesmas versões de bibliotecas (registradas no próprio JSON).
