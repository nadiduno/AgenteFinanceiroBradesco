import argparse
import json
import os
import sys

import yaml

from src.config import PROJECT_ROOT, load_settings, resolve_db_path
from src.crew.guardrails import REQUEST_ID, generate_validated_report, validate_report
from src.crew.providers import GeminiProvider, LLMProvider, read_token_usage
from src.crew.schemas import ExecutiveReport
from src.crew.tools import (
    _get_numeric_top_ten,
    build_deterministic_report,
    create_numeric_ranking_tool,
    verify_report_sources,
)
from src.observability import RunRecord, guardrail_outcome, track_run

AGENTS_CONFIG = PROJECT_ROOT / 'config' / 'agents.yaml'
TASKS_CONFIG = PROJECT_ROOT / 'config' / 'tasks.yaml'
MCP_SERVER = PROJECT_ROOT / 'mcp_servers' / 'sqlite_server.py'


def _read_configuration(path):
    with path.open(encoding='utf-8') as config_file:
        config = yaml.safe_load(config_file)
    if not isinstance(config, dict):
        raise ValueError(f'Configuração YAML inválida: {path.name}.')
    return config


def _prepare_model(timeout=60, call_guard=None, provider: LLMProvider | None = None):
    provider = provider or GeminiProvider.from_settings(load_settings())
    return provider.create_llm(timeout=timeout, call_guard=call_guard)


def build_writer_context(ranking) -> str:
    """Contexto do Redator: dados da tool, formato factual obrigatório e schema."""
    return json.dumps({
        'dados_tool': ranking,
        'formato_factual_obrigatorio': build_deterministic_report(ranking),
        'schema': ExecutiveReport.model_json_schema(),
    }, ensure_ascii=False)


def build_writer_description(base_description: str, error_message: str | None) -> str:
    if error_message is None:
        return base_description
    return base_description + (
        '\nA saída anterior foi rejeitada. Corrija somente o relatório '
        f'conforme este erro de validação:\n{error_message}'
    )


def _string_attribute(value, name, default):
    attribute = getattr(value, name, None)
    return attribute if isinstance(attribute, str) and attribute else default


def _validate_llm_report(candidate, ranking):
    return validate_report(candidate, ranking)[0]


def _run_real_report(top_n=10, db_path=None, call_guard=None, timeout=60, provider=None):
    """Executa a crew real e registra uma linha JSON de observabilidade."""
    settings = load_settings()
    record = RunRecord(
        request_id=REQUEST_ID.get(), modo='llm',
        provedor=provider.name if provider else 'gemini',
        modelo=provider.model if provider else (settings.llm_model.removeprefix('gemini/') or 'nao_configurado'),
        top_n=top_n,
    )
    stats: dict = {}
    created: dict = {}
    with track_run(record):
        try:
            return _execute_real_report(top_n, db_path, call_guard, timeout, provider, stats, created)
        finally:
            record.apply_guardrails(stats)
            if 'llm' in created:
                record.modelo = _string_attribute(created['llm'], 'model', record.modelo)
                record.apply_usage(
                    read_token_usage(created['llm']),
                    settings.llm_price_input_per_mtok, settings.llm_price_output_per_mtok,
                )


