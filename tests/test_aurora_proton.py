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
from unittest import mock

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


class ProtonDXVK(unittest.TestCase):
    def setUp(self):
        spec = importlib.util.spec_from_file_location('verify_proton', PROTON_DIR / 'debian/verify-proton.py')
        self.verify = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.verify)
        self.wine = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (self.wine / 'kernel32.dll').touch()

    def check(self, **changes):
        def readobj(tool, mode, path):
            defaults = {
                '--file-headers': 'Machine: IMAGE_FILE_MACHINE_ARM64 (0xAA64)',
                '--coff-exports': 'Ordinal: 1\n  Name: Function\n  RVA: 0x1200\n'
                                  'Ordinal: 2\n  Name: \n  RVA: 0x0\n'
                                  'Ordinal: 3\n  Name: \n  RVA: 0x1204\n',
                '--coff-imports': 'Import {\n  Name: kernel32.dll\n  Symbol: Function (1)\n}',
            }
            if path == 'built/d3d9.dll':
                defaults.update(changes)
            return defaults[mode]

        with mock.patch.object(self.verify, 'output', side_effect=readobj), mock.patch('builtins.print'):
            self.verify.verify_graphics('ge', 'built', self.wine, self.verify.DXVK_DLLS)

    def test_accepts_matching_interfaces_and_ignores_empty_export_slots(self):
        self.check(**{'--coff-exports': 'Ordinal: 1\n  Name: Function\n  RVA: 0x2100\n'
                                       'Ordinal: 3\n  Name: \n  RVA: 0x2104\n'})

    def test_rejects_missing_ordinal_only_export(self):
        with self.assertRaisesRegex(ValueError, 'd3d9.dll PE exports differ'):
            self.check(**{'--coff-exports': 'Ordinal: 1\n  Name: Function\n  RVA: 0x2100\n'})

    def test_rejects_different_machine(self):
        with self.assertRaisesRegex(ValueError, 'machine differs'):
            self.check(**{'--file-headers': 'Machine: IMAGE_FILE_MACHINE_AMD64'})

    def test_rejects_unresolved_import(self):
        with self.assertRaisesRegex(ValueError, 'unresolved imports'):
            self.check(**{'--coff-imports': 'Import {\n  Name: kernel32.dll\n  Symbol: Missing (2)\n}'})


