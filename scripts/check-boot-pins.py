#!/usr/bin/env python3
"""Refuse an image whose boot chain is not the one this repository pins.

  check-boot-pins.py --root ROOT [--edge]
  check-boot-pins.py --boot-bin ESP/m1n1/boot.bin

--root compares the installed uboot-aurora and linux-image-aurora versions
(the image's dpkg database) with packages/uboot-aurora/recipe.json and
packages/linux-aurora/recipe.json. An image built from a repository snapshot
that does not carry the pinned packages yet installs the older ones without
an error from apt; this check turns that into a failed build. --edge skips
the kernel: an Edge image installs the kernel build its signed Edge record
names (scripts/edge.py proof checks those exact binaries).

--boot-bin reads the U-Boot banner from the composed Stage 2 (the gzip
members after aura and the device trees) and requires its -g<commit> to be
the uboot-aurora commit in sources.json.
"""
import argparse
import importlib.util
import json
from pathlib import Path
import re
import sys
import zlib

ROOT = Path(__file__).resolve().parents[1]
# Binary package -> the recipe whose version it must carry.
PINNED_PACKAGES = {
    'uboot-aurora': 'uboot-aurora',
    'linux-image-aurora': 'linux-aurora',
}
KERNEL_PACKAGES = {'linux-image-aurora'}
UBOOT_COMMIT = re.compile(r'-g([0-9a-f]{7,40})(?![0-9a-zA-Z])')


class Mismatch(Exception):
    pass


def bootchain():
    spec = importlib.util.spec_from_file_location(
        'bootchain', ROOT / 'packages/update-aura/debian/bootchain.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def recipe_version(name, repo=ROOT):
    return json.loads((repo / 'packages' / name / 'recipe.json').read_text())['version']


def pinned_uboot_commit(repo=ROOT):
    return json.loads((repo / 'sources.json').read_text())['uboot-aurora']['commit']


def installed_versions(root):
    """{package: version} of the packages dpkg lists as installed in ROOT."""
    status = Path(root) / 'var/lib/dpkg/status'
    found = {}
    for stanza in status.read_text().split('\n\n'):
        fields = {}
        for line in stanza.splitlines():
            if line[:1] in (' ', '\t') or ':' not in line:
                continue
            key, value = line.split(':', 1)
            fields[key] = value.strip()
        if fields.get('Status') == 'install ok installed' and 'Package' in fields:
            found[fields['Package']] = fields.get('Version')
    return found


def check_packages(root, edge=False, repo=ROOT):
    installed = installed_versions(root)
    problems = []
    for package, recipe in PINNED_PACKAGES.items():
        if edge and package in KERNEL_PACKAGES:
            continue
        want = recipe_version(recipe, repo)
        have = installed.get(package)
        if have is None:
            problems.append(f'{package} is not installed (pinned {want})')
        elif have != want:
            problems.append(f'{package} {have} is installed, but packages/{recipe}/recipe.json pins {want}')
    if problems:
        raise Mismatch('; '.join(problems))
    return {p: installed[p] for p in PINNED_PACKAGES if p in installed}


def gzip_members(data, start):
    """Every gzip member from `start` on, decompressed, until the data ends."""
    out = []
    while data[start:start + 2] == b'\x1f\x8b':
        stream = zlib.decompressobj(wbits=31)
        try:
            out.append(stream.decompress(data[start:]))
        except zlib.error:
            break
        if not stream.eof:
            break
        start = len(data) - len(stream.unused_data)
    return out


def stage2_uboot_version(image, chain=None):
    """The U-Boot banner version in a composed Stage 2, or None."""
    chain = chain or bootchain()
    trees = chain.stage2_dtbs(image)
    if not trees:
        return None
    blob = b''.join(trees)
    offset = image.find(blob)
    if offset < 0:
        return None
    for member in gzip_members(image, offset + len(blob)):
        version = chain.uboot_version(member)
        if version:
            return version
    return None


def check_boot_bin(path, repo=ROOT, chain=None):
    pinned = pinned_uboot_commit(repo)
    version = stage2_uboot_version(Path(path).read_bytes(), chain)
    if version is None:
        raise Mismatch(f'{path} carries no U-Boot banner after its device trees')
    match = UBOOT_COMMIT.search(version)
    if not match:
        raise Mismatch(f'{path}: U-Boot {version} names no source commit')
    if not pinned.startswith(match[1]):
        raise Mismatch(f'{path}: U-Boot {version} was built from {match[1]}, '
                       f'but sources.json pins uboot-aurora {pinned[:12]}')
    return version


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--root', help='the image root (its dpkg database)')
    parser.add_argument('--edge', action='store_true', help='Edge image: the kernel is checked by scripts/edge.py')
    parser.add_argument('--boot-bin', help="the image's ESP m1n1/boot.bin")
    args = parser.parse_args(argv)
    if not args.root and not args.boot_bin:
        parser.error('--root or --boot-bin required')
    try:
        if args.root:
            for package, version in check_packages(args.root, args.edge).items():
                print(f'boot pins: {package} {version} matches its recipe')
        if args.boot_bin:
            print(f'boot pins: {args.boot_bin} carries U-Boot {check_boot_bin(args.boot_bin)}')
    except (Mismatch, OSError, KeyError, ValueError) as error:
        print(f'boot pins: {error}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
