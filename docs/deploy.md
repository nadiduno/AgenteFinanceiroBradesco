# Deploy: Render (API) + Vercel (UI)

> Projeto educacional (bootcamp DIO), dados 100% sintéticos. Não é produto oficial do Bradesco.

## Fluxo

```mermaid
flowchart LR
    PR[PR] -->|merge| M[push na main]
    M --> CI["CI: ruff, mypy, pytest,<br/>build Docker + smoke"]
    CI -->|verde| D["Deploy: hook do Render<br/>com ref=commit"]
    D --> S["Smoke na URL pública:<br/>/health na versão certa + 401"]
```

- **`render.yaml`** (Blueprint) descreve o web service Docker no plano gratuito, com health check em `/health`, `autoDeployTrigger: 'off'` e variáveis declaradas sem valor (`sync: false`).
- **`.github/workflows/deploy.yml`** roda quando o CI termina verde num push na `main`. Ele chama o deploy hook com `ref=<commit testado>`, para publicar exatamente o commit que passou no CI. Depois roda `src/deploy_smoke.py` contra a URL pública. O smoke test espera o `/health` responder com o cabeçalho `X-App-Version` igual a esse commit; o Render define `RENDER_GIT_COMMIT` e a API devolve esse valor nesse cabeçalho. Também confere que `/analisar` sem chave responde 401. O prazo é de 20 min, para cobrir o build da imagem e o tempo que o plano gratuito leva para acordar.
- O workflow também pode ser disparado manualmente (Actions → Deploy → Run workflow).

## Checklist do painel (uma vez)

Nenhum destes passos exige colar chaves em arquivos do repositório.

### 1. Render: criar o serviço pelo Blueprint
- [ ] Render → **New → Blueprint** → conectar o repositório `AgenteFinanceiroBradesco` (branch `main`).
- [ ] Na criação, preencher as variáveis `sync: false`:
  - `API_ACCESS_KEY`: gere uma chave longa e aleatória, por exemplo com `python -c "import secrets; print(secrets.token_urlsafe(32))"`. Ela deve ser diferente da chave do Gemini.
  - `ALLOW_LLM`: `false`. É obrigatório escrever `true` ou `false`: com o campo vazio a API não sobe, porque a configuração exige um valor explícito.
  - `CORS_ORIGINS`: `["https://<seu-app>.vercel.app"]` (passo 4). Se o domínio ainda não existir, use `[]`.
  - `LLM_MODEL`: `gemini/gemini-3.8-flash`, ou deixe vazio enquanto `ALLOW_LLM=false`.
  - `GEMINI_API_KEY`: deixe vazio enquanto `ALLOW_LLM=false`.
- [ ] Aguarde o primeiro deploy e abra `https://<serviço>.onrender.com/health`. A resposta esperada é `{"status":"ok"}`.
- [ ] Em **Settings → Deploy Hook**, copie a URL do hook. Ela é secreta: quem a tem consegue disparar deploys.

### 2. GitHub: secrets do repositório
Em Settings → Secrets and variables → Actions → **New repository secret**:
- [ ] `RENDER_DEPLOY_HOOK_URL`: a URL do deploy hook (passo 1).
- [ ] `RENDER_API_URL`: `https://<serviço>.onrender.com`, sem barra no final.
- [ ] Opcional: `RENDER_SMOKE_API_KEY`, com o mesmo valor de `API_ACCESS_KEY`. Com ele, o smoke test também gera um relatório determinístico top-3.

### 3. Vercel: publicar a UI do Lovable
- [ ] Gere a UI com o prompt de [`docs/lovable-prompt.md`](lovable-prompt.md) e conecte o Lovable ao GitHub (Lovable → GitHub → Connect). Isso cria o repositório da UI.
- [ ] Adicione `api/analisar.ts` e `api/health.ts` ao repositório da UI. O código está no mesmo documento.
- [ ] Vercel → **Add New → Project** → importe o repositório da UI. A Vercel detecta o Vite automaticamente.
- [ ] Em Settings → Environment Variables (Production e Preview):
  - `VITE_API_URL` = `/api`
  - `API_URL` = `https://<serviço>.onrender.com`
  - `API_ACCESS_KEY` = o mesmo valor do Render. **Nunca** com o prefixo `VITE_`.
  - `PROXY_ALLOW_LLM` = `false`
- [ ] Faça um deploy e anote o domínio `https://<seu-app>.vercel.app`.

### 4. Fechar o circuito
- [ ] No Render, ajuste `CORS_ORIGINS` para `["https://<seu-app>.vercel.app"]` e salve; isso reinicia o serviço. Pelo proxy, as chamadas saem do servidor e não dependem de CORS. Mesmo assim, a lista restringe chamadas diretas de navegador: a API recusa com 403 qualquer `Origin` que não esteja nela.
- [ ] Teste a UI: o primeiro acesso depois de 15 min sem uso leva cerca de 1 min, enquanto o serviço gratuito acorda.
- [ ] Faça um merge na `main` e confira, em Actions, o workflow **Deploy** verde.

## Limites do plano gratuito do Render

Segundo a documentação oficial do Render, consultada em 18/12/2026:
- O serviço para depois de **15 min sem tráfego** e leva **cerca de 1 min** para voltar.
- O limite é de **750 horas por mês** por workspace.
- O sistema de arquivos é efêmero. Isso não afeta o projeto: a base sintética é gerada no build da imagem (semente 42).
- O Render pode reiniciar o serviço a qualquer momento.

## Segurança

- Nenhum segredo fica em `render.yaml`, nos workflows ou no código. Os segredos ficam só nos painéis do Render, do GitHub e da Vercel.
- O GitHub mascara os secrets nos logs, e o smoke test não imprime a URL nem a chave.
- A chave da API nunca chega ao navegador; quem a envia é a Function da Vercel.
- O LLM fica desligado por padrão em duas camadas: `ALLOW_LLM=false` no Render e `PROXY_ALLOW_LLM=false` na Vercel.
