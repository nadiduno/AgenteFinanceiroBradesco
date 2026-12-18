import json
import os
import unittest
from unittest.mock import Mock, patch

from crewai.llms.providers.gemini.completion import GeminiCompletion
from pydantic import SecretStr
from support import SyntheticDatabaseEnvironment, synthetic_database

from src.config import load_settings
from src.crew import main as crew_main
from src.crew.llm import ReviewGeminiCompletion
from src.crew.providers import (
    FakeLLMProvider,
    GeminiProvider,
    LLMProvider,
    TokenUsage,
    factual_writer_response,
    read_token_usage,
)
from src.crew.tools import _get_numeric_top_ten, build_deterministic_report
from src.observability import RunRecord, estimate_cost, guardrail_outcome, log_run, track_run

_DATABASE = SyntheticDatabaseEnvironment()


def setUpModule():
    _DATABASE.start()


def tearDownModule():
    _DATABASE.stop()


def settings(**values):
    with patch('src.config.ENV_FILE', None), patch.dict(os.environ, values, clear=True):
        return load_settings()


class ProviderTests(unittest.TestCase):
    def test_gemini_provider_validates_configuration_with_clear_messages(self):
        cases = (
            ({}, 'LLM_MODEL'),
            ({'LLM_MODEL': 'gemini/modelo'}, 'GEMINI_API_KEY'),
            ({'LLM_MODEL': 'openai/modelo', 'GEMINI_API_KEY': 'x'}, 'prefixo gemini/'),
        )
        for values, message in cases:
            with self.subTest(values=values), self.assertRaisesRegex(RuntimeError, message):
                GeminiProvider.from_settings(settings(**values))

    def test_gemini_provider_passes_key_explicitly_and_disables_sdk_retries(self):
        provider = GeminiProvider.from_settings(
            settings(LLM_MODEL='gemini/modelo-simulado', GEMINI_API_KEY='placeholder-de-teste'),
        )
        self.assertIsInstance(provider, LLMProvider)
        self.assertEqual((provider.name, provider.model), ('gemini', 'modelo-simulado'))
        guard = Mock()
        with patch.object(GeminiCompletion, '_initialize_client', return_value=Mock()):
            llm = provider.create_llm(timeout=12, call_guard=guard)
        self.assertIsInstance(llm, ReviewGeminiCompletion)
        self.assertEqual(llm.api_key, 'placeholder-de-teste')
        self.assertEqual(llm.client_params['http_options'].timeout, 12_000)
        self.assertEqual(llm.client_params['http_options'].retry_options.attempts, 1)
        self.assertIs(llm._call_guard, guard)
        self.assertNotIn('placeholder-de-teste', repr(provider.__dict__))

    def test_fake_provider_is_deterministic_and_counts_tokens(self):
        ranking = _get_numeric_top_ten(top_n=2)
        context = crew_main.build_writer_context(ranking)
        messages = [{'role': 'system', 'content': 'instrução'}, {'role': 'user', 'content': context}]
        first = FakeLLMProvider().create_llm()
        second = FakeLLMProvider().create_llm()
        self.assertEqual(first.call(messages), second.call(messages))
        self.assertEqual(json.loads(first.call(messages)), build_deterministic_report(ranking))
        usage = read_token_usage(first)
        self.assertEqual(first.get_token_usage_summary().successful_requests, 2)
        self.assertEqual(usage.total_tokens, usage.prompt_tokens + usage.completion_tokens)
        self.assertGreater(usage.prompt_tokens, usage.completion_tokens)
        self.assertEqual(json.loads(factual_writer_response(context)), build_deterministic_report(ranking))

    def test_fake_provider_runs_guard_and_repeats_last_responder(self):
        guard = Mock()
        llm = FakeLLMProvider([lambda _m: 'a', lambda _m: 'b'], model='fake-x').create_llm(call_guard=guard)
        self.assertEqual([llm.call('m') for _ in range(3)], ['a', 'b', 'b'])
        self.assertEqual(guard.call_count, 3)
        self.assertEqual(llm.model, 'fake-x')

    def test_read_token_usage_tolerates_objects_without_counts(self):
        self.assertEqual(read_token_usage(object()), TokenUsage())
        self.assertEqual(read_token_usage(Mock()), TokenUsage())
        broken = Mock()
        broken.get_token_usage_summary.side_effect = RuntimeError
        self.assertEqual(read_token_usage(broken), TokenUsage())


