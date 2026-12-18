# Prompt para o Lovable: painel de priorização de anomalias

> Projeto educacional (bootcamp DIO), dados 100% sintéticos. Não é produto oficial do Bradesco.

Este documento traz o prompt para colar no [Lovable](https://lovable.dev) e o código do proxy da Vercel que guarda a chave da API. A UI consome o contrato [`docs/openapi.json`](openapi.json); o passo a passo de publicação está em [`docs/deploy.md`](deploy.md).

## Arquitetura

```mermaid
flowchart LR
    U[Navegador] -->|"POST /api/analisar (sem chave)"| P["Vercel Function<br/>api/analisar.ts"]
    P -->|"POST /analisar + X-API-Key"| R["API FastAPI<br/>Render (Docker)"]
    U -->|"GET /api/health"| H["Vercel Function<br/>api/health.ts"]
    H -->|"GET /health"| R
```

**Por que um proxy.** Tudo o que começa com `VITE_` vai para o bundle do navegador. Segundo a documentação da Vercel: "Keep private API keys and tokens on the server and leave that prefix off their names". Então a `API_ACCESS_KEY` vive só como variável de ambiente da Function. O navegador chama a própria origem (`/api/...`), sem CORS e sem chave.

| Variável na Vercel | Visível no navegador? | Valor |
|---|---|---|
| `VITE_API_URL` | sim (é pública) | `/api`, o caminho do proxy na mesma origem |
| `API_URL` | não | URL pública do Render, por exemplo `https://<serviço>.onrender.com` |
| `API_ACCESS_KEY` | não | o mesmo valor configurado no Render |
| `PROXY_ALLOW_LLM` | não | `false` (padrão); `true` só para demonstrações controladas |

`PROXY_ALLOW_LLM` existe porque o proxy é público: sem ele, qualquer visitante poderia pedir `use_llm=true` e gastar a cota do Gemini. Com `false`, o proxy força o modo determinístico, seja qual for o `ALLOW_LLM` do Render.

## Prompt para colar no Lovable

````text
Crie um painel web em React + TypeScript + Tailwind (Vite) chamado "Agente Financeiro: priorização de anomalias".

CONTEXTO E AVISOS OBRIGATÓRIOS
- Projeto educacional (bootcamp DIO) com dados 100% sintéticos. NÃO é produto oficial do Bradesco.
- Mostre esse aviso no topo de todas as telas, em um banner discreto e sempre visível.
- Não use logo, nome estilizado, cores (nada de vermelho institucional) nem qualquer identidade visual do Bradesco ou de outro banco. Use uma paleta neutra (cinzas/ardósia com um único azul de destaque), boa legibilidade e modo claro/escuro.
- As pontuações são de anomalia, não probabilidades de fraude. Nunca escreva "fraude confirmada" nem percentuais de fraude. Use "casos priorizados para revisão humana".

CONTRATO DA API
- O contrato OpenAPI 3.1 está no arquivo docs/openapi.json (vou colar o conteúdo abaixo). Gere os tipos TypeScript a partir dele (por exemplo com openapi-typescript em src/types/api.ts) e use-os em todas as chamadas. Não invente campos.
- A URL base vem de import.meta.env.VITE_API_URL (padrão "/api"). O navegador NUNCA envia X-API-Key: quem adiciona a chave é um proxy no servidor (Vercel Functions em api/analisar.ts e api/health.ts, que eu mesmo vou adicionar ao repositório).
- Endpoints, sempre relativos a VITE_API_URL:
  - GET  {VITE_API_URL}/health    → {"status":"ok"}
  - POST {VITE_API_URL}/analisar  corpo {"top_n": 1..20 (padrão 10), "use_llm": boolean (padrão false)}
    → 200 ExecutiveReport {casos: ReportCase[], recomendacoes: string[], limitacoes: string[], degradado: boolean}
       ReportCase {posicao, id_transacao, resumo, fatores: [{nome, rotulo, valor}] x3}
    → erros 401/403/422/429/500/502/503/504 com corpo {detail, request_id}

TELAS E COMPORTAMENTO
1. Cabeçalho com o nome do painel, o aviso educacional e um indicador de status da API (chama /health ao abrir).
   - O servidor gratuito "dorme" após 15 min sem uso e leva cerca de 1 minuto para acordar. Enquanto o /health não responder, mostre "Acordando o servidor (pode levar ~1 min)..." e tente de novo a cada 5 s, por até 2 minutos.
2. Formulário: campo numérico top_n (1 a 20, padrão 10, com validação no cliente) e um interruptor "Narrativa com IA (experimental)", desligado por padrão, com o texto de ajuda "Pode ser recusado pelo servidor; o ranking é sempre determinístico". Botão "Gerar relatório".
3. Resultado:
   - Tabela de casos ordenada por posicao: posição, ID da transação, resumo (texto completo, com quebra de linha) e os 3 fatores como chips no formato "rotulo: valor".
   - Seções "Recomendações" e "Limitações" como listas.
   - Se degradado=true, mostre um alerta amarelo: "A narrativa da IA foi rejeitada pelos guardrails; exibindo o relatório determinístico".
   - Botões "Copiar JSON" e "Baixar JSON" do relatório.
4. Erros, sempre com o request_id visível e copiável:
   - 401/503: "Configuração do servidor incompleta (chave de acesso)."
   - 403: "Narrativa com IA desabilitada no servidor. Desligue o interruptor e tente de novo."
   - 422: "Entrada inválida (top_n deve estar entre 1 e 20)."
   - 429: "Limite de chamadas atingido. Aguarde um minuto."
   - 502: "O servidor não respondeu (pode estar acordando). Tente de novo."
   - 504: "Tempo limite excedido."
   - outros: "Não foi possível gerar o relatório."
5. Estado de carregamento com skeleton da tabela. Desabilite o botão durante a requisição e use timeout de 120 s no fetch.

QUALIDADE
- Componentes pequenos e tipados, sem any. Funções de chamada à API isoladas em src/lib/api.ts.
- Acessibilidade: labels nos campos, foco visível, contraste AA, tabela com cabeçalhos semânticos.
- Responsivo: no celular, a tabela vira uma lista de cards.
- Testes com Vitest + Testing Library para: renderização do relatório, alerta de degradado e mensagens de erro por status.
- Não adicione autenticação de usuário, analytics nem armazenamento de dados.

[cole aqui o conteúdo de docs/openapi.json]
````

## Proxy na Vercel (adicionar ao repositório do Lovable)

A Vercel executa arquivos em `api/` na raiz do projeto como Functions, sem framework. Os handlers usam a assinatura Web padrão (`export default { fetch(request) }`) da documentação da Vercel. No plano Hobby, a duração padrão e máxima é de 300 s, suficiente para o tempo que o Render leva para acordar.

`api/analisar.ts`:

```ts
// Proxy server-side: a chave da API nunca vai para o navegador.
// Projeto educacional (bootcamp DIO), dados 100% sintéticos. Não é produto oficial do Bradesco.
const MAX_BODY_BYTES = 1024;
const UPSTREAM_TIMEOUT_MS = 120_000;

function json(status: number, body: unknown, extra: Record<string, string> = {}): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json', 'Cache-Control': 'no-store', ...extra },
  });
}

export default {
  async fetch(request: Request): Promise<Response> {
    if (request.method !== 'POST') {
      return json(405, { detail: 'Método não permitido.', request_id: '' }, { Allow: 'POST' });
    }
    const apiUrl = process.env.API_URL?.replace(/\/+$/, '');
    const apiKey = process.env.API_ACCESS_KEY;
    if (!apiUrl || !apiKey) {
      return json(503, { detail: 'Proxy sem configuração.', request_id: '' });
    }

    const raw = await request.text();
    if (raw.length > MAX_BODY_BYTES) {
      return json(422, { detail: 'Entrada inválida.', request_id: '' });
    }
    let input: { top_n?: unknown; use_llm?: unknown };
    try {
      input = raw ? JSON.parse(raw) : {};
    } catch {
      return json(422, { detail: 'Entrada inválida.', request_id: '' });
    }

    // Repassa só os campos do contrato; a API valida tipos e limites (422).
    const body: Record<string, unknown> = {};
    if (input.top_n !== undefined) body.top_n = input.top_n;
    // O proxy é público: sem PROXY_ALLOW_LLM=true, força o modo determinístico.
    body.use_llm = process.env.PROXY_ALLOW_LLM === 'true' && input.use_llm === true;

    try {
      const upstream = await fetch(`${apiUrl}/analisar`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-API-Key': apiKey },
        body: JSON.stringify(body),
        signal: AbortSignal.timeout(UPSTREAM_TIMEOUT_MS),
      });
      const requestId = upstream.headers.get('X-Request-ID') ?? '';
      return new Response(await upstream.text(), {
        status: upstream.status,
        headers: { 'Content-Type': 'application/json', 'Cache-Control': 'no-store', 'X-Request-ID': requestId },
      });
    } catch {
      return json(502, { detail: 'A API não respondeu.', request_id: '' });
    }
  },
};
```

`api/health.ts`:

```ts
export default {
  async fetch(): Promise<Response> {
    const apiUrl = process.env.API_URL?.replace(/\/+$/, '');
    if (!apiUrl) return new Response(JSON.stringify({ status: 'sem-configuracao' }), { status: 503 });
    try {
      const upstream = await fetch(`${apiUrl}/health`, { signal: AbortSignal.timeout(90_000) });
      return new Response(await upstream.text(), {
        status: upstream.status,
        headers: { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' },
      });
    } catch {
      return new Response(JSON.stringify({ status: 'indisponivel' }), { status: 502 });
    }
  },
};
```

Para testar localmente, rode `vercel dev` com `API_URL` e `API_ACCESS_KEY` num `.env.local`, que deve ficar fora do Git. O servidor do Vite sozinho não executa a pasta `api/`.
