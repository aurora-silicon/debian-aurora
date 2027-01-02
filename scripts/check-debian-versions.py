#!/usr/bin/env python3
"""Verify that every Debian Aurora recipe sorts strictly above Debian testing.

Debian binNMUs append ``+bN`` to binary package versions without changing the
source version.  Because ``+b1`` sorts above ``+auroraN`` under Debian version
ordering, an unbumped Aurora rebuild is replaced by Debian's stock binary on
``apt upgrade``.

This script compares every recipe in ``packages/*/recipe.json`` against Debian
testing's ``binary-arm64`` package index using ``dpkg --compare-versions``:

- ``rebuild`` recipes are compared against every binary package in Debian
  testing whose ``Source`` matches ``recipe["debian"]["source"]``.
- ``upstream`` and ``native`` recipes are compared against every binary package
  in Debian testing matching a non-``oldlibs`` ``Package`` stanza in
  ``packages/<name>/debian/control``.

A recipe can stay behind one Debian version on purpose:
``scripts/held-debian-versions.json`` names the recipe, that exact version and
the reason. The report lists it, and the next Debian version fails again.
Installed systems keep our package, because aurora-archive-keyring pins the
Aurora archive above Debian's.

Exit status is 0 when every matching recipe sorts strictly above Debian
testing or is held, 1 when one or more other recipes sort at or below Debian
testing, and 2 on usage, hold-file or index-fetch errors.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import gzip
import json
import lzma
import os
from pathlib import Path
import subprocess
import sys
import time
import urllib.error
import urllib.request

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import recipe as recipe_mod  # noqa: E402

ROOT = SCRIPTS_DIR.parent
DEFAULT_MIRROR = 'https://deb.debian.org/debian'
DEFAULT_SUITE = 'testing'
DEFAULT_ARCH = 'arm64'
DEFAULT_COMPONENTS = ('main', 'contrib', 'non-free', 'non-free-firmware')


@dataclass(frozen=True)
class DebianBinary:
    package: str
    source: str
    version: str


@dataclass(frozen=True)
class VersionMismatch:
    recipe_name: str
    kind: str
    ours: str
    debian_version: str
    debian_package: str
    suggestion: str | None = None


def dpkg_compare(v1: str, op: str, v2: str) -> bool:
    """Compare two Debian versions using ``dpkg --compare-versions``."""
    result = subprocess.run(
        ['dpkg', '--compare-versions', v1, op, v2],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
    )
    return result.returncode == 0


def highest_binary(entries: list[DebianBinary]) -> DebianBinary:
    """Return the highest-versioned ``DebianBinary`` using ``dpkg --compare-versions``."""
    best = entries[0]
    seen_versions = {best.version}
    for entry in entries[1:]:
        if entry.version in seen_versions:
            continue
        seen_versions.add(entry.version)
        if dpkg_compare(entry.version, 'gt', best.version):
            best = entry
    return best


def parse_packages_index(
    text: str,
) -> tuple[dict[str, list[DebianBinary]], dict[str, list[DebianBinary]]]:
    """Parse a Deb822 ``Packages`` index without spawning ``dpkg``.

    Returns ``(by_package, by_source)`` mapping package and source names to
    their observed ``DebianBinary`` entries.
    """
    by_package: dict[str, list[DebianBinary]] = {}
    by_source: dict[str, list[DebianBinary]] = {}

    for stanza in text.split('\n\n'):
        if not stanza.strip():
            continue
        pkg = None
        ver = None
        src = None
        for line in stanza.splitlines():
            if line.startswith('Package:'):
                pkg = line.split(':', 1)[1].strip()
            elif line.startswith('Version:'):
                ver = line.split(':', 1)[1].strip()
            elif line.startswith('Source:'):
                raw_src = line.split(':', 1)[1].strip()
                if raw_src:
                    src = raw_src.split()[0]
        if not pkg or not ver:
            continue
        entry = DebianBinary(package=pkg, source=src or pkg, version=ver)
        by_package.setdefault(pkg, []).append(entry)
        by_source.setdefault(entry.source, []).append(entry)

    return by_package, by_source


def read_packages_bytes(data: bytes, path_hint: str = '') -> str:
    """Decompress ``.xz`` / ``.gz`` or decode plain-text ``Packages`` bytes."""
    if data.startswith(b'\xfd7zXZ\x00') or path_hint.endswith('.xz'):
        return lzma.decompress(data).decode('utf-8', errors='replace')
    if data.startswith(b'\x1f\x8b') or path_hint.endswith('.gz'):
        return gzip.decompress(data).decode('utf-8', errors='replace')
    return data.decode('utf-8', errors='replace')


def fetch_debian_index(
    mirror: str = DEFAULT_MIRROR,
    suite: str = DEFAULT_SUITE,
    arch: str = DEFAULT_ARCH,
    components: tuple[str, ...] = DEFAULT_COMPONENTS,
    retries: int = 3,
    timeout: int = 30,
) -> str:
    """Download and concatenate ``Packages.xz`` across requested components."""
    mirror = mirror.rstrip('/')
    chunks: list[str] = []
    for component in components:
        url = f'{mirror}/dists/{suite}/{component}/binary-{arch}/Packages.xz'
        last_err: Exception | None = None
        for attempt in range(1, retries + 1):
            try:
                req = urllib.request.Request(url, headers={'User-Agent': 'debian-aurora-version-check/1'})
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    raw = resp.read()
                chunks.append(read_packages_bytes(raw, url))
                last_err = None
                break
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                last_err = exc
                if attempt < retries:
                    time.sleep(2 * attempt)
        if last_err is not None:
            raise RuntimeError(f'failed to fetch {url}: {last_err}') from last_err
    return '\n\n'.join(chunks)


def control_binaries(control_path: Path) -> list[str]:
    """Return non-``oldlibs`` binary ``Package`` names declared in ``debian/control``."""
    if not control_path.is_file():
        return []
    text = control_path.read_text(encoding='utf-8')
    stanzas = text.split('\n\n')
    source_section = ''
    binaries: list[str] = []
    for idx, stanza in enumerate(stanzas):
        fields: dict[str, str] = {}
        for line in stanza.splitlines():
            if not line or line[0].isspace() or line.startswith('#'):
                continue
            if ':' in line:
                key, val = line.split(':', 1)
                fields[key.strip().lower()] = val.strip()
        if idx == 0:
            source_section = fields.get('section', '')
            continue
        pkg = fields.get('package')
        if not pkg:
            continue
        section = fields.get('section', source_section)
        if section == 'oldlibs' or section.endswith('/oldlibs'):
            continue
        binaries.append(pkg)
    return binaries


def load_held(root: Path) -> dict[str, dict[str, str]]:
    """Read the recipes that stay behind one Debian version on purpose."""
    path = root / 'scripts' / 'held-debian-versions.json'
    if not path.is_file():
        return {}
    held = json.loads(path.read_text(encoding='utf-8'))
    for name, entry in held.items():
        if (not isinstance(entry, dict) or set(entry) != {'debian', 'reason'}
                or not all(isinstance(v, str) and v.strip() for v in entry.values())):
            raise ValueError(f'{path.name}: {name} needs "debian" (one exact version) and "reason"')
        if not (root / 'packages' / name / 'recipe.json').is_file():
            raise ValueError(f'{path.name}: {name} is not a recipe')
    return held


def split_held(
    mismatches: list[VersionMismatch], held: dict[str, dict[str, str]],
) -> tuple[list[VersionMismatch], list[VersionMismatch]]:
    """Split mismatches into those that fail and those held at this exact version."""
    kept = [m for m in mismatches if held.get(m.recipe_name, {}).get('debian') == m.debian_version]
    return [m for m in mismatches if m not in kept], kept


def suggest_version(kind: str, debian_version: str) -> str | None:
    """Suggest an Aurora version bump for a rebuild behind Debian."""
    if kind != 'rebuild':
        return None
    return f'{debian_version}+aurora1'


def check_recipes(
    root: Path,
    by_package: dict[str, list[DebianBinary]],
    by_source: dict[str, list[DebianBinary]],
) -> tuple[int, int, list[VersionMismatch]]:
    """Check every recipe under ``root/packages``.

    Returns ``(total_recipes, compared_recipes, mismatches)``.
    """
    recipe_dirs = sorted(p.parent.name for p in (root / 'packages').glob('*/recipe.json'))
    compared = 0
    mismatches: list[VersionMismatch] = []

    for name in recipe_dirs:
        rec = recipe_mod.load(name, root=root)
        kind = rec['kind']
        ours = rec['version']

        if kind == 'rebuild':
            deb_source = rec['debian']['source']
            entries = by_source.get(deb_source)
            if not entries:
                continue
            compared += 1
            highest = highest_binary(entries)
            if not dpkg_compare(ours, 'gt', highest.version):
                mismatches.append(VersionMismatch(
                    recipe_name=name,
                    kind=kind,
                    ours=ours,
                    debian_version=highest.version,
                    debian_package=highest.package,
                    suggestion=suggest_version(kind, highest.version),
                ))
        else:
            bins = control_binaries(root / 'packages' / name / 'debian' / 'control')
            matched: list[DebianBinary] = []
            for b in bins:
                matched.extend(by_package.get(b, ()))
            if not matched:
                continue
            compared += 1
            highest = highest_binary(matched)
            if not dpkg_compare(ours, 'gt', highest.version):
                mismatches.append(VersionMismatch(
                    recipe_name=name,
                    kind=kind,
                    ours=ours,
                    debian_version=highest.version,
                    debian_package=highest.package,
                    suggestion=None,
                ))

    return len(recipe_dirs), compared, mismatches


def format_report(total: int, compared: int, mismatches: list[VersionMismatch], suite: str, arch: str,
                  held: int = 0) -> str:
    if not mismatches:
        return (
            f'All {compared - held} Debian-overlapping recipes that are not held (of {total} total) '
            f'sort strictly above Debian {suite} ({arch}).\n'
        )
    lines = [
        f'{len(mismatches)} recipe(s) do not sort strictly above Debian {suite} ({arch}) '
        f'(checked {compared} overlapping of {total} total):',
        '',
        '| Recipe | Kind | Ours | Debian | Binary | Suggested |',
        '| --- | --- | --- | --- | --- | --- |',
    ]
    for m in mismatches:
        sugg = f'`{m.suggestion}`' if m.suggestion else '—'
        lines.append(
            f'| `{m.recipe_name}` | {m.kind} | `{m.ours}` | `{m.debian_version}` | `{m.debian_package}` | {sugg} |'
        )
    lines.append('')
    return '\n'.join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=ROOT, help='Repository root directory')
    parser.add_argument('--mirror', default=DEFAULT_MIRROR, help='Debian mirror base URL')
    parser.add_argument('--suite', default=DEFAULT_SUITE, help='Debian suite (default: testing)')
    parser.add_argument('--arch', default=DEFAULT_ARCH, help='Debian architecture (default: arm64)')
    parser.add_argument(
        '--components',
        default=','.join(DEFAULT_COMPONENTS),
        help='Comma-separated archive components',
    )
    parser.add_argument(
        '--packages-file',
        action='append',
        type=Path,
        help='Local Packages(.xz/.gz) file(s) to check against instead of downloading',
    )
    parser.add_argument('--summary-file', type=Path, help='Append markdown report to this file')
    args = parser.parse_args(argv)

    try:
        held = load_held(args.root)
        if args.packages_file:
            chunks = [read_packages_bytes(p.read_bytes(), str(p)) for p in args.packages_file]
            index_text = '\n\n'.join(chunks)
        else:
            components = tuple(c.strip() for c in args.components.split(',') if c.strip())
            index_text = fetch_debian_index(
                mirror=args.mirror,
                suite=args.suite,
                arch=args.arch,
                components=components,
            )
    except Exception as exc:
        sys.stderr.write(f'error: {exc}\n')
        return 2

    by_package, by_source = parse_packages_index(index_text)
    total, compared, mismatches = check_recipes(args.root, by_package, by_source)
    mismatches, kept = split_held(mismatches, held)
    report = format_report(total, compared, mismatches, args.suite, args.arch, held=len(kept))
    for m in kept:
        report += (f'Held on purpose: `{m.recipe_name}` stays at `{m.ours}`, Debian has '
                   f'`{m.debian_version}`. {held[m.recipe_name]["reason"]}\n')
    sys.stdout.write(report)

    summary_path = args.summary_file
    if summary_path is None and os.environ.get('GITHUB_STEP_SUMMARY'):
        summary_path = Path(os.environ['GITHUB_STEP_SUMMARY'])
    if summary_path is not None:
        with summary_path.open('a', encoding='utf-8') as fh:
            fh.write(report)

    return 1 if mismatches else 0


if __name__ == '__main__':
    raise SystemExit(main())
