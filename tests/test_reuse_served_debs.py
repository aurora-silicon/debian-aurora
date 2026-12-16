"""A rebuilt .deb of an unchanged recipe is replaced by the file the channel serves."""
import datetime
import hashlib
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('reuse_served_debs', ROOT / 'scripts/reuse-served-debs.py')
reuse = importlib.util.module_from_spec(spec)
spec.loader.exec_module(reuse)

SIGNED = datetime.datetime(2026, 12, 16, 15, 56, 10, tzinfo=datetime.timezone.utc)
COMMIT = 'd4e50dbe528d03f57620fe37ed98a7bdc4c9b507'


def sha(data):
    return hashlib.sha256(data).hexdigest()


class ReuseTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.packages = Path(self.tmp.name)
        self.controls = {}
        self.served = {}
        self.pool = {}

    def deb(self, name, package, version, source, built, served=None):
        (self.packages / name).write_bytes(built)
        self.controls[name] = (package, 'arm64', version, source)
        if served is not None:
            filename = f'pool/main/{name}'
            self.served[package, 'arm64', version] = (sha(served), filename)
            self.pool[filename] = served

    def run_reuse(self, unchanged=lambda commit, directory, pin: True, pool=None):
        known = {'linux-aurora': ('linux-aurora', 'kernel-aurora'), 'mesa': ('mesa', 'mesa-aurora')}
        pool = self.pool if pool is None else pool
        return reuse.reuse(self.packages, self.served, COMMIT, pool.get, known=known, unchanged=unchanged,
                           read=lambda deb: self.controls[deb.name])

    def test_unchanged_recipe_gets_the_served_bytes(self):
        self.deb('linux-image_7.3.0-17_arm64.deb', 'linux-image-7.3.0-10-aurora', '7.3.0-17', 'linux-aurora',
                 b'rebuild', served=b'served build')
        self.assertEqual(self.run_reuse(), ['linux-image_7.3.0-17_arm64.deb'])
        self.assertEqual((self.packages / 'linux-image_7.3.0-17_arm64.deb').read_bytes(), b'served build')

    def test_changed_recipe_keeps_the_build_for_the_deployment_check_to_refuse(self):
        self.deb('linux-image_7.3.0-17_arm64.deb', 'linux-image-7.3.0-10-aurora', '7.3.0-17', 'linux-aurora',
                 b'rebuild', served=b'served build')
        self.assertEqual(self.run_reuse(unchanged=lambda *recipe: False), [])
        self.assertEqual((self.packages / 'linux-image_7.3.0-17_arm64.deb').read_bytes(), b'rebuild')

    def test_new_version_identical_bytes_and_unknown_source_are_left_alone(self):
        self.deb('linux-image_7.3.0-18_arm64.deb', 'linux-image-7.3.0-10-aurora', '7.3.0-18', 'linux-aurora',
                 b'new version')
        self.deb('mesa_1_arm64.deb', 'libgl1-mesa-dri', '1', 'mesa', b'same', served=b'same')
        self.deb('other_1_arm64.deb', 'other', '1', 'not-a-recipe', b'rebuild', served=b'served')
        checked = []
        self.assertEqual(self.run_reuse(unchanged=lambda *recipe: checked.append(recipe) or True), [])
        self.assertEqual(checked, [])

    def test_served_file_that_does_not_match_its_index_stops_the_run(self):
        self.deb('mesa_1_arm64.deb', 'libgl1-mesa-dri', '1', 'mesa', b'rebuild', served=b'served')
        with self.assertRaisesRegex(SystemExit, 'does not match its signed index'):
            self.run_reuse(pool={'pool/main/mesa_1_arm64.deb': b'tampered'})
        with self.assertRaisesRegex(SystemExit, 'does not match its signed index'):
            self.run_reuse(pool={})

    def test_snapshot_commit_is_the_first_release_published_after_signing(self):
        releases = [
            {'tag_name': 'testing-20261216.139', 'published_at': '2026-12-16T21:57:35Z',
             'target_commitish': '4da431847f1643ca3efa82a14b706f4694e78fcb'},
            {'tag_name': 'testing-20261216.137', 'published_at': '2026-12-16T15:59:45Z',
             'target_commitish': COMMIT},
            {'tag_name': 'payload-debian-kde-1', 'published_at': '2026-12-16T15:57:00Z',
             'target_commitish': '0' * 40},
            {'tag_name': 'testing-20261216.131', 'published_at': '2026-12-16T06:19:48Z',
             'target_commitish': '7b60a5def8f32ca6bcfeba57b084958e36db3df5'},
        ]
        self.assertEqual(reuse.snapshot_commit(releases, 'testing', SIGNED), COMMIT)

    def test_no_release_in_the_window_or_a_branch_target_gives_no_commit(self):
        late = [{'tag_name': 'testing-20261217.140', 'published_at': '2026-12-17T03:00:00Z',
                 'target_commitish': COMMIT}]
        self.assertIsNone(reuse.snapshot_commit(late, 'testing', SIGNED))
        branch = [{'tag_name': 'testing-20261216.137', 'published_at': '2026-12-16T15:59:45Z',
                   'target_commitish': 'main'}]
        self.assertIsNone(reuse.snapshot_commit(branch, 'testing', SIGNED))

    def test_served_packages_are_read_from_indexes_the_release_signs(self):
        index = (b'Package: linux-image-7.3.0-10-aurora\nArchitecture: arm64\nVersion: 7.3.0-17\n'
                 b'Filename: pool/main/linux-image_7.3.0-17_arm64.deb\nSHA256: ' + b'a' * 64 + b'\n')
        release = f'Suite: aurora\nSHA256:\n {sha(index)} {len(index)} main/binary-arm64/Packages\n'
        found = reuse.served_packages(release, {'main/binary-arm64/Packages': index}.get)
        self.assertEqual(found, {('linux-image-7.3.0-10-aurora', 'arm64', '7.3.0-17'):
                                 ('a' * 64, 'pool/main/linux-image_7.3.0-17_arm64.deb')})
        with self.assertRaisesRegex(SystemExit, 'does not match the signed Release'):
            reuse.served_packages(release, {'main/binary-arm64/Packages': index + b'x'}.get)

    def test_every_sources_json_key_a_recipe_reads_is_its_pin(self):
        packages = self.packages / 'tree' / 'packages'
        for directory, upstream in (('linux-aurora', {'pin': 'kernel-aurora'}), ('fex-emu', {'git': 'fex-emu'}),
                                    ('lsp-plugins', {'url': 'https://example.org/a.tar.gz', 'sha256': 'a' * 64}),
                                    ('aurora-logos', None)):
            (packages / directory).mkdir(parents=True)
            recipe = {'source': directory, **({'upstream': upstream} if upstream else {})}
            (packages / directory / 'recipe.json').write_text(json.dumps(recipe))
        self.assertEqual(reuse.recipes(self.packages / 'tree'), {
            'linux-aurora': ('linux-aurora', 'kernel-aurora'), 'fex-emu': ('fex-emu', 'fex-emu'),
            'lsp-plugins': ('lsp-plugins', None), 'aurora-logos': ('aurora-logos', None)})

    def test_the_real_recipes_name_every_git_pin(self):
        known = reuse.recipes()
        for path in (ROOT / 'packages').glob('*/recipe.json'):
            recipe = json.loads(path.read_text())
            key = (recipe.get('upstream') or {}).get('git') or (recipe.get('upstream') or {}).get('pin')
            self.assertEqual(known[recipe['source']][1], key, path)

    def test_recipe_unchanged_compares_the_tree_and_the_pin(self):
        head = reuse.git('rev-parse', 'HEAD').stdout.strip()
        if not head:
            self.skipTest('not a git checkout')
        self.assertTrue(reuse.recipe_unchanged(head, 'linux-aurora', 'kernel-aurora'))
        self.assertFalse(reuse.recipe_unchanged(head, 'no-such-recipe', None))
        self.assertFalse(reuse.recipe_unchanged(head, 'linux-aurora', 'no-such-pin'))


if __name__ == '__main__':
    unittest.main()
