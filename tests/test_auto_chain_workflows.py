import importlib.util
from pathlib import Path
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / 'scripts'
WORKFLOWS = ROOT / '.github/workflows'

spec = importlib.util.spec_from_file_location('resolve_chained_run', SCRIPTS / 'resolve-chained-run.py')
resolver = importlib.util.module_from_spec(spec)
spec.loader.exec_module(resolver)


class DebianAutoChainTests(unittest.TestCase):
    def test_resolve_images_skips_when_publish_or_deploy_did_not_succeed(self):
        sha = '88788823baf58a3827db55a290e6e6c94d460204'
        for jobs in (
            [],
            [{'name': 'publish', 'conclusion': 'skipped'}],
            [{'name': 'publish', 'conclusion': 'success'}, {'name': 'deploy', 'conclusion': 'skipped'}],
        ):
            result = resolver.resolve_images(jobs, [], sha, '179')
            self.assertFalse(result['should_build'])
            self.assertEqual(result['profiles'], [])
            self.assertEqual(result['release_tag'], '')

    def test_resolve_images_picks_testing_release_matching_run_number_and_sha(self):
        sha = '88788823baf58a3827db55a290e6e6c94d460204'
        jobs = [
            {'name': 'publish', 'conclusion': 'success'},
            {'name': 'deploy / deploy', 'conclusion': 'success'},
        ]
        releases = [
            {'tag_name': 'edge-20261219.179', 'draft': False, 'target_commitish': sha,
             'published_at': '2026-12-19T06:53:22Z'},
            {'tag_name': 'testing-20261219.178', 'draft': False, 'target_commitish': sha,
             'published_at': '2026-12-19T05:45:11Z'},
            {'tag_name': 'testing-20261219.179', 'draft': False, 'target_commitish': sha,
             'published_at': '2026-12-19T06:53:21Z'},
        ]
        result = resolver.resolve_images(jobs, releases, sha, '179')
        self.assertTrue(result['should_build'])
        self.assertEqual(result['release_tag'], 'testing-20261219.179')
        self.assertEqual(result['profiles'], ['debian-kde', 'debian-gnome', 'debian-minimal'])

    def test_resolve_images_fails_loudly_when_testing_release_missing(self):
        jobs = [
            {'name': 'publish', 'conclusion': 'success'},
            {'name': 'deploy / deploy', 'conclusion': 'success'},
        ]
        with self.assertRaisesRegex(ValueError, 'no matching testing-\\*\\.179 release'):
            resolver.resolve_images(jobs, [], 'a' * 40, '179')

    def test_resolve_payloads_publishes_built_non_expired_profiles_in_order(self):
        jobs = [{'name': 'image (debian-kde)', 'steps': [
            {'name': resolver.EDGE_STEP_NAME, 'conclusion': 'skipped'},
        ]}]
        artifacts = [
            {'name': 'debian-minimal-candidate', 'expired': False},
            {'name': 'debian-kde-candidate', 'expired': False},
            {'name': 'debian-gnome-candidate', 'expired': True},
        ]
        result = resolver.resolve_payloads(jobs, artifacts)
        self.assertTrue(result['should_publish'])
        self.assertEqual(result['profiles'], ['debian-kde', 'debian-minimal'])

    def test_resolve_payloads_skips_edge_images_and_empty_runs(self):
        edge_jobs = [{'name': 'image (debian-kde)', 'steps': [
            {'name': resolver.EDGE_STEP_NAME, 'conclusion': 'success'},
        ]}]
        artifacts = [{'name': 'debian-kde-candidate', 'expired': False}]
        edge_result = resolver.resolve_payloads(edge_jobs, artifacts)
        self.assertFalse(edge_result['should_publish'])
        self.assertEqual(edge_result['profiles'], [])

        empty_result = resolver.resolve_payloads([], [])
        self.assertFalse(empty_result['should_publish'])
        self.assertEqual(empty_result['profiles'], [])

    def test_workflows_guard_auto_chaining_with_opt_in_var_and_preserve_dispatch(self):
        images = yaml.load((WORKFLOWS / 'images.yml').read_text(), Loader=yaml.BaseLoader)
        self.assertEqual(images['on']['workflow_run']['workflows'], ['Debian Aurora packages'])
        self.assertEqual(images['on']['workflow_run']['branches'], ['main'])
        self.assertIn('profile', images['on']['workflow_dispatch']['inputs'])
        self.assertIn('release-tag', images['on']['workflow_dispatch']['inputs'])
        self.assertIn("vars.AUTO_BUILD_IMAGES == 'true'", images['jobs']['resolve']['if'])
        self.assertIn("github.event.workflow_run.head_branch == 'main'", images['jobs']['resolve']['if'])

        payload = yaml.load((WORKFLOWS / 'publish-payload.yml').read_text(), Loader=yaml.BaseLoader)
        self.assertEqual(payload['on']['workflow_run']['workflows'], ['Debian Aurora images'])
        self.assertEqual(payload['on']['workflow_run']['branches'], ['main'])
        self.assertIn('profile', payload['on']['workflow_dispatch']['inputs'])
        self.assertIn('image-run', payload['on']['workflow_dispatch']['inputs'])
        self.assertIn("vars.AUTO_BUILD_IMAGES == 'true'", payload['jobs']['resolve']['if'])
        self.assertIn("github.event.workflow_run.head_branch == 'main'", payload['jobs']['resolve']['if'])


if __name__ == '__main__':
    unittest.main()