class AuroraProtonRecipeTests(unittest.TestCase):
    def test_inputs_match_sources_json_pins(self):
        sources = json.loads((ROOT / 'sources.json').read_text())
        proton_pin = sources['aurora-proton']
        fex_pin = sources['fex-emu']
        inputs = json.loads((PROTON_DIR / 'debian/inputs.json').read_text())

        self.assertEqual(inputs['ge_commit'], proton_pin['commit'])
        self.assertEqual(inputs['fex_commit'], proton_pin['fex_commit'])
        self.assertEqual(inputs['fex_commit'], fex_pin['commit'])
        # aurora-proton consumes pinned graphics and Wine patches from aurora-steam-native,
        # so its vkd3d-patches pin may lag aurora-steam-native launcher-only updates.
        self.assertEqual(inputs['steam_native_commit'], proton_pin['extra_sources']['vkd3d-patches']['commit'])
        self.assertNotIn('yield_backoff_commit', inputs)
        self.assertNotIn('wine-yield-backoff', proton_pin['extra_sources'])
        self.assertEqual(inputs['ge_archive_sha256'], proton_pin['sha256'])
        self.assertEqual(inputs['ntdll_patches'], [
            'wine-arm64-alert-futex.patch',
            'wine-arm64-alert-adaptive-spin.patch',
            'wine-arm64-slim-syscall-dispatcher.patch',
            'wine-arm64-fast-emulation-return.patch',
            'wine-ntdll-virtual-query-seqlock.patch',
            'wine-uninterrupted-section-abort.patch',
            'wine-arm64-el0-qpc.patch',
            'ge-proton11-9/wine-arm64-futex-queue-fast-wake.patch',
            'wine-ntdll-unwind-seqlock-cache.patch',
            'wine-arm64ec-ec-bitmap-bounds.patch',
            'wine-win32u-message-poll-yield.patch',
            'wine-share-unaligned-image-sections.patch',
            'wine-arm64-yield-spin-backoff.patch',
            'ge-proton11-9/wine-ntdll-srwlock-shared-waiters.patch',
            'ge-proton11-9/wine-ntdll-futex-queue-ttas-hash.patch',
            'ge-proton11-9/wine-ntdll-sync-cache-contention.patch',
        ])
        self.assertEqual(len(inputs['vkd3d_patches']), 0)

        by_name = {item['filename']: item for item in inputs['downloads']}
        self.assertEqual(len(by_name), len(inputs['downloads']))
        for item in inputs['downloads']:
            self.assertTrue(item['url'].startswith('https://'), item['filename'])
            self.assertRegex(item['sha256'], r'^[0-9a-f]{64}$')

        # FEX main archive and every FEX submodule must match fex-emu in sources.json.
        fex_archive = f"fex-{fex_pin['commit']}.tar.gz"
        self.assertEqual(by_name[fex_archive]['url'], fex_pin['source_url'])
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
            self.assertEqual(by_name[extra['archive_file']]['url'], extra['source_url'], key)
            self.assertEqual(by_name[extra['archive_file']]['sha256'], extra['sha256'], key)

        self.assertIn('https://codeload.github.com/aurora-silicon/dxvk/tar.gz/',
                      proton_pin['extra_sources']['dxvk']['source_url'])
        self.assertEqual(inputs['dxvk_commit'], proton_pin['extra_sources']['dxvk']['commit'])
        self.assertEqual(inputs['dxvk_patches'], [])
        self.assertEqual(len(inputs['ge_dxvk_patches']), 7)
        verify = load_module('verify_proton', PROTON_DIR / 'debian/verify-proton.py')
        self.assertCountEqual(inputs['dxvk_dlls'], [name + '.dll' for name in verify.DXVK_DLLS])
        for group in ('fex_submodules', 'vkd3d_submodules', 'dxvk_submodules'):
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
        self.assertIn('debian/wine-arm64ec-ec-bitmap-bounds.patch', rules)
        self.assertIn('$(BUILD)/steam-native/proton/wine-arm64ec-ec-bitmap-bounds.patch', rules)
        self.assertIn('usr/share/doc/aurora-proton/wine-arm64ec-ec-bitmap-bounds.patch', rules)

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

    def test_prepare_steam_native_extracts_unified_patch_set(self):
        fetch = load_module('aurora_proton_fetch_inputs', PROTON_DIR / 'debian/fetch-inputs.py')
        spec = json.loads((PROTON_DIR / 'debian/inputs.json').read_text())
        names = [
            'ge-proton11-9/verify-ntdll.py',
            'wine-arm64-slim-syscall-dispatcher.patch',
            'wine-arm64-fast-emulation-return.patch',
            'wine-arm64-yield-spin-backoff.patch',
        ]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            prefix = 'aurora-steam-native-' + spec['steam_native_commit']
            with tarfile.open(root / (prefix + '.tar.gz'), 'w:gz') as archive:
                for name in names:
                    item = tarfile.TarInfo(f'{prefix}/proton/{name}')
                    item.size = len(name)
                    archive.addfile(item, io.BytesIO(name.encode()))
            fetch.prepare_steam_native(spec, root, root / 'staged')
            for name in names:
                self.assertEqual((root / 'staged/proton' / name).read_text(), name, name)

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

            dxvk = ['d3d8.dll', 'd3d9.dll', 'd3d10core.dll', 'd3d11.dll', 'dxgi.dll']
            (source_dir / 'dxvk/aarch64-windows').mkdir(parents=True)

            # Build a minimal GE-Proton archive containing the expected layout.
            ge_buf = io.BytesIO()
            with tarfile.open(fileobj=ge_buf, mode='w:gz') as tar:
                members = {
                    'GE-Proton11-9-aarch64/proton': (b'#!/bin/sh\n', 0o755),
                    'GE-Proton11-9-aarch64/compatibilitytool.vdf': (b'"GE-Proton11-9-aarch64"\n', 0o644),
                    'GE-Proton11-9-aarch64/files/lib/wine/aarch64-windows/ntdll.dll': (b'orig-pe', 0o755),
                    'GE-Proton11-9-aarch64/files/lib/wine/aarch64-unix/ntdll.so': (b'orig-ntdll', 0o755),
                    'GE-Proton11-9-aarch64/files/lib/wine/aarch64-unix/winepulse.so': (b'orig-pulse', 0o755),
                    'GE-Proton11-9-aarch64/files/lib/wine/aarch64-unix/win32u.so': (b'orig-win32u', 0o755),
                    'GE-Proton11-9-aarch64/files/bin-arm64/wineserver': (b'orig-wineserver', 0o755),
                    'GE-Proton11-9-aarch64/files/lib/wine/aarch64-unix/libarm64ecfex.so': (b'orig-ec-so', 0o755),
                    'GE-Proton11-9-aarch64/files/lib/wine/aarch64-unix/libwow64fex.so': (b'orig-w64-so', 0o755),
                    'GE-Proton11-9-aarch64/files/lib/wine/aarch64-windows/libarm64ecfex.dll': (b'orig-ec-dll', 0o755),
                    'GE-Proton11-9-aarch64/files/lib/wine/aarch64-windows/libwow64fex.dll': (b'orig-w64-dll', 0o755),
                    'GE-Proton11-9-aarch64/files/lib/wine/vkd3d-proton/aarch64-windows/d3d12.dll': (b'orig-d3d12', 0o755),
                    'GE-Proton11-9-aarch64/files/lib/wine/vkd3d-proton/aarch64-windows/d3d12core.dll': (b'orig-d3d12core', 0o755),
                }
                for arch in ('aarch64', 'i386'):
                    for dll in dxvk:
                        members[f'GE-Proton11-9-aarch64/files/lib/wine/dxvk/{arch}-windows/{dll}'] = (b'original', 0o755)
                for rel, (content, mode) in members.items():
                    info = tarfile.TarInfo(rel)
                    info.size = len(content)
                    info.mode = mode
                    tar.addfile(info, io.BytesIO(content))
            ge_bytes = ge_buf.getvalue()
            ge_archive = inputs_dir / 'GE-Proton11-9-aarch64.tar.gz'
            ge_archive.write_bytes(ge_bytes)

            # Write all 15 replacement payloads.
            payloads = {
                'ntdll.so': b'new-ntdll',
                'ntdll.dll': b'new-pe',
                'winepulse.so': b'new-pulse',
                'win32u.so': b'new-win32u',
                'wineserver': b'new-wineserver',
                'fex/aarch64-unix/libarm64ecfex.so': b'new-ec-so',
                'fex/aarch64-unix/libwow64fex.so': b'new-w64-so',
                'fex/aarch64-windows/libarm64ecfex.dll': b'new-ec-dll',
                'fex/aarch64-windows/libwow64fex.dll': b'new-w64-dll',
                'vkd3d-proton/aarch64-windows/d3d12.dll': b'new-d3d12',
                'vkd3d-proton/aarch64-windows/d3d12core.dll': b'new-d3d12core',
            }
            for dll in dxvk:
                payloads['dxvk/aarch64-windows/' + dll] = dll.encode()
            for rel, content in payloads.items():
                (source_dir / rel).write_bytes(content)

            real_spec = json.loads((PROTON_DIR / 'debian/inputs.json').read_text())
            test_spec = dict(real_spec)
            test_spec['ge_archive_sha256'] = sha256_bytes(ge_bytes)
            test_spec['downloads'] = [{'filename': 'GE-Proton11-9-aarch64.tar.gz', 'url': 'https://example.invalid/ge.tar.gz', 'sha256': sha256_bytes(ge_bytes)}]

            manifest = write_manifest.build_manifest(source_dir, test_spec, inputs_dir, PROTON_DIR / 'debian', {})
            self.assertEqual(manifest['schema'], 2)
            self.assertEqual(len(manifest['replacements']), 16)
            self.assertEqual(manifest['ntdll_patches']['commit'], real_spec['steam_native_commit'])
            self.assertEqual(manifest['ntdll_patches']['commit_overrides'], {
                'proton/wine-arm64ec-ec-bitmap-bounds.patch': 'aurora-silicon/wine@5cfd231d7c0c96aac278d6b21872f3dbce64301c',
            })
            self.assertEqual(
                manifest['build_inputs']['wine-arm64ec-ec-bitmap-bounds.patch'],
                '6d1fbef923f372cf2a8231613d039635cf60139a73658fffb1a4305f9d3bc032',
            )
            self.assertEqual(manifest['ntdll_patches']['order'],
                             ['proton/' + name for name in real_spec['ntdll_patches']])
            self.assertEqual(manifest['dxvk_repository'], 'https://github.com/aurora-silicon/dxvk')
            self.assertEqual(len(manifest['ge_dxvk_patches']['order']), 7)
            self.assertEqual(len(manifest['dxvk_patches']['order']), 0)
            self.assertEqual(len(manifest['vkd3d_patches']['order']), 0)
            self.assertEqual(manifest['vkd3d_proton_repository'], 'https://github.com/aurora-silicon/vkd3d-proton')
            self.assertEqual(manifest['fex_commit'], real_spec['fex_commit'])

            # Prepare with schema 1 so we exercise full extraction, 15-file replacement, and lease-based pruning.
            manifest['schema'] = 1
            (source_dir / 'manifest.json').write_text(json.dumps(manifest))

            data_dir = base / 'data'
            cache_dir = base / 'cache'
            proton_root = data_dir / 'aurora-proton'
            proton_root.mkdir(parents=True, mode=0o700)

            (source_dir / 'ntdll.dll').write_bytes(b'tampered')
            with mock.patch.object(prepare_proton, 'extract') as extract:
                with self.assertRaisesRegex(ValueError, 'ntdll.dll'):
                    prepare_proton.prepare(source_dir, data_dir, cache_dir, offline=ge_archive)
                extract.assert_not_called()
            self.assertFalse((proton_root / source_dir.name).exists())
            (source_dir / 'ntdll.dll').write_bytes(payloads['ntdll.dll'])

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
            for dll in dxvk:
                self.assertEqual((target / 'files/lib/wine/dxvk/aarch64-windows' / dll).read_bytes(), dll.encode())
                self.assertEqual((target / 'files/lib/wine/dxvk/i386-windows' / dll).read_bytes(), b'original')
            self.assertEqual((target / 'files/lib/wine/vkd3d-proton/aarch64-windows/d3d12.dll').read_bytes(), b'new-d3d12')
            self.assertEqual((target / 'files/lib/wine/vkd3d-proton/aarch64-windows/d3d12core.dll').read_bytes(), b'new-d3d12core')
            self.assertEqual((target / 'files/lib/wine/aarch64-windows/ntdll.dll').read_bytes(), b'new-pe')
            self.assertEqual((target / 'files/lib/wine/aarch64-unix/ntdll.so').read_bytes(), b'new-ntdll')
            self.assertEqual((target / 'files/lib/wine/aarch64-unix/win32u.so').read_bytes(), b'new-win32u')
            self.assertEqual((target / 'files/bin-arm64/wineserver').read_bytes(), b'new-wineserver')
            self.assertIn('Aurora-Proton11-9', (target / 'compatibilitytool.vdf').read_text())
            self.assertFalse(old_rev.exists(), 'uninstalled old revision should be pruned under exclusive lease')
            self.assertEqual((target / 'user_settings.py').read_text(), 'user_settings = {"PROTON_LOG": "1"}\n')

            # Older packages only replaced the Unix half of ntdll.
            del manifest['replacements']
            del manifest['ntdll_patches']
            (source_dir / 'manifest.json').write_text(json.dumps(manifest))
            legacy = prepare_proton.prepare(source_dir, base / 'rollback', cache_dir, offline=ge_archive)
            self.assertEqual((legacy / 'files/lib/wine/aarch64-unix/ntdll.so').read_bytes(), b'new-ntdll')
            self.assertEqual((legacy / 'files/lib/wine/aarch64-windows/ntdll.dll').read_bytes(), b'orig-pe')


