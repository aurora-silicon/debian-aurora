"""Tests for fast .dsc planning metadata in scripts/recipe.py."""
import hashlib
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import recipe  # noqa: E402


class RecipeMetadataTests(unittest.TestCase):
    def test_metadata_from_control_parses_stanzas_comments_and_udebs(self):
        with tempfile.TemporaryDirectory() as tmp:
            control = Path(tmp) / 'control'
            control.write_text(
                '# Leading comment\n'
                'Source: example\n'
                'Section: utils\n'
                'Priority: optional\n'
                'Build-Depends:\n'
                ' debhelper-compat (= 13),\n'
                ' libfoo-dev,\n'
                'Build-Depends-Indep: python3-doc\n'
                '\n'
                '# Binary comment\n'
                'Package: example-bin\n'
                'Architecture: arm64 amd64\n'
                'Description: main binary\n'
                '\n'
                'Package: example-data\n'
                'Architecture: all\n'
                'Section: misc\n'
                '\n'
                'Package: example-udeb\n'
                'Package-Type: udeb\n'
                'Architecture: any\n'
                '\n'
                'Package: example-xc-udeb\n'
                'XC-Package-Type: udeb\n'
                'Architecture: any\n'
            )
            meta = recipe.metadata_from_control(control, '1.2-3')
            self.assertEqual(meta['Version'], '1.2-3')
            self.assertEqual(meta['Binary'], 'example-bin, example-data, example-udeb, example-xc-udeb')
            self.assertIn('libfoo-dev', meta['Build-Depends'])
            self.assertEqual(meta['Build-Depends-Indep'], 'python3-doc')
            self.assertEqual(
                recipe.dsc_binary_architectures(meta['Package-List']),
                {'example-bin': 'arm64', 'example-data': 'all'},
            )

    def test_upstream_and_native_recipes_read_control_without_prepare(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(recipe, 'prepare', side_effect=AssertionError('should not call prepare')):
                for name in ('linux-aurora', 'mesa', 'mesa-aurora-fex-guest', 'plymouth-theme-aurora'):
                    meta = recipe.metadata(name, Path(tmp) / name)
                    self.assertEqual(meta['Version'], recipe.load(name)['version'])
                    self.assertTrue(meta['Binary'])
                    self.assertTrue(recipe.dsc_binary_architectures(meta['Package-List']))

    def test_rebuild_uses_showsrc_matching_pinned_version(self):
        showsrc_out = (
            'Package: wlroots\n'
            'Binary: libwlroots-old\n'
            'Version: 0.19.0-1\n'
            'Build-Depends: meson\n'
            'Package-List:\n'
            ' libwlroots-old deb libs optional arch=any\n'
            '\n'
            'Package: wlroots\n'
            'Binary: libwlroots-0.20, libwlroots-0.20-dev\n'
            'Version: 0.20.2-1\n'
            'Build-Depends: meson, libwayland-dev\n'
            'Package-List:\n'
            ' libwlroots-0.20 deb libs optional arch=any\n'
            ' libwlroots-0.20-dev deb libdevel optional arch=any\n'
        )
        fake_recipe = {
            'name': 'wlroots',
            'source': 'wlroots',
            'version': '0.20.2-1+aurora2',
            'kind': 'rebuild',
            'debian': {'source': 'wlroots', 'version': '0.20.2-1'},
        }
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pkg_dir = root / 'packages/wlroots'
            pkg_dir.mkdir(parents=True)
            fake_recipe['directory'] = pkg_dir
            (root / 'images').mkdir()
            (root / 'images/base.json').write_text(
                '{"suite":"testing","mirror":"https://snapshot.debian.org/archive/debian/20261221T143900Z",'
                '"components":["main"],"keyring":"/usr/share/keyrings/debian-archive-keyring.gpg"}'
            )

            def fake_run(cmd, **kwargs):
                if cmd[0] == 'apt-cache':
                    return subprocess.CompletedProcess(cmd, 0, stdout=showsrc_out)
                return subprocess.CompletedProcess(cmd, 0, stdout='')

            with mock.patch.object(recipe, 'load', return_value=fake_recipe), \
                    mock.patch.object(recipe, 'prepare', side_effect=AssertionError('should not call prepare')), \
                    mock.patch.object(recipe.subprocess, 'run', side_effect=fake_run):
                meta = recipe.metadata('wlroots', root / 'work', root=root, cache=root / 'cache')

            self.assertEqual(meta['Version'], '0.20.2-1+aurora2')
            self.assertEqual(meta['Binary'], 'libwlroots-0.20, libwlroots-0.20-dev')
            self.assertIn('libwayland-dev', meta['Build-Depends'])
            self.assertEqual(
                recipe.dsc_binary_architectures(meta['Package-List']),
                {'libwlroots-0.20': 'arm64', 'libwlroots-0.20-dev': 'arm64'},
            )

    def test_rebuild_packaging_patch_patches_debian_tar_without_prepare(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pkg_dir = root / 'packages/patched'
            pkg_dir.mkdir(parents=True)
            (pkg_dir / 'packaging.patch').write_text(
                '--- a/debian/control\n'
                '+++ b/debian/control\n'
                '@@ -2,7 +2,8 @@\n'
                ' Section: utils\n'
                ' Priority: optional\n'
                ' Build-Depends:\n'
                '- debhelper-compat (= 13)\n'
                '+ debhelper-compat (= 13),\n'
                '+ libaurora-extra-dev\n'
                ' \n'
                ' Package: patched\n'
                ' Architecture: any\n'
            )
            # Create a small .debian.tar.xz archive matching what Debian mirrors serve.
            debian_src = root / 'debian-src/debian'
            debian_src.mkdir(parents=True)
            (debian_src / 'control').write_text(
                'Source: patched\n'
                'Section: utils\n'
                'Priority: optional\n'
                'Build-Depends:\n'
                ' debhelper-compat (= 13)\n'
                '\n'
                'Package: patched\n'
                'Architecture: any\n'
            )
            deb_tar = root / 'patched_1.0-1.debian.tar.xz'
            with tarfile.open(deb_tar, 'w:xz') as archive:
                archive.add(debian_src, arcname='debian')
            digest = hashlib.sha256(deb_tar.read_bytes()).hexdigest()
            size = deb_tar.stat().st_size
            showsrc_out = (
                'Package: patched\n'
                'Binary: patched\n'
                'Version: 1.0-1\n'
                'Directory: pool/main/p/patched\n'
                'Build-Depends: debhelper-compat (= 13)\n'
                'Package-List:\n'
                ' patched deb utils optional arch=any\n'
                'Checksums-Sha256:\n'
                f' {digest} {size} patched_1.0-1.debian.tar.xz\n'
            )
            (root / 'images').mkdir()
            (root / 'images/base.json').write_text(
                '{"suite":"testing","mirror":"https://snapshot.debian.org/archive/debian/20261221T143900Z",'
                '"components":["main"],"keyring":"/usr/share/keyrings/debian-archive-keyring.gpg"}'
            )
            fake_recipe = {
                'name': 'patched',
                'source': 'patched',
                'version': '1.0-1+aurora1',
                'kind': 'rebuild',
                'debian': {'source': 'patched', 'version': '1.0-1'},
                'directory': pkg_dir,
            }
            real_run = subprocess.run

            def fake_run(cmd, **kwargs):
                if cmd[0] == 'apt-get':
                    return subprocess.CompletedProcess(cmd, 0, stdout='')
                if cmd[0] == 'apt-cache':
                    return subprocess.CompletedProcess(cmd, 0, stdout=showsrc_out)
                return real_run(cmd, **kwargs)

            self.assertTrue(recipe.packaging_patch_touches_control(pkg_dir))
            with mock.patch.object(recipe, 'load', return_value=fake_recipe), \
                    mock.patch.object(recipe, 'download', return_value=deb_tar) as dl, \
                    mock.patch.object(recipe, 'prepare', side_effect=AssertionError('should not call prepare')), \
                    mock.patch.object(recipe.subprocess, 'run', side_effect=fake_run):
                meta = recipe.metadata('patched', root / 'work', root=root, cache=root / 'cache')
            dl.assert_called_once_with(
                'https://snapshot.debian.org/archive/debian/20261221T143900Z/pool/main/p/patched/patched_1.0-1.debian.tar.xz',
                digest,
                (root / 'cache/debian-meta').resolve(),
            )
            self.assertEqual(meta['Version'], '1.0-1+aurora1')
            self.assertEqual(meta['Binary'], 'patched')
            self.assertIn('libaurora-extra-dev', meta['Build-Depends'])

    def test_falls_back_to_prepare_when_packaging_patch_cannot_apply_to_debian_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pkg_dir = root / 'packages/patched'
            pkg_dir.mkdir(parents=True)
            (pkg_dir / 'packaging.patch').write_text(
                '--- a/debian/control\n+++ b/debian/control\n@@ -1 +1 @@\n-foo\n+bar\n'
                '--- a/upstream.c\n+++ b/upstream.c\n@@ -1 +1 @@\n-old\n+new\n'
            )
            debian_src = root / 'debian-src/debian'
            debian_src.mkdir(parents=True)
            (debian_src / 'control').write_text('foo\n')
            deb_tar = root / 'patched_1.0-1.debian.tar.xz'
            with tarfile.open(deb_tar, 'w:xz') as archive:
                archive.add(debian_src, arcname='debian')
            digest = hashlib.sha256(deb_tar.read_bytes()).hexdigest()
            showsrc_out = (
                'Package: patched\n'
                'Binary: patched\n'
                'Version: 1.0-1\n'
                'Directory: pool/main/p/patched\n'
                'Package-List:\n'
                ' patched deb utils optional arch=any\n'
                'Checksums-Sha256:\n'
                f' {digest} {deb_tar.stat().st_size} patched_1.0-1.debian.tar.xz\n'
            )
            fake_dsc = root / 'patched_1.0-1+aurora1.dsc'
            fake_dsc.write_text(
                'Source: patched\n'
                'Binary: patched\n'
                'Version: 1.0-1+aurora1\n'
                'Package-List:\n'
                ' patched deb utils optional arch=any\n'
            )
            (root / 'images').mkdir()
            (root / 'images/base.json').write_text(
                '{"suite":"testing","mirror":"https://snapshot.debian.org/archive/debian/20261221T143900Z",'
                '"components":["main"],"keyring":"/usr/share/keyrings/debian-archive-keyring.gpg"}'
            )
            fake_recipe = {
                'name': 'patched',
                'source': 'patched',
                'version': '1.0-1+aurora1',
                'kind': 'rebuild',
                'debian': {'source': 'patched', 'version': '1.0-1'},
                'directory': pkg_dir,
            }
            real_run = subprocess.run

            def fake_run(cmd, **kwargs):
                if cmd[0] == 'apt-get':
                    return subprocess.CompletedProcess(cmd, 0, stdout='')
                if cmd[0] == 'apt-cache':
                    return subprocess.CompletedProcess(cmd, 0, stdout=showsrc_out)
                return real_run(cmd, **kwargs)

            with mock.patch.object(recipe, 'load', return_value=fake_recipe), \
                    mock.patch.object(recipe, 'download', return_value=deb_tar), \
                    mock.patch.object(recipe, 'prepare', return_value=fake_dsc) as prep, \
                    mock.patch.object(recipe.subprocess, 'run', side_effect=fake_run):
                meta = recipe.metadata('patched', root / 'work', root=root, cache=root / 'cache')
            prep.assert_called_once()
            self.assertEqual(meta['Binary'], 'patched')

    def test_falls_back_to_prepare_when_showsrc_misses_version(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pkg_dir = root / 'packages/missing'
            pkg_dir.mkdir(parents=True)
            (root / 'images').mkdir()
            (root / 'images/base.json').write_text(
                '{"suite":"testing","mirror":"https://snapshot.debian.org/archive/debian/20261221T143900Z",'
                '"components":["main"],"keyring":"/usr/share/keyrings/debian-archive-keyring.gpg"}'
            )
            fake_dsc = root / 'missing_2.0-1+aurora1.dsc'
            fake_dsc.write_text(
                'Source: missing\n'
                'Binary: missing\n'
                'Version: 2.0-1+aurora1\n'
                'Package-List:\n'
                ' missing deb utils optional arch=all\n'
            )
            fake_recipe = {
                'name': 'missing',
                'source': 'missing',
                'version': '2.0-1+aurora1',
                'kind': 'rebuild',
                'debian': {'source': 'missing', 'version': '2.0-1'},
                'directory': pkg_dir,
            }
            with mock.patch.object(recipe, 'load', return_value=fake_recipe), \
                    mock.patch.object(recipe, 'rebuild_metadata', return_value=None), \
                    mock.patch.object(recipe, 'prepare', return_value=fake_dsc) as prep:
                meta = recipe.metadata('missing', root / 'work', root=root, cache=root / 'cache')
            prep.assert_called_once()
            self.assertEqual(meta['Binary'], 'missing')


if __name__ == '__main__':
    unittest.main()
