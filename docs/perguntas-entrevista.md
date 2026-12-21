# Perguntas de entrevista (com respostas)

> Projeto educacional (bootcamp DIO), dados 100% sintéticos. Não é produto oficial do Bradesco.

As respostas descrevem o que o projeto **realmente faz**, com o arquivo onde conferir. Números de `reports/metrics.json` e dos registros de execução em `reports/`.

## Modelagem e avaliação

### 1. Por que um modelo não supervisionado (Isolation Forest) e não um classificador?
Na prática, rótulos de fraude são raros, chegam atrasados e são enviesados: só vira rótulo o que alguém investigou. O objetivo aqui também não é classificar, e sim **ordenar uma fila de revisão**. O Isolation Forest (`n_estimators=200`, semente 42) produz um score relativo de anomalia sem usar rótulos. Os rótulos (tabela `rotulos_fraude`) entram **só na avaliação**, e só depois de calculados os scores do teste. Código em `src/ml/transaction_anomaly.py` e `src/ml/evaluate.py`.

### 2. Como você evitou vazamento de informação?
De três formas:
1. As features são **point-in-time**: o z-score do valor, a cidade nova e o horário fora do padrão usam só o histórico **anterior** de cada cliente.
2. A avaliação usa **corte temporal 80/20** por `data_hora`, e não divisão aleatória.
3. Os rótulos ficam em outra tabela, que o modelo e os agentes nunca leem; os guardrails proíbem citá-la.

Também auditei a descrição textual: ela é derivada dos mesmos sinais e por isso ficou fora do modelo padrão (`USE_TEXT_FEATURES=false`).

### 3. Por que PR-AUC e precision/recall@k, e não acurácia ou ROC-AUC?
Com prevalência de 3% no teste, um modelo que diz "nada é anômalo" tem 97% de acurácia. A ROC-AUC também fica otimista com classes muito desbalanceadas. A PR-AUC tem como baseline a própria prevalência (0,03), e **precision/recall@k** traduz o uso real: "se a equipe revisa k casos, quantos acerta e quanto cobre". Resultado: PR-AUC 0,775 contra 0,357 da regra z-score e 0,03 do aleatório; **recall@100 = 0,83**.

### 4. Quão confiável é o 0,775?
Pouco preciso, e o projeto diz isso. São só **30 positivos** no teste. O IC95 por bootstrap (1.000 reamostragens) vai de **0,62 a 0,90**. A variação entre cinco sementes do modelo é pequena (±0,005), mas ela mede só a aleatoriedade do algoritmo, não a incerteza da amostra. Além disso, o gerador sintético foi ajustado depois de resultados preliminares, então a avaliação **não é independente**. A conclusão é que o pipeline supera os baselines com folga nesse cenário, não que funcione em fraude real.

### 5. Por que dados sintéticos? Isso não invalida o projeto?
Transações reais são protegidas por LGPD e sigilo bancário e não podem estar num repositório público. Os dados sintéticos dão reprodutibilidade (semente 42, um comando) e permitem injetar padrões conhecidos. O custo é a validade externa: as métricas mostram **o método**, não desempenho real. O próximo passo seria um protocolo congelado num gerador independente ou numa base pública anonimizada (README, seção 7).

### 6. Como os "fatores mais influentes" são calculados? São causais?
Não são causais. É uma **sensibilidade local**: para cada caso, troca-se uma feature por vez por um valor de referência e mede-se quanto o score de anomalia cai; os três maiores impactos viram os fatores (`_local_feature_sensitivities`). É barato e fácil de explicar ao analista, mas ignora interações entre features. Para o relatório, o z-score do valor é convertido em "razão do valor pela mediana histórica do cliente", que é mais legível.

### 7. Por que o texto da transação não entrou no modelo?
Foi testado. TF-IDF **piorou** a PR-AUC (0,557) e embeddings do Hugging Face deram 0,733, contra 0,775 só com as variáveis numéricas. A diferença de precision@100 ficou dentro do ruído. Como a descrição é derivada dos mesmos sinais e tem ruído deliberado, ela acrescentava custo e risco de vazamento sem ganho. Ficou como experimento opcional (`requirements-hf.txt`).

## IA generativa e agentes

### 8. Como você garante que o LLM não inventa fatos?
Por construção, e não por prompt:
1. O LLM gera **só** recomendações e limitações (schema `WriterNarrative`). Os casos (IDs, posições, valores, datas, cidades e fatores) são montados pelo código a partir do ranking.
2. O relatório inteiro passa por `validate_report` (`src/crew/guardrails.py`), que faz quatro conferências:
   - **schema Pydantic estrito**, sem campos extras;
   - **IDs e ordem** iguais aos da ferramenta, e existentes no banco;
   - **valores, datas e cidades** iguais aos do banco;
   - **todo número** do texto presente nos dados da ferramenta.
3. Vocabulário proibido: "probabilidade", "chance de fraude", "fraude confirmada", percentual com "fraude", `rotulos_fraude`.

A avaliação em `tests/eval/` injeta **10 tipos de alucinação**, e todos são rejeitados.

