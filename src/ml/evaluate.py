"""Avaliação reprodutível do modelo numérico padrão.

Uso: `python -m src.ml.evaluate [--db CAMINHO] [--output reports/metrics.json]`.

Protocolo: divisão temporal 80/20; Isolation Forest só com as seis features
numéricas, ajustado no treino; scores calculados no teste **antes** de ler os
rótulos. Os rótulos entram apenas para medir PR-AUC (com intervalo bootstrap),
precision@k e recall@k, comparados a dois baselines: ordem aleatória e uma
regra simples pelo z-score do valor. Sementes fixas: a saída é idêntica entre
execuções na mesma base e nas mesmas versões de bibliotecas.
"""

import argparse
import json
import sqlite3
import sys
from collections.abc import Sequence
from contextlib import closing
from pathlib import Path
from typing import Any

import numpy as np
import sklearn
from sklearn.metrics import average_precision_score

from src.config import PROJECT_ROOT, resolve_db_path
from src.ml.transaction_anomaly import (
    NUMERIC_FEATURE_COLUMNS,
    _build_structured_features,
    _client_history_features,
    _fit_detector,
    _split_by_time,
    load_transactions,
)

DEFAULT_OUTPUT = PROJECT_ROOT / 'reports' / 'metrics.json'
MODEL_SEED = 42
MODEL_SEEDS = (42, 43, 44, 45, 46)
BOOTSTRAP_SEED = 42
BOOTSTRAP_SAMPLES = 1000
K_VALUES = (50, 100, 200)


def _load_test_labels(db_path: Path, transaction_ids: Sequence[int]) -> np.ndarray:
    """Lê rótulos somente dos IDs de teste, depois que os scores já existem."""
    with closing(sqlite3.connect(f'{db_path.resolve().as_uri()}?mode=ro', uri=True)) as connection:
        rows = dict(connection.execute(
            'SELECT transacao_id, fraude FROM rotulos_fraude'
        ).fetchall())
    missing = [identifier for identifier in transaction_ids if identifier not in rows]
    if missing:
        raise ValueError('Há transações de teste sem rótulo correspondente.')
    return np.array([rows[identifier] for identifier in transaction_ids], dtype=np.int8)


def precision_recall_at_k(labels: np.ndarray, scores: np.ndarray, k: int) -> dict[str, float]:
    k = min(k, len(labels))
    top = np.argsort(-scores, kind='stable')[:k]
    hits = int(labels[top].sum())
    positives = int(labels.sum())
    return {
        'precision': hits / k,
        'recall': hits / positives if positives else 0.0,
        'acertos': hits,
    }


def bootstrap_pr_auc(
    labels: np.ndarray, scores: np.ndarray, samples: int = BOOTSTRAP_SAMPLES, seed: int = BOOTSTRAP_SEED,
) -> dict[str, float | int]:
    """Intervalo percentil de 95% reamostrando as linhas do teste com reposição."""
    rng = np.random.default_rng(seed)
    values = []
    for _ in range(samples):
        sample = rng.integers(0, len(labels), len(labels))
        if labels[sample].sum() == 0:
            continue
        values.append(average_precision_score(labels[sample], scores[sample]))
    low, high = np.percentile(values, [2.5, 97.5])
    return {
        'ic95_inferior': round(float(low), 4),
        'ic95_superior': round(float(high), 4),
        'reamostragens_validas': len(values),
    }


def _ranking_summary(labels: np.ndarray, scores: np.ndarray) -> dict[str, Any]:
    return {
        'pr_auc': round(float(average_precision_score(labels, scores)), 4),
        'precision_at_k': {
            str(k): round(precision_recall_at_k(labels, scores, k)['precision'], 4) for k in K_VALUES
        },
        'recall_at_k': {
            str(k): round(precision_recall_at_k(labels, scores, k)['recall'], 4) for k in K_VALUES
        },
    }


