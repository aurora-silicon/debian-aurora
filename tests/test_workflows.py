from pathlib import Path
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / '.github/workflows'


class WorkflowConcurrencyTests(unittest.TestCase):
    def test_all_workflows_parse_as_yaml(self):
        files = sorted(WORKFLOWS.glob('*.yml'))
        self.assertTrue(files)
        for path in files:
            data = yaml.safe_load(path.read_text())
            self.assertIsInstance(data, dict, path.name)
            self.assertIn('jobs', data, path.name)

    def test_checks_restricts_push_to_main_and_cancels_stale_pr_runs(self):
        workflow = yaml.load((WORKFLOWS / 'checks.yml').read_text(), Loader=yaml.BaseLoader)
        self.assertEqual(workflow['on']['push']['branches'], ['main'])
        concurrency = workflow['concurrency']
        self.assertEqual(
            concurrency['group'],
            "checks-${{ github.event_name == 'pull_request' && format('pr-{0}', github.event.pull_request.number) || github.run_id }}",
        )
        self.assertEqual(concurrency['cancel-in-progress'], "${{ github.event_name == 'pull_request' }}")

    def test_pr_readiness_cancels_stale_per_pr_runs_only(self):
        workflow = yaml.load((WORKFLOWS / 'pr-readiness.yml').read_text(), Loader=yaml.BaseLoader)
        concurrency = workflow['jobs']['readiness']['concurrency']
        self.assertEqual(
            concurrency['cancel-in-progress'],
            '${{ (github.event.pull_request.number || github.event.issue.number || inputs.pr) && true || false }}',
        )

    def test_track_sources_isolates_pr_dry_runs_from_live_group(self):
        workflow = yaml.load((WORKFLOWS / 'track-sources.yml').read_text(), Loader=yaml.BaseLoader)
        concurrency = workflow['concurrency']
        self.assertEqual(
            concurrency['group'],
            "track-sources-${{ github.event_name == 'pull_request' && format('pr-{0}', github.event.pull_request.number) || 'live' }}",
        )
        self.assertEqual(concurrency['cancel-in-progress'], "${{ github.event_name == 'pull_request' }}")


if __name__ == '__main__':
    unittest.main()