def _execute_real_report(top_n, db_path, call_guard, timeout, provider, stats, created):
    api_mode = call_guard is not None
    if provider is not None:
        llm = _prepare_model(timeout, call_guard, provider)
    elif api_mode:
        llm = _prepare_model(timeout, call_guard)
    else:
        llm = _prepare_model()
    created['llm'] = llm
    from crewai import Agent, Crew, Process, Task
    from crewai_tools.adapters.mcp_adapter import MCPServerAdapter
    from mcp import StdioServerParameters

    ranking_tool = (
        create_numeric_ranking_tool(db_path, top_n) if api_mode
        else create_numeric_ranking_tool()
    )
    numeric_tool_result = ranking_tool.run()
    ranking = json.loads(numeric_tool_result)
    if len(ranking) != top_n:
        raise ValueError('A ferramenta numérica não retornou a quantidade solicitada.')

    agents_config = _read_configuration(AGENTS_CONFIG)
    tasks_config = _read_configuration(TASKS_CONFIG)
    if api_mode:
        for configuration in (agents_config, tasks_config):
            for values in configuration.values():
                for key, value in values.items():
                    if isinstance(value, str):
                        values[key] = value.replace('top-10', f'top-{top_n}').replace(
                            'dez', str(top_n),
                        )
    mcp_parameters = StdioServerParameters(
        command=sys.executable,
        args=[str(MCP_SERVER)],
        cwd=str(PROJECT_ROOT),
        env=(
            {**os.environ, 'DATABASE_URL': f'sqlite:///{resolve_db_path(db_path).resolve()}'}
            if api_mode else None
        ),
    )
    with MCPServerAdapter(mcp_parameters, connect_timeout=60) as mcp_tools:
        analyst = Agent(
            config=agents_config['analista_sql'],
            llm=llm,
            tools=list(mcp_tools),
            verbose=False,
        )
        scientist = Agent(
            config=agents_config['cientista_dados'],
            llm=llm,
            tools=[ranking_tool],
            verbose=False,
        )
        writer = Agent(
            config=agents_config['redator_executivo'],
            llm=llm,
            verbose=False,
        )
        # description/expected_output vêm de `config`.
        sql_task = Task(config=tasks_config['consulta_sql'], agent=analyst)  # type: ignore[call-arg]
        numeric_task = Task(  # type: ignore[call-arg]
            config=tasks_config['ranking_numerico'],
            agent=scientist,
            context=[sql_task],
        )
        crew = Crew(
            agents=[analyst, scientist, writer],
            tasks=[sql_task, numeric_task],
            process=Process.sequential,
            verbose=False,
            max_rpm=5,
            memory=False,
        )
        crew.kickoff()
        writer_context = build_writer_context(ranking)

        def generate(error_message):
            stats['tentativas'] = stats.get('tentativas', 0) + 1
            description = build_writer_description(
                tasks_config['relatorio_executivo']['description'], error_message,
            )
            # JSON bruto evita retries ocultos do conversor output_pydantic.
            task = Task(
                description=description,
                expected_output=tasks_config['relatorio_executivo']['expected_output'],
                agent=writer,
            )
            return writer.execute_task(task, context=writer_context)

        if api_mode:
            report, _ = generate_validated_report(generate, ranking, db_path, top_n)
            audit = verify_report_sources(report, ranking, db_path, top_n)
        else:
            report, _ = generate_validated_report(generate, ranking)
            audit = verify_report_sources(report, ranking)
        stats['resultado'] = guardrail_outcome(report, stats.get('tentativas', 0))
        return report, audit


def main(argv=None):
    parser = argparse.ArgumentParser(
        description='Gera relatório de prioridade de revisão de transações.'
    )
    parser.add_argument(
        '--dry-run',
        action='store_true',
        help='Gera relatório determinístico sem inicializar LLM ou servidor MCP.',
    )
    args = parser.parse_args(argv)

    if args.dry_run:
        record = RunRecord(
            request_id=REQUEST_ID.get(), modo='deterministico',
            provedor='nenhum', modelo='nenhum', top_n=10,
        )
        with track_run(record):
            ranking = _get_numeric_top_ten()
            report, _ = validate_report(build_deterministic_report(ranking), ranking)
            audit = verify_report_sources(report, ranking)
            record.guardrails = 'aprovado'
        print(json.dumps({
            'relatorio': report,
            'auditoria': audit,
        }, ensure_ascii=False, indent=2))
        return 0

    report, audit = _run_real_report()
    print(json.dumps({
        'relatorio': report,
        'auditoria': audit,
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
