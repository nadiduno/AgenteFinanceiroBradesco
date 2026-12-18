"""Configuração centralizada lida de variáveis de ambiente e do `.env` local.

Os nomes das variáveis são os mesmos de `.env.example`. Variáveis do ambiente
têm precedência sobre o arquivo `.env`. Valores de chaves ficam em `SecretStr`
e nunca aparecem em `repr`, logs ou mensagens de erro.
"""

import json
import math
from pathlib import Path
from typing import Annotated, Any, Literal
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[1]
# Lido a cada chamada de `load_settings`; testes podem trocar por None para ignorar o `.env`.
ENV_FILE: Path | None = PROJECT_ROOT / '.env'
DEFAULT_DATABASE_URL = 'sqlite:///data/transacoes.db'


def _strict_bool(value: Any) -> Any:
    """Aceita somente true/false (sem diferenciar caixa), como o contrato original."""
    if isinstance(value, bool):
        return value
    normalized = str(value).strip().lower()
    if normalized not in {'true', 'false'}:
        raise ValueError('use true ou false')
    return normalized == 'true'


def _valid_origin(origin: object) -> bool:
    if not isinstance(origin, str) or '*' in origin:
        return False
    parts = urlsplit(origin)
    return (
        parts.scheme in {'http', 'https'} and bool(parts.netloc) and not parts.username
        and parts.path == '' and not parts.query and not parts.fragment
    )


class AppSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file_encoding='utf-8',
        extra='ignore',
        case_sensitive=False,
        hide_input_in_errors=True,
    )

    database_url: str = DEFAULT_DATABASE_URL
    api_access_key: SecretStr = SecretStr('')
    gemini_api_key: SecretStr = SecretStr('')
    llm_model: str = ''
    allow_llm: bool = False
    use_text_features: bool = False
    cors_origins: Annotated[tuple[str, ...], NoDecode] = ()
    # Uma execução completa faz até LLM_MAX_CALLS_PER_RUN chamadas; o limite por minuto precisa comportá-la.
    llm_max_calls_per_minute: int = Field(default=10, ge=1)
    llm_max_calls_per_run: int = Field(default=8, ge=1, le=50)
    llm_timeout_seconds: float = Field(default=60, gt=0, le=300)
    # O Gemini 3.8 Flash aceita low/medium/high; tokens de thinking contam em max_output_tokens.
    llm_thinking_level: Literal['minimal', 'low', 'medium', 'high'] = 'low'
    llm_max_output_tokens: int = Field(default=4096, ge=256, le=65536)
    # Preços por milhão de tokens para estimar custo nos logs; sem valor, o custo fica nulo.
    llm_price_input_per_mtok: float | None = Field(default=None, ge=0)
    llm_price_output_per_mtok: float | None = Field(default=None, ge=0)

    @field_validator('allow_llm', 'use_text_features', mode='before')
    @classmethod
    def _parse_bool(cls, value: Any) -> Any:
        return _strict_bool(value)

    @field_validator('llm_thinking_level', mode='before')
    @classmethod
    def _normalize_thinking(cls, value: Any) -> Any:
        return value.strip().lower() if isinstance(value, str) else value

    @field_validator('llm_price_input_per_mtok', 'llm_price_output_per_mtok', mode='before')
    @classmethod
    def _empty_price_is_unset(cls, value: Any) -> Any:
        return None if isinstance(value, str) and not value.strip() else value

    @field_validator('cors_origins', mode='before')
    @classmethod
    def _parse_origins(cls, value: Any) -> Any:
        # Vazio equivale ao padrão: nenhuma origem de navegador permitida.
        if isinstance(value, str) and not value.strip():
            return ()
        origins = json.loads(value) if isinstance(value, str) else value
        if not isinstance(origins, (list, tuple)) or not all(_valid_origin(item) for item in origins):
            raise ValueError('CORS_ORIGINS deve ser uma lista JSON de origens HTTP(S) exatas')
        return tuple(origins)

    @field_validator('llm_timeout_seconds')
    @classmethod
    def _finite_timeout(cls, value: float) -> float:
        if not math.isfinite(value):
            raise ValueError('timeout deve ser finito')
        return value

    @field_validator('database_url')
    @classmethod
    def _sqlite_only(cls, value: str) -> str:
        if not value.startswith('sqlite:///') or value == 'sqlite:///':
            raise ValueError('DATABASE_URL deve usar sqlite:///')
        return value

    @model_validator(mode='after')
    def _distinct_keys(self) -> 'AppSettings':
        api_key = self.api_access_key.get_secret_value()
        if api_key and api_key == self.gemini_api_key.get_secret_value():
            raise ValueError('API_ACCESS_KEY deve ser diferente de GEMINI_API_KEY')
        return self

    @property
    def database_path(self) -> Path:
        path = Path(self.database_url.removeprefix('sqlite:///'))
        return (path if path.is_absolute() else PROJECT_ROOT / path).resolve()


def load_settings() -> AppSettings:
    """Lê a configuração atual; não há cache para refletir mudanças do ambiente."""
    return AppSettings(_env_file=ENV_FILE)  # type: ignore[call-arg]


def resolve_db_path(db_path: str | Path | None = None) -> Path:
    """Caminho explícito, ou `DATABASE_URL` quando nenhum caminho é informado."""
    if db_path is not None:
        return Path(db_path)
    return load_settings().database_path
