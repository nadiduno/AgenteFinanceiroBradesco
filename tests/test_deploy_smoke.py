"""Smoke test de deploy: lógica de espera, versão e checagens, sem rede real (exceto um servidor local)."""

import io
import json
import threading
import unittest
import urllib.error
from contextlib import redirect_stderr, redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

from src import deploy_smoke
from src.deploy_smoke import HttpResult, SmokeTestError, check_auth_required, check_report, run, wait_for_health

SHA = '0123456789abcdef0123456789abcdef01234567'
HEALTHY = HttpResult(200, {}, b'{"status": "ok"}')


def healthy(version=None):
    return HttpResult(200, {'x-app-version': version} if version else {}, b'{"status": "ok"}')


def report(count=3, degradado=False):
    body = {'casos': [{'posicao': i} for i in range(1, count + 1)], 'degradado': degradado}
    return HttpResult(200, {}, json.dumps(body).encode())


class FakeClock:
    def __init__(self):
        self.now = 0.0
        self.sleeps = []

    def clock(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds


class ScriptedFetch:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = []

    def __call__(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        item = self.responses.pop(0) if len(self.responses) > 1 else self.responses[0]
        if isinstance(item, Exception):
            raise item
        return item


class WaitForHealthTests(unittest.TestCase):
    def wait(self, fetch, **kwargs):
        clock = FakeClock()
        kwargs.setdefault('timeout', 60)
        kwargs.setdefault('interval', 10)
        message = wait_for_health('https://api', fetch=fetch, sleep=clock.sleep, clock=clock.clock, **kwargs)
        return message, clock

    def test_tolerates_cold_start_errors_until_healthy(self):
        fetch = ScriptedFetch(
            urllib.error.URLError('recusada'), TimeoutError(), HttpResult(502), HttpResult(200, {}, b'nao-json'),
            HEALTHY,
        )
        message, clock = self.wait(fetch)
        self.assertEqual(message, 'saudável')
        self.assertEqual(clock.sleeps, [10, 10, 10, 10])
        self.assertEqual(fetch.calls[0][:2], ('GET', 'https://api/health'))

    def test_waits_for_expected_commit_while_old_version_serves(self):
        fetch = ScriptedFetch(healthy('ffffffffffff'), healthy(SHA))
        message, clock = self.wait(fetch, expected_commit=SHA)
        self.assertEqual(message, 'saudável na versão 0123456789ab')
        self.assertEqual(len(clock.sleeps), 1)

    def test_short_and_long_commit_forms_match(self):
        message, _ = self.wait(ScriptedFetch(healthy(SHA[:7].upper())), expected_commit=SHA)
        self.assertIn('saudável na versão', message)

    def test_missing_version_header_is_accepted_with_warning(self):
        message, _ = self.wait(ScriptedFetch(HEALTHY), expected_commit=SHA)
        self.assertIn('versão não confirmada', message)

    def test_times_out_with_last_reason(self):
        with self.assertRaisesRegex(SmokeTestError, 'diferente da esperada'):
            self.wait(ScriptedFetch(healthy('ffffffffffff')), expected_commit=SHA, timeout=30)
        with self.assertRaisesRegex(SmokeTestError, r'HTTP 503'):
            self.wait(ScriptedFetch(HttpResult(503)), timeout=30)


class EndpointChecksTests(unittest.TestCase):
    def test_auth_must_be_enforced(self):
        fetch = ScriptedFetch(HttpResult(401))
        check_auth_required('https://api', fetch=fetch)
        method, url, kwargs = fetch.calls[0]
        self.assertEqual((method, url), ('POST', 'https://api/analisar'))
        self.assertNotIn('X-API-Key', kwargs['headers'])
        with self.assertRaisesRegex(SmokeTestError, '401'):
            check_auth_required('https://api', fetch=ScriptedFetch(HttpResult(200)))

    def test_report_is_validated(self):
        fetch = ScriptedFetch(report())
        check_report('https://api', 'chave', fetch=fetch)
        self.assertEqual(fetch.calls[0][2]['headers']['X-API-Key'], 'chave')
        self.assertEqual(json.loads(fetch.calls[0][2]['body']), {'top_n': 3})
        for response, reason in (
            (HttpResult(500), 'respondeu 500'), (HttpResult(200, {}, b'[]'), 'fora do contrato'),
            (report(count=2), '3 casos'), (report(degradado=True), 'degradado'),
        ):
            with self.subTest(reason=reason), self.assertRaisesRegex(SmokeTestError, reason):
                check_report('https://api', 'chave', fetch=ScriptedFetch(response))


class RunAndMainTests(unittest.TestCase):
    def run_smoke(self, fetch, api_key=None, url='https://api/'):
        lines = []
        clock = FakeClock()
        run(
            url, expected_commit=SHA, api_key=api_key, timeout=30, interval=5,
            fetch=fetch, sleep=clock.sleep, clock=clock.clock, out=lines.append,
        )
        return lines

    def test_full_run_never_prints_url_or_key(self):
        lines = self.run_smoke(ScriptedFetch(healthy(SHA), HttpResult(401), report()), api_key='chave-secreta')
        self.assertEqual(len(lines), 3)
        self.assertTrue(all('https://api' not in line and 'chave-secreta' not in line for line in lines))
        self.assertIn('pulado', self.run_smoke(ScriptedFetch(healthy(SHA), HttpResult(401)))[-1])

    def test_rejects_url_without_scheme(self):
        with self.assertRaisesRegex(SmokeTestError, 'http'):
            self.run_smoke(ScriptedFetch(HEALTHY), url='api.onrender.com')

    def test_main_reports_success_and_failure(self):
        with patch.object(deploy_smoke, 'run') as fake_run, redirect_stdout(io.StringIO()) as out:
            self.assertEqual(deploy_smoke.main(['--url', 'https://api', '--commit', SHA]), 0)
        self.assertEqual(fake_run.call_args.kwargs['expected_commit'], SHA)
        self.assertIn('smoke test ok', out.getvalue())
        with (
            patch.object(deploy_smoke, 'run', side_effect=SmokeTestError('motivo')),
            redirect_stderr(io.StringIO()) as err,
        ):
            self.assertEqual(deploy_smoke.main(['--url', 'https://api']), 1)
        self.assertIn('motivo', err.getvalue())


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.reply(200, b'{"status": "ok"}', {'X-App-Version': SHA})

    def do_POST(self):
        self.rfile.read(int(self.headers.get('Content-Length', 0)))
        self.reply(401, b'{"detail": "Nao autorizado."}', {})

    def reply(self, status, body, headers):
        self.send_response(status)
        for name, value in headers.items():
            self.send_header(name, value)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class RealHttpTests(unittest.TestCase):
    def test_http_request_returns_errors_as_results(self):
        server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        base = f'http://127.0.0.1:{server.server_address[1]}'
        lines = []
        run(base, expected_commit=SHA, api_key=None, timeout=5, interval=1, out=lines.append)
        self.assertIn('saudável na versão', lines[0])
        result = deploy_smoke.http_request('POST', f'{base}/analisar', body=b'{}')
        self.assertEqual(result.status, 401)
