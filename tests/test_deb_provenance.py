import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import deb_provenance as provenance
import recipe

REPOSITORY = 'aurora-silicon/debian-aurora'
RUN = 42
COMMIT = 'a' * 40
REF = 'refs/heads/main'


def planned(name):
    return {'name': name, 'runner': 'ubuntu-24.04-arm', 'version': '2:1-1',
            'binaries': {name: 'arm64', f'{name}-data': 'all'}, 'debug': [f'{name}-dbgsym']}


def job(package, attempt, job_id, level=0, **overrides):
    return {'name': f'level{level} / build ({package})', 'id': job_id, 'run_id': RUN, 'run_attempt': attempt,
            'status': 'completed', 'conclusion': 'success', 'runner_group_name': 'GitHub Actions',
            'labels': ['ubuntu-24.04-arm'], 'runner_id': 500 + attempt,
            'runner_name': f'hosted-{attempt}',
            'started_at': f'2026-12-01T1{attempt}:00:00Z',
            'completed_at': f'2026-12-01T1{attempt}:05:00Z', **overrides}


class NamespaceGateTests(unittest.TestCase):
    def test_route_is_checked_case_sensitively_before_build_scheduling(self):
        workflow = yaml.load((ROOT / '.github/workflows/package-level.yml').read_text(), Loader=yaml.BaseLoader)
        gate, build = (workflow['jobs'][name] for name in ('gate', 'build'))
        self.assertEqual(gate['runs-on'], 'ubuntu-24.04')
        self.assertEqual(build['needs'], 'gate')
        self.assertIn(provenance.NAMESPACE_LABEL, build['runs-on'])
        self.assertIn(provenance.NAMESPACE_AMD64_LABEL, build['runs-on'])
        self.assertNotIn('aurora-gcp-arm64', build['runs-on'])
        for hosted_pkg in ('aurora-sep-luks', 'firefox', 'libva-v4l2-request', 'speakerguardd-v2'):
            self.assertIn(f'"{hosted_pkg}"', build['runs-on'])
        self.assertIn("needs.gate.outputs.namespace-allowed == 'true'", build['runs-on'])
        self.assertEqual(gate['outputs']['namespace-allowed'], '${{ steps.route.outputs.namespace-allowed }}')
        step = next(step for step in gate['steps'] if step.get('id') == 'route')
        self.assertEqual(step['env']['NAMESPACE_OPT_IN'], '${{ vars.AURORA_NAMESPACE_CI }}')
        self.assertEqual(step['env']['NAMESPACE_REQUESTED'], '${{ inputs.allow-namespace }}')
        valid = {'NAMESPACE_REQUESTED': 'true', 'NAMESPACE_OPT_IN': 'on', 'GITHUB_REPOSITORY': REPOSITORY, 'GITHUB_REF': REF,
                 'GITHUB_WORKFLOW_REF': f'{REPOSITORY}/.github/workflows/packages.yml@{REF}',
                 'GITHUB_EVENT_NAME': 'push'}
        cases = [({}, 'true'), ({'GITHUB_EVENT_NAME': 'workflow_dispatch'}, 'true'),
                 ({'GITHUB_REF': 'refs/heads/Main'}, 'false'),
                 ({'GITHUB_REPOSITORY': 'Aurora-Silicon/debian-aurora'}, 'false'),
                 ({'GITHUB_WORKFLOW_REF': valid['GITHUB_WORKFLOW_REF'].replace('packages.yml', 'Packages.yml')}, 'false'),
                 ({'NAMESPACE_OPT_IN': 'On'}, 'false'), ({'NAMESPACE_REQUESTED': 'false'}, 'false'),
                 ({'GITHUB_EVENT_NAME': 'pull_request'}, 'false')]
        with tempfile.TemporaryDirectory() as scratch:
            output = Path(scratch) / 'output'
            for changes, expected in cases:
                with self.subTest(changes=changes):
                    output.write_text('')
                    subprocess.run(['bash', '-e', '-c', step['run']], check=True,
                                   env={**os.environ, **valid, **changes, 'GITHUB_OUTPUT': str(output)})
                    self.assertEqual(output.read_text(), f'namespace-allowed={expected}\nubicloud-allowed=false\n')

    def test_ubicloud_route_is_off_by_default_and_needs_the_same_trusted_context(self):
        workflow = yaml.load((ROOT / '.github/workflows/package-level.yml').read_text(), Loader=yaml.BaseLoader)
        gate, build = (workflow['jobs'][name] for name in ('gate', 'build'))
        self.assertIn('ubicloud-standard-30-arm', build['runs-on'])
        self.assertTrue(build['runs-on'].startswith("${{ needs.gate.outputs.ubicloud-allowed == 'true' &&"))
        self.assertEqual(gate['outputs']['ubicloud-allowed'], '${{ steps.route.outputs.ubicloud-allowed }}')
        step = next(step for step in gate['steps'] if step.get('id') == 'route')
        self.assertEqual(step['env']['UBICLOUD_OPT_IN'], '${{ vars.AURORA_UBICLOUD_ARM64 }}')
        self.assertEqual(step['env']['UBICLOUD_REQUESTED'], '${{ inputs.allow-ubicloud }}')
        valid = {'UBICLOUD_REQUESTED': 'true', 'UBICLOUD_OPT_IN': 'on', 'GITHUB_REPOSITORY': REPOSITORY, 'GITHUB_REF': REF,
                 'GITHUB_WORKFLOW_REF': f'{REPOSITORY}/.github/workflows/packages.yml@{REF}',
                 'GITHUB_EVENT_NAME': 'push'}
        cases = [({}, 'true'), ({'GITHUB_EVENT_NAME': 'workflow_dispatch'}, 'true'),
                 ({'UBICLOUD_OPT_IN': ''}, 'false'), ({'UBICLOUD_OPT_IN': 'On'}, 'false'),
                 ({'UBICLOUD_REQUESTED': 'false'}, 'false'), ({'GITHUB_REF': 'refs/heads/Main'}, 'false'),
                 ({'GITHUB_REPOSITORY': 'Aurora-Silicon/debian-aurora'}, 'false'),
                 ({'GITHUB_WORKFLOW_REF': valid['GITHUB_WORKFLOW_REF'].replace('packages.yml', 'Packages.yml')}, 'false'),
                 ({'GITHUB_EVENT_NAME': 'pull_request'}, 'false')]
        with tempfile.TemporaryDirectory() as scratch:
            output = Path(scratch) / 'output'
            for changes, expected in cases:
                with self.subTest(changes=changes):
                    output.write_text('')
                    env = {k: v for k, v in os.environ.items() if not k.startswith(('NAMESPACE_', 'UBICLOUD_'))}
                    subprocess.run(['bash', '-e', '-c', step['run']], check=True,
                                   env={**env, **valid, **changes, 'GITHUB_OUTPUT': str(output)})
                    self.assertEqual(output.read_text(), f'namespace-allowed=false\nubicloud-allowed={expected}\n')

    def test_dependency_inputs_use_only_resolved_artifacts_and_verify_before_build(self):
        workflow = yaml.load((ROOT / '.github/workflows/package-level.yml').read_text(), Loader=yaml.BaseLoader)
        steps = workflow['jobs']['build']['steps']
        download = next(index for index, step in enumerate(steps) if 'artifact-ids' in step.get('with', {}))
        verify = next(index for index, step in enumerate(steps) if 'deb_provenance.py verify' in step.get('run', ''))
        build = next(index for index, step in enumerate(steps) if 'scripts/build-package' in step.get('run', ''))
        self.assertEqual(steps[download]['with'], {'artifact-ids': '${{ needs.gate.outputs.artifact-ids }}',
                                                   'path': 'out/dependencies'})
        self.assertLess(download, verify)
        self.assertLess(verify, build)
        caller = yaml.load((ROOT / '.github/workflows/packages.yml').read_text(), Loader=yaml.BaseLoader)
        for level in ('level1', 'level2', 'level3', 'level4'):
            self.assertEqual(caller['jobs'][level]['with']['package-plan'], '${{ toJSON(needs.plan.outputs) }}')

    def test_deploy_pages_workflow_call_forwards_signing_secrets(self):
        deploy_pages = yaml.load((ROOT / '.github/workflows/deploy-pages.yml').read_text(), Loader=yaml.BaseLoader)
        packages = yaml.load((ROOT / '.github/workflows/packages.yml').read_text(), Loader=yaml.BaseLoader)
        expected = ('DEBIAN_SIGNING_KEY', 'DEBIAN_SIGNING_PASSPHRASE')
        self.assertEqual(deploy_pages['jobs']['refresh']['environment'], 'testing-signing')
        declared = deploy_pages['on']['workflow_call']['secrets']
        for name in expected:
            self.assertIn(name, declared)
            self.assertEqual(declared[name]['required'], 'false')
        deploy_job = packages['jobs']['deploy']
        self.assertEqual(deploy_job['uses'], './.github/workflows/deploy-pages.yml')
        for name in expected:
            self.assertEqual(deploy_job['secrets'][name], f'${{{{ secrets.{name} }}}}')

    def test_incremental_reuse_workflow_guards_and_ordering(self):
        packages = yaml.load((ROOT / '.github/workflows/packages.yml').read_text(), Loader=yaml.BaseLoader)
        level_wf = yaml.load((ROOT / '.github/workflows/package-level.yml').read_text(), Loader=yaml.BaseLoader)
        self.assertIn('rebuild-all', packages['on']['workflow_dispatch']['inputs'])
        self.assertIn('reused', packages['jobs']['plan']['outputs'])
        for level in ('level0', 'level1', 'level2', 'level3', 'level4'):
            self.assertIn(f"needs.plan.outputs.{level} != '[]'", packages['jobs'][level]['if'])
        for level in ('level1', 'level2', 'level3', 'level4'):
            self.assertIn("needs.level0.result == 'skipped'", packages['jobs'][level]['if'])
        sign_if = packages['jobs']['sign']['if']
        for level in ('level0', 'level1', 'level2', 'level3', 'level4'):
            self.assertIn(f"needs.{level}.result == 'success' || needs.{level}.result == 'skipped'", sign_if)
        sign_steps = packages['jobs']['sign']['steps']
        verify_plan = next(i for i, s in enumerate(sign_steps) if '--verify-plan' in s.get('run', ''))
        resolve = next(i for i, s in enumerate(sign_steps) if 'deb_provenance.py resolve' in s.get('run', ''))
        stage = next(i for i, s in enumerate(sign_steps) if '--stage-reused' in s.get('run', ''))
        sign = next(i for i, s in enumerate(sign_steps) if 'sign-repository.py' in s.get('run', ''))
        self.assertLess(verify_plan, resolve)
        self.assertLess(resolve, stage)
        self.assertLess(stage, sign)
        build_steps = level_wf['jobs']['build']['steps']
        verify_dep = next(i for i, s in enumerate(build_steps) if 'deb_provenance.py verify' in s.get('run', ''))
        stage_dep = next(i for i, s in enumerate(build_steps) if '--stage-reused' in s.get('run', ''))
        build_pkg = next(i for i, s in enumerate(build_steps) if 'scripts/build-package' in s.get('run', ''))
        self.assertLess(verify_dep, stage_dep)
        self.assertLess(stage_dep, build_pkg)


