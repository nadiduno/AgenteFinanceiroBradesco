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
    def create_llm(
        self, timeout: float = 60, call_guard: CallGuard | None = None, retry_transient: bool = False,
    ) -> Any:
        """Cria o objeto LLM. `call_guard` roda antes de cada chamada nativa.

        `retry_transient` permite repetir erros transitórios do provedor (429/503),
        sempre passando pelo guard.
        """


class GeminiProvider(LLMProvider):
    name = 'gemini'

    def __init__(
        self, model: str, api_key: SecretStr, thinking_level: str = 'low', max_output_tokens: int = 4096,
    ):
        self.model = model
        self._api_key = api_key
        self.thinking_level = thinking_level
        self.max_output_tokens = max_output_tokens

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
        return cls(
            model_name.removeprefix('gemini/'), settings.gemini_api_key,
            thinking_level=settings.llm_thinking_level,
            max_output_tokens=settings.llm_max_output_tokens,
        )

    def create_llm(
        self, timeout: float = 60, call_guard: CallGuard | None = None, retry_transient: bool = False,
    ) -> Any:
        from google.genai.types import HttpOptions, HttpRetryOptions, ThinkingConfig, ThinkingLevel

        from src.crew.llm import ReviewGeminiCompletion

        llm = ReviewGeminiCompletion(  # type: ignore[call-arg]  # timeout é aceito pelo modelo pydantic
            model=self.model,
            api_key=self._api_key.get_secret_value(),
            temperature=0.1,
            max_output_tokens=self.max_output_tokens,
            # Sem isso o CrewAI liga thinking com include_thoughts=True (nível padrão medium).
            thinking_config=ThinkingConfig(
                thinking_level=ThinkingLevel(self.thinking_level.upper()), include_thoughts=False,
            ),
            timeout=timeout,
            use_vertexai=False,
            client_params={
                # O SDK envia este prazo também como X-Server-Timeout: acima dele o servidor responde 504.
                'http_options': HttpOptions(
                    timeout=int(timeout * 1000),
                    retry_options=HttpRetryOptions(attempts=1),
                ),
            },
        )
        if call_guard is not None:
            llm.configure_call_guard(call_guard, retry_transient=retry_transient)
        return llm


def _approximate_tokens(text: str) -> int:
    # Aproximação fixa de 4 caracteres por token: suficiente para testar a contabilidade.
    return max(1, len(text) // 4)


def _message_text(messages: str | list[dict[str, Any]]) -> str:
    if isinstance(messages, str):
        return messages
    return '\n'.join(str(message.get('content', '')) for message in messages)


FAITHFUL_NARRATIVE = {
    'recomendacoes': [
        'Revisar manualmente os casos pela posição no ranking, sem tratar a ordem como decisão automática.',
        'Conferir primeiro os sinais de dispositivo novo e conta de destino recente.',
    ],
    'limitacoes': [
        'O score é heurístico e representa somente uma posição relativa no ranking.',
    ],
}


def factual_writer_response(messages: str | list[dict[str, Any]]) -> str:
    """Resposta fiel do Redator: narrativa geral, sem fatos, dado um contexto válido."""
    raw_context = messages if isinstance(messages, str) else messages[-1]['content']
    context = json.loads(raw_context)
    if not context.get('casos_top_k'):
        raise ValueError('Contexto do Redator sem casos_top_k.')
    return json.dumps(FAITHFUL_NARRATIVE, ensure_ascii=False)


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

    def create_llm(
        self, timeout: float = 60, call_guard: CallGuard | None = None, retry_transient: bool = False,
    ) -> FakeLLM:
        return FakeLLM(self.model, list(self._responders), call_guard)
