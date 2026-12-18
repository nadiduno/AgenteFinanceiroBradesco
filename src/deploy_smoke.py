"""Smoke test de uma instância publicada da API (CI com Docker e deploy no Render).

Só usa a biblioteca padrão, para rodar no runner sem instalar dependências:

    python3 src/deploy_smoke.py --url https://servico.onrender.com --commit <sha>

Verifica, nesta ordem:
1. `/health` responde 200 com `{"status": "ok"}`. Erros de rede e 5xx são
   tolerados até o prazo, porque o plano gratuito do Render "acorda" em ~1 min
   e a versão anterior continua no ar enquanto a nova é construída.
2. Com `--commit`, espera o cabeçalho `X-App-Version` igual ao commit
   esperado. Sem o cabeçalho, segue com aviso: não dá para confirmar a versão.
3. `POST /analisar` sem chave responde 401 (autenticação ativa).
4. Com a variável `SMOKE_API_KEY`, gera um relatório determinístico com
   `top_n=3` e confere os 3 casos e `degradado=false`.

A URL e a chave nunca são impressas.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field

VERSION_HEADER = 'x-app-version'


@dataclass(frozen=True)
class HttpResult:
    status: int
    headers: dict[str, str] = field(default_factory=dict)
    body: bytes = b''

    def json(self) -> object:
        return json.loads(self.body.decode('utf-8'))


Fetch = Callable[..., HttpResult]


class SmokeTestError(RuntimeError):
    pass


def http_request(
    method: str, url: str, *, headers: dict[str, str] | None = None,
    body: bytes | None = None, timeout: float = 30,
) -> HttpResult:
    """Faz a requisição e devolve status, cabeçalhos (minúsculos) e corpo, inclusive em 4xx/5xx."""
    request = urllib.request.Request(url, data=body, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 - URL do operador
            return HttpResult(
                response.status, {k.lower(): v for k, v in response.headers.items()}, response.read(),
            )
    except urllib.error.HTTPError as error:
        return HttpResult(error.code, {k.lower(): v for k, v in error.headers.items()}, error.read())


def _same_commit(reported: str, expected: str) -> bool:
    reported, expected = reported.strip().lower(), expected.strip().lower()
    return bool(reported) and (reported.startswith(expected) or expected.startswith(reported))


def wait_for_health(
    base_url: str, *, expected_commit: str | None = None, timeout: float = 900, interval: float = 15,
    fetch: Fetch = http_request, sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> str:
    """Espera o `/health` ficar saudável (e na versão esperada). Devolve uma mensagem de status."""
    deadline = clock() + timeout
    last = 'sem resposta'
    while True:
        try:
            result = fetch('GET', f'{base_url}/health', timeout=30)
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as error:
            last = f'erro de rede ({type(error).__name__})'
        else:
            healthy = result.status == 200 and _json_or_none(result) == {'status': 'ok'}
            reported = result.headers.get(VERSION_HEADER, '').strip()
            if not healthy:
                last = f'HTTP {result.status}'
            elif expected_commit and reported and not _same_commit(reported, expected_commit):
                last = f'versão publicada {reported[:12]} diferente da esperada {expected_commit[:12]}'
            elif expected_commit and not reported:
                return 'saudável; aviso: a API não expõe X-App-Version, versão não confirmada'
            elif expected_commit:
                return f'saudável na versão {reported[:12]}'
            else:
                return 'saudável'
        if clock() + interval > deadline:
            raise SmokeTestError(f'/health não ficou pronto em {timeout:.0f} s: {last}')
        sleep(interval)


def _json_or_none(result: HttpResult) -> object:
    try:
        return result.json()
    except (ValueError, UnicodeDecodeError):
        return None


def check_auth_required(base_url: str, *, fetch: Fetch = http_request) -> None:
    result = fetch(
        'POST', f'{base_url}/analisar', headers={'Content-Type': 'application/json'},
        body=b'{"top_n": 1}', timeout=60,
    )
    if result.status != 401:
        raise SmokeTestError(f'/analisar sem chave deveria responder 401, respondeu {result.status}')


def check_report(base_url: str, api_key: str, *, top_n: int = 3, fetch: Fetch = http_request) -> None:
    result = fetch(
        'POST', f'{base_url}/analisar',
        headers={'Content-Type': 'application/json', 'X-API-Key': api_key},
        body=json.dumps({'top_n': top_n}).encode('utf-8'), timeout=120,
    )
    if result.status != 200:
        raise SmokeTestError(f'/analisar com chave respondeu {result.status}')
    report = _json_or_none(result)
    if not isinstance(report, dict) or not isinstance(report.get('casos'), list):
        raise SmokeTestError('/analisar devolveu um corpo fora do contrato')
    if [case.get('posicao') for case in report['casos']] != list(range(1, top_n + 1)):
        raise SmokeTestError(f'/analisar deveria devolver {top_n} casos em ordem')
    if report.get('degradado') is not False:
        raise SmokeTestError('/analisar determinístico não deveria vir degradado')


def run(
    base_url: str, *, expected_commit: str | None, api_key: str | None, timeout: float, interval: float,
    fetch: Fetch = http_request, sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic, out: Callable[[str], None] = print,
) -> None:
    base_url = base_url.strip().rstrip('/')
    if not base_url.startswith(('http://', 'https://')):
        raise SmokeTestError('a URL base deve começar com http:// ou https://')
    out('health: ' + wait_for_health(
        base_url, expected_commit=expected_commit, timeout=timeout, interval=interval,
        fetch=fetch, sleep=sleep, clock=clock,
    ))
    check_auth_required(base_url, fetch=fetch)
    out('autenticação: /analisar sem chave responde 401')
    if api_key:
        check_report(base_url, api_key, fetch=fetch)
        out('relatório: top-3 determinístico válido')
    else:
        out('relatório: pulado (SMOKE_API_KEY não definida)')


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description='Smoke test da API publicada.')
    parser.add_argument('--url', default=os.environ.get('SMOKE_BASE_URL', ''), help='URL base (ou SMOKE_BASE_URL)')
    parser.add_argument('--commit', default=None, help='commit esperado no cabeçalho X-App-Version')
    parser.add_argument('--timeout', type=float, default=900, help='prazo total para o /health, em segundos')
    parser.add_argument('--interval', type=float, default=15, help='intervalo entre tentativas, em segundos')
    args = parser.parse_args(argv)
    try:
        run(
            args.url, expected_commit=args.commit, api_key=os.environ.get('SMOKE_API_KEY') or None,
            timeout=args.timeout, interval=args.interval,
        )
    except SmokeTestError as error:
        print(f'smoke test falhou: {error}', file=sys.stderr)
        return 1
    print('smoke test ok')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
