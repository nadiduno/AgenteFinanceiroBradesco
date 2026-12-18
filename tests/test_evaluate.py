import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from support import SyntheticDatabaseEnvironment

from src.ml import evaluate as evaluate_module
from src.ml.evaluate import bootstrap_pr_auc, evaluate, main, precision_recall_at_k

_DATABASE = SyntheticDatabaseEnvironment()


def setUpModule():
    _DATABASE.start()


def tearDownModule():
    _DATABASE.stop()


class RankingMetricTests(unittest.TestCase):
    def test_precision_and_recall_at_k(self):
        labels = np.array([1, 0, 1, 0, 0, 1], dtype=np.int8)
        scores = np.array([0.9, 0.8, 0.7, 0.1, 0.2, 0.05])
        self.assertEqual(precision_recall_at_k(labels, scores, 3), {'precision': 2 / 3, 'recall': 2 / 3, 'acertos': 2})
        self.assertEqual(precision_recall_at_k(labels, scores, 100)['recall'], 1.0)

    def test_bootstrap_interval_contains_point_estimate_and_is_seeded(self):
        rng = np.random.default_rng(0)
        labels = (rng.random(400) < 0.1).astype(np.int8)
        scores = labels + rng.normal(0, 0.8, 400)
        first = bootstrap_pr_auc(labels, scores, samples=200, seed=7)
        self.assertEqual(first, bootstrap_pr_auc(labels, scores, samples=200, seed=7))
        self.assertLess(first['ic95_inferior'], first['ic95_superior'])
        self.assertEqual(first['reamostragens_validas'], 200)


class EvaluateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = evaluate(bootstrap_samples=100)

    def test_protocol_and_regression_against_documented_metrics(self):
        protocol = self.result['protocolo']
        self.assertEqual((protocol['n_treino'], protocol['n_teste'], protocol['positivos_teste']), (4000, 1000, 30))
        model = self.result['modelo_isolation_forest']
        self.assertAlmostEqual(model['pr_auc'], 0.7753, places=3)
        self.assertEqual(model['precision_at_k']['100'], 0.25)
        interval = model['pr_auc_bootstrap']
        self.assertLessEqual(interval['ic95_inferior'], model['pr_auc'])
        self.assertGreaterEqual(interval['ic95_superior'], model['pr_auc'])

    def test_model_beats_both_baselines(self):
        model = self.result['modelo_isolation_forest']
        baselines = self.result['baselines']
        self.assertEqual(baselines['aleatorio_esperado']['pr_auc'], self.result['protocolo']['prevalencia_teste'])
        for baseline in baselines.values():
            self.assertGreater(model['pr_auc'], baseline['pr_auc'])

    def test_labels_are_read_only_after_all_scores(self):
        events = []
        original_fit = evaluate_module._fit_detector
        original_labels = evaluate_module._load_test_labels

        def fit(*args, **kwargs):
            events.append('score')
            return original_fit(*args, **kwargs)

        def labels(*args, **kwargs):
            events.append('rotulos')
            return original_labels(*args, **kwargs)

        with (
            patch.object(evaluate_module, '_fit_detector', fit),
            patch.object(evaluate_module, '_load_test_labels', labels),
        ):
            evaluate(bootstrap_samples=10)
        self.assertEqual(events[-1], 'rotulos')
        self.assertEqual(events.count('rotulos'), 1)

    def test_cli_writes_identical_json_on_repeated_runs(self):
        with tempfile.TemporaryDirectory() as directory:
            outputs = [Path(directory) / f'metrics-{index}.json' for index in range(2)]
            for output in outputs:
                with contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(main(['--output', str(output), '--bootstrap', '20']), 0)
            first, second = (output.read_text(encoding='utf-8') for output in outputs)
        self.assertEqual(first, second)
        self.assertIn('sintéticos', json.loads(first)['aviso'])

    def test_cli_rejects_invalid_bootstrap(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            main(['--bootstrap', '0'])

    def test_versioned_report_matches_current_code(self):
        versioned = json.loads(evaluate_module.DEFAULT_OUTPUT.read_text(encoding='utf-8'))
        current = self.result
        self.assertEqual(versioned['protocolo']['n_teste'], current['protocolo']['n_teste'])
        self.assertEqual(versioned['modelo_isolation_forest']['pr_auc'], current['modelo_isolation_forest']['pr_auc'])
        self.assertEqual(versioned['baselines']['regra_zscore_valor'], current['baselines']['regra_zscore_valor'])


if __name__ == '__main__':
    unittest.main()
