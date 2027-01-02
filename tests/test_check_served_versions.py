"""scripts/check-served-versions.py on a small repository and a small signed Testing feed."""
import contextlib
import http.client
import importlib.util
import io
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock
import urllib.error

import yaml

import test_sign_repository as apt

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('check_served_versions', ROOT / 'scripts/check-served-versions.py')
MOD = importlib.util.module_from_spec(spec)
spec.loader.exec_module(MOD)
needs_dpkg = unittest.skipUnless(shutil.which('dpkg'), 'needs dpkg version comparison')

RECIPES = {
    'libfprint': {'source': 'libfprint', 'version': '1:1.94.100-1+aurora1', 'upstream': {'pin': 'libfprint'}},
    'speakerguardd-v2': {'source': 'speakerguardd-v2', 'version': '1.0.0~alpha.2-26'},
    'speakersafetyd': {'source': 'rust-speakersafetyd', 'version': '3.0.0-1+aurora1'},
}


@unittest.skipUnless(apt.HAVE_GPG and shutil.which('git'), 'needs git, gpg and gpgv')
class ServedVersions(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        apt.setUpModule()
        cls.addClassCleanup(apt.tearDownModule)

    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='aurora-served-')
        self.addCleanup(temporary.cleanup)
        self.work = Path(temporary.name)
        self.tree = self.work / 'repository'
        subprocess.run(['git', 'init', '-q', str(self.tree)], check=True)
        self.write('sources.json', json.dumps({'libfprint': {'commit': 'a' * 40}}))
        for name, recipe in RECIPES.items():
            self.write(f'packages/{name}/recipe.json', json.dumps(recipe))
            self.write(f'packages/{name}/debian/rules', 'build: with LTO\n')
        self.commit()
        # Testing serves what this first commit builds.
        built = subprocess.check_output(['git', '-C', str(self.tree), 'rev-parse', 'HEAD'], text=True).strip()
        self.releases = [{'tag_name': 'testing-20261126.1', 'target_commitish': built,
                          'published_at': '2026-11-26T12:04:00Z'}]
        self.floor = self.feed('served')

    def write(self, path, text):
        (self.tree / path).parent.mkdir(parents=True, exist_ok=True)
        (self.tree / path).write_text(text)

    def set_version(self, name, version):
        self.write(f'packages/{name}/recipe.json', json.dumps(dict(RECIPES[name], version=version)))

    def commit(self):
        for command in (['add', '-A'], ['commit', '-q', '-m', 'change']):
            subprocess.run(['git', '-C', str(self.tree), '-c', 'user.name=Test', '-c', 'user.email=test@example.org',
                            *command], check=True)

    def feed(self, name, key='key', extra=''):
        dists = self.work / name / 'dists/aurora'
        index = dists / 'main/binary-arm64/Packages'
        index.parent.mkdir(parents=True)
        index.write_text('\n'.join(
            f'Package: {recipe["source"]}-bin\nSource: {recipe["source"]}\nArchitecture: arm64\n'
            f'Version: {recipe["version"]}\nFilename: pool/main/{recipe["source"]}.deb\nSHA256: {"0" * 64}\n'
            for recipe in RECIPES.values()) + extra)
        text = apt.release_text('testing', index.read_bytes())
        (dists / 'Release').write_text(apt.signer.stamp(text, apt.NOW, apt.signer.format_date(apt.NOW)))
        apt.signer.sign(dists, apt.KEYS[key])
        return dists / 'InRelease'

    def check(self, *options, floor=None):
        (self.work / 'releases.json').write_text(json.dumps(self.releases))
        output = io.StringIO()
        with mock.patch.object(MOD.reuse, 'ROOT', self.tree), contextlib.redirect_stdout(output):
            status = MOD.main(['--base', 'HEAD^', '--keyring', str(apt.KEYS['keyring']),
                               '--releases', str(self.work / 'releases.json'),
                               '--floor', str(floor or self.floor), *options])
        return status, output.getvalue()

    @needs_dpkg
    def test_a_change_at_the_served_version_is_refused(self):
        for name, recipe in RECIPES.items():
            with self.subTest(name):
                self.write(f'packages/{name}/debian/rules', 'build: without LTO\n')
                self.commit()
                status, output = self.check()
                self.assertEqual(status, 1)
                self.assertIn(f'{name} changed, but Testing already serves {recipe["version"]}.', output)
                self.assertEqual(output.count('::error'), 1)
                self.set_version(name, recipe['version'] + '.1')
                self.commit()
                self.assertEqual(self.check('--base', 'HEAD^^')[0], 0)

    @needs_dpkg
    def test_a_different_spelling_of_the_served_version_is_refused(self):
        self.write('packages/libfprint/debian/rules', 'build: without LTO\n')
        self.set_version('libfprint', '1:1.94.100-1+aurora01')
        self.commit()
        status, output = self.check()
        self.assertEqual(status, 1, output)
        self.assertEqual(output.count('::error'), 1)
        self.assertIn('::error file=packages/libfprint/recipe.json,', output)
        self.assertIn('Testing already serves 1:1.94.100-1+aurora1', output)
        self.assertIn('1:1.94.100-1+aurora01', output)
        self.assertIn('Changed recipes: 1. At a version that Testing already serves: 1.', output)

    def test_the_annotation_stays_on_one_line(self):
        self.set_version('libfprint', '\n1:1.94.100-1+aurora01')
        self.commit()
        # Don't depend on which malformed versions dpkg accepts.
        with mock.patch.object(MOD, 'matching_version', return_value=RECIPES['libfprint']['version']):
            status, output = self.check()
        self.assertEqual(status, 1, output)
        self.assertEqual(len(output.splitlines()), 2, output)
        self.assertIn('Debian treats 1:1.94.100-1+aurora01 as the same version. Raise the version', output)

    @needs_dpkg
    def test_only_equal_versions_of_the_same_source_are_refused(self):
        # The last version is equal to one served for rust-speakersafetyd, not libfprint.
        for version in ('1:1.94.100-1+aurora2', '1:1.94.100-1+aurora0', '3.0.0-1+aurora01'):
            with self.subTest(version):
                self.set_version('libfprint', version)
                self.commit()
                self.assertEqual(self.check(),
                                 (0, 'Changed recipes: 1. At a version that Testing already serves: 0.\n'))

    @needs_dpkg
    def test_all_versions_of_a_source_count(self):
        floor = self.feed('several', extra=(
            '\nPackage: speakersafetyd-tools\nSource: rust-speakersafetyd\nArchitecture: arm64\n'
            'Version: 3.0.0-1+aurora2\nFilename: pool/main/speakersafetyd-tools.deb\n'
            f'SHA256: {"1" * 64}\n'))
        for revision in ('1', '2'):
            with self.subTest(revision):
                self.set_version('speakersafetyd', '3.0.0-1+aurora0' + revision)
                self.commit()
                status, output = self.check(floor=floor)
                self.assertEqual(status, 1)
                self.assertIn(f'speakersafetyd changed, but Testing already serves 3.0.0-1+aurora{revision}.', output)

    @needs_dpkg
    def test_a_version_is_not_a_dpkg_option(self):
        # Without '--', dpkg prints help and exits 0 instead of comparing the versions.
        self.set_version('libfprint', '--force-help')
        self.commit()
        self.assertEqual(self.check(), (0, 'Changed recipes: 1. At a version that Testing already serves: 0.\n'))

    def test_a_dpkg_failure_is_not_a_feed_warning(self):
        self.set_version('libfprint', '1:1.94.100-1+aurora2')
        self.commit()
        with mock.patch.object(MOD, 'subprocess') as dpkg:
            dpkg.run.return_value.returncode = 2
            with self.assertRaisesRegex(SystemExit, 'dpkg.*exit 2'):
                self.check()
            dpkg.run.side_effect = FileNotFoundError('dpkg')
            with self.assertRaisesRegex(SystemExit, 'cannot run dpkg'):
                self.check()

    def test_a_recipe_without_a_version_string_is_named(self):
        for recipe in ({'source': 'libfprint'}, {'source': 'libfprint', 'version': 1},
                       {'source': 'new-source', 'version': ''}, {'source': 'new-source', 'version': ' \t '}):
            with self.subTest(recipe):
                self.write('packages/libfprint/recipe.json', json.dumps(recipe))
                self.commit()
                with self.assertRaisesRegex(SystemExit, 'packages/libfprint/recipe.json has no version string'):
                    self.check()

    def test_a_moved_pin_is_a_change(self):
        self.write('sources.json', json.dumps({'libfprint': {'commit': 'b' * 40}}))
        self.commit()
        with mock.patch.object(MOD, 'subprocess') as dpkg:
            status, output = self.check()
            dpkg.run.assert_not_called()
        self.assertEqual((status, output.count('::error')), (1, 1))
        self.assertIn('libfprint changed', output)

    @needs_dpkg
    def test_what_main_already_has_is_not_this_change(self):
        self.write('packages/libfprint/debian/rules', 'build: on main\n')
        self.commit()
        self.set_version('speakerguardd-v2', '1.0.0~alpha.2-27')
        self.commit()
        self.assertEqual(self.check(), (0, 'Changed recipes: 1. At a version that Testing already serves: 0.\n'))

    @needs_dpkg
    def test_a_version_that_testing_does_not_serve_yet_passes(self):
        self.set_version('libfprint', '1:1.94.100-1+aurora2')
        self.commit()
        self.write('packages/libfprint/debian/rules', 'build: before +aurora2 is published\n')
        self.commit()
        self.assertEqual(self.check()[0], 0)

    def test_a_new_version_that_another_change_took_is_refused(self):
        self.set_version('libfprint', '1:1.94.100-1')
        self.commit()
        self.set_version('libfprint', RECIPES['libfprint']['version'])
        self.write('packages/libfprint/debian/rules', 'build: another change\n')
        self.commit()
        self.assertEqual(self.check()[0], 1)

    def test_a_recipe_put_back_to_what_testing_serves_passes(self):
        self.write('packages/libfprint/debian/rules', 'build: on main\n')
        self.commit()
        self.write('packages/libfprint/debian/rules', 'build: with LTO\n')
        self.commit()
        self.assertEqual(self.check()[0], 0)
        # Without the release that names the served commit, it counts as any other change.
        self.releases = []
        self.assertEqual(self.check()[0], 1)

    def test_a_feed_that_cannot_be_read_only_warns(self):
        self.write('packages/libfprint/debian/rules', 'build: without a new version\n')
        self.commit()
        floors = {name: self.feed(name, key) for name, key in (('foreign', 'other'), ('changed', 'key'))}
        (floors['changed'].parent / 'main/binary-arm64/Packages').write_text('')
        for name, floor in dict(floors, missing=self.work / 'missing/InRelease').items():
            with self.subTest(name):
                status, output = self.check(floor=floor)
                self.assertEqual(status, 0)
                self.assertRegex(output, r'\A::warning title=[^\n]+\n\Z')
        for error in (urllib.error.URLError('no route'), TimeoutError('timed out'), http.client.IncompleteRead(b'')):
            with self.subTest(error=error), mock.patch('urllib.request.urlopen', side_effect=error), \
                    mock.patch('time.sleep'):
                status, output = self.check(floor=MOD.reuse.check.live_floor('testing'))
                self.assertEqual(status, 0)
                self.assertIn('::warning', output)

    def test_an_unknown_base_is_an_error(self):
        with self.assertRaises(SystemExit) as raised, contextlib.redirect_stderr(io.StringIO()):
            self.check('--base', 'no-such-commit')
        self.assertEqual(raised.exception.code, 2)

    def test_workflow_runs_for_recipes_and_pins(self):
        workflow = yaml.load((ROOT / '.github/workflows/check-debian-versions.yml').read_text(),
                             Loader=yaml.BaseLoader)
        self.assertLessEqual({'packages/**', 'sources.json', 'scripts/check-served-versions.py'},
                             set(workflow['on']['pull_request']['paths']))
        self.assertIn('check-served-versions', workflow['jobs'])


if __name__ == '__main__':
    unittest.main()
