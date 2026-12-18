import asyncio
import hmac
import logging
import os
import threading
import time
from collections import deque
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Literal
from uuid import uuid4

from fastapi import Depends, FastAPI, HTTPException, Request, Security
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.security import APIKeyHeader
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException as StarletteHTTPException

from src.config import load_settings
from src.crew.guardrails import REQUEST_ID, validate_report
from src.crew.main import _run_real_report
from src.crew.schemas import ExecutiveReport
from src.crew.tools import _get_numeric_top_ten, build_deterministic_report
from src.observability import RunRecord, track_run
from src.utils.db_gen import generate_synthetic_data

LOGGER = logging.getLogger(__name__)

API_TITLE = 'Agente Financeiro — priorização de anomalias (projeto educacional)'
API_VERSION = '1.0.0'
API_DESCRIPTION = (
    'Projeto educacional (bootcamp DIO) com dados 100% sintéticos; não é produto oficial do Bradesco. '
    'Prioriza transações para revisão humana: o ranking é numérico e determinístico, e o relatório '
    'passa por guardrails antes de ser devolvido. Pontuações de anomalia não são probabilidades de fraude.'
)
VERSION_HEADER = 'X-App-Version'
API_KEY_HEADER = APIKeyHeader(
    name='X-API-Key', auto_error=False, scheme_name='ChaveDeAcesso',
    description='Chave de acesso da API (API_ACCESS_KEY). Nunca envie do navegador: use um proxy no servidor.',
)


def configure_safe_logging():
    previous_factory = logging.getLogRecordFactory()
    if getattr(previous_factory, '_api_safe', False):
        return

    def factory(*args, **kwargs):
        record = previous_factory(*args, **kwargs)
        request_id = REQUEST_ID.get()
        if request_id != 'cli' and record.name not in {
            __name__, 'src.crew.guardrails', 'src.observability',
        }:
            record.msg = 'request_id=%s evento=dependencia status=%s'
            record.args = (request_id, record.levelname)
            record.exc_info = None
            record.exc_text = None
            record.stack_info = None
        return record

    setattr(factory, '_api_safe', True)  # noqa: B010 - marcador em função
    logging.setLogRecordFactory(factory)


class AnalysisInput(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)

    top_n: int = Field(default=10, ge=1, le=20, description='Quantidade de casos priorizados (1 a 20).')
    use_llm: bool = Field(
        default=False,
        description='Pede a narrativa gerada por LLM; recusado com 403 quando ALLOW_LLM=false no servidor.',
    )


class ErrorResponse(BaseModel):
    detail: str = Field(description='Mensagem genérica; nunca repete a entrada nem detalhes internos.')
    request_id: str = Field(description='Identificador da requisição, igual ao cabeçalho X-Request-ID.')


class HealthResponse(BaseModel):
    status: Literal['ok']


ERROR_RESPONSES: dict[int | str, dict] = {
    status: {'model': ErrorResponse, 'description': description}
    for status, description in {
        401: 'Chave ausente ou incorreta.',
        403: 'Origem não permitida ou LLM desabilitado no servidor.',
        422: 'Entrada inválida.',
        429: 'Limite de chamadas ao LLM por minuto atingido.',
        500: 'Erro interno genérico.',
        503: 'Servidor sem chave de acesso configurada.',
        504: 'Tempo limite da geração com LLM excedido.',
    }.items()
}


@dataclass(frozen=True)
class Settings:
    api_access_key: str
    cors_origins: tuple[str, ...]
    allow_llm: bool
    db_path: Path
    max_calls_per_minute: int = 5
    timeout_seconds: float = 60
    # Commit publicado (o Render define RENDER_GIT_COMMIT); exposto só como cabeçalho do /health.
    app_version: str | None = None

    @classmethod
    def from_environment(cls):
        try:
            config = load_settings()
        except ValueError:
            # Não repassa valores nem detalhes da validação.
            raise RuntimeError('Configuração da API inválida.') from None
        return cls(
            api_access_key=config.api_access_key.get_secret_value(),
            cors_origins=config.cors_origins,
            allow_llm=config.allow_llm,
            db_path=config.database_path,
            max_calls_per_minute=config.llm_max_calls_per_minute,
            timeout_seconds=config.llm_timeout_seconds,
            app_version=os.environ.get('RENDER_GIT_COMMIT', '').strip() or None,
        )


class CallLimitExceeded(RuntimeError):
    pass


class CallLimiter:
    def __init__(self, limit: int):
        self.limit = limit
        self.calls: deque[float] = deque()
        self.lock = threading.Lock()

    def acquire(self):
        with self.lock:
            now = time.monotonic()
            while self.calls and self.calls[0] <= now - 60:
                self.calls.popleft()
            if len(self.calls) >= self.limit:
                raise CallLimitExceeded
            self.calls.append(now)


