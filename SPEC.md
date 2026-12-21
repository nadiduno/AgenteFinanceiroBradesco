# Especificação — Detecção experimental de anomalias transacionais

Status: Fases 1–3 concluídas. Fase 5 implementada e validada offline, integrada à Fase 4. Fase 6 concluída e mesclada em `main`; suíte e smoke test Uvicorn local aprovados. Fase 7 concluída: README atualizado para avaliação técnica, sem push. Execuções reais autorizadas: HTTP 404 com o modelo antigo; HTTP 504 (`DEADLINE_EXCEEDED`) com `gemini-3.8-flash`, sem relatório. Aguardar nova autorização antes de outra chamada.

## 1. Contexto e objetivo

- **Problema / evento a prevenir:** identificar transações sintéticas atípicas para análise experimental.
- **Quem usa e que decisão toma com o resultado:** não definido; a saída é apenas um sinal para inspeção, não uma decisão automática.
- **Horizonte e ação:** não aplicáveis nesta etapa.
- **Custo de erro:** não definido; não usar as saídas para decisões financeiras reais.

## 2. Dados

| Fonte | Local | Período | Sensível? | Observações |
|---|---|---|---|---|
| Transações sintéticas SQLite | `data/transacoes.db`, tabela `transacoes` | Datas sintéticas | Não contém dados reais | Descrições livres sem números/datas; variáveis estruturadas em colunas próprias |

O pipeline lê somente `transacoes`; não acessa `rotulos_fraude`. Os rótulos são consultados separadamente apenas para calcular métricas. O modelo Hugging Face, quando disponível, executa localmente em CPU.

## 3. Critérios de aceitação

- **Métrica principal e meta:** PR-AUC, precision@100 e ganho sobre acaso calculado pela prevalência observada no conjunto de teste, com divisão temporal e repetição em cinco sementes.
- **Baseline:** Isolation Forest com variáveis transacionais estruturadas, comparado ao mesmo detector acrescido do score textual e embeddings por cliente via PCA.
- **Validação:** três cenários (somente numéricas, numéricas + texto Hugging Face, numéricas + TF-IDF compacto); rótulos só entram após gerar scores do teste. Auditoria separada de 6 descrições por classe.
- **Calibração:** scores textuais e de anomalia são heurísticos e não representam probabilidades calibradas.

Resultado na base regenerada e semanticamente consistente (corte temporal 2023-10-21 17:07:36; treino 4.000; teste 1.000; 30 fraudes; prevalência real 3,0%). Métricas são média ± desvio-padrão amostral de cinco sementes do Isolation Forest; o ganho usa a prevalência real de 3,0%.

| Cenário | PR-AUC | Precision@100 | Ganho sobre acaso |
|---|---:|---:|---:|
| Somente numéricas | 0,7753 ± 0,0046 | 25,0% ± 0,0 pp | 8,33× ± 0,00 |
| Numéricas + texto Hugging Face | 0,7329 ± 0,0118 | 25,2% ± 0,84 pp | 8,40× ± 0,28 |
| Numéricas + TF-IDF compacto | 0,5567 ± 0,0190 | 20,6% ± 0,55 pp | 6,87× ± 0,18 |

O score Hugging Face foi calculado no ranking HF combinado; o cenário numérico continua sendo o controle. Cada valor de precision@100 corresponde, em média, a 25,0, 25,2 e 20,6 fraudes entre os cem primeiros, respectivamente. Há apenas um corte temporal e uma base sintética; a variação das cinco sementes mede a aleatoriedade do Isolation Forest, não a incerteza entre novas amostras. Trate as diferenças como dentro do ruído experimental desta avaliação, sem alegação de superioridade. O README registra essas ressalvas.

### Variação histórica da PR-AUC

A PR-AUC numérica de aproximadamente 0,39 da rodada inicial e a média 0,5760 ± 0,0269 da rodada seguinte não vieram de uma comparação controlada: a primeira era uma execução com uma semente e o conjunto numérico anterior; a segunda agregou cinco sementes após a troca para seis sinais históricos por cliente (`valor_z_cliente`, cidade nova, hora fora do padrão, dispositivo novo, idade da conta destino e quantidade de transações na última hora). A definição da métrica não mudou: ambas usam Average Precision (`average_precision_score`) em divisão temporal. A base e o gerador também evoluíram depois; portanto, não é possível atribuir a diferença a um único fator nem comparar diretamente esses valores com a rodada atual.

O gerador atual deriva o texto de tipo, canal e categoria. Os testes e a auditoria do banco encontraram zero contradições nas combinações verificadas, zero descrições com números/datas, 23% das fraudes com texto inocente e 6,45% das normais com texto suspeito. A frase “durante viagem” aparece nos dois grupos (1 fraude e 123 normais). O pipeline codificou 102 descrições únicas com o modelo Hugging Face em CPU; a avaliação final de cinco sementes e auditoria levou 406,9 segundos.

