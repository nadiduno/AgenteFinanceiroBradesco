"""Ensaio do orquestrador real: CrewAI (Agent, Task, Crew) e servidor MCP reais.

Só o provedor é trocado por um LLM fake compatível com `BaseLLM` do CrewAI,
sem rede. Garante que a integração usada na execução real funciona de ponta a
ponta e respeita o teto de chamadas por execução.
"""

import json
import os
import unittest
from unittest.mock import patch

from crewai.llms.base_llm import BaseLLM
from support import SyntheticDatabaseEnvironment

from src.crew import main as crew_main
from src.crew.fidelity import factual_fidelity
from src.crew.providers import FAITHFUL_NARRATIVE, LLMProvider
from src.crew.tools import _get_numeric_top_ten

_DATABASE = SyntheticDatabaseEnvironment()


def setUpModule():
    _DATABASE.start()


def tearDownModule():
    _DATABASE.stop()


class RehearsalLLM(BaseLLM):
    """Responde como agente ReAct concluído; no Redator, devolve a narrativa fiel."""

    def call(self, messages, tools=None, callbacks=None, available_functions=None,
             from_task=None, from_agent=None, response_model=None):
        guard = getattr(self, '_ensaio_guard', None)
        if guard is not None:
            guard()
        text = messages if isinstance(messages, str) else json.dumps(messages, ensure_ascii=False)
        if 'casos_top_k' in text:
            return json.dumps(FAITHFUL_NARRATIVE, ensure_ascii=False)
        return 'Thought: concluído\nFinal Answer: resumo curto sem fatos novos.'

    def supports_function_calling(self):
        return False


class RehearsalProvider(LLMProvider):
    name = 'ensaio'
    model = 'ensaio-offline'

    def create_llm(self, timeout=60, call_guard=None, retry_transient=False):
        llm = RehearsalLLM(model=self.model)
        object.__setattr__(llm, '_ensaio_guard', call_guard)
        return llm


class CrewRehearsalTests(unittest.TestCase):
    def run_rehearsal(self, **env):
        with (
            patch.dict(os.environ, {'CREWAI_TELEMETRY_DISABLED': 'true', 'OTEL_SDK_DISABLED': 'true', **env}),
            self.assertLogs('src.observability', level='INFO') as logs,
        ):
            try:
                result = crew_main._run_real_report(provider=RehearsalProvider())
            except Exception as error:  # noqa: BLE001 - o teste inspeciona o log mesmo em falha
                result = error
        return result, json.loads(logs.records[-1].getMessage())

    def test_real_crew_and_mcp_produce_faithful_report_within_call_budget(self):
        (report, audit), payload = self.run_rehearsal()
        self.assertFalse(report['degradado'])
        self.assertTrue(factual_fidelity(report, _get_numeric_top_ten())['fiel'])
        self.assertEqual(audit['ids_verificados'], 10)
        self.assertEqual(payload['status'], 'sucesso')
        self.assertEqual(payload['guardrails'], 'aprovado')
        # Analista, Cientista e uma chamada direta do Redator.
        self.assertEqual(payload['chamadas_llm'], 3)

    def test_call_budget_interrupts_the_real_crew(self):
        error, payload = self.run_rehearsal(LLM_MAX_CALLS_PER_RUN='1')
        self.assertIsInstance(error, Exception)
        self.assertEqual(payload['status'], 'erro')
        self.assertEqual(payload['chamadas_llm'], 1)


if __name__ == '__main__':
    unittest.main()
