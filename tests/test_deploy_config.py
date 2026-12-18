"""Valida render.yaml e os workflows sem precisar do Render nem do GitHub."""

import re
import unittest

import yaml

from src.config import PROJECT_ROOT

REQUIRED_SECRET_LIKE = {'API_ACCESS_KEY', 'GEMINI_API_KEY', 'ALLOW_LLM', 'CORS_ORIGINS', 'LLM_MODEL'}


def load(path):
    return yaml.safe_load((PROJECT_ROOT / path).read_text(encoding='utf-8'))


def triggers(workflow):
    # PyYAML lê a chave `on` como o booleano True.
    return workflow.get('on', workflow.get(True))


class RenderBlueprintTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = (PROJECT_ROOT / 'render.yaml').read_text(encoding='utf-8')
        cls.service = yaml.safe_load(cls.text)['services'][0]

    def test_docker_web_service_on_free_plan_with_health_check(self):
        expected = {
            'type': 'web', 'runtime': 'docker', 'plan': 'free', 'healthCheckPath': '/health',
            'dockerfilePath': './Dockerfile', 'branch': 'main',
        }
        self.assertEqual({key: self.service[key] for key in expected}, expected)
        self.assertTrue((PROJECT_ROOT / self.service['dockerfilePath']).exists())

    def test_auto_deploy_is_off_so_only_the_workflow_publishes(self):
        self.assertEqual(self.service['autoDeployTrigger'], 'off')
        self.assertNotIn('autoDeploy', self.service, 'campo antigo; use autoDeployTrigger')

    def test_env_vars_are_declared_without_values(self):
        variables = {item['key']: item for item in self.service['envVars']}
        self.assertTrue(REQUIRED_SECRET_LIKE <= set(variables))
        for key in REQUIRED_SECRET_LIKE:
            with self.subTest(key=key):
                self.assertEqual(variables[key], {'key': key, 'sync': False})
        self.assertEqual(variables['PORT'], {'key': 'PORT', 'value': '10000'})

    def test_blueprint_contains_no_secret_values(self):
        self.assertIsNone(re.search(r'AIza[0-9A-Za-z_-]{10,}', self.text))
        self.assertNotIn('api.render.com/deploy', self.text)
        self.assertIn('educacional', self.text)


class DeployWorkflowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = (PROJECT_ROOT / '.github/workflows/deploy.yml').read_text(encoding='utf-8')
        cls.workflow = yaml.safe_load(cls.text)
        cls.job = cls.workflow['jobs']['deploy']

    def test_runs_only_after_green_ci_on_main_push(self):
        run = triggers(self.workflow)['workflow_run']
        self.assertEqual((run['workflows'], run['types'], run['branches']), (['CI'], ['completed'], ['main']))
        condition = self.job['if']
        self.assertIn("github.event.workflow_run.conclusion == 'success'", condition)
        self.assertIn("github.event.workflow_run.event == 'push'", condition)
        self.assertEqual(self.workflow['permissions'], {'contents': 'read'})
        self.assertFalse(self.workflow['concurrency']['cancel-in-progress'])

    def test_deploys_the_tested_commit_and_smoke_tests_it(self):
        self.assertIn('workflow_run.head_sha', self.job['env']['COMMIT_SHA'])
        steps = {step.get('name'): step for step in self.job['steps']}
        hook = steps['Disparar deploy hook do Render']
        self.assertEqual(hook['env'], {'RENDER_DEPLOY_HOOK_URL': '${{ secrets.RENDER_DEPLOY_HOOK_URL }}'})
        self.assertIn('ref=${COMMIT_SHA}', hook['run'])
        smoke = steps['Smoke test da URL pública']
        self.assertEqual(smoke['env']['SMOKE_BASE_URL'], '${{ secrets.RENDER_API_URL }}')
        self.assertIn('src/deploy_smoke.py --commit "$COMMIT_SHA"', smoke['run'])

    def test_secrets_only_come_from_github_secrets(self):
        self.assertNotIn('onrender.com', self.text)
        self.assertNotIn('api.render.com', self.text)
        for line in self.text.splitlines():
            if 'RENDER_' in line and ':' in line and '${{' not in line and 'secrets' not in line.lower():
                self.assertNotRegex(line, r'https?://', line)


class CIWorkflowTests(unittest.TestCase):
    def test_docker_job_reuses_the_deploy_smoke_test(self):
        workflow = load('.github/workflows/ci.yml')
        self.assertEqual(set(triggers(workflow)), {'push', 'pull_request'})
        steps = workflow['jobs']['docker']['steps']
        smoke = next(step for step in steps if str(step.get('name', '')).startswith('Smoke test'))
        self.assertIn('python3 src/deploy_smoke.py', smoke['run'])
        self.assertIn('RENDER_GIT_COMMIT="$GITHUB_SHA"', smoke['run'])
