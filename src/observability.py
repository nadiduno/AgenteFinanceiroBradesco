"""Log estruturado (uma linha JSON) por execução do relatório.

Registra modo, provedor, modelo, latência, tokens, custo estimado, resultado
dos guardrails e uso do fallback degradado. Nunca registra chaves, prompts,
conteúdo do relatório ou mensagens de exceção; erros aparecem só pelo tipo.
"""

import json
import logging
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from typing import Any

from src.crew.providers import TokenUsage

LOGGER = logging.getLogger(__name__)

GUARDRAIL_OUTCOMES = ('aprovado', 'corrigido', 'fallback', 'nao_executado')


@dataclass
class RunRecord:
    request_id: str
    modo: str
    provedor: str
    modelo: str
    top_n: int
    latencia_ms: float = 0.0
    tokens_entrada: int = 0
    tokens_saida: int = 0
    tokens_total: int = 0
    custo_estimado_usd: float | None = None
    guardrails: str = 'nao_executado'
    tentativas_redator: int = 0
    chamadas_llm: int = 0
    degradado: bool = False
    status: str = 'sucesso'
    erro: str | None = None
    evento: str = 'execucao_relatorio'

    def apply_usage(self, usage: TokenUsage, price_input: float | None, price_output: float | None) -> None:
        self.tokens_entrada = usage.prompt_tokens
        self.tokens_saida = usage.completion_tokens
        self.tokens_total = usage.total_tokens
        self.custo_estimado_usd = estimate_cost(usage, price_input, price_output)

    def apply_guardrails(self, stats: dict[str, Any]) -> None:
        self.guardrails = stats.get('resultado', 'nao_executado')
        self.tentativas_redator = int(stats.get('tentativas', 0))
        self.degradado = self.guardrails == 'fallback'


def guardrail_outcome(report: dict[str, Any], attempts: int) -> str:
    """Resultado dos guardrails a partir do relatório final e das tentativas do Redator."""
    if report.get('degradado'):
        return 'fallback'
    return 'aprovado' if attempts <= 1 else 'corrigido'


def estimate_cost(usage: TokenUsage, price_input: float | None, price_output: float | None) -> float | None:
    """Custo em USD a partir dos preços por milhão de tokens; nulo sem preços configurados."""
    if price_input is None or price_output is None:
        return None
    cost = usage.prompt_tokens * price_input / 1_000_000 + usage.completion_tokens * price_output / 1_000_000
    return round(cost, 6)


def _ensure_handler() -> None:
    if not LOGGER.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter('%(message)s'))
        LOGGER.addHandler(handler)
        LOGGER.setLevel(logging.INFO)
        LOGGER.propagate = False


def log_run(record: RunRecord) -> None:
    _ensure_handler()
    LOGGER.info(json.dumps(asdict(record), ensure_ascii=False, sort_keys=True))


@contextmanager
def track_run(record: RunRecord) -> Iterator[RunRecord]:
    """Mede a latência e registra a execução mesmo quando ela falha."""
    start = time.perf_counter()
    try:
        yield record
    except BaseException as error:
        record.status = 'erro'
        record.erro = type(error).__name__
        raise
    finally:
        record.latencia_ms = round((time.perf_counter() - start) * 1000, 1)
        log_run(record)