class ArtifactSelectionTests(unittest.TestCase):
    def setUp(self):
        self.plan = {'allow-namespace': 'true', 'level0': json.dumps([planned('aura'), planned('mesa')]),
                     'level1': json.dumps([planned('linux-aurora')]), 'level2': '[]', 'level3': '[]', 'level4': '[]'}
        self.jobs = [job('aura', 2, 12), job('aura', 1, 11), job('mesa', 1, 13),
                     job('mesa', 2, 15, runner_id=501, runner_name='hosted-1',
                         started_at='2026-12-01T11:00:00Z', completed_at='2026-12-01T11:05:00Z'),
                     job('linux-aurora', 2, 14, level=1)]
        self.artifacts = [self.artifact('aura', 1, 101), self.artifact('aura', 2, 102),
                          self.artifact('mesa', 1, 103), self.artifact('linux-aurora', 2, 104),
                          self.artifact('unplanned', 2, 105)]
        self.receipts = {i: [self.receipt(i + 90)] for i in range(11, 15)}
        self.receipts[15] = []

    @staticmethod
    def artifact(package, attempt, artifact_id):
        return {'id': artifact_id, 'name': f'debian-package-{package}-attempt-{attempt}', 'expired': False}

    @staticmethod
    def receipt(artifact_id):
        return {'annotation_level': 'notice', 'title': provenance.RECEIPT_TITLE, 'message': f'{artifact_id} ' + 'b' * 64}

    def api(self, endpoint):
        if '/jobs?' in endpoint:
            self.assertIn('filter=all', endpoint)
            return [{'jobs': self.jobs[:2]}, {'jobs': self.jobs[2:]}]
        if '/artifacts?' in endpoint:
            return [{'artifacts': self.artifacts}]
        check_run = int(endpoint.split('/')[-2])
        return [self.receipts[check_run]]

    def resolve(self, before=1):
        with patch.object(provenance, 'gh_pages', side_effect=self.api) as api:
            try:
                return provenance.resolve_artifacts(self.plan, before, REPOSITORY, RUN)
            finally:
                self.endpoints = [call.args[0] for call in api.call_args_list]

    def test_partial_rerun_selects_latest_per_recipe_and_only_earlier_levels(self):
        selected = self.resolve()
        self.assertEqual([producer['id'] for producer in selected], [102, 103])
        self.assertEqual([producer['invocation'].rsplit('/', 1)[-1] for producer in selected], ['2', '1'])
        self.assertFalse(any(f'/check-runs/{i}/' in endpoint for i in (11, 14, 15) for endpoint in self.endpoints))
        self.assertEqual([producer['id'] for producer in self.resolve(before=4)], [102, 103, 104])

    def test_copied_job_in_later_attempt_retains_middle_producing_attempt(self):
        self.jobs = [
            job('aura', 1, 11, conclusion='failure'),
            job('aura', 2, 12),
            job('aura', 3, 16, runner_id=502, runner_name='hosted-2',
                started_at='2026-12-01T12:00:00Z', completed_at='2026-12-01T12:05:00Z'),
            job('mesa', 1, 13),
            job('mesa', 2, 15, runner_id=501, runner_name='hosted-1',
                started_at='2026-12-01T11:00:00Z', completed_at='2026-12-01T11:05:00Z'),
            job('mesa', 3, 17, runner_id=501, runner_name='hosted-1',
                started_at='2026-12-01T11:00:00Z', completed_at='2026-12-01T11:05:00Z'),
        ]
        self.receipts[16] = []
        self.receipts[17] = []
        selected = self.resolve()
        self.assertEqual([producer['id'] for producer in selected], [102, 103])
        self.assertEqual([producer['invocation'].rsplit('/', 1)[-1] for producer in selected], ['2', '1'])
        self.assertFalse(any(f'/check-runs/{i}/' in endpoint for i in (11, 15, 16, 17) for endpoint in self.endpoints))

    def test_superseded_attempt_is_rejected(self):
        self.receipts[12] = [self.receipt(101)]
        with self.assertRaisesRegex(ValueError, 'available debian-package-aura-attempt-2'):
            self.resolve()

    def test_does_not_fall_back_to_a_superseded_success(self):
        self.jobs[0]['conclusion'] = 'failure'
        with self.assertRaisesRegex(ValueError, 'effective build job did not succeed'):
            self.resolve()

    def test_sibling_receipt_cannot_fill_in_for_expected_job(self):
        self.receipts[12] = []
        self.receipts[13].append(self.receipt(102))
        with self.assertRaisesRegex(ValueError, 'check run 12 has no unique artifact receipt'):
            self.resolve()

    def test_rejects_same_attempt_artifact_of_another_package(self):
        self.receipts[12] = [self.receipt(104)]
        with self.assertRaisesRegex(ValueError, 'did not identify an available'):
            self.resolve()

    def test_managed_profile_accepts_matching_arch_packages_and_rejects_mismatch(self):
        job = self.jobs[-1]
        job.update(runner_group_name='Default', runner_group_id=1, runner_name='nsc-runner-example',
                   labels=[provenance.NAMESPACE_LABEL])
        self.assertEqual(self.resolve(before=4)[-1]['runner_environment'], 'self-hosted')
        # Any arm64 package may use namespace-profile-linux-arm64-8x16; amd64 packages require namespace-profile-linux-amd64-build.
        arm_pkg = dict(job, name='level0 / build (mesa-aurora)')
        self.assertEqual(provenance.effective_job([arm_pkg], RUN, 'level0', 'mesa-aurora', 'ubuntu-24.04-arm', True)[1], 'self-hosted')
        amd_pkg = dict(job, name='level0 / build (fex-guest)', labels=[provenance.NAMESPACE_AMD64_LABEL])
        self.assertEqual(provenance.effective_job([amd_pkg], RUN, 'level0', 'fex-guest', 'ubuntu-24.04', True)[1], 'self-hosted')
        for delta in ({'runner_group_id': 2}, {'labels': ['self-hosted']}, {'labels': [provenance.NAMESPACE_AMD64_LABEL]}, {'runner_name': 'other'}):
            with self.assertRaisesRegex(ValueError, 'eligible runner'):
                provenance.effective_job([job | delta], RUN, 'level1', 'linux-aurora', 'ubuntu-24.04-arm', True)
        with self.assertRaisesRegex(ValueError, 'eligible runner'):
            provenance.effective_job([amd_pkg | {'labels': [provenance.NAMESPACE_LABEL]}], RUN, 'level0', 'fex-guest', 'ubuntu-24.04', True)
        self.plan['allow-namespace'] = 'false'
        with self.assertRaisesRegex(ValueError, 'eligible runner'):
            self.resolve(before=4)

    def test_the_32_core_size_is_accepted_only_for_the_kernel_and_mesa(self):
        large = dict(self.jobs[-1], runner_group_name='Default', runner_group_id=1, runner_name='nsc-runner-example',
                     labels=[provenance.NAMESPACE_LARGE_LABEL])
        for package in ('linux-aurora', 'mesa'):
            job = dict(large, name=f'level0 / build ({package})')
            self.assertEqual(provenance.effective_job([job], RUN, 'level0', package, 'ubuntu-24.04-arm', True)[1],
                             'self-hosted')
            for change, allowed in (({'runner_name': 'other'}, True), ({'runner_group_id': 2}, True), ({}, False)):
                with self.assertRaisesRegex(ValueError, 'eligible runner'):
                    provenance.effective_job([job | change], RUN, 'level0', package, 'ubuntu-24.04-arm', allowed)
            with self.assertRaisesRegex(ValueError, 'eligible runner'):
                provenance.effective_job([job], RUN, 'level0', package, 'ubuntu-24.04', True)
        with self.assertRaisesRegex(ValueError, 'eligible runner'):
            provenance.effective_job([dict(large, name='level0 / build (kwin)')], RUN, 'level0', 'kwin',
                                     'ubuntu-24.04-arm', True)

    def test_the_workflow_sends_only_accepted_packages_to_the_32_core_size(self):
        workflow = yaml.load((ROOT / '.github/workflows/package-level.yml').read_text(), Loader=yaml.BaseLoader)
        packages = ', '.join(f'"{name}"' for name in sorted(provenance.NAMESPACE_LARGE_PACKAGES)).replace(', ', ',')
        self.assertIn(f"contains(fromJSON('[{packages}]'), matrix.package.name) && "
                      f"'{provenance.NAMESPACE_LARGE_LABEL}'", workflow['jobs']['build']['runs-on'])

    def test_ubicloud_runner_is_accepted_only_when_allowed_and_exact(self):
        job = self.jobs[-1] | {'runner_group_name': 'Default', 'runner_group_id': 1,
                               'runner_name': 'gr' + 'a1b2c3d4e5f6g7h8i9j0k1l2', 'labels': ['ubicloud-standard-30-arm']}
        arm = dict(job, name='level1 / build (linux-aurora)')
        self.assertEqual(provenance.effective_job([arm], RUN, 'level1', 'linux-aurora', 'ubuntu-24.04-arm', False, True)[1],
                         'self-hosted')
        small = arm | {'labels': ['ubicloud-standard-16-arm']}
        self.assertEqual(provenance.effective_job([small], RUN, 'level1', 'linux-aurora', 'ubuntu-24.04-arm', False, True)[1],
                         'self-hosted')
        # Flag off (default): a Ubicloud job is not an eligible producer, with or without Namespace.
        for allow_namespace in (False, True):
            with self.assertRaisesRegex(ValueError, 'eligible runner'):
                provenance.effective_job([arm], RUN, 'level1', 'linux-aurora', 'ubuntu-24.04-arm', allow_namespace)
        for delta in ({'runner_group_id': 2}, {'runner_group_name': 'GitHub Actions'},
                      {'labels': ['ubicloud-standard-16']}, {'labels': ['ubicloud-standard-30-arm', 'self-hosted']},
                      {'labels': [provenance.NAMESPACE_LABEL]}, {'runner_name': 'gr' + 'A1b2c3d4e5f6g7h8i9j0k1l2'},
                      {'runner_name': 'gr' + 'a1b2c3d4e5f6g7h8i9j0k1l'}, {'runner_name': 'nsc-runner-example'},
                      {'runner_name': 'xgr' + 'a1b2c3d4e5f6g7h8i9j0k1l2'}, {'runner_name': None}):
            with self.subTest(delta=delta), self.assertRaisesRegex(ValueError, 'eligible runner'):
                provenance.effective_job([arm | delta], RUN, 'level1', 'linux-aurora', 'ubuntu-24.04-arm', False, True)
        # amd64 recipes never go to Ubicloud.
        amd = dict(job, name='level0 / build (fex-guest)')
        with self.assertRaisesRegex(ValueError, 'eligible runner'):
            provenance.effective_job([amd], RUN, 'level0', 'fex-guest', 'ubuntu-24.04', False, True)
        # resolve() reads the plan's allow-ubicloud output.
        self.jobs[-1].update(runner_group_name='Default', runner_group_id=1,
                             runner_name='gr' + 'a1b2c3d4e5f6g7h8i9j0k1l2', labels=['ubicloud-standard-16-arm'])
        with self.assertRaisesRegex(ValueError, 'eligible runner'):
            self.resolve(before=4)
        self.plan['allow-ubicloud'] = 'true'
        self.assertEqual(self.resolve(before=4)[-1]['runner_environment'], 'self-hosted')

    def test_wrong_runner_group_is_rejected_and_hosted_fallback_works(self):
        self.jobs[0]['runner_group_name'] = 'other'
        with self.assertRaisesRegex(ValueError, 'eligible runner'):
            self.resolve()
        self.jobs[0].update(runner_group_name='GitHub Actions', labels=['ubuntu-24.04-arm'])
        self.assertEqual(self.resolve()[0]['runner_environment'], 'github-hosted')

    def test_planned_reused_filters_by_level_and_allows_empty_producers_in_cli(self):
        plan = {
            'allow-namespace': 'true',
            'level0': '[]',
            'level1': json.dumps([planned('linux-aurora')]),
            'level2': '[]',
            'level3': '[]',
            'level4': '[]',
            'reused': json.dumps([
                {'level': 0, 'name': 'aura', 'source': 'aura', 'version': '2:1-1', 'binaries': {'aura': 'arm64'}},
                {'level': 1, 'name': 'mesa', 'source': 'mesa', 'version': '2:1-1', 'binaries': {'mesa': 'arm64'}},
            ]),
        }
        self.assertEqual([r['name'] for r in provenance.planned_reused(plan, 1)], ['aura'])
        self.assertEqual([r['name'] for r in provenance.planned_reused(plan, 4)], ['aura', 'mesa'])
        with tempfile.TemporaryDirectory() as scratch:
            output = Path(scratch) / 'github_output'
            env = {
                'GITHUB_REPOSITORY': REPOSITORY,
                'GITHUB_RUN_ID': str(RUN),
                'GITHUB_OUTPUT': str(output),
                'PACKAGE_PLAN': json.dumps(plan),
            }
            with patch.dict(os.environ, env, clear=False), patch.object(sys, 'argv', ['deb_provenance.py', 'resolve', '--before-level', '1']):
                provenance.main()
            self.assertEqual(output.read_text(), 'artifact-ids=\nproducers=[]\nhas-reused=true\n')
            empty_plan = dict(plan, reused='[]')
            with patch.dict(os.environ, {**env, 'PACKAGE_PLAN': json.dumps(empty_plan)}, clear=False), \
                 patch.object(sys, 'argv', ['deb_provenance.py', 'resolve', '--before-level', '1']):
                with self.assertRaisesRegex(ValueError, 'no planned package artifacts'):
                    provenance.main()


