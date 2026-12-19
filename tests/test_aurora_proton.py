"""Verify aurora-proton and aurora-steam-native packaging contracts and helpers."""
import fcntl
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import py_compile
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
PROTON_DIR = ROOT / 'packages/aurora-proton'
STEAM_DIR = ROOT / 'packages/aurora-steam-native'
FEX_DIR = ROOT / 'packages/fex-emu'


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


class AuroraProtonRecipeTests(unittest.TestCase):
    def test_inputs_match_sources_json_pins(self):
        sources = json.loads((ROOT / 'sources.json').read_text())
        proton_pin = sources['aurora-proton']
        fex_pin = sources['fex-emu']
        inputs = json.loads((PROTON_DIR / 'debian/inputs.json').read_text())

        self.assertEqual(inputs['ge_commit'], proton_pin['commit'])
        self.assertEqual(inputs['fex_commit'], proton_pin['fex_commit'])
        self.assertEqual(inputs['fex_commit'], fex_pin['commit'])
        # aurora-proton consumes only proton/vkd3d-*.patch from aurora-steam-native,
        # so its vkd3d-patches pin may lag aurora-steam-native launcher-only updates.
        self.assertEqual(inputs['steam_native_commit'], proton_pin['extra_sources']['vkd3d-patches']['commit'])
        self.assertEqual(inputs['ge_archive_sha256'], proton_pin['sha256'])
        self.assertEqual(len(inputs['vkd3d_patches']), 18)

        by_name = {item['filename']: item for item in inputs['downloads']}
        self.assertEqual(len(by_name), len(inputs['downloads']))
        for item in inputs['downloads']:
            self.assertTrue(item['url'].startswith('https://'), item['filename'])
            self.assertRegex(item['sha256'], r'^[0-9a-f]{64}$')

        # FEX main archive and every FEX submodule must match fex-emu in sources.json.
        fex_archive = f"fex-{fex_pin['commit']}.tar.gz"
        self.assertEqual(by_name[fex_archive]['sha256'], fex_pin['sha256'])
        for sub_name, sub_pin in fex_pin['extra_sources'].items():
            expected_file = f"{sub_name}-{sub_pin['commit']}.tar.gz"
            self.assertIn(expected_file, by_name)
            self.assertEqual(by_name[expected_file]['sha256'], sub_pin['sha256'])

        # Every extra_source in sources.json['aurora-proton'] except the vendored patch must be in downloads.
        for key, extra in proton_pin['extra_sources'].items():
            if key == 'restore-configure':
                vendored = PROTON_DIR / 'debian' / extra['archive_file']
                self.assertEqual(sha256_bytes(vendored.read_bytes()), extra['sha256'])
                continue
            self.assertIn(extra['archive_file'], by_name, key)
            self.assertEqual(by_name[extra['archive_file']]['sha256'], extra['sha256'], key)

        # Every submodule referenced by fex_submodules and vkd3d_submodules must exist in downloads.
        for group in ('fex_submodules', 'vkd3d_submodules'):
            for sub in inputs[group]:
                self.assertIn(sub['filename'], by_name)

    def test_recipe_flags_and_mesa_floor(self):
        recipe = json.loads((PROTON_DIR / 'recipe.json').read_text())
        self.assertEqual(recipe['kind'], 'native')
        self.assertTrue(recipe['network'])
        self.assertFalse(recipe['cross'])
        self.assertEqual(recipe['alarm'], ['aurora-proton'])

        control = (PROTON_DIR / 'debian/control').read_text()
        match = re.search(r'mesa-vulkan-drivers\s*\(>=\s*([^)]+)\)', control)
        self.assertIsNotNone(match)
        floor = match.group(1).strip()
        mesa_version = json.loads((ROOT / 'packages/mesa/recipe.json').read_text())['version']
        if shutil.which('dpkg'):
            res = subprocess.run(['dpkg', '--compare-versions', mesa_version, 'ge', floor], check=False)
            self.assertEqual(res.returncode, 0, f'mesa {mesa_version} is below aurora-proton floor {floor}')

        rules = (PROTON_DIR / 'debian/rules').read_text()
        self.assertIn('hardening=-all optimize=-lto', rules)
        self.assertIn('override_dh_strip', rules)

    def test_scripts_parse_cleanly(self):
        for path in sorted((PROTON_DIR / 'debian').glob('*.py')):
            py_compile.compile(str(path), doraise=True)
        for path in sorted((PROTON_DIR / 'debian').glob('*.sh')):
            subprocess.run(['bash', '-n', str(path)], check=True)
        for path in sorted((STEAM_DIR / 'debian').glob('*.py')):
            py_compile.compile(str(path), doraise=True)
        subprocess.run(['bash', '-n', str(STEAM_DIR / 'debian/proton-env')], check=True)

    def test_fetch_inputs_validation_and_cache_reuse(self):
        fetch = load_module('aurora_proton_fetch_inputs', PROTON_DIR / 'debian/fetch-inputs.py')
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cached = root / 'sample.bin'
            payload = b'aurora-proton-test'
            cached.write_bytes(payload)
            digest = sha256_bytes(payload)
            result = fetch.download_verified('https://example.invalid/sample.bin', digest, cached)
            self.assertEqual(result, cached)
            with self.assertRaises(ValueError):
                fetch.download_verified('http://example.invalid/sample.bin', digest, root / 'bad.bin')
            with self.assertRaises(ValueError):
                fetch.download_verified('https://example.invalid/sample.bin', 'not-a-sha256', root / 'bad.bin')

    def test_write_manifest_and_prepare_proton_end_to_end(self):
        write_manifest = load_module('aurora_proton_write_manifest', PROTON_DIR / 'debian/write-manifest.py')
        prepare_proton = load_module('aurora_proton_prepare', PROTON_DIR / 'debian/prepare-proton.py')

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            inputs_dir = base / 'inputs'
            inputs_dir.mkdir()
            source_dir = base / 'share/Aurora-Proton11-9-11.9+aurora1.debian'
            (source_dir / 'fex/aarch64-unix').mkdir(parents=True)
            (source_dir / 'fex/aarch64-windows').mkdir(parents=True)
            (source_dir / 'vkd3d-proton/aarch64-windows').mkdir(parents=True)

            # Build a minimal GE-Proton archive containing the expected layout.
            ge_buf = io.BytesIO()
            with tarfile.open(fileobj=ge_buf, mode='w:gz') as tar:
                members = {
                    'GE-Proton11-9-aarch64/proton': (b'#!/bin/sh\n', 0o755),
                    'GE-Proton11-9-aarch64/compatibilitytool.vdf': (b'"GE-Proton11-9-aarch64"\n', 0o644),
                    'GE-Proton11-9-aarch64/files/lib/wine/aarch64-unix/ntdll.so': (b'orig-ntdll', 0o755),
                    'GE-Proton11-9-aarch64/files/lib/wine/aarch64-unix/winepulse.so': (b'orig-pulse', 0o755),
                    'GE-Proton11-9-aarch64/files/lib/wine/aarch64-unix/win32u.so': (b'orig-win32u', 0o755),
                    'GE-Proton11-9-aarch64/files/lib/wine/aarch64-unix/libarm64ecfex.so': (b'orig-ec-so', 0o755),
                    'GE-Proton11-9-aarch64/files/lib/wine/aarch64-unix/libwow64fex.so': (b'orig-w64-so', 0o755),
                    'GE-Proton11-9-aarch64/files/lib/wine/aarch64-windows/libarm64ecfex.dll': (b'orig-ec-dll', 0o755),
                    'GE-Proton11-9-aarch64/files/lib/wine/aarch64-windows/libwow64fex.dll': (b'orig-w64-dll', 0o755),
                    'GE-Proton11-9-aarch64/files/lib/wine/vkd3d-proton/aarch64-windows/d3d12.dll': (b'orig-d3d12', 0o755),
                    'GE-Proton11-9-aarch64/files/lib/wine/vkd3d-proton/aarch64-windows/d3d12core.dll': (b'orig-d3d12core', 0o755),
                }
                for rel, (content, mode) in members.items():
                    info = tarfile.TarInfo(rel)
                    info.size = len(content)
                    info.mode = mode
                    tar.addfile(info, io.BytesIO(content))
            ge_bytes = ge_buf.getvalue()
            ge_archive = inputs_dir / 'GE-Proton11-9-aarch64.tar.gz'
            ge_archive.write_bytes(ge_bytes)

            # Write all 9 replacement payloads.
            payloads = {
                'ntdll.so': b'new-ntdll',
                'winepulse.so': b'new-pulse',
                'win32u.so': b'new-win32u',
                'fex/aarch64-unix/libarm64ecfex.so': b'new-ec-so',
                'fex/aarch64-unix/libwow64fex.so': b'new-w64-so',
                'fex/aarch64-windows/libarm64ecfex.dll': b'new-ec-dll',
                'fex/aarch64-windows/libwow64fex.dll': b'new-w64-dll',
                'vkd3d-proton/aarch64-windows/d3d12.dll': b'new-d3d12',
                'vkd3d-proton/aarch64-windows/d3d12core.dll': b'new-d3d12core',
            }
            for rel, content in payloads.items():
                (source_dir / rel).write_bytes(content)

            real_spec = json.loads((PROTON_DIR / 'debian/inputs.json').read_text())
            test_spec = dict(real_spec)
            test_spec['ge_archive_sha256'] = sha256_bytes(ge_bytes)
            test_spec['downloads'] = [{'filename': 'GE-Proton11-9-aarch64.tar.gz', 'url': 'https://example.invalid/ge.tar.gz', 'sha256': sha256_bytes(ge_bytes)}]

            manifest = write_manifest.build_manifest(source_dir, test_spec, inputs_dir, PROTON_DIR / 'debian', {})
            self.assertEqual(manifest['schema'], 2)
            self.assertEqual(len(manifest['replacements']), 9)
            self.assertEqual(len(manifest['vkd3d_patches']['order']), 18)
            self.assertEqual(manifest['fex_commit'], real_spec['fex_commit'])

            # Prepare with schema 1 so we exercise full extraction, 9-file replacement, and lease-based pruning.
            manifest['schema'] = 1
            (source_dir / 'manifest.json').write_text(json.dumps(manifest))

            data_dir = base / 'data'
            cache_dir = base / 'cache'
            proton_root = data_dir / 'aurora-proton'
            proton_root.mkdir(parents=True, mode=0o700)

            # Seed an uninstalled old revision with personal user_settings.py to verify pruning + migration.
            old_rev = proton_root / 'Aurora-Proton11-9-old'
            old_rev.mkdir()
            (old_rev / '.aurora-proton-source').write_text(str(base / 'share/nonexistent-old') + '\n')
            (old_rev / 'user_settings.py').write_text('user_settings = {"PROTON_LOG": "1"}\n')

            lease_path = proton_root / '.use.lease'
            lease_fd = os.open(lease_path, os.O_CREAT | os.O_APPEND | os.O_RDWR, 0o600)
            try:
                fcntl.flock(lease_fd, fcntl.LOCK_SH)
                target = prepare_proton.prepare(source_dir, data_dir, cache_dir, offline=ge_archive, lease=lease_fd)
            finally:
                os.close(lease_fd)

            self.assertEqual(target, proton_root / source_dir.name)
            self.assertEqual((target / 'files/lib/wine/vkd3d-proton/aarch64-windows/d3d12.dll').read_bytes(), b'new-d3d12')
            self.assertEqual((target / 'files/lib/wine/vkd3d-proton/aarch64-windows/d3d12core.dll').read_bytes(), b'new-d3d12core')
            self.assertEqual((target / 'files/lib/wine/aarch64-unix/ntdll.so').read_bytes(), b'new-ntdll')
            self.assertEqual((target / 'files/lib/wine/aarch64-unix/win32u.so').read_bytes(), b'new-win32u')
            self.assertIn('Aurora-Proton11-9', (target / 'compatibilitytool.vdf').read_text())
            self.assertFalse(old_rev.exists(), 'uninstalled old revision should be pruned under exclusive lease')
            self.assertEqual((target / 'user_settings.py').read_text(), 'user_settings = {"PROTON_LOG": "1"}\n')


class AuroraSteamNativeWiringTests(unittest.TestCase):
    def test_steam_native_wires_proton_and_tools(self):
        control = (STEAM_DIR / 'debian/control').read_text()
        self.assertIn('aurora-proton', control)
        self.assertIn('libopenal1', control)
        self.assertIn('util-linux', control)

        rules = (STEAM_DIR / 'debian/rules').read_text()
        for expected in (
            'bin/aurora-fex-vk',
            'bin/aurora-core-pin',
            'libexec/aurora-core-pinner',
            'prepare-proton',
            'proton-env',
            'aurora-play.aurora',
            'test-aurora-core-pinner.py',
            'test-aurora-fex-vk.py',
            'debian/test-play.py',
            'debian/test-installer.py',
        ):
            self.assertIn(expected, rules)

        steam_in = (STEAM_DIR / 'debian/steam.in').read_text()
        self.assertIn('source "$lib/proton-env"', steam_in)
        self.assertIn('AURORA_SYSTEM_LAUNCHERS=1', steam_in)

        play_in = (STEAM_DIR / 'debian/aurora-play.in').read_text()
        self.assertIn('source "$lib/proton-env"', play_in)


if __name__ == '__main__':
    unittest.main()