No treino há 500 clientes; a quantidade de transações por cliente tem mínimo 1, mediana 8, média 8 e máximo 19. Quarenta e sete clientes têm menos de cinco transações. A transação 2003 da base atual está no treino, não no teste: é fraude de R$ 83,26, com score numérico 0,2048 (semente 42; posição 24 entre 4.000). Seus sinais incluem z-score do valor −1,18, cidade nova, dispositivo novo e idade de destino de 7 dias. Isso não é a mesma linha antiga citada como R$ 2.335,54 e score ~0,02: a regeneração substituiu a base e não preservou aquela linha, então seu vetor antigo não pode ser reconstruído. O score do Isolation Forest é um valor bruto de ranking, não uma probabilidade; um valor baixo pode ocorrer quando o valor não é atípico frente ao histórico curto e os demais sinais numéricos não formam um padrão raro. Como 47 clientes têm histórico menor que cinco, recomenda-se avaliar shrinkage entre estatísticas do cliente e globais antes de confiar em z-scores individuais.

### Regras de descrição e qualidade factual

`src/utils/db_gen.py` define `DESCRIPTION_RULES`, uma tabela de chaves `(tipo_transacao, canal, categoria_estabelecimento)` para prefixos permitidos e marcador da categoria; `description_rule_violations` aplica a tabela linha a linha. O teste `test_5000_rows_follow_description_rules_without_violations` verifica 5.000 registros e exige zero violações. `test_same_seed_generates_identical_database_contents` gera dois bancos completos de 5.000 registros com a mesma semente e compara todas as linhas das tabelas `clientes`, `transacoes` e `rotulos_fraude`.

Descrições são texto livre para facilitar leitura, **não são evidência** de que o evento declarado ocorreu. Na base de 5.000 linhas, a auditoria das alegações explicitamente verificáveis encontrou:

| Alegação no texto | Ocorrências | Divergências das colunas/histórico |
|---|---:|---:|
| “horário incomum” vs. `hora_fora_padrao_cliente` | 40 | 36 |
| “dispositivo novo” vs. `dispositivo_novo` | 55 | 35 |
| “local não habitual” vs. `cidade_nova_cliente` | 13 | 10 |
| Linhas com pelo menos uma divergência (deduplicadas) | — | 81 |

O ID 4562, por exemplo, descreve “horário incomum” às 17:43, embora `hora_fora_padrao_cliente` seja 0. Essas divergências decorrem da liberdade textual e do ruído deliberado do gerador; consumidores devem usar as colunas estruturadas para fatos e não inferir fatos a partir da descrição.

### Padrão de modelo e limite da evidência

O modelo numérico é o padrão de execução (`USE_TEXT_FEATURES=false`); texto permanece apenas como comparação experimental. Na última avaliação registrada, adicionar HF reduziu PR-AUC de 0,7753 para 0,7329 e alterou Precision@100 de 25,0% para 25,2% (diferença dentro do ruído observado); TF-IDF compacto teve resultados inferiores. O texto não trouxe ganho consistente porque é derivado dos mesmos sinais transacionais já codificados nas features, adiciona formulações deliberadamente ruidosas e contém afirmações não verificadas. Portanto, ele não representa uma fonte independente de evidência nem justifica torná-lo padrão.

Todos os números desta especificação vêm de dados gerados sinteticamente, de um único split temporal e de cinco sementes do Isolation Forest. As sementes medem variabilidade do algoritmo, não variação entre clientes, períodos, instituições ou dados reais. Resultados não demonstram eficácia em fraude real; são necessários dados representativos, rotulados e avaliação apropriada antes de qualquer uso operacional. Nenhuma métrica foi recalculada nesta auditoria de regras e afirmações.

## 4. Entregáveis

- [x] Pipeline executável com Isolation Forest e embeddings de texto.
- [x] Fallback TF-IDF com aviso de log.
- [x] Testes funcionais.
- [x] Usuário aprovou a amostra de descrições sintéticas.
- [x] Métricas temporais dos três cenários, com média/desvio em cinco sementes, registradas.
- [x] Auditoria de vazamento concluída com exemplos de ambas as classes.

## 5. Requisitos não funcionais

- Inferência de embeddings em CPU.
- Nenhum rótulo de fraude como entrada, feature ou critério de ajuste.
- Nenhuma dependência adicional.
- Nenhum envio das transações a serviços externos; download do modelo é opcional e contém apenas artefatos públicos.

## 6. Fora de escopo

- Aprovar transações, bloquear contas ou tomar decisões financeiras reais.
- Treinar ou calibrar o modelo com `rotulos_fraude`.
- Alegações de desempenho ou qualidade preditiva sem critérios e avaliação confirmados.

