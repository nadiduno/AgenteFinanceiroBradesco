import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from pydantic import ValidationError

from src.config import PROJECT_ROOT, load_settings, resolve_db_path


def settings(**values):
    with patch('src.config.ENV_FILE', None), patch.dict(os.environ, values, clear=True):
        return load_settings()


class SettingsTests(unittest.TestCase):
    def test_defaults_match_env_example_names_and_safe_values(self):
        config = settings()
        self.assertFalse(config.allow_llm)
        self.assertFalse(config.use_text_features)
        self.assertEqual(config.cors_origins, ())
        self.assertEqual(config.llm_max_calls_per_minute, 10)
        self.assertEqual(config.llm_max_calls_per_run, 8)
        self.assertGreaterEqual(config.llm_max_calls_per_minute, config.llm_max_calls_per_run)
        self.assertEqual((config.llm_thinking_level, config.llm_max_output_tokens), ('low', 4096))
        self.assertEqual(config.llm_timeout_seconds, 60)
        self.assertEqual(config.database_path, (PROJECT_ROOT / 'data' / 'transacoes.db').resolve())
        self.assertIsNone(config.llm_price_input_per_mtok)
        example = (PROJECT_ROOT / '.env.example').read_text(encoding='utf-8')
        for name in config.model_fields:
            self.assertIn(name.upper() + '=', example, f'{name} ausente do .env.example')

    def test_booleans_accept_only_true_or_false(self):
        self.assertTrue(settings(ALLOW_LLM=' TRUE ').allow_llm)
        for value in ('1', 'yes', 'sim', 'on', ''):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                settings(ALLOW_LLM=value)

    def test_empty_cors_origins_means_no_browser_origin(self):
        for value in ('', '  ', '[]'):
            with self.subTest(value=value):
                self.assertEqual(settings(CORS_ORIGINS=value).cors_origins, ())
        self.assertEqual(
            settings(CORS_ORIGINS='["https://painel.vercel.app"]').cors_origins, ('https://painel.vercel.app',),
        )

    def test_secrets_never_appear_in_repr_or_errors(self):
        config = settings(API_ACCESS_KEY='api-ultrassecreta', GEMINI_API_KEY='gemini-ultrassecreta')
        self.assertNotIn('ultrassecreta', repr(config))
        with self.assertRaises(ValidationError) as raised:
            settings(API_ACCESS_KEY='mesma-ultrassecreta', GEMINI_API_KEY='mesma-ultrassecreta')
        self.assertNotIn('ultrassecreta', str(raised.exception))

    def test_env_file_is_read_and_environment_takes_precedence(self):
        with tempfile.TemporaryDirectory() as directory:
            env_file = Path(directory) / '.env'
            env_file.write_text('LLM_MODEL=gemini/arquivo\nLLM_TIMEOUT_SECONDS=30\n', encoding='utf-8')
            with (
                patch('src.config.ENV_FILE', env_file),
                patch.dict(os.environ, {'LLM_TIMEOUT_SECONDS': '15'}, clear=True),
            ):
                config = load_settings()
        self.assertEqual(config.llm_model, 'gemini/arquivo')
        self.assertEqual(config.llm_timeout_seconds, 15)

    def test_invalid_values_are_rejected(self):
        for values in (
            {'LLM_TIMEOUT_SECONDS': 'inf'}, {'LLM_TIMEOUT_SECONDS': '301'},
            {'LLM_MAX_CALLS_PER_MINUTE': '-1'}, {'LLM_PRICE_INPUT_PER_MTOK': '-0.1'},
            {'DATABASE_URL': 'sqlite:///'}, {'CORS_ORIGINS': '"https://a.example"'},
            {'LLM_THINKING_LEVEL': 'off'}, {'LLM_MAX_OUTPUT_TOKENS': '100'}, {'LLM_MAX_CALLS_PER_RUN': '0'},
        ):
            with self.subTest(values=values), self.assertRaises(ValidationError):
                settings(**values)

    def test_resolve_db_path_prefers_explicit_path_then_database_url(self):
        self.assertEqual(resolve_db_path('outro.db'), Path('outro.db'))
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / 'base.db'
            with patch('src.config.ENV_FILE', None), patch.dict(
                os.environ, {'DATABASE_URL': f'sqlite:///{target.as_posix()}'}, clear=True,
            ):
                self.assertEqual(resolve_db_path(), target.resolve())
        relative = {'DATABASE_URL': 'sqlite:///rel/x.db'}
        with patch('src.config.ENV_FILE', None), patch.dict(os.environ, relative, clear=True):
            self.assertEqual(resolve_db_path(), (PROJECT_ROOT / 'rel' / 'x.db').resolve())


if __name__ == '__main__':
    unittest.main()
