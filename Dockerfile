# syntax=docker/dockerfile:1
# Projeto educacional (bootcamp DIO), dados 100% sintéticos. Não é produto oficial do Bradesco.

# Etapa 1: instala as dependências travadas num ambiente virtual isolado.
FROM python:3.11-slim AS builder
ENV PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1
RUN python -m venv /opt/venv
ENV PATH=/opt/venv/bin:$PATH
COPY requirements.txt /tmp/requirements.txt
RUN pip install -r /tmp/requirements.txt

# Etapa 2: imagem final só com o venv, o código e a base sintética.
FROM python:3.11-slim AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH=/opt/venv/bin:$PATH \
    PORT=8000 \
    ALLOW_LLM=false \
    USE_TEXT_FEATURES=false \
    CREWAI_TELEMETRY_DISABLED=true \
    OTEL_SDK_DISABLED=true
RUN groupadd --system app \
    && useradd --system --gid app --create-home --home-dir /home/app app
WORKDIR /app
COPY --from=builder /opt/venv /opt/venv
COPY src ./src
COPY config ./config
COPY mcp_servers ./mcp_servers
# Base sintética gerada no build (semente 42); nenhum dado real entra na imagem.
RUN python -m src.utils.db_gen \
    && chown -R app:app /app/data
USER app
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD ["python", "-c", "import os, urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"PORT\", \"8000\")}/health', timeout=4)"]
# `sh -c` expande $PORT (definida pelo Render); `exec` mantém o uvicorn como PID 1.
CMD ["sh", "-c", "exec uvicorn src.api.app:app --host 0.0.0.0 --port ${PORT}"]