class AuroraSteamNativeWiringTests(unittest.TestCase):
    def test_remote_play_is_in_the_arm64_launcher(self):
        control = (STEAM_DIR / 'debian/control').read_text()
        source, native, wrapper = control.strip().split('\n\n')
        for dep in ('libavcodec-dev', 'libavutil-dev', 'libva-dev', 'libgbm-dev', 'pkgconf'):
            self.assertIn(dep, source)
        self.assertIn('Architecture: arm64', native)
        self.assertIn('${shlibs:Depends}', native)
        self.assertIn('Architecture: all', wrapper)
        rules = (STEAM_DIR / 'debian/rules').read_text()
        self.assertIn('$(MAKE) -C remote-play check', rules)
        self.assertIn('DESTDIR=$(CURDIR)/debian/aurora-steam-native libexecdir=$(LIB)/libexec', rules)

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

    def test_steam_native_disables_ten_core_topology_until_gamemode_ships(self):
        series = (STEAM_DIR / 'debian/patches/series').read_text().splitlines()
        self.assertIn('disable-ten-core-topology.patch', series)
        patch = (STEAM_DIR / 'debian/patches/disable-ten-core-topology.patch').read_text()
        self.assertIn('-SHARED_CPUS = 10', patch)
        self.assertIn('self.check("6:0,1,2,3,4,5", M5_MAX)', patch)
        rules = (STEAM_DIR / 'debian/rules').read_text()
        self.assertIn('tests/test-cpu-topology.py', rules)


if __name__ == '__main__':
    unittest.main()
