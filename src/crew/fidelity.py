"""Métrica de fidelidade factual do relatório frente à saída do ranking.

Independe do validador dos guardrails: compara caso a caso o que o relatório
cita (ID, posição, valor, data/hora, cidade e fatores) com o ranking numérico.
Serve para avaliar provedores de LLM offline e para regressão.
"""

from typing import Any

from src.crew.tools import _format_currency_brl, _report_factors


def _rate(hits: int, total: int) -> float:
    return round(hits / total, 4) if total else 0.0


def factual_fidelity(report: dict[str, Any], ranking: list[dict[str, Any]]) -> dict[str, Any]:
    cases = report.get('casos', [])
    expected_ids = {row['id_transacao'] for row in ranking}
    total = len(ranking)
    id_hits = value_hits = date_hits = city_hits = factor_hits = 0
    for case, row in zip(cases, ranking, strict=False):
        summary = str(case.get('resumo', ''))
        if case.get('id_transacao') == row['id_transacao'] and case.get('posicao') == row['posicao']:
            id_hits += 1
        if _format_currency_brl(row['valor']) in summary:
            value_hits += 1
        if row['data_hora'] in summary:
            date_hits += 1
        if row['cidade'] in summary:
            city_hits += 1
        if case.get('fatores') == _report_factors(row):
            factor_hits += 1
    invented = sorted({case.get('id_transacao') for case in cases} - expected_ids, key=str)
    metrics: dict[str, Any] = {
        'casos_esperados': total,
        'casos_no_relatorio': len(cases),
        'ids_e_posicoes': _rate(id_hits, total),
        'valores': _rate(value_hits, total),
        'datas': _rate(date_hits, total),
        'cidades': _rate(city_hits, total),
        'fatores': _rate(factor_hits, total),
        'ids_inventados': len(invented),
    }
    metrics['fiel'] = (
        len(cases) == total and not invented
        and all(metrics[key] == 1.0 for key in ('ids_e_posicoes', 'valores', 'datas', 'cidades', 'fatores'))
    )
    return metrics
