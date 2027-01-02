"""Tests for scripts/check-debian-versions.py."""

import gzip
import importlib.util
import json
import lzma
from pathlib import Path
import sys
import tempfile
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'scripts/check-debian-versions.py'

SPEC = importlib.util.spec_from_file_location('check_debian_versions', SCRIPT)
MOD = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
sys.modules[SPEC.name] = MOD
SPEC.loader.exec_module(MOD)


def _write_recipe(root: Path, name: str, data: dict, control: str | None = None) -> None:
    pkg_dir = root / 'packages' / name
    pkg_dir.mkdir(parents=True, exist_ok=True)
    (pkg_dir / 'recipe.json').write_text(json.dumps(data, indent=2) + '\n', encoding='utf-8')
    if control is not None:
        (pkg_dir / 'debian').mkdir(exist_ok=True)
        (pkg_dir / 'debian' / 'control').write_text(control, encoding='utf-8')


class CheckDebianVersionsTests(unittest.TestCase):
    def test_binnmu_sorts_above_plain_aurora_suffix(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_recipe(root, 'network-manager', {
                'source': 'network-manager',
                'version': '1.58.1-1+aurora1',
                'kind': 'rebuild',
                'debian': {'source': 'network-manager', 'version': '1.58.1-1'},
                'changes': 'Keep WoWLAN devices active after wake.',
            })
            packages = '\n'.join([
                'Package: network-manager-l10n',
                'Source: network-manager',
                'Version: 1.58.1-1',
                '',
                'Package: network-manager',
                'Source: network-manager (1.58.1-1)',
                'Version: 1.58.1-1+b1',
                '',
            ])
            by_pkg, by_src = MOD.parse_packages_index(packages)
            total, compared, mismatches = MOD.check_recipes(root, by_pkg, by_src)
            self.assertEqual((total, compared), (1, 1))
            self.assertEqual(len(mismatches), 1)
            m = mismatches[0]
            self.assertEqual(m.recipe_name, 'network-manager')
            self.assertEqual(m.ours, '1.58.1-1+aurora1')
            self.assertEqual(m.debian_version, '1.58.1-1+b1')
            self.assertEqual(m.debian_package, 'network-manager')
            self.assertEqual(m.suggestion, '1.58.1-1+b1+aurora1')

    def test_binnmu_prefixed_aurora_version_sorts_above_binnmu(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_recipe(root, 'fprintd', {
                'source': 'fprintd',
                'version': '1.94.5-4+b2+aurora1',
                'kind': 'rebuild',
                'debian': {'source': 'fprintd', 'version': '1.94.5-4'},
                'changes': 'Touch ID storage handling.',
            })
            packages = '\n'.join([
                'Package: fprintd',
                'Source: fprintd (1.94.5-4)',
                'Version: 1.94.5-4+b2',
                '',
                'Package: fprintd-doc',
                'Source: fprintd',
                'Version: 1.94.5-4',
                '',
            ])
            by_pkg, by_src = MOD.parse_packages_index(packages)
            total, compared, mismatches = MOD.check_recipes(root, by_pkg, by_src)
            self.assertEqual((total, compared, mismatches), (1, 1, []))

    def test_equal_version_is_flagged_as_mismatch(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_recipe(root, 'libfprint', {
                'source': 'libfprint',
                'version': '1:1.94.10-1',
                'kind': 'upstream',
                'upstream': {'pin': 'libfprint'},
                'changes': 'Apple Touch ID support.',
            }, control=(
                'Source: libfprint\nSection: libs\n\n'
                'Package: libfprint-2-2\nArchitecture: any\n'
            ))
            packages = 'Package: libfprint-2-2\nSource: libfprint\nVersion: 1:1.94.10-1\n'
            by_pkg, by_src = MOD.parse_packages_index(packages)
            total, compared, mismatches = MOD.check_recipes(root, by_pkg, by_src)
            self.assertEqual((total, compared), (1, 1))
            self.assertEqual(mismatches[0].recipe_name, 'libfprint')

    def test_upstream_non_overlapping_binary_and_oldlibs_are_ignored(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # Same source name as Debian's avd-fw, but different binary package name.
            _write_recipe(root, 'avd-fw', {
                'source': 'avd-fw',
                'version': '0.1.aurora4-4',
                'kind': 'upstream',
                'upstream': {'pin': 'avd-fw'},
                'changes': 'Open AVD firmware.',
            }, control=(
                'Source: avd-fw\nSection: kernel\n\n'
                'Package: avd-fw\nArchitecture: all\n'
            ))
            # Transitional oldlibs dummy package should not trigger a false positive.
            _write_recipe(root, 'update-aura', {
                'source': 'update-aura',
                'version': '20261023-17',
                'kind': 'upstream',
                'upstream': {'pin': 'asahi-scripts'},
                'changes': 'Stage 2 updater.',
            }, control=(
                'Source: update-aura\nSection: admin\n\n'
                'Package: update-aura\nArchitecture: all\n\n'
                'Package: asahi-scripts\nSection: oldlibs\nArchitecture: all\n'
            ))
            packages = '\n'.join([
                'Package: firmware-apple-avd',
                'Source: avd-fw',
                'Version: 0.2-2',
                '',
                'Package: asahi-scripts',
                'Version: 20261205-1',
                '',
            ])
            by_pkg, by_src = MOD.parse_packages_index(packages)
            total, compared, mismatches = MOD.check_recipes(root, by_pkg, by_src)
            self.assertEqual((total, compared, mismatches), (2, 0, []))

    def test_cli_reads_xz_and_gz_packages_and_writes_summary(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_recipe(root, 'power-profiles-daemon', {
                'source': 'power-profiles-daemon',
                'version': '0.30-2+aurora2',
                'kind': 'rebuild',
                'debian': {'source': 'power-profiles-daemon', 'version': '0.30-2'},
                'changes': 'Two-profile platform support.',
            })
            xz_file = root / 'Packages.xz'
            xz_file.write_bytes(lzma.compress(
                b'Package: power-profiles-daemon\nSource: power-profiles-daemon (0.30-2)\nVersion: 0.30-2+b1\n'
            ))
            gz_file = root / 'Packages.gz'
            gz_file.write_bytes(gzip.compress(
                b'Package: unrelated\nVersion: 1.0-1\n'
            ))
            summary = root / 'summary.md'
            rc = MOD.main([
                '--root', str(root),
                '--packages-file', str(xz_file),
                '--packages-file', str(gz_file),
                '--summary-file', str(summary),
            ])
            self.assertEqual(rc, 1)
            text = summary.read_text(encoding='utf-8')
            self.assertIn('power-profiles-daemon', text)
            self.assertIn('0.30-2+b1+aurora1', text)

    def _held_root(self, root, held):
        _write_recipe(root, 'lsp-plugins', {
            'source': 'lsp-plugins',
            'version': '1.2.37-1+aurora1',
            'kind': 'rebuild',
            'debian': {'source': 'lsp-plugins', 'version': '1.2.37-1'},
            'changes': 'Report the latency of the FFT size in use.',
        })
        (root / 'scripts').mkdir()
        (root / 'scripts/held-debian-versions.json').write_text(json.dumps(held), encoding='utf-8')

    def _run_held(self, held, debian_version):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._held_root(root, held)
            packages = root / 'Packages'
            packages.write_text(f'Package: lsp-plugins-lv2\nSource: lsp-plugins\nVersion: {debian_version}\n')
            summary = root / 'summary.md'
            rc = MOD.main(['--root', str(root), '--packages-file', str(packages), '--summary-file', str(summary)])
            return rc, summary.read_text(encoding='utf-8') if summary.is_file() else ''

    def test_held_version_passes_and_is_reported(self):
        rc, text = self._run_held({'lsp-plugins': {'debian': '1.2.38-1', 'reason': 'Needs a listening test.'}}, '1.2.38-1')
        self.assertEqual(rc, 0)
        self.assertIn('Held on purpose: `lsp-plugins`', text)
        self.assertIn('Needs a listening test.', text)

    def test_a_newer_version_than_the_held_one_fails(self):
        held = {'lsp-plugins': {'debian': '1.2.38-1', 'reason': 'Needs a listening test.'}}
        for version in ('1.2.38-1+b1', '1.2.38-2', '1.2.39-1'):
            with self.subTest(version=version):
                self.assertEqual(self._run_held(held, version)[0], 1)

    def test_a_hold_needs_a_known_recipe_and_a_reason(self):
        for held in ({'lsp-plugins': {'debian': '1.2.38-1', 'reason': ' '}},
                     {'lsp-plugins': {'debian': '1.2.38-1'}},
                     {'lsp-plugin': {'debian': '1.2.38-1', 'reason': 'Misspelt.'}}):
            with self.subTest(held=held):
                self.assertEqual(self._run_held(held, '1.2.38-1')[0], 2)

    def test_the_hold_file_of_this_repository_is_valid(self):
        self.assertIsInstance(MOD.load_held(ROOT), dict)

    def test_workflow_runs_on_pull_request_and_schedule(self):
        workflow = yaml.load(
            (ROOT / '.github/workflows/check-debian-versions.yml').read_text(encoding='utf-8'),
            Loader=yaml.BaseLoader,
        )
        self.assertIn('pull_request', workflow['on'])
        self.assertIn('schedule', workflow['on'])
        self.assertIn('workflow_dispatch', workflow['on'])
        self.assertEqual(
            workflow['concurrency']['cancel-in-progress'],
            "${{ github.event_name == 'pull_request' }}",
        )


if __name__ == '__main__':
    unittest.main()