## 7. Riscos e hipóteses em aberto

- Descrições textuais são amostradas sem ler os rótulos; atributos estruturados podem influenciar os sinais descritos. Na base atual, 23% das fraudes recebem texto inocente e 6,45% das transações normais recebem texto suspeito.
- A similaridade com protótipos depende da cobertura semântica e não equivale à probabilidade de fraude.
- A redução PCA representa comportamento textual médio por cliente, não um histórico temporal validado.

## 8. Definition of Done

- [x] Código restringe entrada a transações e não lê os rótulos.
- [x] Fallback TF-IDF produz embeddings e emite aviso.
- [x] Testes funcionais da geração verificados.
- [x] Métricas temporais dos três cenários e ganho sobre acaso usando prevalência real registrados.
- [x] Usuário aprovou as descrições.
- [x] Auditoria mostra 6 descrições por classe e verifica frase compartilhada entre grupos.

## 9. Fase 4 — agentes e relatório de prioridade

### Implementação

- `config/agents.yaml` define Analista SQL, Cientista de Dados e Redator Executivo; `config/tasks.yaml` configura as três tarefas. `Process.sequential` executa Analista e Cientista; em seguida o Redator executa sua tarefa com o JSON original da tool, formato factual e schema. A Fase 5 controla localmente sua única correção, sem reiniciar a crew.
- O Analista usa `MCPServerAdapter` por stdio com `sys.executable`. O servidor aplica o authorizer do SQLite e permite leitura somente de `clientes` e `transacoes`; `rotulos_fraude` continua negada pelo próprio SQLite.
- `src/crew/tools.py` calcula o ranking somente com as features numéricas existentes, usando `USE_TEXT_FEATURES=false` como padrão, Isolation Forest com semente fixa e top-10. As três features são ordenadas por sensibilidade local heurística; a descrição é transportada apenas como contexto marcado “texto livre, não evidência”.
- O top-10 é calculado sobre a **base inteira**: tanto scaler quanto detector são ajustados e aplicados sobre todas as transações. Trata-se de **ranking de revisão, não avaliação de desempenho**; não deve ser comparado diretamente às métricas do split temporal da Fase 3. Essa ressalva consta nas limitações do relatório e em cada registro da tool.
- Na saída da tool, `valor_z_cliente` é limitado a ±10 e traz `limitado=true` quando houve clipping (`false` nos demais casos). O clipping é somente de apresentação: detector, scores, ordem e sensibilidade continuam usando as features numéricas anteriores. O z-score bruto aparece exclusivamente em `auditoria.z_scores_brutos`, nunca no JSON da tool ou no relatório do Redator.
- `valor_vs_mediana_cliente` é a razão do valor atual pela mediana das transações **anteriores do mesmo cliente**, ordenadas por data/hora e ID, excluindo a transação atual. Sem histórico ou com mediana não positiva, a tool informa explicitamente indisponibilidade; não substitui por zero nem inventa baseline. O Redator cita a razão em cada caso e substitui o fator z-score por ela quando ele está entre os três fatores; essa razão é explicativa, não uma nova feature do detector.
- O esquema Pydantic contém casos (`id_transacao`, `posicao`, `resumo`, `fatores`), recomendações e limitações. A integração dos guardrails concorrentes foi confirmada pelo usuário: o JSON do Redator é validado localmente com schema estrito e indicador `degradado`, sem retries ocultos do conversor `output_pydantic`. O relatório final preserva campos/valores da ferramenta e não aceita IDs, posições ou features divergentes. A descrição não fundamenta conclusões; os scores não são probabilidades.
- A execução `--dry-run` não inicializa CrewAI/MCP nem chama LLM; produz relatório determinístico e audita IDs, datas, valores e features diretamente contra o SQLite em modo somente leitura.
- Restrições de custo configuradas: `max_rpm=5`, `max_iter=2`, temperatura `0.1`, saída limitada e top-10.
- Retry por chamada Gemini: uma chamada inicial e até três novas tentativas, aguardando exatamente 5, 15 e 45 segundos, somente para HTTP 503/429. HTTP 401/404 falha imediatamente com orientação para conferir `LLM_MODEL` e a chave; outros códigos e falhas de rede não são repetidos. O SDK usa `attempts=1` e os agentes `max_retry_limit=0`; uma falha HTTP terminal bloqueia novas chamadas da mesma instância, inclusive tentativas do conversor de saída. A crew não é reiniciada. Configuração baseada nas APIs locais de CrewAI 1.15.34 e google-genai 3.0.0, sem novas dependências.
- `google-genai` foi instalado apenas na `.venv` e incluído em `requirements.txt`; CrewAI instalado: 1.15.34. `pip check` não apontou conflitos.

