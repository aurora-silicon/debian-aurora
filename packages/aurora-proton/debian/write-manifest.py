#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Write aurora-proton's schema 2 manifest.json with all replacement digests and build inputs."""
import argparse
import hashlib
import json
from pathlib import Path
import sys


def digest(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def build_manifest(destination, spec, inputs_dir, debian_dir, arm64x_inventory):
    archive = inputs_dir / spec['ge_archive']
    if digest(archive) != spec['ge_archive_sha256']:
        raise ValueError(f'{archive}: does not match pinned GE archive SHA-256')

    ntdll_sha = digest(destination / 'ntdll.so')
    replacements = {
        'files/lib/wine/aarch64-windows/ntdll.dll': {
            'source': 'ntdll.dll',
            'sha256': digest(destination / 'ntdll.dll'),
        },
        'files/lib/wine/aarch64-unix/ntdll.so': {
            'source': 'ntdll.so',
            'sha256': ntdll_sha,
        },
        'files/lib/wine/aarch64-unix/winepulse.so': {
            'source': 'winepulse.so',
            'sha256': digest(destination / 'winepulse.so'),
        },
        'files/lib/wine/aarch64-unix/win32u.so': {
            'source': 'win32u.so',
            'sha256': digest(destination / 'win32u.so'),
        },
        'files/bin-arm64/wineserver': {
            'source': 'wineserver',
            'sha256': digest(destination / 'wineserver'),
        },
        'files/lib/wine/aarch64-unix/libarm64ecfex.so': {
            'source': 'fex/aarch64-unix/libarm64ecfex.so',
            'sha256': digest(destination / 'fex/aarch64-unix/libarm64ecfex.so'),
        },
        'files/lib/wine/aarch64-unix/libwow64fex.so': {
            'source': 'fex/aarch64-unix/libwow64fex.so',
            'sha256': digest(destination / 'fex/aarch64-unix/libwow64fex.so'),
        },
        'files/lib/wine/aarch64-windows/libarm64ecfex.dll': {
            'source': 'fex/aarch64-windows/libarm64ecfex.dll',
            'sha256': digest(destination / 'fex/aarch64-windows/libarm64ecfex.dll'),
        },
        'files/lib/wine/aarch64-windows/libwow64fex.dll': {
            'source': 'fex/aarch64-windows/libwow64fex.dll',
            'sha256': digest(destination / 'fex/aarch64-windows/libwow64fex.dll'),
        },
    }
    for dll in spec['dxvk_dlls']:
        rel = 'dxvk/aarch64-windows/' + dll
        replacements['files/lib/wine/' + rel] = {'source': rel, 'sha256': digest(destination / rel)}
    for dll in ('d3d12.dll', 'd3d12core.dll'):
        replacements[f'files/lib/wine/vkd3d-proton/aarch64-windows/{dll}'] = {
            'source': f'vkd3d-proton/aarch64-windows/{dll}',
            'sha256': digest(destination / 'vkd3d-proton/aarch64-windows' / dll),
        }

    build_inputs = {}
    for item in spec['downloads']:
        name = item['filename']
        build_inputs[name] = digest(inputs_dir / name)
    for local in (
        'e813ca5771658b00875924ab88d525322e50d39f.patch',
        'wine-sve-guard.patch',
        'wine-pulse-cap-8ch.patch',
    ):
        build_inputs[local] = digest(debian_dir / local)

    return {
        'schema': 2,
        'arm64x': arm64x_inventory,
        'revision': destination.name,
        'ge_commit': spec['ge_commit'],
        'wine_commit': spec['wine_commit'],
        'staging_commit': spec['staging_commit'],
        'fex_commit': spec['fex_commit'],
        'dxvk_repository': 'https://github.com/aurora-silicon/dxvk',
        'dxvk_commit': spec['dxvk_commit'],
        'dxvk_patches': {
            'repository': 'https://github.com/aurora-silicon/aurora-steam-native',
            'commit': spec['steam_native_commit'],
            'order': [f'proton/dxvk-{name}.patch' for name in spec['dxvk_patches']],
        },
        'ge_dxvk_patches': {
            'repository': 'https://github.com/GloriousEggroll/proton-ge-custom',
            'commit': spec['ge_commit'],
            'order': [f'patches/dxvk/{name}' for name in spec['ge_dxvk_patches']],
        },
        'vkd3d_proton_repository': 'https://github.com/aurora-silicon/vkd3d-proton',
        'vkd3d_proton_commit': spec['vkd3d_commit'],
        'vkd3d_patches': {
            'repository': 'https://github.com/aurora-silicon/aurora-steam-native',
            'commit': spec['steam_native_commit'],
            'order': [f'proton/vkd3d-{name}.patch' for name in spec['vkd3d_patches']],
        },
        'ge_vkd3d_patches': {
            'repository': 'https://github.com/GloriousEggroll/proton-ge-custom',
            'commit': spec['ge_commit'],
            'order': [f'patches/vkd3d-proton/{name}' for name in spec['ge_vkd3d_patches']],
        },
        'archive_name': spec['ge_archive'],
        'archive_root': spec['ge_archive_root'],
        'archive_url': spec['ge_archive_url'],
        'archive_sha256': spec['ge_archive_sha256'],
        'archive_bytes': archive.stat().st_size,
        'ntdll_patches': {
            'repository': 'https://github.com/aurora-silicon/aurora-steam-native',
            'commit': spec['steam_native_commit'],
            'commit_overrides': {
                'proton/wine-arm64-yield-spin-backoff.patch': spec['yield_backoff_commit'],
                'proton/wine-win32u-message-poll-yield.patch': spec['yield_backoff_commit'],
                'proton/wine-share-unaligned-image-sections.patch': spec['yield_backoff_commit'],
            },
            'order': ['proton/' + name for name in spec['ntdll_patches']],
        },
        'ntdll_sha256': ntdll_sha,
        'replacements': replacements,
        'original_tool': spec['ge_archive_root'],
        'tool': f"Aurora-Proton{spec['ge_version']}",
        'build_inputs': build_inputs,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('destination', type=Path)
    parser.add_argument('spec', type=Path)
    parser.add_argument('inputs_dir', type=Path)
    parser.add_argument('debian_dir', type=Path)
    parser.add_argument('arm64x_json', type=Path)
    args = parser.parse_args()
    spec = json.loads(args.spec.read_text())
    arm64x_inventory = json.loads(args.arm64x_json.read_text())
    manifest = build_manifest(args.destination, spec, args.inputs_dir, args.debian_dir, arm64x_inventory)
    (args.destination / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, KeyError) as error:
        sys.exit(f'write-manifest: {error}')