def evaluate(db_path: str | Path | None = None, bootstrap_samples: int = BOOTSTRAP_SAMPLES) -> dict[str, Any]:
    path = resolve_db_path(db_path)
    transactions = load_transactions(path)
    train_mask, test_mask, cutoff = _split_by_time(transactions)
    train_features, test_features = _build_structured_features(transactions, train_mask)

    # Scores antes de qualquer acesso aos rótulos.
    model_scores = -_fit_detector(train_features, MODEL_SEED).decision_function(test_features)
    seed_scores = [
        -_fit_detector(train_features, seed).decision_function(test_features) for seed in MODEL_SEEDS
    ]
    raw_test = _client_history_features(transactions)[test_mask]
    z_score_rule = raw_test[:, NUMERIC_FEATURE_COLUMNS.index('valor_z_cliente')]

    test_ids = transactions.loc[test_mask, 'id'].astype(int).tolist()
    labels = _load_test_labels(path, test_ids)
    prevalence = float(labels.mean())

    model = _ranking_summary(labels, model_scores)
    model['pr_auc_bootstrap'] = bootstrap_pr_auc(labels, model_scores, bootstrap_samples)
    seed_pr_auc = [float(average_precision_score(labels, scores)) for scores in seed_scores]
    model['pr_auc_entre_sementes'] = {
        'media': round(float(np.mean(seed_pr_auc)), 4),
        'desvio_padrao': round(float(np.std(seed_pr_auc, ddof=1)), 4),
        'sementes': list(MODEL_SEEDS),
    }

    return {
        'gerado_por': 'python -m src.ml.evaluate',
        'aviso': (
            'Dados 100% sintéticos; métricas exploratórias de um único corte temporal. '
            'Não representam desempenho em dados reais. Scores não são probabilidades.'
        ),
        'protocolo': {
            'divisao': 'temporal 80/20 por data_hora',
            'corte_temporal': str(cutoff),
            'n_treino': int(train_mask.sum()),
            'n_teste': int(test_mask.sum()),
            'positivos_teste': int(labels.sum()),
            'prevalencia_teste': round(prevalence, 4),
            'features': list(NUMERIC_FEATURE_COLUMNS),
            'modelo': 'IsolationForest(n_estimators=200, contamination=auto)',
            'semente_modelo': MODEL_SEED,
            'semente_bootstrap': BOOTSTRAP_SEED,
            'reamostragens_bootstrap': bootstrap_samples,
            'rotulos': 'lidos somente após calcular os scores do teste',
        },
        'modelo_isolation_forest': model,
        'baselines': {
            'aleatorio_esperado': {
                'descricao': 'ordem aleatória: PR-AUC e precision@k esperados iguais à prevalência',
                'pr_auc': round(prevalence, 4),
                'precision_at_k': {str(k): round(prevalence, 4) for k in K_VALUES},
                'recall_at_k': {str(k): round(min(k, len(labels)) / len(labels), 4) for k in K_VALUES},
            },
            'regra_zscore_valor': {
                'descricao': 'ordena pelo z-score do valor frente ao histórico do cliente',
                **_ranking_summary(labels, z_score_rule),
            },
        },
        'versoes': {
            'python': f'{sys.version_info.major}.{sys.version_info.minor}',
            'numpy': np.__version__,
            'scikit_learn': sklearn.__version__,
        },
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description='Avalia o ranking numérico com split temporal.')
    parser.add_argument('--db', type=Path, default=None, help='Base SQLite (padrão: DATABASE_URL).')
    parser.add_argument('--output', type=Path, default=DEFAULT_OUTPUT, help='Arquivo JSON de saída.')
    parser.add_argument('--bootstrap', type=int, default=BOOTSTRAP_SAMPLES, help='Reamostragens bootstrap.')
    args = parser.parse_args(argv)
    if args.bootstrap < 1:
        parser.error('--bootstrap deve ser positivo.')
    metrics = evaluate(args.db, args.bootstrap)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(metrics, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    model = metrics['modelo_isolation_forest']
    print(
        f"PR-AUC {model['pr_auc']} (IC95 {model['pr_auc_bootstrap']['ic95_inferior']}"
        f"–{model['pr_auc_bootstrap']['ic95_superior']}); saída em {args.output}"
    )
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