### Verificações e pendência

- A suíte completa executada com o Python da `.venv`: 16 testes passaram. Os casos de autorização cobrem acesso direto, identificador entre aspas, alias, CTE, JOIN, subconsulta, UNION, ATTACH e PRAGMA.
- O comando `python -m src.crew.main --dry-run` terminou com sucesso; a auditoria determinística confirmou os dez IDs, datas, valores e features contra o banco.
- Foram feitas duas execuções reais de uma rodada cada. Na primeira, o MCP iniciou e o provedor retornou HTTP 404 para o modelo configurado. Depois de autorização, houve uma segunda execução com o modelo sugerido fornecido apenas no ambiente daquele processo; o MCP iniciou, mas o provedor retornou HTTP 503 por alta demanda, após retries internos do SDK. O `.env` local continua com o identificador antigo. Nenhum relatório real foi produzido; por isso, IDs e valores de um relatório real não puderam ser conferidos. Não fazer nova tentativa sem atualizar o `.env` para modelo acessível e obter nova autorização.
- Nesta revisão, foram preservados os guardrails estritos recebidos por alterações concorrentes, após confirmação explícita do usuário; não foram feitas chamadas ao provedor.
- 2026-11-08: trabalho exclusivamente offline. Suíte completa: 35 testes passaram (`.venv\Scripts\python.exe -m unittest discover -s tests -v`); compilação e `git diff --check` aprovados. Testes de bloqueio separados por nome para SELECT direto, aspas, alias, CTE, JOIN, subconsulta, UNION, ATTACH e PRAGMA; retries testados com exceções simuladas e sleeps mockados. Dry-run completo conferido: dez IDs, valores/datas iguais ao banco e features iguais ao top-10. Nenhuma chamada real foi feita; autorização anterior não foi consumida nesta etapa.
- Revisão offline subsequente: suíte integrada com **63 testes aprovados**, incluindo clipping positivo/negativo, mediana point-in-time, exclusão do z-score bruto do relatório, preservação da razão e ressalva de base inteira. `test_mcp_stdio_allowed_rows_and_label_read_denied_without_llm` inicia o servidor por `sys.executable` com `MCPServerAdapter`, usa banco temporário e confirma linhas permitidas, erro de autorização para `rotulos_fraude` e consulta permitida novamente após a recusa. Nenhum LLM ou provedor foi chamado.

## 10. Fase 5 — guardrails offline

### Contrato e decisões

- `src/crew/schemas.py`: `extra="forbid"` e `strict=True` em todos os níveis; não aceita coerção de strings, floats ou booleanos para IDs/posições. São exatamente dez casos, com IDs positivos, posição >= 1, resumo não vazio de até 500 caracteres e exatamente três fatores. Recomendações e limitações são listas não vazias de textos não vazios.
- Lista fechada dos fatores apresentados: `valor_vs_mediana_cliente`, `cidade_nova_cliente`, `hora_fora_padrao_cliente`, `dispositivo_novo`, `idade_conta_destino_dias` e `qtd_transacoes_ultima_hora`. A substituição explicativa do z-score pela razão histórica da Fase 4 foi preservada; não muda o detector.
- Resumos curtos são **canônicos**, não paráfrases livres: preservam posição, tipo, canal, categoria, cidade, data/hora, valor e razão histórica. Fatores ficam na lista própria, sem duplicação no resumo. Essa restrição permite verificar todas as citações do caso e impede adicionar cidades, datas ou valores não vinculados à transação. Divergências são rejeitadas, nunca corrigidas silenciosamente.
- `src/crew/guardrails.py` confere todo ID no SQLite somente leitura e exige os mesmos dez IDs, ordem e posições da tool. Compara valor, data/hora, cidade, tipo, canal e categoria da tool com o banco, incluindo a formatação monetária; fatores, rótulos e valores devem corresponder exatamente à saída da tool.
- Cada número nos textos deve ocorrer nos dados estruturados da tool. Comparação por tokens numéricos completos e `Decimal`, com suporte à moeda brasileira e notação científica, não por substring. A descrição livre e os z-scores brutos exclusivos da auditoria não autorizam números no relatório. Recomendações/limitações continuam gerais e não podem incluir citações factuais específicas; a ressalva de base inteira é sempre preservada.
- Linguagem proibida em todos os textos: probabilidade (inclusive plural), chance de fraude, `%` ligado a fraude, fraude confirmada e menção a `rotulos_fraude`, com comparação sem distinção de caixa/acentos. O formato usa **prioridade de revisão** e **suspeita**.
- O Redator devolve JSON bruto, convertido pelo Pydantic **localmente**, em vez de `output_pydantic` do CrewAI: isso evita retries ocultos de conversão. Uma falha de schema, fatos, números ou linguagem gera exatamente **uma** nova execução do Redator com a mensagem do erro; Analista e Cientista não são repetidos.
- Se a correção também falhar, retorna o mesmo relatório determinístico do dry-run com `degradado=true`, validado pelo mesmo caminho. Saídas válidas e dry-run usam `degradado=false`, controlado pela aplicação. Falhas são registradas explicitamente. Se o banco/tool não permitir validar nem o fallback, a execução falha sem apresentar relatório; falhas do provedor não são mascaradas como erros de validação.

