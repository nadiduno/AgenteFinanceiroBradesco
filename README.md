# Agente Financeiro: priorização de anomalias para revisão humana

[![CI](https://github.com/nadiduno/AgenteFinanceiroBradesco/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/nadiduno/AgenteFinanceiroBradesco/actions/workflows/ci.yml)
[![Deploy](https://github.com/nadiduno/AgenteFinanceiroBradesco/actions/workflows/deploy.yml/badge.svg?branch=main)](https://github.com/nadiduno/AgenteFinanceiroBradesco/actions/workflows/deploy.yml)
![Cobertura](https://img.shields.io/badge/cobertura-91%25%20%28m%C3%ADn.%2087%25%20no%20CI%29-brightgreen)
![Python](https://img.shields.io/badge/python-3.11-blue)

> **Projeto educacional desenvolvido no bootcamp da DIO. Não é um produto oficial do Bradesco e usa apenas dados 100% sintéticos. Nunca use dados reais de clientes.**

Estudo de caso de ciência de dados com uma camada de IA generativa. Um modelo não supervisionado ordena transações para **revisão humana**. Um fluxo de agentes (CrewAI + MCP + Gemini) pode redigir a narrativa do relatório, mas **todo fato do relatório vem do código e passa por guardrails**. O modo padrão é determinístico e não chama nenhum LLM.

**Em 30 segundos**

- **Problema:** a equipe de revisão não consegue olhar todas as transações. O que olhar primeiro?
- **Solução:** Isolation Forest com seis sinais por cliente calculados só com o histórico anterior (sem vazamento), mais um relatório executivo em JSON validado.
- **Resultado (dados sintéticos):** PR-AUC **0,775** (IC95 0,62–0,90), contra 0,357 da regra z-score e 0,03 do aleatório. Revisando 100 de 1.000 transações do período de teste, encontram-se **83%** dos casos rotulados.
- **IA generativa com controle:** o LLM escreve só recomendações e limitações. IDs, valores, datas, cidades e fatores são montados pelo código; uma saída reprovada ganha uma correção e, se falhar de novo, o relatório determinístico volta com `degradado=true`.
- **Engenharia:** 175 testes (unitários, contrato, avaliação de alucinação e ponta a ponta com Uvicorn, CrewAI e MCP reais), cobertura de 91%, ruff e mypy no CI, imagem Docker não-root e deploy no Render só depois do CI verde.

## 1. Problema de negócio

Áreas de prevenção a fraude recebem muito mais transações do que conseguem revisar. Um score que ordene a fila deixa o analista começar pelos casos mais atípicos. Mas o score **não pode decidir sozinho**:

- falso positivo bloqueia cliente legítimo;
- falso negativo deixa passar perda;
- e um texto gerado por IA que "invente" um valor ou uma cidade destrói a confiança no processo.

O objetivo, portanto, não é "detectar fraude". É **priorizar a revisão** com:

1. um ranking mensurável contra baselines simples;
2. uma explicação curta por caso (os três fatores mais influentes);
3. um relatório executivo legível, em que **nenhum número seja inventado**.

## 2. Dados sintéticos, e por quê

- **Base:** SQLite gerada por `src/utils/db_gen.py` (semente 42): 500 clientes, 5.000 transações (PIX, TED, DOC, boleto, cartão e saque, nos canais app, web, POS e ATM) e 100 casos rotulados (2%).
- **Por que sintéticos:** dados reais de transações são sigilosos (LGPD e sigilo bancário) e não poderiam estar num repositório público. A base sintética permite reproduzir tudo com um comando e controlar os padrões injetados: valor atípico para o cliente, cidade nova, horário fora do padrão, dispositivo novo, conta de destino recente e rajada de transações.
- **Isolamento dos rótulos:** os rótulos ficam numa tabela separada (`rotulos_fraude`). O modelo e os agentes leem só `transacoes`, e os guardrails proíbem citar a tabela de rótulos.
- **Limite honesto:** o gerador foi ajustado depois de resultados preliminares. Por isso a avaliação **não é independente**: as métricas mostram que o pipeline funciona, não desempenho em fraude real.

## 3. Arquitetura

```mermaid
flowchart LR
    subgraph Vercel["Vercel (UI)"]
        UI["UI React + TS<br/>gerada no Lovable"] --> PX["Function proxy<br/>guarda API_ACCESS_KEY"]
    end
    subgraph Render["Render (Docker, plano gratuito)"]
        API["FastAPI<br/>POST /analisar"] --> RANK["Ranking determinístico<br/>Isolation Forest + fatores"]
        RANK --> DB[("SQLite<br/>dados sintéticos")]
        API -.->|"use_llm=true e ALLOW_LLM=true"| CREW["CrewAI: Analista (MCP SQL<br/>somente leitura), Cientista e Redator"]
        CREW --> LLM["Gemini<br/>só a narrativa"]
        RANK --> GR["Guardrails<br/>schema + checagem factual"]
        CREW --> GR
        GR --> API
    end
    PX -->|"X-API-Key"| API
    GH["GitHub Actions<br/>CI verde na main"] -->|"deploy hook ref=commit"| Render
```

**Caminho padrão (determinístico):**

1. A API calcula o top-N com o Isolation Forest.
2. Para cada caso, os três fatores mais influentes saem de uma sensibilidade local: troca-se cada feature por um valor de referência e mede-se quanto o score cai.
3. O relatório é montado e validado sem custo: ~2,5 s na primeira chamada (ajuste do modelo) e ~10 ms nas seguintes, com o ranking em cache.

**Caminho com LLM (opt-in duplo: `ALLOW_LLM=true` no servidor e `use_llm=true` no pedido):**

1. O **Analista** consulta o banco por um servidor MCP somente leitura (`mode=ro`, `query_only` e um autorizador do SQLite que só permite SELECT).
2. O **Cientista** chama a ferramenta de ranking e devolve só os IDs.
3. O **Redator** recebe ~4 mil caracteres de contexto compacto e devolve só recomendações e limitações.
4. O código junta essa narrativa aos casos determinísticos, e o resultado passa pelos guardrails.

## 4. Decisões e trade-offs

| Decisão | Alternativa descartada | Por quê |
|---|---|---|
| **Determinístico por padrão** | LLM sempre ligado | Custo zero, latência baixa e resultado reproduzível. O LLM é opcional e nunca é necessário para a resposta. |
| **LLM só para a narrativa** | LLM escrevendo o relatório inteiro | Na execução real, o Redator recopiava ~2,1 mil tokens de dados e estourava prazo e limite de saída (HTTP 504). Montar os casos no código elimina a principal fonte de alucinação e reduziu o contexto de 17,8 mil para ~4 mil caracteres. |
| **Guardrails com fallback degradado** | Confiar na saída ou devolver erro | Schema Pydantic estrito e checagem factual contra o banco. Vocabulário proibido: "probabilidade", "fraude confirmada", percentuais de fraude. Todo número do texto precisa existir nos dados da ferramenta. Uma correção; depois, relatório determinístico com `degradado=true`. O usuário sempre recebe algo correto. |
| **Isolation Forest não supervisionado** | Classificador supervisionado | Rótulos de fraude são raros, atrasados e enviesados. O ranking não depende deles; os rótulos entram só na avaliação. |
| **Features point-in-time** | Estatísticas sobre a base inteira | O z-score do valor e a cidade nova usam só o histórico **anterior** do cliente, para não vazar informação do futuro. |
| **Texto fora do modelo** | TF-IDF ou embeddings da descrição | TF-IDF piorou (PR-AUC 0,557) e embeddings HF não trouxeram ganho consistente (0,733). Ver [resultados exploratórios](#resultados-exploratórios-com-texto). |
| **Tetos de custo do LLM** | Confiar no provedor | Até 8 chamadas por execução, 10 por minuto, thinking `low`, prazo por chamada. Retry de 429/503 só no CLI e dentro do teto; a API não faz retry. |
| **Proxy na Vercel** | Chave no front-end | Variáveis `VITE_*` vão para o bundle do navegador. A chave fica numa Function, que também força `use_llm=false` por padrão. |
| **Deploy por hook depois do CI** | Auto-deploy do Render | Publica exatamente o commit testado, e o smoke test confere essa versão na URL pública. |

## 5. Métricas

### Modelo (corte temporal 80/20, 1.000 transações de teste, 30 positivos)

| Métrica | Isolation Forest | Regra z-score do valor | Aleatório |
|---|---:|---:|---:|
| PR-AUC | **0,775** (IC95 0,621–0,897) | 0,357 | 0,030 |
| Precision@50 | 0,46 | 0,20 | 0,03 |
| Precision@100 | 0,25 | 0,12 | 0,03 |
| Recall@100 | 0,83 | 0,40 | 0,10 |

O desvio da PR-AUC entre cinco sementes é de ±0,005. O intervalo bootstrap, bem mais largo, mostra que 30 positivos tornam a estimativa instável. Reprodução: `python -m src.ml.evaluate`, que grava [`reports/metrics.json`](reports/metrics.json). Os detalhes estão no [model card](docs/model_card.md).

### Qualidade e confiabilidade

| Item | Resultado |
|---|---|
| Testes | 175 aprovados: unitários, contrato OpenAPI, smoke de deploy, avaliação e ponta a ponta |
| Cobertura | 91% (o CI falha abaixo de 87%) |
| Avaliação de alucinação (`tests/eval/`) | 10 tipos de narrativa inválida, todos rejeitados: número sem fonte, probabilidade, percentual de fraude, "fraude confirmada", citação factual, tabela de rótulos, campo extra, reescrita de casos, lista vazia, texto não-JSON. O relatório final ficou 100% fiel aos dados |
| Ensaio offline do fluxo de agentes | CrewAI e servidor MCP reais com LLM fake: relatório fiel em 3 chamadas |
| Execuções reais com Gemini (18/12/2026) | 2 tentativas autorizadas, ambas interrompidas por **HTTP 503 de alta demanda** do provedor. O 504 original não se repetiu nas 3 chamadas concluídas. Custo total ≈ US$ 0,004. Registro em [`reports/`](reports/execucao-real-2026-12-18.md) |

### Resultados exploratórios com texto

| Configuração | PR-AUC | Precisão@100 |
|---|---:|---:|
| Apenas variáveis numéricas | 0,775 | 25,0% ± 0,00 p.p. |
| Numéricas + texto com Hugging Face | 0,733 | 25,2% ± 0,84 p.p. |
| Numéricas + TF-IDF | 0,557 | 20,6% ± 0,55 p.p. |

São exploratórios: a diferença entre numéricas e Hugging Face está dentro do ruído.

## 6. Limitações

- **Dados sintéticos e avaliação não independente:** as métricas não se transferem para fraude real.
- **Poucos positivos** (30 no teste): diferenças de poucos pontos estão dentro do ruído.
- **O score não é probabilidade**, e os fatores são sensibilidade local heurística, não causalidade.
- **O ranking da API** ajusta o detector na base inteira para ordenar casos; esse uso não mede desempenho.
- **O fluxo completo com o LLM real ainda não foi concluído**, por indisponibilidade do provedor (503). A integração está coberta pelo ensaio offline com CrewAI e MCP reais.
- **Limites operacionais:** o limite de chamadas é por processo, não global entre réplicas. CORS não substitui autenticação. O plano gratuito do Render dorme após 15 min, e o primeiro acesso leva ~1 min.

Não use este projeto para decisões financeiras reais nem para tratar qualquer transação como fraude confirmada.

## 7. Próximos passos

1. Repetir a execução real fora de pico, com autorização, e avaliar o relatório completo: fidelidade, latência e custo por execução.
2. Avaliação com protocolo congelado, num gerador independente ou numa base pública anonimizada.
3. Shrinkage do histórico de clientes com poucas transações (47 clientes têm menos de 5 no treino).
4. Monitoramento: drift das features e taxa de `degradado`, além de limite de taxa global (Redis) para múltiplas réplicas.
5. Feedback do analista (caso confirmado ou descartado) como rótulo para calibrar o ranking.

## 8. Deploy e links

| Recurso | Link |
|---|---|
| API (Render) | ainda não publicada; siga o [checklist do painel](docs/deploy.md) |
| UI (Vercel) | ainda não publicada; prompt e proxy em [`docs/lovable-prompt.md`](docs/lovable-prompt.md) |
| Contrato OpenAPI | [`docs/openapi.json`](docs/openapi.json) |
| Roteiro de demonstração (5 min) | [`docs/roteiro-demo.md`](docs/roteiro-demo.md) |
| Perguntas de entrevista | [`docs/perguntas-entrevista.md`](docs/perguntas-entrevista.md) |

**Fluxo de publicação:**

1. Um merge na `main` dispara o CI: ruff, mypy, pytest, build Docker e smoke test.
2. Com o CI verde, o workflow **Deploy** chama o deploy hook do Render com o commit testado.
3. O smoke test espera o `/health` responder com esse commit no cabeçalho `X-App-Version` e confere que `/analisar` sem chave responde 401.

## 9. Como rodar

Requisitos: Python 3.11. Os exemplos usam PowerShell.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements-dev.txt   # núcleo + LLM + ferramentas de desenvolvimento

if (-not (Test-Path .\data\transacoes.db)) { python -m src.utils.db_gen }   # nunca sobrescreve a base
python -m src.crew.main --dry-run                                           # relatório determinístico
```

> **Atenção:** `python -m src.utils.db_gen` recria as tabelas da base indicada. Os arquivos `data/*.db` são ignorados pelo Git.

Trecho de saída do `--dry-run` (resumos encurtados):

```json
{
  "casos": [
    {"id_transacao": 3540, "posicao": 1, "resumo": "Prioridade de revisão; PIX web no Rio de Janeiro; R$ 5.616,46 ..."},
    {"id_transacao": 988, "posicao": 2, "resumo": "Prioridade de revisão; PIX app no Rio de Janeiro; R$ 15.172,14 ..."},
    {"id_transacao": 4682, "posicao": 3, "resumo": "Prioridade de revisão; PIX app em São Paulo; R$ 1.586,02 ..."}
  ],
  "degradado": false
}
```

API local: crie o `.env` a partir de [.env.example](./.env.example). Nunca versione o `.env`.

```powershell
python -m uvicorn src.api.app:app --host 127.0.0.1 --port 8000
```

- `GET /health` é público.
- `POST /analisar` exige o cabeçalho `X-API-Key` e aceita `{"top_n": 10, "use_llm": false}`.

Qualidade, contrato e métricas:

```powershell
ruff check .
mypy
python -m pytest --cov                        # falha abaixo de 87% de cobertura
python -m src.api.openapi_export --check      # contrato em dia com a API
python -m src.ml.evaluate                     # grava reports/metrics.json
```

Os testes usam uma base sintética temporária e nunca chamam um provedor de LLM. `python -m unittest discover -s tests` também funciona.

Container (gera a base no build e roda como não-root):

```powershell
docker build -t agente-financeiro .
docker run -p 8000:8000 -e API_ACCESS_KEY=<chave-forte> agente-financeiro
```

Comparação experimental com Hugging Face (dependências opcionais): `python -m pip install -r requirements-hf.txt`.

As dependências são declaradas em `pyproject.toml` e travadas em `requirements.txt` e `requirements-dev.txt` com `uv pip compile pyproject.toml --universal --python-version 3.11 --extra llm [--extra dev]`.

## 10. Configuração

| Variável | Finalidade | Padrão / observação |
|---|---|---|
| `DATABASE_URL` | Banco SQLite | Base sintética local; bancos existentes são preservados. |
| `API_ACCESS_KEY` | Autenticação de `POST /analisar` | Sem ela, a análise responde 503. Mantenha fora do código e do navegador. |
| `CORS_ORIGINS` | Origens de navegador permitidas | Lista JSON de origens exatas; vazio equivale a nenhuma. Sem wildcard. |
| `ALLOW_LLM` | Libera o opt-in de LLM pela API | `false`; exige `true` ou `false` explícito. Também é preciso `use_llm=true` no pedido. |
| `GEMINI_API_KEY` | Credencial do Gemini | Só com LLM; diferente de `API_ACCESS_KEY`. |
| `LLM_MODEL` | Modelo do provedor | Só com LLM, por exemplo `gemini/gemini-3.8-flash`. |
| `LLM_MAX_CALLS_PER_MINUTE` | Chamadas ao LLM por minuto, por processo | `10`; comporta uma execução completa. |
| `LLM_MAX_CALLS_PER_RUN` | Teto de chamadas por execução, retries incluídos | `8`; atingido o teto, a execução para. |
| `LLM_THINKING_LEVEL` | Raciocínio do Gemini (`minimal`, `low`, `medium`, `high`) | `low`; tokens de thinking contam na saída. |
| `LLM_MAX_OUTPUT_TOKENS` | Tokens de saída por chamada | `4096`. |
| `LLM_TIMEOUT_SECONDS` | Prazo por chamada | `60` (máximo `300`). Vai ao servidor via `X-Server-Timeout`; passou disso, HTTP 504. |
| `LLM_PRICE_INPUT_PER_MTOK` / `LLM_PRICE_OUTPUT_PER_MTOK` | Preço por milhão de tokens, para o custo no log | Opcionais; sem eles, o custo fica nulo. |

**Retries:** no CLI, HTTP 429/503 são repetidos após 5, 15 e 45 s, e cada tentativa conta no teto por execução. A API não faz retry.

A configuração é lida por `src/config.py` (`pydantic-settings`); variáveis de ambiente têm precedência sobre o `.env`. Cada execução do relatório emite uma linha JSON (logger `src.observability`) com modo, modelo, latência, tokens, chamadas, custo estimado, resultado dos guardrails e `degradado`, sem chaves nem conteúdo do relatório.

## 11. Estrutura do repositório

```text
config/         agentes e tarefas do CrewAI (YAML)
docs/           model card, contrato OpenAPI, deploy, prompt do Lovable, roteiro e perguntas
mcp_servers/    servidor MCP SQLite somente leitura
src/
  api/          FastAPI e exportador do contrato OpenAPI
  crew/         agentes, provedores de LLM, relatório e guardrails
  ml/           ranking de anomalias e avaliação
  utils/        gerador da base sintética
  deploy_smoke.py  smoke test usado no CI e no deploy
tests/          unitários, contrato, eval/ (alucinação) e e2e/ (Uvicorn, CrewAI e MCP reais)
reports/        métricas e registros das execuções reais
Dockerfile      imagem multi-stage, não-root
render.yaml     Blueprint do Render
.github/        CI e deploy
```
