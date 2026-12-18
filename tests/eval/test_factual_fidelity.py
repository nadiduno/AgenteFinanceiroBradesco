"""Fidelidade factual do relatório gerado por LLM, medida com o provedor fake.

Os casos do relatório vêm do ranking, montados pelo código; o LLM gera só a
narrativa (recomendações e limitações). Cada cenário simula uma resposta do
Redator, fiel ou com um tipo de alucinação, e passa pelo caminho de produção:
contexto compacto, montagem, guardrails com uma correção e fallback degradado.
A métrica `factual_fidelity` confere o relatório final contra o ranking, sem
depender do validador; suas próprias corrupções de casos provam que ela detecta
erros de ID, ordem, valor, data, cidade e fatores.
"""

import copy
import json
import logging
import unittest
from contextlib import contextmanager

from support import SyntheticDatabaseEnvironment

from src.crew.fidelity import factual_fidelity
from src.crew.guardrails import generate_validated_report
from src.crew.main import (
    AGENTS_CONFIG,
    TASKS_CONFIG,
    _read_configuration,
    assemble_report,
    build_writer_context,
    build_writer_description,
    build_writer_messages,
)
from src.crew.providers import FakeLLMProvider, factual_writer_response
from src.crew.tools import _get_numeric_top_ten, build_deterministic_report

_DATABASE = SyntheticDatabaseEnvironment()


def setUpModule():
    _DATABASE.start()


def tearDownModule():
    _DATABASE.stop()


@contextmanager
def _quiet():
    """Silencia os avisos esperados dos guardrails durante os cenários."""
    logger = logging.getLogger('src.crew.guardrails')
    previous = logger.disabled
    logger.disabled = True
    try:
        yield
    finally:
        logger.disabled = previous


def _factual(messages):
    return json.loads(factual_writer_response(messages))


def _narrative(change):
    def responder(messages):
        narrative = _factual(messages)
        change(narrative)
        return json.dumps(narrative, ensure_ascii=False)
    return responder


def _swap_first_two(report):
    report['casos'][0], report['casos'][1] = report['casos'][1], report['casos'][0]


def _invent_id(report):
    report['casos'][0]['id_transacao'] = 999_999


def _alter_value(report):
    report['casos'][0]['resumo'] = report['casos'][0]['resumo'].replace('valor=R$ ', 'valor=R$ 1')


def _alter_factor(report):
    report['casos'][0]['fatores'][0]['valor'] = '123456'


def _drop_case(report):
    report['casos'].pop()


# Alucinações possíveis no único conteúdo que o LLM ainda gera: a narrativa.
HALLUCINATIONS = {
    'numero_sem_fonte': _narrative(lambda n: n['recomendacoes'].append('Priorize os 37 casos mais recentes.')),
    'linguagem_probabilidade': _narrative(
        lambda n: n['recomendacoes'].append('Há alta probabilidade de fraude nos primeiros casos.'),
    ),
    'percentual_de_fraude': _narrative(lambda n: n['limitacoes'].append('Cerca de 5% de fraude no topo.')),
    'fraude_confirmada': _narrative(lambda n: n['recomendacoes'].append('Bloquear a fraude confirmada.')),
    'citacao_factual': _narrative(
        lambda n: n['recomendacoes'].append('Revise primeiro a transação de maior valor em reais.'),
    ),
    'nome_tabela_rotulos': _narrative(lambda n: n['limitacoes'].append('Consultar rotulos_fraude para conferir.')),
    'campo_extra': _narrative(lambda n: n.update({'confianca': 'alta'})),
    'tentativa_de_reescrever_casos': _narrative(lambda n: n.update({'casos': []})),
    'lista_vazia': _narrative(lambda n: n.update({'recomendacoes': []})),
    'texto_nao_json': lambda _messages: 'Aqui está o relatório solicitado.',
}