### Aceite e limites

- [x] Saídas fabricadas cobrem ID inexistente e fora do top-10, valor/data/cidade alterados, linguagem proibida, campo ausente/extra em todos os níveis, número ausente da tool e formato numérico inválido.
- [x] Testes verificam tipos estritos, textos/listas vazios, limite de resumo, lista fechada de fatores, duplicatas, ordem, divergências entre tool e banco, correção única e fallback validado.
- [x] Caminho real testado com agentes, MCP e geração simulados: uma execução da crew e no máximo duas do Redator, com mensagem do erro e sem conversor automático.
- [x] 23 testes de guardrails aprovados; dry-run completo aprovado, resumo máximo observado de 251 caracteres, compilação e `git diff --check` aprovados.
- [x] Suíte completa: 63 testes aprovados com `.venv\Scripts\python.exe -m unittest discover -s tests -v`, incluindo MCP stdio somente leitura e retries HTTP simulados. Os logs HTTP 429/503 e a negação SQLite são cenários esperados dos testes, não chamadas reais.
- Nenhuma chamada ao provedor, instalação de dependência ou alteração do banco local nesta fase. As mudanças offline concorrentes da Fase 4 foram integradas após confirmação explícita do usuário.
- Os guardrails não calibram scores nem comprovam suspeita; recomendações gerais ainda exigem revisão humana. A integração com resposta real do provedor permanece não exercitada.

## 11. Fase 6 — FastAPI

### Contrato confirmado

- `src/api/app.py`: `GET /health` público e `POST /analisar` autenticado
  por `X-API-Key`, conferido contra `API_ACCESS_KEY`, independente do Gemini.
  Chave ausente/incorreta recebe 401; servidor sem chave configurada, 503.
- Entrada Pydantic estrita, sem campos extras: `top_n` inteiro de 1 a 20
  (padrão 10) e `use_llm` booleano opcional (padrão false).
- Saída direta `ExecutiveReport`, incluindo `degradado`, sem auditoria.
  O schema aceita 1–20 casos; o validador exige exatamente os IDs, posições
  e quantidade do ranking solicitado. Fases 4/5 e CLI preservam top-10.
  Resumos, fatores, números, fatos e linguagem seguem os mesmos guardrails.
- Modo determinístico não inicializa LLM/MCP nem usa provedor.
  LLM somente com opt-in no payload e `ALLOW_LLM=true`; caso contrário,
  a solicitação explícita de LLM recebe 403, não uma resposta silenciosa.
- Crew e cálculo numérico fora do event loop, via threadpool.
  `LLM_MAX_CALLS_PER_MINUTE` (padrão 5) limita chamadas nativas em janela
  móvel de 60 segundos, compartilhada e protegida por lock por processo.
  Limite excedido retorna 429. No caminho API não há retries HTTP;
  a correção única do Redator continua sujeita ao mesmo orçamento.
- `LLM_TIMEOUT_SECONDS` (padrão 60, positivo até 300) limita a espera HTTP
  e o SDK; prazo excedido retorna 504. O guard cancela novas chamadas do
  trabalho após expirar. Threads/HTTP já em curso não são terminados à força.
  A resposta continua 504 se a crew encapsular ou suprimir a exceção do guard;
  uma execução que ultrapassou o prazo não é apresentada como sucesso.
- `CORS_ORIGINS` é array JSON de origens HTTP(S) exatas, sem wildcard,
  credenciais ou caminho. Padrão vazio; origem não permitida recebe 403,
  inclusive no preflight. Clientes sem Origin continuam sujeitos à chave.
- Respostas de erro nunca incluem dados de entrada, exceções, caminhos,
  chaves, traceback ou conteúdo da tabela de rótulos. UUID gerado pelo
  servidor em cada requisição aparece em `X-Request-ID`, erros e logs.
  Logs dos guardrails omitem o conteúdo da validação; logs de dependências
  no contexto da requisição são sanitizados, preservando evento/nível/ID.
- `.env` local não foi editado. Configuração inválida falha com mensagem
  genérica; nenhuma chave é exposta pela rota de saúde ou OpenAPI.
- SQLite inexistente é gerado no lifespan com semente 42, 5.000 transações
  e 500 clientes; banco existente não é sobrescrito. `DATABASE_URL` local
  é compartilhada entre ranking, guardrails e subprocesso MCP.
