"""Documentação do case: avisos obrigatórios, links válidos e consistência com o projeto."""

import re
import tomllib
import unittest
from urllib.parse import unquote

from src.config import PROJECT_ROOT

CASE_DOCS = (
    'README.md', 'docs/roteiro-demo.md', 'docs/perguntas-entrevista.md',
    'docs/deploy.md', 'docs/lovable-prompt.md', 'docs/model_card.md',
)
LINK = re.compile(r'\]\(([^)\s]+)\)')


def read(path):
    return (PROJECT_ROOT / path).read_text(encoding='utf-8')


class CaseDocumentationTests(unittest.TestCase):
    def test_every_case_document_keeps_the_educational_notice(self):
        for path in CASE_DOCS:
            with self.subTest(path=path):
                text = read(path).lower()
                self.assertIn('educacional', text)
                self.assertRegex(text, r'n[ãa]o [ée] (um )?produto oficial do bradesco')
                self.assertIn('sintétic', text)

    def test_relative_links_point_to_existing_files(self):
        for path in CASE_DOCS:
            base = (PROJECT_ROOT / path).parent
            for target in LINK.findall(read(path)):
                if target.startswith(('http://', 'https://', '#', 'mailto:')):
                    continue
                with self.subTest(path=path, target=target):
                    self.assertTrue((base / unquote(target.split('#')[0])).exists(), target)

    def test_readme_is_a_case_study_with_required_sections(self):
        readme = read('README.md')
        for heading in (
            'Problema de negócio', 'Dados sintéticos', 'Arquitetura', 'Decisões e trade-offs',
            'Métricas', 'Limitações', 'Próximos passos', 'Deploy e links',
        ):
            with self.subTest(heading=heading):
                self.assertRegex(readme, rf'(?m)^## \d+\. {re.escape(heading)}')
        self.assertIn('```mermaid', readme)
        self.assertIn('Render', readme)
        self.assertIn('Vercel', readme)
        self.assertIn('actions/workflows/ci.yml/badge.svg', readme)

    def test_coverage_badge_respects_the_ci_minimum(self):
        minimum = tomllib.loads(read('pyproject.toml'))['tool']['coverage']['report']['fail_under']
        badge = re.search(r'img\.shields\.io/badge/cobertura-(\d+)%25', read('README.md'))
        self.assertIsNotNone(badge)
        self.assertGreaterEqual(int(badge.group(1)), minimum)

    def test_readme_metrics_match_versioned_metrics(self):
        import json

        metrics = json.loads(read('reports/metrics.json'))['modelo_isolation_forest']
        readme = read('README.md')
        self.assertIn(f"{metrics['pr_auc']:.3f}".replace('.', ','), readme)
        self.assertIn(f"{metrics['recall_at_k']['100']:.2f}".replace('.', ','), readme)

    def test_interview_questions_and_demo_script(self):
        questions = re.findall(r'(?m)^### (\d+)\. .+\?$', read('docs/perguntas-entrevista.md'))
        self.assertEqual([int(number) for number in questions], list(range(1, 16)))
        demo = read('docs/roteiro-demo.md')
        times = re.findall(r'(?m)^## (\d+):(\d+)[–-](\d+):(\d+)', demo)
        self.assertEqual(times[0][:2], ('0', '00'))
        self.assertEqual(times[-1][2:], ('5', '00'))
