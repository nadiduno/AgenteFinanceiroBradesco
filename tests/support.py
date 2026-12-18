"""Apoio compartilhado: base sintética temporária para testes que usam o caminho padrão.

A base é gerada uma única vez por processo, com a mesma semente da base local
(42, 5.000 transações), e removida ao final. Os testes nunca leem nem escrevem
`data/transacoes.db`.
"""

import atexit
import contextlib
import io
import os
import shutil
import tempfile
from pathlib import Path
from unittest.mock import patch

from src.utils.db_gen import generate_synthetic_data

_DATABASE: Path | None = None


def synthetic_database() -> Path:
    global _DATABASE
    if _DATABASE is None:
        directory = tempfile.mkdtemp(prefix='agente-testes-')
        atexit.register(shutil.rmtree, directory, ignore_errors=True)
        path = Path(directory) / 'transacoes.db'
        with contextlib.redirect_stdout(io.StringIO()):
            generate_synthetic_data(path, seed=42)
        _DATABASE = path
    return _DATABASE


class SyntheticDatabaseEnvironment:
    """Aponta DATABASE_URL para a base temporária e ignora o `.env` local."""

    def __init__(self) -> None:
        self._patches: list = []

    def start(self) -> Path:
        path = synthetic_database()
        self._patches = [
            patch.dict(os.environ, {'DATABASE_URL': f'sqlite:///{path.as_posix()}'}),
            patch('src.config.ENV_FILE', None),
        ]
        for active in self._patches:
            active.start()
        return path

    def stop(self) -> None:
        for active in reversed(self._patches):
            active.stop()
        self._patches = []