- `requirements.txt` sem torch/transformers; extras em `requirements-hf.txt`.
  Imports HF já são tardios; modelo padrão segue somente numérico.

### Validação e limites

- TestClient offline cobre saúde, autenticação, 422, CORS permitido/recusado,
  top_n 1/10/20, relatório factual validado, opt-in duplo, threadpool,
  limite entre requisições, timeout sem novas chamadas, erros/logs seguros
  e geração reprodutível apenas se o banco estiver ausente.
- Quota é por processo, não distribuída; múltiplos workers multiplicam o limite.
  Primeira geração simultânea do mesmo banco não é suportada.
- Não há deploy nem push nesta etapa.
- Suíte completa: **86 testes aprovados** com
  `.venv\Scripts\python.exe -m unittest discover -s tests -v` (328,468 s).
  Após endurecer a tradução de exceções encapsuladas da crew para 429,
  os dois testes específicos passaram com
  `.venv\Scripts\python.exe -m unittest discover -s tests -p test_api.py -k rate_limit -v`
  (65,070 s). São 87 casos distintos na árvore final, 21 deles da API.
  Compilação de `src`/`tests` e `git diff --check` aprovados.
- Conclusão na branch `fase-6`, criada a partir do checkpoint de encerramento
  da Fase 5 com todas as alterações
  pendentes preservadas, sem conflito. Suíte completa final: **90 testes
  aprovados** (91,468 s), incluindo **24 da API**. `pip check`, compilação
  e `git diff --check` aprovados; nenhuma dependência instalada.
- Teste em subprocesso bloqueia os imports de `torch` e `transformers` e
  confirma `/health` e análise determinística com relatório validado.
  Saída LLM inválida é recusada com 500 genérico; timeouts encapsulados
  ou suprimidos são testados com relógio simulado, sem provedor.
- Smoke test adicional com servidor Uvicorn real em socket `127.0.0.1`
  efêmero: `/health` 200; `/analisar` sem chave 401; chave efêmera gerada
  com `secrets.token_urlsafe(32)` e mantida apenas em memória, com CORS local
  permitido e análise determinística top-1 200; opt-in de LLM sem autorização
  403. Servidor encerrado ao final. A chave não foi exibida nem persistida;
  nenhuma chamada ao provedor foi feita.
- Uma execução real, autorizada em 2026-11-08, falhou imediatamente com
  HTTP 404: `gemini-2.5-flash` não está disponível para novos usuários; a
  resposta do provedor recomenda `gemini-3.8-flash`. O cliente não fez retry
  para 404, conforme política; nenhum relatório ou valor `degradado` foi
  produzido. Não foi feita uma segunda execução; aguardar atualização do
  modelo no `.env` e nova autorização.
- Após atualizar a configuração para `gemini/gemini-3.8-flash`, uma única
  execução autorizada chegou ao provedor e recebeu HTTP 504
  (`DEADLINE_EXCEEDED`). Não houve retry automático para esse status, relatório
  nem valor `degradado`; não repetir nem alternar modelo sem nova autorização.
- Uma execução subsequente não chegou ao provedor: a inicialização MCP excedeu
  o timeout padrão de 30 s. O servidor foi reproduzido localmente, conectou em
  aproximadamente 42 s com `connect_timeout=60`, e o fluxo CLI passou a dar
  esse prazo explícito. Teste de integração confirma o valor; sem chamada LLM.

## 12. Fase 7 — README

- [x] Documentado o objetivo do projeto, o fluxo SQL/MCP → ML → storytelling
  → guardrails → API e o modo determinístico padrão.
- [x] Aviso destacado de projeto independente, dados 100% sintéticos e
  proibição de usar dados reais de clientes.
- [x] Instruções para ambiente virtual, instalação, geração segura do banco,
  `--dry-run`, API, testes e variáveis de ambiente sem valores de credenciais.
- [x] Resultados PR-AUC e precision@100 da Fase 3 com ressalvas sobre dados
  sintéticos, ajuste do gerador após observação dos resultados, diferenças
  dentro do ruído e ausência de ganho demonstrado pelo texto.
- [x] Descritos os guardrails, linguagem proibida, limitações do score/ranking,
  estado da execução real de LLM e integração com Lovable via URL pública,
  CORS e chave de acesso protegida.
- [x] Incluídos estrutura de pastas e próximos passos. Suíte existente após a
  correção MCP: 90 testes aprovados; nenhuma chamada adicional ao provedor.

## 13. Case de entrevista — Fase 1: qualidade, observabilidade e CI