### 9. E quando o LLM erra?
Há **uma** tentativa de correção, com a mensagem do erro devolvida ao Redator. Se ela também falhar, a API devolve o relatório **determinístico** validado, com `degradado=true`. O usuário sempre recebe algo correto, e a taxa de `degradado` vira uma métrica de qualidade do LLM no log JSON de cada execução (`src/observability.py`).

### 10. A primeira execução real deu HTTP 504. Como você diagnosticou?
Sem gastar novas chamadas, lendo o SDK e medindo os contextos. Encontrei quatro causas:
1. O `google-genai` envia o timeout do cliente ao servidor (`X-Server-Timeout: 60`), e o servidor corta com `DEADLINE_EXCEEDED`.
2. O CrewAI liga o **thinking** sozinho em nível `medium`, e esses tokens contam no limite de saída.
3. O Cientista recopiava ~9,7 mil caracteres e o Redator ~2,1 mil tokens, acima de `max_output_tokens=2048`.
4. O Redator recebia 17,8 mil caracteres de contexto redundante.

A correção:
- deixar só a narrativa para o LLM;
- montar os casos no código;
- usar thinking `low`, `max_output_tokens=4096` e um contexto de ~4 mil caracteres;
- trocar o Redator ReAct por uma chamada direta.

Validei com um **ensaio offline** usando CrewAI e MCP reais e um LLM fake: relatório fiel em 3 chamadas. Nas duas execuções reais seguintes, o 504 não voltou, mas o provedor respondeu **503 de alta demanda**. Isso está documentado em `reports/`, sem esconder a falha.

### 11. Como você controla custo e abuso do LLM?
Com várias camadas:
- **opt-in duplo**: `ALLOW_LLM=true` no servidor e `use_llm=true` no pedido;
- **teto de 8 chamadas por execução**, retries incluídos;
- **10 chamadas por minuto** por processo;
- prazo por chamada e thinking `low`;
- retry de 429/503 (5, 15 e 45 s) **só no CLI**, dentro do teto; a API não faz retry e responde 429 ou 504;
- no front-end, o proxy da Vercel força `use_llm=false`, a menos que `PROXY_ALLOW_LLM=true`.

Cada execução registra tokens, chamadas e custo estimado. As duas tentativas reais custaram juntas cerca de US$ 0,004.

### 12. Para que serve o MCP aqui, e como ele é seguro?
O agente Analista consulta o banco por um servidor **MCP** (`mcp_servers/sqlite_server.py`) em vez de receber SQL livre no prompt. A segurança é em camadas:
- conexão `mode=ro`;
- `PRAGMA query_only = ON`;
- um **autorizador do SQLite** que só permite leitura;
- regex que exige `SELECT` ou `WITH`;
- limite de linhas.

Mesmo que o LLM tente um `DROP`, o banco recusa.

## Engenharia e produção

### 13. Como a API se protege?
De seis formas:
1. **Autenticação:** `X-API-Key` comparada em tempo constante (`hmac.compare_digest`). Sem chave configurada, a API **falha fechada** com 503, e a chave da API precisa ser diferente da chave do Gemini.
2. **Entrada:** validação estrita (`extra='forbid'`, `strict=True`, `top_n` entre 1 e 20).
3. **Erros:** mensagens genéricas que nunca ecoam a entrada, sempre com `request_id`.
4. **CORS:** origens exatas, sem wildcard; requisições com `Origin` fora da lista recebem 403.
5. **Logs:** sem chaves nem conteúdo do relatório.
6. **Navegador:** a chave nunca chega ao navegador, porque fica numa Vercel Function (`docs/lovable-prompt.md`).

### 14. Como funciona o CI/CD e o que os testes cobrem?
**CI** (`ci.yml`):
- ruff, mypy e pytest com **cobertura mínima de 87%** (hoje 91%, 175 testes);
- build da imagem Docker, com smoke test no container: usuário não-root, `/health`, 401 sem chave e top-3.

**Deploy** (`deploy.yml`):
- roda só **depois do CI verde em push na `main`**;
- chama o deploy hook do Render com `ref=<commit testado>`;
- espera o `/health` responder com esse commit no cabeçalho `X-App-Version`, para não testar a versão antiga por engano.

Os testes cobrem unidade, contrato OpenAPI (`docs/openapi.json` igual à API), avaliação de alucinação, ensaio do CrewAI com MCP real e ponta a ponta com Uvicorn real. Nenhum teste chama um LLM pago.

### 15. O que faltaria para produção?
Seis coisas:
1. **Avaliação independente** com protocolo congelado.
2. **Feedback do analista** (caso confirmado ou descartado) como rótulo para calibrar e reordenar.
3. **Monitoramento**: drift das features, taxa de `degradado`, latência e custo por execução.
4. **Limite de taxa global** (Redis), porque o atual é por processo.
5. **Shrinkage** para clientes com pouco histórico (47 têm menos de 5 transações no treino).
6. Concluir e medir o **fluxo completo com o LLM real** quando o provedor estiver estável.

Também deixaria de reajustar o modelo a cada processo: um modelo versionado e treinado offline, com model card atualizado a cada versão.