@unittest.skipUnless(shutil.which('dpkg-deb'), 'requires dpkg-deb')
class PackageProvenanceTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.download = self.root / 'unsigned'
        self.producer = {'recipe': planned('aura'), 'name': 'debian-package-aura-attempt-2',
                         'runner_environment': 'self-hosted',
                         'invocation': f'https://github.com/{REPOSITORY}/actions/runs/{RUN}/attempts/2'}
        self.artifact = self.download / self.producer['name']
        self.artifact.mkdir(parents=True)
        self.output = self.root / 'candidate'
        self.bundle = self.artifact / 'provenance.jsonl'
        self.bundle.write_text('bundle from the exact build job')
        self.producer['bundle_digest'] = provenance.sha256(self.bundle)
        self.manifest = self.artifact / 'debian-package-aura.sha256'
        self.certificate = {'runnerEnvironment': 'self-hosted', 'runInvocationURI': self.producer['invocation']}
        self.deb = self.make_deb()
        self.subject = {'name': self.manifest.name, 'digest': {}}

    def make_deb(self, package='aura', version='2:1-1', arch='arm64', debug=False, filename=None):
        tree = self.root / 'deb' / 'DEBIAN'
        tree.mkdir(parents=True, exist_ok=True)
        (tree / 'control').write_text(f'Package: {package}\nVersion: {version}\nArchitecture: {arch}\n'
                                      'Maintainer: Test <test@example.invalid>\nDescription: test package\n'
                                      + ('Auto-Built-Package: debug-symbols\n' if debug else ''))
        deb = self.artifact / (filename or f'{package}_{version.split(":")[-1]}_{arch}.deb')
        subprocess.run(['dpkg-deb', '--build', str(tree.parent), str(deb)], check=True, stdout=subprocess.DEVNULL)
        return deb

    def hash_debs(self):
        self.manifest.write_bytes(provenance.package_checksums(sorted(self.artifact.glob('*.deb'))))
        self.subject['digest']['sha256'] = provenance.sha256(self.manifest)

    def verify(self, *, hash_debs=True):
        if hash_debs:
            self.hash_debs()
        result = {'signature': {'certificate': self.certificate}, 'statement': {'subject': [self.subject]}}
        check_output = subprocess.check_output

        def command(args, **kwargs):
            if args[0] == 'gh':
                self.assertIn('--bundle', args)
                return json.dumps([{'verificationResult': result}])
            return check_output(args, **kwargs)

        with patch.object(provenance.subprocess, 'check_output', side_effect=command):
            provenance.verify_packages(self.download, self.output, [self.producer], REPOSITORY, COMMIT, REF)

    def test_stages_only_verified_packages_and_allows_declared_debug_symbols(self):
        debug = self.make_deb('aura-dbgsym', debug=True)
        data = self.make_deb('aura-data', arch='all')
        (self.artifact / 'aura.buildinfo').write_text('build metadata')
        unplanned = self.download / 'debian-package-hosted-attempt-2'
        unplanned.mkdir()
        (unplanned / 'unplanned.deb').write_bytes(self.deb.read_bytes())
        self.verify()
        self.assertEqual({path.name for path in self.output.iterdir()}, {self.deb.name, debug.name, data.name})

    def test_rejects_siblings_bundle_even_if_attestation_has_matching_attempt_and_subject(self):
        self.bundle.write_text('bundle from another job on the same runner class and attempt')
        with self.assertRaisesRegex(ValueError, 'producing check run'):
            self.verify()

    def test_rejects_attestation_from_superseded_attempt(self):
        self.certificate['runInvocationURI'] = self.producer['invocation'].removesuffix('2') + '1'
        with self.assertRaisesRegex(ValueError, 'no attestation'):
            self.verify()

    def test_rejects_attestation_subject_for_sibling_recipe(self):
        self.subject['name'] = 'debian-package-mesa.sha256'
        with self.assertRaisesRegex(ValueError, 'no attestation'):
            self.verify()

    def test_rejects_tampered_package(self):
        self.hash_debs()
        self.deb.write_bytes(b'different bytes')
        with self.assertRaisesRegex(ValueError, 'do not match'):
            self.verify(hash_debs=False)

    def test_rejects_wrong_debian_identity_even_with_a_matching_attestation(self):
        for fields in ({'package': 'hosted-recipe'}, {'version': '2:1-2'}, {'arch': 'amd64'}, {'arch': 'all'},
                       {'package': 'aura-dbgsym'}):
            with self.subTest(fields=fields):
                invalid = self.make_deb(**fields)
                try:
                    with self.assertRaisesRegex(ValueError, 'is not declared by aura'):
                        self.verify()
                    self.assertFalse(self.output.exists())
                finally:
                    invalid.unlink()

    def test_rejects_deb_whose_filename_does_not_match_its_control(self):
        self.make_deb(filename='different_1-1_arm64.deb')
        with self.assertRaisesRegex(ValueError, 'filename does not match'):
            self.verify()


class RecipeMetadataTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which('dpkg-architecture'), 'requires dpkg-architecture')
    def test_prepared_source_metadata_keeps_target_architecture_and_excludes_udebs(self):
        package_list = '''
         sample deb misc optional arch=linux-any,any-amd64
         sample-data deb misc optional arch=all
         sample-x86 deb misc optional arch=amd64,i386
         sample-installer udeb debian-installer optional arch=any
        '''
        self.assertEqual(recipe.dsc_binary_architectures(package_list), {'sample': 'arm64', 'sample-data': 'all'})

    def test_download_failure_removes_only_its_partial_file(self):
        with tempfile.TemporaryDirectory() as scratch:
            cache = Path(scratch)
            other = cache / 'other-build.part'
            other.touch()
            with patch.object(recipe.urllib.request, 'urlopen', side_effect=OSError('connection lost')):
                with self.assertRaisesRegex(OSError, 'connection lost'):
                    recipe.download('https://example.invalid/archive', 'a' * 64, cache)
            self.assertEqual(list(cache.iterdir()), [other])