- [x] `pyproject.toml` (Python 3.11) com núcleo/API e extras `llm`, `hf` e `dev`; `requirements.txt` e `requirements-dev.txt` travados por `uv pip compile --universal`. `matplotlib` saiu das dependências por não ser usado.
- [x] `src/config.py` com `pydantic-settings` substitui os `os.getenv` de `src/api/app.py`, `src/crew/main.py` e `src/crew/tools.py`, com os mesmos nomes do `.env.example`. Booleanos aceitam só `true`/`false`; chaves ficam em `SecretStr`; erros não ecoam valores. `DATABASE_URL` passou a valer também para CLI e avaliação. O servidor MCP, processo separado, continua lendo o ambiente diretamente.
- [x] `LLMProvider` (`src/crew/providers.py`): `GeminiProvider` passa a chave explicitamente ao cliente; `FakeLLMProvider` é determinístico, conta tokens aproximados e não usa rede.
- [x] Log JSON por execução (`src/observability.py`): modo, provedor, modelo, latência, tokens, custo estimado (só com preços configurados), resultado dos guardrails (`aprovado`, `corrigido`, `fallback`), tentativas do Redator e status/tipo de erro.
- [x] `python -m src.ml.evaluate` grava `reports/metrics.json` com sementes fixas: PR-AUC 0,7753 (IC95 bootstrap 0,621–0,897), precision@100 0,25, recall@100 0,83; baselines aleatório (0,03) e regra por z-score do valor (0,357). Rótulos lidos só depois dos scores. Model card em `docs/model_card.md`.
- [x] `tests/eval/`: nove tipos de alucinação simulados com o provedor fake são rejeitados na primeira tentativa e, quando persistentes, levam ao fallback degradado; a métrica independente `factual_fidelity` confirma 100% de fidelidade no relatório final.
- [x] Testes usam base sintética temporária (semente 42); a suíte passa sem `data/transacoes.db`. Teste e2e sobe Uvicorn real e chama `/health` e `/analisar`.
- [x] `Dockerfile` multi-stage, usuário não-root, base gerada no build, `uvicorn` em `$PORT`. `.github/workflows/ci.yml`: ruff, mypy, pytest com cobertura mínima de 87% e build + smoke test da imagem.
- Verificação local: 127 testes aprovados (pytest e unittest), cobertura 89,7% (linha de base 87%), ruff e mypy sem apontamentos. Docker não está instalado na máquina local; o build da imagem é verificado só no CI.

## 14. Case de entrevista — Fase 2: orquestrador real

### Diagnóstico do HTTP 504 (offline, sem chamar o provedor)

- **Prazo do servidor:** `HttpOptions(timeout=60000)` faz o SDK `google-genai` enviar `X-Server-Timeout: 60`; o servidor devolve 504 `DEADLINE_EXCEEDED` quando uma chamada passa de 60 s.
- **Thinking:** para Gemini ≥ 2.5 o CrewAI liga `ThinkingConfig(include_thoughts=True)` no nível padrão do modelo (`medium` no `gemini-3.8-flash`). Pela documentação oficial, tokens de thinking contam em `max_output_tokens`.
- **Saídas longas:** o Cientista era instruído a reproduzir o JSON completo do top-10 (~9,7 mil caracteres) e o Redator a reproduzir ~6,4 mil caracteres (~2,1 mil tokens) de resumos canônicos, acima de `max_output_tokens=2048`.
- **Contexto redundante:** o Redator recebia 17,8 mil caracteres (dados da tool, formato pronto e schema).
- **Chamadas:** com `max_iter=2`, o CrewAI faz até três chamadas por agente; o limite da API (5/min) era menor que uma execução completa.
- **Modelo:** `gemini-3.8-flash` confirmado como estável na documentação oficial (2026-12-18); aceita `thinking_level` low/medium/high.

### Mudanças

- O LLM gera apenas a narrativa (`WriterNarrative`: recomendações e limitações, 1–5 cada); os casos são montados pelo código a partir do ranking e o relatório inteiro continua validado pelos guardrails. Contexto do Redator: top-k compacto (~4 mil caracteres), sem descrição livre e sem schema.
- O Redator é uma chamada direta ao LLM (sem loop ReAct): no máximo duas, contando a correção. O Cientista devolve só os IDs; o Analista, um resumo de até cinco linhas.
- `LLM_THINKING_LEVEL=low`, `LLM_MAX_OUTPUT_TOKENS=4096`, `LLM_MAX_CALLS_PER_RUN=8` (teto por execução, também no CLI, sem retries automáticos) e `LLM_MAX_CALLS_PER_MINUTE` com padrão 10. Falha ao interpretar a saída do Redator conta como tentativa rejeitada.
- Streaming não foi adotado: não reduz o tempo de geração; a redução de saída e de thinking ataca a causa.
- Ensaio offline (`tests/e2e/test_crew_rehearsal.py`): CrewAI e MCP reais com LLM fake — relatório fiel em 3 chamadas; teto de chamadas interrompe a execução.

