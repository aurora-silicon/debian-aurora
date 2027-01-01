"""A rebuilt .deb of an unchanged recipe is replaced by the file the channel serves."""
import datetime
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import tarfile
import tempfile
import unittest
from unittest import mock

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

    def test_no_release_in_the_window_or_an_unknown_tag_gives_no_commit(self):
        late = [{'tag_name': 'testing-20261217.140', 'published_at': '2026-12-17T03:00:00Z',
                 'target_commitish': COMMIT}]
        self.assertIsNone(reuse.snapshot_commit(late, 'testing', SIGNED))
        branch = [{'tag_name': 'testing-20261216.137', 'published_at': '2026-12-16T15:59:45Z',
                   'target_commitish': 'main'}]
        self.assertIsNone(reuse.snapshot_commit(branch, 'testing', SIGNED, tag_commit=lambda tag: None))

    def test_a_branch_target_falls_back_to_the_release_tag(self):
        branch = [{'tag_name': 'testing-20261216.137', 'published_at': '2026-12-16T15:59:45Z',
                   'target_commitish': 'main'}]
        tags = {'testing-20261216.137': COMMIT}
        self.assertEqual(reuse.snapshot_commit(branch, 'testing', SIGNED, tag_commit=tags.get), COMMIT)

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
        self.assertTrue(reuse.build_inputs_unchanged(head))


class IncrementalPlanAndStageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.known = {
            'libfprint': ('libfprint', 'libfprint'),
            'fprintd': ('fprintd', None),
            'firefox': ('firefox', None),
            'mutter': ('mutter', None),
            'gnome-settings-daemon': ('gnome-settings-daemon', None),
            'rust-speakersafetyd': ('speakersafetyd', None),
        }
        self.levels = [
            [
                {'name': 'firefox', 'runner': 'ubuntu-24.04-arm', 'version': '162.0-1+aurora2',
                 'binaries': {'firefox': 'arm64', 'firefox-l10n-de': 'all'}, 'debug': []},
                {'name': 'libfprint', 'runner': 'ubuntu-24.04-arm', 'version': '1:1.94.100-1+aurora3',
                 'binaries': {'libfprint-2-2': 'arm64', 'libfprint-2-dev': 'arm64'}, 'debug': []},
                {'name': 'speakersafetyd', 'runner': 'ubuntu-24.04-arm', 'version': '3.0.0-1+aurora1',
                 'binaries': {'speakersafetyd': 'arm64'}, 'debug': []},
            ],
            [
                {'name': 'fprintd', 'runner': 'ubuntu-24.04-arm', 'version': '1.94.5-4+aurora2',
                 'binaries': {'fprintd': 'arm64'}, 'debug': []},
                {'name': 'gnome-settings-daemon', 'runner': 'ubuntu-24.04-arm', 'version': '51.0-2+aurora2',
                 'binaries': {'gnome-settings-daemon': 'arm64'}, 'debug': []},
                {'name': 'mutter', 'runner': 'ubuntu-24.04-arm', 'version': '51.0-3+aurora6',
                 'binaries': {'libmutter-16-0': 'arm64'}, 'debug': []},
            ],
        ]
        self.depends = {
            'firefox': [],
            'libfprint': [],
            'speakersafetyd': [],
            'fprintd': ['libfprint'],
            'gnome-settings-daemon': ['mutter'],
            'mutter': ['gnome-settings-daemon'],
        }
        self.pool = {}
        self.served_records = {}
        self.add_served('firefox', 'arm64', '162.0-1+aurora2', 'firefox', b'firefox-deb')
        self.add_served('firefox-l10n-de', 'all', '162.0-1+aurora2', 'firefox', b'firefox-l10n-deb')
        self.add_served('libfprint-2-2', 'arm64', '1:1.94.100-1+aurora3', 'libfprint', b'libfprint-deb')
        self.add_served('libfprint-2-dev', 'arm64', '1:1.94.100-1+aurora3', 'libfprint', b'libfprint-dev-deb')
        self.add_served('speakersafetyd', 'arm64', '3.0.0-1+aurora1', 'rust-speakersafetyd', b'ssd-deb')
        self.add_served('fprintd', 'arm64', '1.94.5-4+aurora2', 'fprintd', b'fprintd-deb')
        self.add_served('gnome-settings-daemon', 'arm64', '51.0-2+aurora2', 'gnome-settings-daemon', b'gsd-deb')
        self.add_served('libmutter-16-0', 'arm64', '51.0-3+aurora6', 'mutter', b'mutter-deb')

    def add_served(self, pkg, arch, version, source, data):
        filename = f'pool/main/{pkg}_{version.split(":", 1)[-1]}_{arch}.deb'
        self.served_records[pkg, arch, version] = (sha(data), filename, source)
        self.pool[filename] = data

    def test_plan_reusable_skips_unchanged_and_rebuilds_transitive_dependents(self):
        changed = {'libfprint'}
        build_levels, reused = reuse.plan_reusable(
            self.levels, self.depends, self.served_records, COMMIT,
            known=self.known,
            unchanged=lambda commit, directory, pin: directory not in changed,
            global_unchanged=lambda commit: True,
        )
        self.assertEqual([[m['name'] for m in level] for level in build_levels], [['libfprint'], ['fprintd']])
        self.assertEqual([r['name'] for r in reused],
                         ['firefox', 'speakersafetyd', 'gnome-settings-daemon', 'mutter'])
        self.assertEqual([r['level'] for r in reused], [0, 0, 1, 1])

    def test_plan_reusable_invalidates_mutual_dependency_cycle(self):
        changed = {'gnome-settings-daemon'}
        build_levels, reused = reuse.plan_reusable(
            self.levels, self.depends, self.served_records, COMMIT,
            known=self.known,
            unchanged=lambda commit, directory, pin: directory not in changed,
            global_unchanged=lambda commit: True,
        )
        self.assertEqual([[m['name'] for m in level] for level in build_levels],
                         [[], ['gnome-settings-daemon', 'mutter']])
        self.assertEqual([r['name'] for r in reused], ['firefox', 'libfprint', 'speakersafetyd', 'fprintd'])

    def test_plan_reusable_forces_full_rebuild_when_global_build_inputs_change(self):
        build_levels, reused = reuse.plan_reusable(
            self.levels, self.depends, self.served_records, COMMIT,
            known=self.known,
            unchanged=lambda *args: True,
            global_unchanged=lambda commit: False,
        )
        self.assertEqual(build_levels, self.levels)
        self.assertEqual(reused, [])

    def test_tooling_edit_builds_only_the_smoke_recipes(self):
        # libfprint stands in for a smoke recipe with a dependent (fprintd).
        with mock.patch.object(reuse, 'TOOLING_SMOKE', ('libfprint',)):
            build_levels, reused = reuse.plan_reusable(
                self.levels, self.depends, self.served_records, COMMIT, known=self.known,
                unchanged=lambda *args: True, global_unchanged=lambda commit: True,
                paths_unchanged=lambda commit, paths: paths != reuse.TOOLING_PATHS)
        self.assertEqual([[m['name'] for m in level] for level in build_levels], [['libfprint'], []])
        self.assertIn('fprintd', [r['name'] for r in reused])

    def test_build_configuration_rebuilds_only_the_recipes_that_read_it(self):
        with mock.patch.object(reuse, 'RECIPE_BUILD_PATHS', {'mutter': ('mutter.sbuildrc',)}):
            build_levels, _ = reuse.plan_reusable(
                self.levels, self.depends, self.served_records, COMMIT, known=self.known,
                unchanged=lambda *args: True, global_unchanged=lambda commit: True,
                paths_unchanged=lambda commit, paths: paths != ('mutter.sbuildrc',))
        self.assertEqual([[m['name'] for m in level] for level in build_levels],
                         [[], ['gnome-settings-daemon', 'mutter']])

    def test_build_paths_and_the_recipes_they_name_exist(self):
        paths = [*reuse.GLOBAL_BUILD_PATHS, *reuse.TOOLING_PATHS]
        for names in reuse.RECIPE_BUILD_PATHS.values():
            paths += names
        for path in paths:
            self.assertTrue((ROOT / path).is_file(), path)
        for name in (*reuse.TOOLING_SMOKE, *reuse.RECIPE_BUILD_PATHS):
            self.assertTrue((ROOT / 'packages' / name / 'recipe.json').is_file(), name)
        kinds = {json.loads((ROOT / f'packages/{name}/recipe.json').read_text()).get('build_on', 'arm64')
                 for name in reuse.TOOLING_SMOKE}
        self.assertEqual(kinds, {'arm64', 'amd64'})

    def test_plan_reusable_rebuilds_recipe_missing_or_version_mismatched_in_served_index(self):
        del self.served_records['speakersafetyd', 'arm64', '3.0.0-1+aurora1']
        self.served_records['libfprint-2-2', 'arm64', '1:1.94.100-1+aurora2'] = (
            sha(b'old'), 'pool/main/libfprint-2-2_1.94.100-1+aurora2_arm64.deb', 'libfprint')
        build_levels, reused = reuse.plan_reusable(
            self.levels, self.depends, self.served_records, COMMIT,
            known=self.known,
            unchanged=lambda *args: True,
            global_unchanged=lambda commit: True,
        )
        self.assertEqual([[m['name'] for m in level] for level in build_levels],
                         [['libfprint', 'speakersafetyd'], ['fprintd']])
        self.assertEqual([r['name'] for r in reused], ['firefox', 'gnome-settings-daemon', 'mutter'])

    def test_partial_source_rebuilds_with_its_dependents(self):
        del self.served_records['libfprint-2-dev', 'arm64', '1:1.94.100-1+aurora3']
        levels, reused = reuse.plan_reusable(
            self.levels, self.depends, self.served_records, COMMIT, known=self.known,
            unchanged=lambda *args: True, global_unchanged=lambda commit: True,
        )
        self.assertEqual([[item['name'] for item in level] for level in levels],
                         [['libfprint'], ['fprintd']])
        self.assertIn('firefox', [item['name'] for item in reused])

    def test_staging_rechecks_arch_all_siblings(self):
        firefox = dict(self.levels[0][0], source='firefox', level=0)
        del self.served_records['firefox-l10n-de', 'all', firefox['version']]
        out = self.root / 'candidate'
        with self.assertRaisesRegex(SystemExit, 'firefox is missing or mismatched'):
            reuse.stage_reused(
                out, [firefox], self.served_records, COMMIT, self.pool.get, known=self.known,
                unchanged=lambda *args: True, global_unchanged=lambda commit: True,
                read=lambda deb: ('firefox', 'arm64', firefox['version'], 'firefox'),
            )
        self.assertFalse(out.exists())

    def test_served_package_records_parses_source_and_rejects_conflicting_indexes(self):
        arm64_index = (b'Package: asahi-scripts\nSource: update-aura (20261023-13)\nArchitecture: all\n'
                       b'Version: 20261023-13\nFilename: pool/main/asahi-scripts_20261023-13_all.deb\n'
                       b'SHA256: ' + b'a' * 64 + b'\n')
        all_index = arm64_index.replace(b'a' * 64, b'b' * 64)
        release = (f'Suite: aurora\nSHA256:\n'
                   f' {sha(arm64_index)} {len(arm64_index)} main/binary-arm64/Packages\n'
                   f' {sha(all_index)} {len(all_index)} main/binary-all/Packages\n')
        records = reuse.served_package_records(
            f'Suite: aurora\nSHA256:\n {sha(arm64_index)} {len(arm64_index)} main/binary-arm64/Packages\n',
            {'main/binary-arm64/Packages': arm64_index}.get,
        )
        self.assertEqual(records['asahi-scripts', 'all', '20261023-13'],
                         ('a' * 64, 'pool/main/asahi-scripts_20261023-13_all.deb', 'update-aura'))
        with self.assertRaisesRegex(SystemExit, 'conflicting records'):
            reuse.served_package_records(release, {
                'main/binary-arm64/Packages': arm64_index,
                'main/binary-all/Packages': all_index,
            }.get)

    def test_verify_plan_coverage_enforces_exact_partition_and_edge_rules(self):
        tree = self.root / 'repo'
        for source, (directory, pin) in self.known.items():
            (tree / 'packages' / directory).mkdir(parents=True)
            item = next(m for lvl in self.levels for m in lvl if m['name'] == directory)
            recipe = {'source': source, 'version': item['version'],
                      **({'upstream': {'pin': pin}} if pin else {})}
            (tree / 'packages' / directory / 'recipe.json').write_text(json.dumps(recipe))

        plan = {
            'level0': json.dumps([self.levels[0][1]]),
            'level1': json.dumps([self.levels[1][0]]),
            'level2': '[]',
            'level3': '[]',
            'level4': '[]',
            'reused': json.dumps([
                {'level': 0, 'name': 'firefox', 'source': 'firefox', 'version': '162.0-1+aurora2',
                 'binaries': {'firefox': 'arm64', 'firefox-l10n-de': 'all'}},
                {'level': 0, 'name': 'speakersafetyd', 'source': 'rust-speakersafetyd', 'version': '3.0.0-1+aurora1',
                 'binaries': {'speakersafetyd': 'arm64'}},
                {'level': 1, 'name': 'gnome-settings-daemon', 'source': 'gnome-settings-daemon',
                 'version': '51.0-2+aurora2', 'binaries': {'gnome-settings-daemon': 'arm64'}},
                {'level': 1, 'name': 'mutter', 'source': 'mutter', 'version': '51.0-3+aurora6',
                 'binaries': {'libmutter-16-0': 'arm64'}},
            ]),
        }
        built, reused = reuse.verify_plan_coverage(plan, 'testing', root=tree)
        self.assertEqual(built, ['libfprint', 'fprintd'])
        self.assertEqual(len(reused), 4)

        with self.assertRaisesRegex(SystemExit, 'edge channel must not reuse'):
            reuse.verify_plan_coverage(plan, 'edge', root=tree)

        missing = dict(plan, level1='[]')
        with self.assertRaisesRegex(SystemExit, 'missing='):
            reuse.verify_plan_coverage(missing, 'testing', root=tree)

        overlap = dict(plan, level0=json.dumps([self.levels[0][0], self.levels[0][1]]))
        with self.assertRaisesRegex(SystemExit, 'both build levels and reused'):
            reuse.verify_plan_coverage(overlap, 'testing', root=tree)

    def test_stage_reused_verifies_hash_control_collision_and_stages_atomically(self):
        out = self.root / 'candidate'
        reused = [
            {'level': 0, 'name': 'firefox', 'source': 'firefox', 'version': '162.0-1+aurora2',
             'binaries': {'firefox': 'arm64', 'firefox-l10n-de': 'all'}},
            {'level': 0, 'name': 'speakersafetyd', 'source': 'rust-speakersafetyd', 'version': '3.0.0-1+aurora1',
             'binaries': {'speakersafetyd': 'arm64'}},
        ]
        controls = {
            'firefox_162.0-1+aurora2_arm64.deb': ('firefox', 'arm64', '162.0-1+aurora2', 'firefox'),
            'firefox-l10n-de_162.0-1+aurora2_all.deb': ('firefox-l10n-de', 'all', '162.0-1+aurora2', 'firefox'),
            'speakersafetyd_3.0.0-1+aurora1_arm64.deb': ('speakersafetyd', 'arm64', '3.0.0-1+aurora1', 'rust-speakersafetyd'),
        }
        staged = reuse.stage_reused(
            out, reused, self.served_records, COMMIT, self.pool.get,
            known=self.known, unchanged=lambda *args: True, global_unchanged=lambda commit: True,
            read=lambda deb: controls[deb.name],
        )
        self.assertEqual(staged, sorted(controls))
        self.assertEqual((out / 'speakersafetyd_3.0.0-1+aurora1_arm64.deb').read_bytes(), b'ssd-deb')

        # Collision with an existing package refuses without modifying destination.
        with self.assertRaisesRegex(SystemExit, 'collides'):
            reuse.stage_reused(
                out, reused[:1], self.served_records, COMMIT, self.pool.get,
                known=self.known, unchanged=lambda *args: True, global_unchanged=lambda commit: True,
                read=lambda deb: controls[deb.name],
            )

        # Tampered second package fails atomically: nothing is written to a fresh directory.
        fresh = self.root / 'fresh'
        tampered = dict(self.pool, **{'pool/main/speakersafetyd_3.0.0-1+aurora1_arm64.deb': b'bad'})
        with self.assertRaisesRegex(SystemExit, 'does not match its signed index'):
            reuse.stage_reused(
                fresh, reused, self.served_records, COMMIT, tampered.get,
                known=self.known, unchanged=lambda *args: True, global_unchanged=lambda commit: True,
                read=lambda deb: controls[deb.name],
            )
        self.assertFalse(fresh.exists())

        # Control metadata mismatch fails closed.
        bad_controls = dict(controls, **{'speakersafetyd_3.0.0-1+aurora1_arm64.deb':
                                         ('wrong', 'arm64', '3.0.0-1+aurora1', 'rust-speakersafetyd')})
        with self.assertRaisesRegex(SystemExit, 'control .* does not match index'):
            reuse.stage_reused(
                fresh, reused, self.served_records, COMMIT, self.pool.get,
                known=self.known, unchanged=lambda *args: True, global_unchanged=lambda commit: True,
                read=lambda deb: bad_controls[deb.name],
            )
        self.assertFalse(fresh.exists())

        # Changed recipe or global build input refuses staging.
        with self.assertRaisesRegex(SystemExit, 'changed since'):
            reuse.stage_reused(
                fresh, reused, self.served_records, COMMIT, self.pool.get,
                known=self.known, unchanged=lambda *args: False, global_unchanged=lambda commit: True,
                read=lambda deb: controls[deb.name],
            )
        with self.assertRaisesRegex(SystemExit, 'archive snapshot changed'):
            reuse.stage_reused(
                fresh, reused, self.served_records, COMMIT, self.pool.get,
                known=self.known, unchanged=lambda *args: True, global_unchanged=lambda commit: False,
                read=lambda deb: controls[deb.name],
            )


class CarryForwardTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def _build_tar(self, name, files):
        archive = self.root / name
        with tarfile.open(archive, 'w') as tf:
            for rel, data in files.items():
                info = tarfile.TarInfo(name=rel)
                info.size = len(data)
                tf.addfile(info, io.BytesIO(data))
        return archive

    def _make_entry(self, img_bytes=b'linux-7.3-image', hdr_bytes=b'linux-7.3-headers'):
        img_name = 'pool/main/linux-image-7.3.0-10-aurora_7.3.0-27_arm64.deb'
        hdr_name = 'pool/main/linux-headers-7.3.0-10-aurora_7.3.0-27_arm64.deb'
        img_sha = sha(img_bytes)
        hdr_sha = sha(hdr_bytes)
        packages_txt = (
            'Package: linux-image-7.3.0-10-aurora\n'
            'Architecture: arm64\n'
            'Version: 7.3.0-27\n'
            'Source: linux-aurora\n'
            f'Filename: {img_name}\n'
            f'SHA256: {img_sha}\n\n'
            'Package: linux-headers-7.3.0-10-aurora\n'
            'Architecture: arm64\n'
            'Version: 7.3.0-27\n'
            'Source: linux-aurora\n'
            f'Filename: {hdr_name}\n'
            f'SHA256: {hdr_sha}\n'
        ).encode()
        inrelease = (
            'Suite: aurora\n'
            'SHA256:\n'
            f' {sha(packages_txt)} {len(packages_txt)} main/binary-arm64/Packages\n'
        ).encode()
        tar_path = self._build_tar('debian-aurora-repository.tar', {
            './dists/aurora/InRelease': inrelease,
            './dists/aurora/main/binary-arm64/Packages': packages_txt,
            f'./{img_name}': img_bytes,
            f'./{hdr_name}': hdr_bytes,
        })
        entry = {
            'release': 'testing-20261221.248',
            'asset': 'debian-aurora-repository.tar',
            'asset_sha256': sha(tar_path.read_bytes()),
            'packages': [
                {
                    'package': 'linux-image-7.3.0-10-aurora',
                    'architecture': 'arm64',
                    'version': '7.3.0-27',
                    'source': 'linux-aurora',
                    'filename': img_name,
                    'sha256': img_sha,
                },
                {
                    'package': 'linux-headers-7.3.0-10-aurora',
                    'architecture': 'arm64',
                    'version': '7.3.0-27',
                    'source': 'linux-aurora',
                    'filename': hdr_name,
                    'sha256': hdr_sha,
                },
            ],
        }
        return entry, tar_path, {img_name: img_bytes, hdr_name: hdr_bytes}

    def test_repo_carry_forward_manifest_is_valid(self):
        entries = reuse.load_carry_forward()
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]['release'], 'testing-20261221.248')
        names = [p['package'] for p in entries[0]['packages']]
        self.assertEqual(names, ['linux-image-7.3.0-10-aurora', 'linux-headers-7.3.0-10-aurora'])
        for pkg in entries[0]['packages']:
            self.assertEqual(pkg['version'], '7.3.0-27')
            self.assertEqual(pkg['architecture'], 'arm64')

    def test_plan_and_stage_reused_ignore_carried_forward_packages_sharing_source(self):
        entry, _, _ = self._make_entry()
        levels = [[{
            'name': 'linux-aurora',
            'version': '7.4.0-aurora30-1',
            'binaries': {
                'linux-image-7.4.0-aurora30': 'arm64',
                'linux-headers-7.4.0-aurora30': 'arm64',
                'linux-image-aurora': 'arm64',
                'linux-headers-aurora': 'arm64',
                'aurora-userpages': 'arm64',
            },
        }]]
        known = {'linux-aurora': ('linux-aurora', 'kernel-aurora')}
        pool = {}
        served = {}
        controls = {}
        for bin_name in levels[0][0]['binaries']:
            deb_name = f'{bin_name}_7.4.0-aurora30-1_arm64.deb'
            fn = f'pool/main/{deb_name}'
            data = f'data-{bin_name}'.encode()
            pool[fn] = data
            served[(bin_name, 'arm64', '7.4.0-aurora30-1')] = (sha(data), fn, 'linux-aurora')
            controls[deb_name] = (bin_name, 'arm64', '7.4.0-aurora30-1', 'linux-aurora')
        for pkg in entry['packages']:
            served[(pkg['package'], pkg['architecture'], pkg['version'])] = (
                pkg['sha256'], pkg['filename'], pkg['source']
            )

        build_levels, reused = reuse.plan_reusable(
            levels, {'linux-aurora': []}, served, COMMIT,
            known=known, unchanged=lambda *a: True,
            global_unchanged=lambda c: True, paths_unchanged=lambda c, p: True,
            carry_forward=[entry],
        )
        self.assertEqual(build_levels, [[]])
        self.assertEqual([r['name'] for r in reused], ['linux-aurora'])

        out = self.root / 'candidate'
        staged = reuse.stage_reused(
            out, reused, served, COMMIT, pool.get,
            known=known, unchanged=lambda *a: True, global_unchanged=lambda c: True,
            read=lambda deb: controls[deb.name], carry_forward=[entry],
        )
        self.assertEqual(len(staged), 5)

    def test_stage_carry_forward_live_fast_path_and_bootstrap_tar_path(self):
        entry, tar_path, pool = self._make_entry()
        controls = {
            'linux-image-7.3.0-10-aurora_7.3.0-27_arm64.deb': ('linux-image-7.3.0-10-aurora', 'arm64', '7.3.0-27', 'linux-aurora'),
            'linux-headers-7.3.0-10-aurora_7.3.0-27_arm64.deb': ('linux-headers-7.3.0-10-aurora', 'arm64', '7.3.0-27', 'linux-aurora'),
        }
        # 1. Fast path from live served snapshot (never downloads archive)
        live_served = {
            (p['package'], p['architecture'], p['version']): (p['sha256'], p['filename'], p['source'])
            for p in entry['packages']
        }
        out_live = self.root / 'out-live'
        staged_live = reuse.stage_carry_forward(
            out_live, [entry], live_served, pool.get, self.root / 'keyring.gpg',
            fetch_release_asset=lambda *a: self.fail('should not download tar when live serves exact sha'),
            verify_gpg=lambda *a: None,
            read=lambda deb: controls[deb.name],
        )
        self.assertEqual(staged_live, sorted(controls))
        self.assertEqual((out_live / 'linux-image-7.3.0-10-aurora_7.3.0-27_arm64.deb').read_bytes(), b'linux-7.3-image')

        # 2. Bootstrap path from verified historical release archive when live lacks 7.3
        out_boot = self.root / 'out-boot'
        gpg_calls = []
        staged_boot = reuse.stage_carry_forward(
            out_boot, [entry], {}, None, self.root / 'keyring.gpg',
            fetch_release_asset=lambda rel, asset, d: tar_path,
            verify_gpg=lambda kr, path: gpg_calls.append((kr, path.name)),
            read=lambda deb: controls[deb.name],
        )
        self.assertEqual(staged_boot, sorted(controls))
        self.assertEqual(len(gpg_calls), 1)
        self.assertEqual((out_boot / 'linux-headers-7.3.0-10-aurora_7.3.0-27_arm64.deb').read_bytes(), b'linux-7.3-headers')

    def test_stage_carry_forward_fails_closed_on_tamper_gpg_control_or_collision(self):
        entry, tar_path, pool = self._make_entry()
        controls = {
            'linux-image-7.3.0-10-aurora_7.3.0-27_arm64.deb': ('linux-image-7.3.0-10-aurora', 'arm64', '7.3.0-27', 'linux-aurora'),
            'linux-headers-7.3.0-10-aurora_7.3.0-27_arm64.deb': ('linux-headers-7.3.0-10-aurora', 'arm64', '7.3.0-27', 'linux-aurora'),
        }
        # Bad archive sha256
        bad_entry = dict(entry, asset_sha256='0' * 64)
        out = self.root / 'fail1'
        with self.assertRaisesRegex(SystemExit, 'sha256'):
            reuse.stage_carry_forward(
                out, [bad_entry], {}, None, self.root / 'keyring.gpg',
                fetch_release_asset=lambda rel, asset, d: tar_path,
                verify_gpg=lambda *a: None, read=lambda deb: controls[deb.name],
            )
        self.assertFalse(out.exists())

        # GPG refusal
        def refuse_gpg(*a):
            raise SystemExit('gpgv refused InRelease')
        with self.assertRaisesRegex(SystemExit, 'gpgv refused'):
            reuse.stage_carry_forward(
                out, [entry], {}, None, self.root / 'keyring.gpg',
                fetch_release_asset=lambda rel, asset, d: tar_path,
                verify_gpg=refuse_gpg, read=lambda deb: controls[deb.name],
            )
        self.assertFalse(out.exists())

        # Control mismatch
        bad_ctrl = dict(controls, **{'linux-headers-7.3.0-10-aurora_7.3.0-27_arm64.deb': ('wrong', 'arm64', '7.3.0-27', 'linux-aurora')})
        with self.assertRaisesRegex(SystemExit, 'control .* does not match'):
            reuse.stage_carry_forward(
                out, [entry], {}, None, self.root / 'keyring.gpg',
                fetch_release_asset=lambda rel, asset, d: tar_path,
                verify_gpg=lambda *a: None, read=lambda deb: bad_ctrl[deb.name],
            )
        self.assertFalse(out.exists())

        # Collision with existing file
        coll = self.root / 'coll'
        coll.mkdir()
        (coll / 'linux-image-7.3.0-10-aurora_7.3.0-27_arm64.deb').write_bytes(b'existing')
        with self.assertRaisesRegex(SystemExit, 'collides'):
            reuse.stage_carry_forward(
                coll, [entry], {}, None, self.root / 'keyring.gpg',
                fetch_release_asset=lambda rel, asset, d: tar_path,
                verify_gpg=lambda *a: None, read=lambda deb: controls[deb.name],
            )


if __name__ == '__main__':
    unittest.main()
