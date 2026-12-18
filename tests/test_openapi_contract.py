"""Teste de contrato: docs/openapi.json é o contrato que a UI (Lovable/Vercel) consome."""

import json
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from src.api.app import Settings, create_app
from src.api.openapi_export import OPENAPI_PATH, build_openapi, main, render
from src.crew.schemas import ExecutiveReport
from tests.support import SyntheticDatabaseEnvironment, synthetic_database

ENVIRONMENT = SyntheticDatabaseEnvironment()


def setUpModule():
    ENVIRONMENT.start()


def tearDownModule():
    ENVIRONMENT.stop()


class OpenAPIContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.committed = json.loads(OPENAPI_PATH.read_text(encoding='utf-8'))

    def test_committed_contract_matches_the_application(self):
        self.assertEqual(
            self.committed, build_openapi(),
            'docs/openapi.json desatualizado: rode python -m src.api.openapi_export',
        )

    def test_contract_exposes_only_the_public_routes(self):
        self.assertEqual(set(self.committed['paths']), {'/health', '/analisar'})
        self.assertEqual(set(self.committed['paths']['/health']), {'get'})
        self.assertEqual(set(self.committed['paths']['/analisar']), {'post'})
        self.assertIn('educacional', self.committed['info']['description'])
        self.assertIn('não é produto oficial do Bradesco', self.committed['info']['description'])

    def test_analysis_requires_api_key_header_and_health_is_public(self):
        scheme = self.committed['components']['securitySchemes']['ChaveDeAcesso']
        self.assertEqual((scheme['type'], scheme['in'], scheme['name']), ('apiKey', 'header', 'X-API-Key'))
        self.assertEqual(self.committed['paths']['/analisar']['post']['security'], [{'ChaveDeAcesso': []}])
        self.assertNotIn('security', self.committed['paths']['/health']['get'])

    def test_request_schema_is_strict_and_bounded(self):
        schema = self.committed['components']['schemas']['AnalysisInput']
        self.assertFalse(schema['additionalProperties'])
        self.assertEqual(set(schema['properties']), {'top_n', 'use_llm'})
        top_n = schema['properties']['top_n']
        self.assertEqual((top_n['minimum'], top_n['maximum'], top_n['default']), (1, 20, 10))
        self.assertIs(schema['properties']['use_llm']['default'], False)

    def test_response_and_error_schemas(self):
        responses = self.committed['paths']['/analisar']['post']['responses']
        self.assertEqual(
            responses['200']['content']['application/json']['schema'], {'$ref': '#/components/schemas/ExecutiveReport'},
        )
        for status in ('401', '403', '422', '429', '500', '503', '504'):
            with self.subTest(status=status):
                self.assertEqual(
                    responses[status]['content']['application/json']['schema'],
                    {'$ref': '#/components/schemas/ErrorResponse'},
                )
        self.assertEqual(
            set(self.committed['components']['schemas']['ErrorResponse']['required']), {'detail', 'request_id'},
        )
        report = self.committed['components']['schemas']['ExecutiveReport']
        self.assertEqual(set(report['properties']), set(ExecutiveReport.model_fields))
        self.assertTrue(set(report['required']) <= set(report['properties']))
        self.assertIn('casos', report['required'])

    def test_live_responses_follow_the_contract(self):
        settings = Settings(
            api_access_key='chave-contrato', cors_origins=(), allow_llm=False, db_path=synthetic_database(),
        )
        with TestClient(create_app(settings)) as client:
            health = client.get('/health')
            report = client.post('/analisar', json={'top_n': 2}, headers={'X-API-Key': 'chave-contrato'})
            invalid = client.post('/analisar', json={'top_n': 0}, headers={'X-API-Key': 'chave-contrato'})
            unauthorized = client.post('/analisar', json={})
        self.assertEqual(health.json(), {'status': 'ok'})
        report_schema = self.committed['components']['schemas']['ExecutiveReport']
        self.assertEqual(set(report.json()), set(report_schema['properties']))
        ExecutiveReport.model_validate(report.json())
        for response, status in ((invalid, 422), (unauthorized, 401)):
            with self.subTest(status=status):
                self.assertEqual(response.status_code, status)
                self.assertEqual(set(response.json()), {'detail', 'request_id'})

    def test_export_cli_writes_and_checks(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / 'openapi.json'
            self.assertEqual(main(['--check', '--output', str(target)]), 1)
            self.assertEqual(main(['--output', str(target)]), 0)
            self.assertEqual(target.read_text(encoding='utf-8'), render(build_openapi()))
            self.assertEqual(main(['--check', '--output', str(target)]), 0)