### Execução real autorizada (2026-12-18)

- Uma execução com `gemini-3.8-flash`, thinking `low`, prazo de 120 s por chamada e teto de 8 chamadas: **HTTP 503 `UNAVAILABLE`** (alta demanda) na 2ª chamada, ainda na crew. Sem relatório e sem guardrails executados; 484 tokens, custo estimado US$ 0,0009, 103,8 s. O 504 não se repetiu na chamada concluída, mas a correção não está comprovada no fluxo completo. Registro em `reports/execucao-real-2026-12-18.md` e `.json`. Não repetir sem nova autorização.
- Segunda execução autorizada, com retry de 429/503 no CLI dentro do teto: **HTTP 503 de novo**. Foram 7 chamadas (2 concluídas e 5 respostas 503; uma recuperada após 5 s, a última esgotou as esperas de 5, 15 e 45 s), 340,1 s, 1.753 tokens, US$ 0,0029. Sem relatório. Registro em `reports/execucao-real-2026-12-18-tentativa-2.json`. Não repetir sem nova autorização.

## 15. Case de entrevista — Fase 3: deploy

- **Render:** `render.yaml` declara um web service Docker no plano gratuito, com `healthCheckPath: /health`, `autoDeployTrigger: 'off'` (o campo `autoDeploy` está obsoleto), `PORT=10000` e `API_ACCESS_KEY`, `GEMINI_API_KEY`, `ALLOW_LLM`, `CORS_ORIGINS` e `LLM_MODEL` com `sync: false`, sem valores.
- **Deploy:** `.github/workflows/deploy.yml` roda via `workflow_run` depois do CI verde em push na `main`, ou manualmente. Chama o deploy hook com `ref=<head_sha>` e roda `src/deploy_smoke.py` (só biblioteca padrão) contra `RENDER_API_URL`. O smoke espera `/health` 200 e `X-App-Version` igual ao commit, tolerando o despertar do plano gratuito por até 20 min; confere 401 sem chave e, com `RENDER_SMOKE_API_KEY`, um top-3 determinístico. O job Docker do CI reutiliza o mesmo script contra o container.
- **Versão publicada:** `/health` mantém o corpo `{"status":"ok"}` e só acrescenta o cabeçalho `X-App-Version` a partir de `RENDER_GIT_COMMIT`.
- **Contrato:** a API tem título, versão, esquema de segurança `X-API-Key` (`APIKeyHeader`) e respostas de erro (`ErrorResponse`) documentados. `docs/openapi.json` é gerado por `python -m src.api.openapi_export`, e `tests/test_openapi_contract.py` falha se ele divergir da aplicação ou do comportamento real.
- **Configuração:** `CORS_ORIGINS` vazio equivale a `[]` (nenhuma origem). `ALLOW_LLM` continua exigindo `true` ou `false` explícito; vazio impede a API de subir (falha fechada, health check do Render vermelho).
- **UI:** `docs/lovable-prompt.md` traz o prompt (React+TS+Tailwind, tipos gerados do OpenAPI, `VITE_API_URL=/api`) e o proxy em Vercel Functions (`api/analisar.ts` e `api/health.ts`, assinatura Web `fetch`), que guarda `API_ACCESS_KEY` e força `use_llm=false` sem `PROXY_ALLOW_LLM=true`. O checklist do painel está em `docs/deploy.md`.
- **Pendente:** criar os serviços e os secrets exige ação da pessoa usuária nos painéis; nenhum deploy foi disparado nesta fase.

## 16. Case de entrevista — Fase 4: estudo de caso

- **README** reescrito como estudo de caso: problema de negócio, dados sintéticos e por quê, arquitetura em mermaid com Render e Vercel, decisões e trade-offs, métricas (modelo, qualidade e execuções reais), limitações, próximos passos, links de deploy (pendentes até a configuração dos painéis) e badges de CI, Deploy e cobertura. Afirmações desatualizadas foram corrigidas: retry de 429/503 no CLI, 10 tipos de alucinação, últimas execuções em 503, tipos e canais reais da base, latência medida.
- **`docs/roteiro-demo.md`:** demonstração de 5 minutos, com preparação, falas, comandos e plano B offline.
- **`docs/perguntas-entrevista.md`:** 15 perguntas com respostas baseadas no código e nos números versionados.
- **`tests/test_docs.py`:** confere o aviso educacional em todos os documentos do case, links relativos existentes, seções do README, badge de cobertura ≥ `fail_under`, métricas do README iguais às de `reports/metrics.json`, 15 perguntas e roteiro de 0:00 a 5:00.
- O badge de cobertura é estático (shields.io, sem serviço externo com token); o teste impede que fique abaixo do mínimo exigido pelo CI.
