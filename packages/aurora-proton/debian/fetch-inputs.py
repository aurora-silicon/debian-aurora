#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Fetch, SHA-256 verify, and prepare pinned upstream build inputs for aurora-proton."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request


def sha256_file(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def download_verified(url, expected_sha256, target, retries=3):
    if not isinstance(url, str) or not url.startswith('https://'):
        raise ValueError(f'refusing non-HTTPS URL: {url!r}')
    if not re.fullmatch(r'[0-9a-f]{64}', expected_sha256):
        raise ValueError(f'invalid expected SHA-256 for {target.name}: {expected_sha256!r}')
    if target.is_file() and not target.is_symlink() and sha256_file(target) == expected_sha256:
        return target
    target.parent.mkdir(parents=True, exist_ok=True)
    last_error = None
    for attempt in range(1, retries + 1):
        fd, part_name = tempfile.mkstemp(prefix=f'.{target.name}.', suffix='.part', dir=target.parent)
        part = Path(part_name)
        try:
            with os.fdopen(fd, 'wb') as output:
                request = urllib.request.Request(url, headers={'User-Agent': 'debian-aurora-builder'})
                with urllib.request.urlopen(request, timeout=300) as response:
                    shutil.copyfileobj(response, output, 1024 * 1024)
            observed = sha256_file(part)
            if observed != expected_sha256:
                raise ValueError(f'{target.name}: sha256 {observed}, expected {expected_sha256}')
            part.chmod(0o644)
            os.replace(part, target)
            return target
        except (urllib.error.URLError, OSError, ValueError) as error:
            last_error = error
            part.unlink(missing_ok=True)
            if isinstance(error, ValueError) or attempt == retries:
                raise
            time.sleep(5 * attempt)
    raise last_error


def fetch_all(spec, inputs_dir):
    inputs_dir.mkdir(parents=True, exist_ok=True)
    seen = set()
    for item in spec['downloads']:
        name = item['filename']
        if '/' in name or '\\' in name or name in ('', '.', '..'):
            raise ValueError(f'unsafe input filename: {name!r}')
        if name in seen:
            raise ValueError(f'duplicate input filename: {name!r}')
        seen.add(name)
        download_verified(item['url'], item['sha256'], inputs_dir / name)


def untar_strip1(archive, dest):
    dest.mkdir(parents=True, exist_ok=True)
    subprocess.run(['tar', '-xf', str(archive), '-C', str(dest), '--strip-components=1'], check=True)


def prepare_steam_native(spec, inputs_dir, dest):
    # GE-Proton11-9 needs the fast-wake patch and ABI verifier removed in
    # later Steam Native snapshots. Take the newer Wine patches and tests from yield_backoff_commit.
    untar_strip1(inputs_dir / f"aurora-steam-native-{spec['steam_native_commit']}.tar.gz", dest)
    root = f"aurora-steam-native-{spec['yield_backoff_commit']}"
    files = (
        'wine-arm64-yield-spin-backoff.patch',
        'test-yield-spin-backoff.sh',
        'yield-spin-backoff-test.c',
        'wine-win32u-message-poll-yield.patch',
        'wine-share-unaligned-image-sections.patch',
    )
    subprocess.run(['tar', '-xf', inputs_dir / f'{root}.tar.gz', '-C', dest, '--strip-components=1',
                    *(f'{root}/proton/{name}' for name in files)], check=True)


def prepare_trees(spec, inputs_dir, build_dir):
    for subdir in ('bundle', 'fex-src', 'llvm-mingw', 'vkd3d-src', 'steam-native'):
        target = build_dir / subdir
        if target.exists():
            shutil.rmtree(target)
    untar_strip1(inputs_dir / spec['ge_archive'], build_dir / 'bundle')
    untar_strip1(inputs_dir / f"fex-{spec['fex_commit']}.tar.gz", build_dir / 'fex-src')
    for sub in spec['fex_submodules']:
        untar_strip1(inputs_dir / sub['filename'], build_dir / 'fex-src' / sub['dest'])
    untar_strip1(inputs_dir / spec['llvm_mingw_archive'], build_dir / 'llvm-mingw')
    untar_strip1(inputs_dir / f"vkd3d-proton-{spec['vkd3d_commit']}.tar.gz", build_dir / 'vkd3d-src')
    for sub in spec['vkd3d_submodules']:
        untar_strip1(inputs_dir / sub['filename'], build_dir / 'vkd3d-src' / sub['dest'])
    prepare_steam_native(spec, inputs_dir, build_dir / 'steam-native')

    for name in spec['vkd3d_patches']:
        patch_file = build_dir / 'steam-native' / 'proton' / f'vkd3d-{name}.patch'
        with patch_file.open('rb') as stream:
            subprocess.run(
                ['patch', '-d', str(build_dir / 'vkd3d-src'), '-Np1', '-F0', '--no-backup-if-mismatch'],
                stdin=stream,
                check=True,
            )

    ge_source = inputs_dir / f"GE-Proton{spec['ge_version']}.tar.gz"
    for name in spec['ge_vkd3d_patches']:
        member = f"proton-ge-custom-GE-Proton{spec['ge_version']}/patches/vkd3d-proton/{name}"
        patch_bytes = subprocess.check_output(['tar', '-xzOf', str(ge_source), member])
        subprocess.run(
            ['patch', '-d', str(build_dir / 'vkd3d-src'), '-Np1', '-F0', '--no-backup-if-mismatch'],
            input=patch_bytes,
            check=True,
        )

    prepare_dxvk(spec, inputs_dir, build_dir)


def prepare_dxvk(spec, inputs_dir, build_dir):
    source = build_dir / 'dxvk-src'
    ge_patches = build_dir / 'ge-dxvk-patches'
    for path in (source, ge_patches):
        if path.exists():
            shutil.rmtree(path)
    untar_strip1(inputs_dir / f"dxvk-{spec['dxvk_commit']}.tar.gz", source)
    for sub in spec['dxvk_submodules']:
        untar_strip1(inputs_dir / sub['filename'], source / sub['dest'])

    ge_patches.mkdir()
    version = spec['ge_version']
    subprocess.run(['tar', '-xzf', inputs_dir / f'GE-Proton{version}.tar.gz',
                    '-C', ge_patches, '--strip-components=3',
                    f'proton-ge-custom-GE-Proton{version}/patches/dxvk'], check=True)
    patches = [ge_patches / name for name in spec['ge_dxvk_patches']]
    patches.extend(build_dir / 'steam-native/proton' / f'dxvk-{name}.patch' for name in spec['dxvk_patches'])
    for patch in patches:
        with patch.open('rb') as stream:
            subprocess.run(['patch', '-d', source, '-Np1', '-F0', '--no-backup-if-mismatch'],
                           stdin=stream, check=True)
    header = source / 'version.h.in'
    header.write_text(header.read_text().replace('@VCS_TAG@', spec['dxvk_commit'][:15] + '-aurora'))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('spec', type=Path)
    parser.add_argument('inputs_dir', type=Path)
    parser.add_argument('build_dir', type=Path, nargs='?')
    parser.add_argument('--fetch-only', action='store_true')
    args = parser.parse_args()
    spec = json.loads(args.spec.read_text())
    fetch_all(spec, args.inputs_dir)
    if not args.fetch_only:
        if args.build_dir is None:
            parser.error('build_dir is required unless --fetch-only is set')
        prepare_trees(spec, args.inputs_dir, args.build_dir)


if __name__ == '__main__':
    main()