def deterministic_report(top_n: int, db_path: Path):
    record = RunRecord(
        request_id=REQUEST_ID.get(), modo='deterministico',
        provedor='nenhum', modelo='nenhum', top_n=top_n,
    )
    with track_run(record):
        ranking = _get_numeric_top_ten(db_path, top_n)
        report = validate_report(build_deterministic_report(ranking), ranking, db_path, top_n)[0]
        record.guardrails = 'aprovado'
    return report


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.from_environment()
    configure_safe_logging()
    limiter = CallLimiter(settings.max_calls_per_minute)

    @asynccontextmanager
    async def lifespan(_app):
        try:
            if not settings.db_path.exists():
                await run_in_threadpool(generate_synthetic_data, settings.db_path, seed=42)
        except Exception:
            LOGGER.error('request_id=%s evento=inicializacao_falhou', uuid4().hex)
            raise RuntimeError('Não foi possível inicializar a API.') from None
        yield

    app = FastAPI(
        lifespan=lifespan, debug=False,
        title=API_TITLE, version=API_VERSION, description=API_DESCRIPTION,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(settings.cors_origins),
        allow_methods=['GET', 'POST'],
        allow_headers=['Content-Type', 'X-API-Key'],
        expose_headers=['X-Request-ID'],
    )

    def error_response(request: Request, status: int, message: str):
        LOGGER.warning('request_id=%s status=%s', request.state.request_id, status)
        return JSONResponse(
            status_code=status,
            content={'detail': message, 'request_id': request.state.request_id},
            headers={'X-Request-ID': request.state.request_id},
        )

    @app.middleware('http')
    async def request_boundary(request: Request, call_next):
        request.state.request_id = uuid4().hex
        origin = request.headers.get('origin')
        if origin is not None and origin not in settings.cors_origins:
            return error_response(request, 403, 'Origem não permitida.')
        token = REQUEST_ID.set(request.state.request_id)
        try:
            response = await call_next(request)
        except Exception:
            return error_response(request, 500, 'Não foi possível processar a solicitação.')
        finally:
            REQUEST_ID.reset(token)
        response.headers['X-Request-ID'] = request.state.request_id
        LOGGER.info('request_id=%s status=%s', request.state.request_id, response.status_code)
        return response

    @app.exception_handler(RequestValidationError)
    async def invalid_input(request: Request, _error: RequestValidationError):
        return error_response(request, 422, 'Entrada inválida.')

    @app.exception_handler(StarletteHTTPException)
    async def http_error(request: Request, error: StarletteHTTPException):
        messages = {
            401: 'Não autorizado.',
            403: 'Solicitação não permitida.',
            404: 'Recurso não encontrado.',
            405: 'Método não permitido.',
            429: 'Limite de chamadas atingido.',
            503: 'Serviço indisponível.',
            504: 'Tempo limite excedido.',
        }
        return error_response(request, error.status_code, messages.get(
            error.status_code, 'Não foi possível processar a solicitação.',
        ))

    def authenticate(provided: str | None = Security(API_KEY_HEADER)):
        provided = provided or ''
        if not settings.api_access_key.strip():
            raise HTTPException(status_code=503)
        if not provided or not hmac.compare_digest(
            provided.encode('utf-8'), settings.api_access_key.encode('utf-8'),
        ):
            raise HTTPException(status_code=401)

    @app.get('/health', response_model=HealthResponse, summary='Verificação de saúde (pública)')
    async def health():
        headers = {VERSION_HEADER: settings.app_version} if settings.app_version else None
        return JSONResponse({'status': 'ok'}, headers=headers)

    @app.post(
        '/analisar', response_model=ExecutiveReport, dependencies=[Depends(authenticate)],
        responses=ERROR_RESPONSES, summary='Gera o relatório executivo do top-N',
    )
    async def analyze(payload: AnalysisInput):
        if not payload.use_llm:
            return await run_in_threadpool(deterministic_report, payload.top_n, settings.db_path)
        if not settings.allow_llm:
            raise HTTPException(status_code=403)

        deadline = time.monotonic() + settings.timeout_seconds
        cancelled = threading.Event()
        rate_limited = threading.Event()
        timed_out = threading.Event()

        def guard():
            if cancelled.is_set() or time.monotonic() >= deadline:
                timed_out.set()
                raise TimeoutError
            try:
                limiter.acquire()
            except CallLimitExceeded:
                rate_limited.set()
                raise

        try:
            report, _ = await asyncio.wait_for(
                run_in_threadpool(
                    _run_real_report, top_n=payload.top_n, db_path=settings.db_path,
                    call_guard=guard, timeout=settings.timeout_seconds,
                ),
                timeout=settings.timeout_seconds,
            )
            if timed_out.is_set():
                raise HTTPException(status_code=504)
            if rate_limited.is_set():
                raise HTTPException(status_code=429)
            return report
        except CallLimitExceeded:
            raise HTTPException(status_code=429) from None
        except TimeoutError:
            raise HTTPException(status_code=504) from None
        except Exception:
            if timed_out.is_set():
                raise HTTPException(status_code=504) from None
            if rate_limited.is_set():
                raise HTTPException(status_code=429) from None
            raise
        finally:
            cancelled.set()

    return app


app = create_app()
