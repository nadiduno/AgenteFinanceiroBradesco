"""Gera o contrato OpenAPI versionado em `docs/openapi.json`.

Uso: `python -m src.api.openapi_export` (grava) ou `--check` (falha se o arquivo
estiver desatualizado). O contrato independe do ambiente: usa configuração fictícia.
"""

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from src.api.app import Settings, create_app
from src.config import PROJECT_ROOT

OPENAPI_PATH = PROJECT_ROOT / 'docs' / 'openapi.json'


def build_openapi() -> dict[str, Any]:
    settings = Settings(api_access_key='', cors_origins=(), allow_llm=False, db_path=Path('nao-usado.db'))
    return create_app(settings).openapi()


def render(schema: dict[str, Any]) -> str:
    return json.dumps(schema, ensure_ascii=False, indent=2) + '\n'


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--check', action='store_true', help='só verifica se o arquivo está atualizado')
    parser.add_argument('--output', type=Path, default=OPENAPI_PATH)
    args = parser.parse_args(argv)
    schema = build_openapi()
    if args.check:
        current = json.loads(args.output.read_text(encoding='utf-8')) if args.output.exists() else None
        if current != schema:
            print(f'{args.output} desatualizado: rode python -m src.api.openapi_export', file=sys.stderr)
            return 1
        print(f'{args.output} atualizado')
        return 0
    args.output.write_text(render(schema), encoding='utf-8', newline='\n')
    print(f'contrato gravado em {args.output}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