class ObservabilityTests(unittest.TestCase):
    def test_cost_requires_both_prices(self):
        usage = TokenUsage(1_000_000, 500_000)
        self.assertIsNone(estimate_cost(usage, None, 2.0))
        self.assertEqual(estimate_cost(usage, 0.5, 2.0), 1.5)

    def test_guardrail_outcome(self):
        self.assertEqual(guardrail_outcome({'degradado': True}, 2), 'fallback')
        self.assertEqual(guardrail_outcome({'degradado': False}, 1), 'aprovado')
        self.assertEqual(guardrail_outcome({'degradado': False}, 2), 'corrigido')

    def test_track_run_logs_one_json_line_with_error_type_only(self):
        record = RunRecord(request_id='abc', modo='llm', provedor='fake', modelo='m', top_n=3)
        with self.assertLogs('src.observability', level='INFO') as logs:
            with self.assertRaises(ValueError), track_run(record):
                raise ValueError('segredo-no-erro')
        payload = json.loads(logs.records[0].getMessage())
        self.assertEqual(payload['status'], 'erro')
        self.assertEqual(payload['erro'], 'ValueError')
        self.assertGreaterEqual(payload['latencia_ms'], 0)
        self.assertNotIn('segredo', logs.output[0])

    def test_log_run_has_stable_schema(self):
        with self.assertLogs('src.observability', level='INFO') as logs:
            log_run(RunRecord(request_id='r', modo='deterministico', provedor='nenhum', modelo='nenhum', top_n=1))
        self.assertEqual(set(json.loads(logs.records[0].getMessage())), {
            'request_id', 'modo', 'provedor', 'modelo', 'top_n', 'latencia_ms', 'tokens_entrada',
            'tokens_saida', 'tokens_total', 'custo_estimado_usd', 'guardrails', 'tentativas_redator',
            'degradado', 'status', 'erro', 'evento',
        })


class RunLoggingIntegrationTests(unittest.TestCase):
    """Execução real simulada: crew, MCP e Redator mockados; provedor fake."""

    def run_report(self, writer_outputs, env=None):
        import crewai
        from crewai_tools.adapters import mcp_adapter

        ranking = _get_numeric_top_ten(top_n=2)
        analyst, scientist, writer = Mock(), Mock(), Mock()
        writer.execute_task.side_effect = writer_outputs(ranking)
        adapter = Mock()
        adapter.__enter__ = Mock(return_value=[])
        adapter.__exit__ = Mock(return_value=False)
        provider = FakeLLMProvider()
        with (
            patch.dict(os.environ, env or {}),
            patch.object(crew_main, 'create_numeric_ranking_tool') as tool,
            patch.object(crewai, 'Agent', side_effect=[analyst, scientist, writer]),
            patch.object(crewai, 'Crew'),
            patch.object(crewai, 'Task', side_effect=lambda **kwargs: Mock(**kwargs)),
            patch.object(mcp_adapter, 'MCPServerAdapter', return_value=adapter),
            self.assertLogs('src.observability', level='INFO') as logs,
        ):
            tool.return_value.run.return_value = json.dumps(ranking)
            report, _ = crew_main._run_real_report(
                top_n=2, db_path=synthetic_database(), call_guard=Mock(), timeout=5,
                provider=provider,
            )
        return report, json.loads(logs.records[-1].getMessage())

    def test_successful_run_logs_provider_guardrails_and_cost(self):
        def outputs(ranking):
            return [json.dumps(build_deterministic_report(ranking), ensure_ascii=False)]

        report, payload = self.run_report(
            outputs, {'LLM_PRICE_INPUT_PER_MTOK': '1', 'LLM_PRICE_OUTPUT_PER_MTOK': '2'},
        )
        self.assertFalse(report['degradado'])
        self.assertEqual(payload['provedor'], 'fake')
        self.assertEqual(payload['modelo'], 'fake-deterministico')
        self.assertEqual(payload['guardrails'], 'aprovado')
        self.assertEqual(payload['tentativas_redator'], 1)
        self.assertEqual(payload['status'], 'sucesso')
        self.assertIsNotNone(payload['custo_estimado_usd'])

    def test_degraded_run_is_logged_as_fallback(self):
        report, payload = self.run_report(lambda _ranking: ['não é json', 'ainda não'])
        self.assertTrue(report['degradado'])
        self.assertEqual(payload['guardrails'], 'fallback')
        self.assertTrue(payload['degradado'])
        self.assertEqual(payload['tentativas_redator'], 2)
        self.assertIsNone(payload['custo_estimado_usd'])

    def test_gemini_provider_secret_is_not_logged(self):
        provider = GeminiProvider('modelo', SecretStr('chave-ultrassecreta'))
        record = RunRecord(request_id='r', modo='llm', provedor=provider.name, modelo=provider.model, top_n=1)
        with self.assertLogs('src.observability', level='INFO') as logs:
            log_run(record)
        self.assertNotIn('ultrassecreta', logs.output[0])


if __name__ == '__main__':
    unittest.main()
