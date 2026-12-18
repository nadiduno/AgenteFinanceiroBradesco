"""Sobe a API com Uvicorn real, em modo determinístico, e chama /health e /analisar.

Usa a base sintética temporária dos testes, uma chave efêmera mantida só em
memória e porta livre em 127.0.0.1. Nenhum provedor de LLM é chamado.
"""

import os
import secrets
import socket
import subprocess
import sys
import time
import unittest

import httpx
from support import synthetic_database

from src.config import PROJECT_ROOT
from src.crew.schemas import ExecutiveReport

STARTUP_TIMEOUT_SECONDS = 120


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


class APIEndToEndTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.api_key = secrets.token_urlsafe(32)
        cls.base_url = f'http://127.0.0.1:{_free_port()}'
        environment = {
            **os.environ,
            'DATABASE_URL': f'sqlite:///{synthetic_database().as_posix()}',
            'API_ACCESS_KEY': cls.api_key,
            'GEMINI_API_KEY': '',
            'LLM_MODEL': '',
            'ALLOW_LLM': 'false',
            'USE_TEXT_FEATURES': 'false',
            'CORS_ORIGINS': '[]',
            'PYTHONIOENCODING': 'utf-8',
        }
        port = cls.base_url.rsplit(':', 1)[1]
        cls.server = subprocess.Popen(
            [sys.executable, '-m', 'uvicorn', 'src.api.app:app', '--host', '127.0.0.1', '--port', port],
            cwd=PROJECT_ROOT, env=environment,
            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True, encoding='utf-8',
        )
        cls.client = httpx.Client(base_url=cls.base_url, timeout=60)
        deadline = time.monotonic() + STARTUP_TIMEOUT_SECONDS
        while time.monotonic() < deadline:
            if cls.server.poll() is not None:
                raise RuntimeError('Servidor encerrou na inicialização:\n' + cls.server.stderr.read())
            try:
                if cls.client.get('/health').status_code == 200:
                    return
            except httpx.TransportError:
                time.sleep(0.5)
        cls.tearDownClass()
        raise RuntimeError('Servidor não respondeu /health a tempo.')

    @classmethod
    def tearDownClass(cls):
        cls.client.close()
        if cls.server.poll() is None:
            cls.server.terminate()
            try:
                cls.server.wait(timeout=15)
            except subprocess.TimeoutExpired:
                cls.server.kill()
                cls.server.wait()
        cls.server.stderr.close()

    def test_health_is_public(self):
        response = self.client.get('/health')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {'status': 'ok'})
        self.assertEqual(len(response.headers['X-Request-ID']), 32)

    def test_analysis_requires_key(self):
        self.assertEqual(self.client.post('/analisar', json={}).status_code, 401)
        wrong = {'X-API-Key': 'incorreta'}
        self.assertEqual(self.client.post('/analisar', json={}, headers=wrong).status_code, 401)

    def test_deterministic_analysis_returns_validated_report(self):
        response = self.client.post('/analisar', json={'top_n': 3}, headers={'X-API-Key': self.api_key})
        self.assertEqual(response.status_code, 200, response.text)
        report = ExecutiveReport.model_validate(response.json())
        self.assertEqual([case.posicao for case in report.casos], [1, 2, 3])
        self.assertFalse(report.degradado)

    def test_llm_opt_in_is_refused_when_disabled(self):
        response = self.client.post(
            '/analisar', json={'top_n': 1, 'use_llm': True}, headers={'X-API-Key': self.api_key},
        )
        self.assertEqual(response.status_code, 403)


if __name__ == '__main__':
    unittest.main()
