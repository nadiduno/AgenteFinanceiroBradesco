"""Provedores de LLM atrás de uma interface comum.

`GeminiProvider` cria o cliente real usado pelo CrewAI. `FakeLLMProvider` é
determinístico, não usa rede e serve para testes e avaliações offline.
"""

import json
from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from pydantic import SecretStr

from src.config import AppSettings

CallGuard = Callable[[], None]


@dataclass(frozen=True)
class TokenUsage:
    prompt_tokens: int = 0
    completion_tokens: int = 0

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens


def read_token_usage(llm: Any) -> TokenUsage:
    """Lê o uso acumulado de um LLM do CrewAI ou do fake; ignora objetos sem contagem."""
    summary_method = getattr(llm, 'get_token_usage_summary', None)
    if not callable(summary_method):
        return TokenUsage()
    try:
        summary = summary_method()
    except Exception:
        return TokenUsage()
    prompt = getattr(summary, 'prompt_tokens', 0)
    completion = getattr(summary, 'completion_tokens', 0)
    if type(prompt) is not int or type(completion) is not int:
        return TokenUsage()
    return TokenUsage(prompt, completion)


class LLMProvider(ABC):
    """Contrato mínimo: identificação e criação do LLM consumido pelos agentes."""

    name: str
    model: str

    @abstractmethod
    def create_llm(self, timeout: float = 60, call_guard: CallGuard | None = None) -> Any:
        """Cria o objeto LLM. `call_guard` roda antes de cada chamada nativa."""


class GeminiProvider(LLMProvider):
    name = 'gemini'

    def __init__(self, model: str, api_key: SecretStr):
        self.model = model
        self._api_key = api_key

    @classmethod
    def from_settings(cls, settings: AppSettings) -> 'GeminiProvider':
        model_name = settings.llm_model.strip()
        if not model_name:
            raise RuntimeError(
                'LLM_MODEL não está definido no .env; configure-o para a execução real '
                'ou use --dry-run.'
            )
        if not settings.gemini_api_key.get_secret_value().strip():
            raise RuntimeError(
                'GEMINI_API_KEY não está configurada no .env; configure-a para a '
                'execução real ou use --dry-run.'
            )
        if not model_name.startswith('gemini/'):
            raise RuntimeError('LLM_MODEL deve usar o prefixo gemini/ nesta integração; use --dry-run.')
        return cls(model_name.removeprefix('gemini/'), settings.gemini_api_key)

    def create_llm(self, timeout: float = 60, call_guard: CallGuard | None = None) -> Any:
        from google.genai.types import HttpOptions, HttpRetryOptions

        from src.crew.llm import ReviewGeminiCompletion

        llm = ReviewGeminiCompletion(  # type: ignore[call-arg]  # timeout é aceito pelo modelo pydantic
            model=self.model,
            api_key=self._api_key.get_secret_value(),
            temperature=0.1,
            max_output_tokens=2048,
            timeout=timeout,
            use_vertexai=False,
            client_params={
                'http_options': HttpOptions(
                    timeout=int(timeout * 1000),
                    retry_options=HttpRetryOptions(attempts=1),
                ),
            },
        )
        if call_guard is not None:
            llm.configure_call_guard(call_guard)
        return llm


def _approximate_tokens(text: str) -> int:
    # Aproximação fixa de 4 caracteres por token: suficiente para testar a contabilidade.
    return max(1, len(text) // 4)


def _message_text(messages: str | list[dict[str, Any]]) -> str:
    if isinstance(messages, str):
        return messages
    return '\n'.join(str(message.get('content', '')) for message in messages)


def factual_writer_response(messages: str | list[dict[str, Any]]) -> str:
    """Resposta fiel: devolve o formato factual obrigatório recebido no contexto."""
    if isinstance(messages, str):
        context = json.loads(messages)
    else:
        context = json.loads(messages[-1]['content'])
    return json.dumps(context['formato_factual_obrigatorio'], ensure_ascii=False)


@dataclass
class _FakeUsage:
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    successful_requests: int = 0


class FakeLLM:
    """LLM determinístico: cada chamada usa o próximo responder da sequência."""

    def __init__(self, model: str, responders: list[Callable[[Any], str]], call_guard: CallGuard | None):
        self.model = model
        self._responders = responders
        self._call_guard = call_guard
        self._usage = _FakeUsage()
        self.calls: list[Any] = []

    def call(self, messages: Any, *_args: Any, **_kwargs: Any) -> str:
        if self._call_guard is not None:
            self._call_guard()
        responder = self._responders[min(len(self.calls), len(self._responders) - 1)]
        self.calls.append(messages)
        response = responder(messages)
        prompt_tokens = _approximate_tokens(_message_text(messages))
        completion_tokens = _approximate_tokens(response)
        self._usage.prompt_tokens += prompt_tokens
        self._usage.completion_tokens += completion_tokens
        self._usage.total_tokens += prompt_tokens + completion_tokens
        self._usage.successful_requests += 1
        return response

    def get_token_usage_summary(self) -> _FakeUsage:
        return self._usage


class FakeLLMProvider(LLMProvider):
    """Provedor offline. Sem argumentos, responde sempre com o relatório factual."""

    name = 'fake'

    def __init__(self, responders: list[Callable[[Any], str]] | None = None, model: str = 'fake-deterministico'):
        self.model = model
        self._responders = responders or [factual_writer_response]

    def create_llm(self, timeout: float = 60, call_guard: CallGuard | None = None) -> FakeLLM:
        return FakeLLM(self.model, list(self._responders), call_guard)