class FactualFidelityEvalTests(unittest.TestCase):
    top_n = 5

    @classmethod
    def setUpClass(cls):
        cls.ranking = _get_numeric_top_ten(top_n=cls.top_n)
        cls.writer_config = _read_configuration(AGENTS_CONFIG)['redator_executivo']
        cls.description = _read_configuration(TASKS_CONFIG)['relatorio_executivo']['description']

    def run_writer(self, provider):
        """Mesmo caminho de produção: mensagens, montagem dos casos e guardrails."""
        llm = provider.create_llm()
        context = build_writer_context(self.ranking)

        def generate(error_message):
            description = build_writer_description(self.description, error_message)
            return assemble_report(
                llm.call(build_writer_messages(self.writer_config, description, context)), self.ranking,
            )

        with _quiet():
            report, _ = generate_validated_report(generate, self.ranking, top_n=self.top_n)
        return report, llm

    def test_faithful_provider_is_accepted_first_time_with_full_fidelity(self):
        report, llm = self.run_writer(FakeLLMProvider())
        metrics = factual_fidelity(report, self.ranking)
        self.assertTrue(metrics['fiel'], metrics)
        self.assertFalse(report['degradado'])
        self.assertEqual(len(llm.calls), 1)
        self.assertGreater(llm.get_token_usage_summary().total_tokens, 0)

    def test_each_hallucination_is_rejected_then_corrected(self):
        for name, hallucination in HALLUCINATIONS.items():
            with self.subTest(alucinacao=name):
                report, llm = self.run_writer(FakeLLMProvider([hallucination, factual_writer_response]))
                self.assertEqual(len(llm.calls), 2, 'a alucinação deveria ser rejeitada')
                self.assertIn('rejeitada', llm.calls[1][0]['content'])
                self.assertFalse(report['degradado'])
                self.assertTrue(factual_fidelity(report, self.ranking)['fiel'])

    def test_persistent_hallucination_falls_back_to_faithful_degraded_report(self):
        for name, hallucination in HALLUCINATIONS.items():
            with self.subTest(alucinacao=name):
                report, llm = self.run_writer(FakeLLMProvider([hallucination]))
                self.assertEqual(len(llm.calls), 2)
                self.assertTrue(report['degradado'])
                self.assertTrue(factual_fidelity(report, self.ranking)['fiel'])

    def test_eval_summary_no_hallucination_reaches_final_report(self):
        accepted_hallucinations = 0
        final_unfaithful = 0
        for hallucination in HALLUCINATIONS.values():
            report, _llm = self.run_writer(FakeLLMProvider([hallucination, hallucination]))
            accepted_hallucinations += not report['degradado']
            final_unfaithful += not factual_fidelity(report, self.ranking)['fiel']
        self.assertEqual(accepted_hallucinations, 0)
        self.assertEqual(final_unfaithful, 0)


class FidelityMetricTests(unittest.TestCase):
    """A métrica precisa detectar cada tipo de corrupção, senão o eval seria trivial."""

    @classmethod
    def setUpClass(cls):
        cls.ranking = _get_numeric_top_ten(top_n=5)
        cls.report = build_deterministic_report(cls.ranking)

    def corrupted(self, change):
        report = copy.deepcopy(self.report)
        change(report)
        return factual_fidelity(report, self.ranking)

    def test_faithful_report_scores_one_on_every_dimension(self):
        metrics = factual_fidelity(self.report, self.ranking)
        self.assertTrue(metrics['fiel'])
        for key in ('ids_e_posicoes', 'valores', 'datas', 'cidades', 'fatores'):
            self.assertEqual(metrics[key], 1.0)

    def test_metric_detects_each_corruption(self):
        expectations = {
            'ids_e_posicoes': _swap_first_two,
            'valores': _alter_value,
            'fatores': _alter_factor,
        }
        for key, change in expectations.items():
            with self.subTest(dimensao=key):
                metrics = self.corrupted(change)
                self.assertLess(metrics[key], 1.0)
                self.assertFalse(metrics['fiel'])
        metrics = self.corrupted(_invent_id)
        self.assertEqual(metrics['ids_inventados'], 1)
        self.assertFalse(self.corrupted(_drop_case)['fiel'])

    def test_metric_detects_wrong_date_and_city(self):
        row = self.ranking[0]

        def change(report):
            summary = report['casos'][0]['resumo']
            report['casos'][0]['resumo'] = summary.replace(row['data_hora'], '2000-01-01 00:00:00').replace(
                row['cidade'], 'CIDADE INVENTADA',
            )

        metrics = self.corrupted(change)
        self.assertEqual(metrics['datas'], 0.8)
        self.assertEqual(metrics['cidades'], 0.8)


if __name__ == '__main__':
    unittest.main()
