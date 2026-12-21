import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('reuse_built_debs', ROOT / 'scripts/reuse-built-debs.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)

REPO = 'aurora-silicon/debian-aurora'
COMMIT = 'a' * 40


class ReuseBuiltTests(unittest.TestCase):
    def setUp(self):
        self.item = {'name': 'demo', 'version': '1.0-1', 'binaries': {'demo': 'arm64'}, 'debug': []}
        self.plan = {'level0': json.dumps([self.item]), 'depends': json.dumps({'demo': ['lib'], 'lib': ['base'], 'base': []})}
        self.metadata = {name: (name, None, '1.0-1') for name in ('demo', 'lib', 'base')}
        self.run = {'path': module.WORKFLOW, 'event': 'push', 'head_branch': 'main', 'head_sha': COMMIT,
                    'head_repository': {'full_name': REPO}}

    def artifact(self, directory):
        deb = directory / 'demo_1.0-1_arm64.deb'
        deb.write_bytes(b'package')
        (directory / 'debian-package-demo.sha256').write_bytes(module.provenance.package_checksums([deb]))
        (directory / 'provenance.jsonl').write_text('{}')
        return directory

    def check(self, directory, accepted='self-hosted'):
        seen = []

        def manifest(path, bundle, producer, repository, commit, ref):
            seen.append((producer['runner_environment'], producer['invocation'], commit, ref))
            if producer['runner_environment'] != accepted:
                raise ValueError('other environment')

        with patch.object(module.provenance, 'verify_manifest', manifest), \
             patch.object(module.provenance, 'verify_binary'):
            return module.verify(directory, self.item, REPO, COMMIT, 7, 2), seen

    def test_accepts_packages_attested_by_that_run_on_main(self):
        with tempfile.TemporaryDirectory() as temporary:
            debs, seen = self.check(self.artifact(Path(temporary)))
        self.assertEqual([deb.name for deb in debs], ['demo_1.0-1_arm64.deb'])
        self.assertEqual(seen[-1], ('self-hosted', f'https://github.com/{REPO}/actions/runs/7/attempts/2',
                                    COMMIT, 'refs/heads/main'))

    def test_refuses_a_changed_an_added_and_an_unattested_package(self):
        def change(directory):
            (directory / 'demo_1.0-1_arm64.deb').write_bytes(b'tampered')

        def add(directory):
            (directory / 'extra_1.0-1_arm64.deb').write_bytes(b'extra')

        def strip(directory):
            (directory / 'provenance.jsonl').unlink()

        for tamper in (change, add, strip):
            with self.subTest(tamper=tamper.__name__), tempfile.TemporaryDirectory() as temporary:
                directory = self.artifact(Path(temporary))
                tamper(directory)
                with self.assertRaises(ValueError):
                    self.check(directory)
        with tempfile.TemporaryDirectory() as temporary, self.assertRaisesRegex(ValueError, 'no attestation'):
            self.check(self.artifact(Path(temporary)), accepted=None)

    def test_refuses_a_build_that_lacks_a_declared_package(self):
        self.item['binaries']['demo-tools'] = 'arm64'
        with tempfile.TemporaryDirectory() as temporary, self.assertRaisesRegex(ValueError, 'declared package'):
            self.check(self.artifact(Path(temporary)))

    def test_only_main_runs_of_the_package_workflow_are_trusted(self):
        with patch.object(module.served, 'git') as git:
            git.return_value.returncode = 0
            self.assertTrue(module.trusted_run(self.run, REPO))
            for change in ({'event': 'pull_request'}, {'head_branch': 'fix/x'}, {'path': '.github/workflows/other.yml'},
                           {'head_repository': {'full_name': 'someone/debian-aurora'}}, {'head_sha': 'HEAD'}):
                with self.subTest(change=change):
                    self.assertFalse(module.trusted_run({**self.run, **change}, REPO))
            git.return_value.returncode = 1
            self.assertFalse(module.trusted_run(self.run, REPO))

    def test_a_changed_indirect_build_dependency_means_a_build(self):
        names = module.build_inputs('demo', json.loads(self.plan['depends']))
        self.assertEqual(names, ['base', 'demo', 'lib'])
        for changed in (None, 'demo', 'base'):
            with self.subTest(changed=changed), \
                 patch.object(module.served, 'build_inputs_unchanged', return_value=True), \
                 patch.object(module.served, 'recipe_unchanged', side_effect=lambda c, name, pin: name != changed):
                self.assertEqual(module.same_inputs(COMMIT, names, self.metadata), changed is None)
        with patch.object(module.served, 'build_inputs_unchanged', return_value=False):
            self.assertFalse(module.same_inputs(COMMIT, names, self.metadata))

    def test_unpublished_packages_also_need_the_current_tooling_and_configuration(self):
        for name, config in (('demo', ()), ('demo', ('extra.conf',))):
            with self.subTest(name=name, config=config), \
                 patch.object(module.served, 'RECIPE_BUILD_PATHS', {name: config}), \
                 patch.object(module.served, 'build_inputs_unchanged', return_value=False) as unchanged:
                self.assertFalse(module.same_inputs(COMMIT, [name], self.metadata))
                self.assertEqual(set(unchanged.call_args.args[1]),
                                 {*module.served.GLOBAL_BUILD_PATHS, *module.served.TOOLING_PATHS, *config})

    def test_a_refused_build_falls_back_to_the_next_and_leaves_nothing(self):
        def verify(directory, item, repository, commit, run, attempt):
            if run == 9:
                raise ValueError('bad')
            deb = directory / 'demo_1.0-1_arm64.deb'
            deb.write_bytes(b'package')
            return [deb]

        def fetch(repository, artifact, directory):
            return directory

        for available, expected in (([(2, 1, 9), (1, 1, 8)], 8), ([(2, 1, 9)], None)):
            with self.subTest(expected=expected), tempfile.TemporaryDirectory() as temporary, \
                 patch.object(module.served, 'recipe_metadata', return_value=self.metadata), \
                 patch.object(module, 'artifacts', return_value=available), \
                 patch.object(module, 'gh_json', return_value=self.run), \
                 patch.object(module, 'trusted_run', return_value=True), \
                 patch.object(module, 'same_inputs', return_value=True), \
                 patch.object(module, 'download', fetch), patch.object(module, 'verify', verify):
                output = Path(temporary) / 'built'
                self.assertEqual(module.reuse('demo', self.plan, REPO, output), expected)
                self.assertEqual(output.exists(), expected is not None)

    def test_download_rejects_entries_outside_a_flat_directory(self):
        for name in ('../x.deb', 'a/b.deb', '/etc/x', '.hidden'):
            with self.subTest(name=name), tempfile.TemporaryDirectory() as temporary:
                def run(args, stdout, check, name=name):
                    with zipfile.ZipFile(stdout, 'w') as archive:
                        archive.writestr(name, 'x')
                with patch.object(module.subprocess, 'run', run), self.assertRaisesRegex(ValueError, 'unexpected'):
                    module.download(REPO, 1, Path(temporary))

    def test_workflow_skips_the_build_only_on_a_verified_hit(self):
        level = (ROOT / '.github/workflows/package-level.yml').read_text()
        packages = (ROOT / '.github/workflows/packages.yml').read_text()
        build = level.split('- name: Build natively in ')[1].split('- name:')[0]
        self.assertIn("if: steps.reuse.outputs.hit != 'true'", build)
        attest = level.split('- name: Hash the binary packages for provenance')[1]
        self.assertNotIn('steps.reuse', attest)
        self.assertEqual(packages.count("reuse-built: ${{ inputs.channel != 'edge' && !inputs.rebuild-all }}"), 4)
        self.assertIn('depends: ${{ steps.plan.outputs.depends }}', packages)


if __name__ == '__main__':
    unittest.main()
