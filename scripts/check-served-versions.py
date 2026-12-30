#!/usr/bin/env python3
"""Refuse a changed recipe whose version Testing already serves.

    check-served-versions.py --base REV --keyring FILE --releases FILE [--floor URL|FILE]

Pull request checks do not build the changed recipes, so other checks can miss
a recipe changed without a new version. If a rebuild changes a .deb at an equal
Debian version, check-repository.py refuses the whole feed ("Different .deb at
the same version"). This asks before the merge, for each recipe that differs
between REV and HEAD: does Testing serve its version, or one that dpkg treats
as equal, built from another packages/<recipe> or sources.json pin?

A version that Testing does not serve yet passes, even if main has it already.
So does a recipe put back to what Testing serves, because its served .debs are
kept (reuse-served-debs.py, which also describes --releases).

When it cannot read the feed, this warns and exits 0: the deployment still
refuses a different .deb at an equal version, and an outage of the site must
not stop every pull request.
"""
import argparse
import http.client
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import urllib.parse

ROOT = Path(__file__).resolve().parents[1]
CHANNEL = 'testing'


def load_reuse():
    spec = importlib.util.spec_from_file_location('reuse_served_debs', ROOT / 'scripts/reuse-served-debs.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


reuse = load_reuse()


def served_versions(floor, keyring, releases):
    """The served commit (or None if unknown) and the set of versions for each Debian source."""
    snapshot = reuse.check.served_snapshot(floor, keyring, CHANNEL)
    if snapshot is None:
        raise SystemExit(f'nothing is served at {floor}')
    _, signed_at, release, _ = snapshot
    records = reuse.served_package_records(
        release, lambda name: reuse.check.read_floor(urllib.parse.urljoin(floor, name), CHANNEL))
    versions = {}
    for (_, _, version), (_, _, source) in records.items():
        versions.setdefault(source, set()).add(version)
    return reuse.snapshot_commit(releases, CHANNEL, signed_at), versions


def matching_version(version, served):
    """Return the served spelling, even when Debian equates different strings such as 1 and 1-0."""
    if version in served:
        return version
    for other in sorted(served):
        try:
            status = subprocess.run(['dpkg', '--compare-versions', '--', version, 'eq', other]).returncode
        except OSError as error:
            raise SystemExit(f'cannot run dpkg: {error}') from error
        if status == 0:
            return other
        if status != 1:
            raise SystemExit(f'dpkg failed to compare {version} and {other} (exit {status})')
    return None


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--base', required=True, metavar='REV', help='the commit the change is compared with')
    parser.add_argument('--keyring', type=Path, required=True, help='the archive key, dearmored')
    parser.add_argument('--releases', type=Path, required=True)
    parser.add_argument('--floor', help="Testing's served InRelease (default: the live one)")
    args = parser.parse_args(argv)
    if reuse.git('rev-parse', '--verify', '--quiet', f'{args.base}^{{commit}}').returncode:
        parser.error(f'{args.base} is not a commit in this checkout')

    try:
        commit, versions = served_versions(args.floor or reuse.check.live_floor(CHANNEL), args.keyring,
                                           json.loads(args.releases.read_text()))
    except (SystemExit, OSError, ValueError, http.client.HTTPException) as error:
        print(f'::warning title=Versions not compared with Testing::{" ".join(str(error).split())}')
        return 0

    changed = taken = 0
    for name, (source, pin, version) in reuse.recipe_metadata(reuse.ROOT).items():
        if reuse.recipe_unchanged(args.base, name, pin):
            continue
        changed += 1
        if not isinstance(version, str) or not version.strip():
            raise SystemExit(f'packages/{name}/recipe.json has no version string')
        served = matching_version(version, versions.get(source, ()))
        if served is not None and not (commit and reuse.recipe_unchanged(commit, name, pin)):
            taken += 1
            note = '' if version == served else f' Debian treats {version} as the same version.'
            message = (f'{name} changed, but Testing already serves {served}.{note} '
                       f'Raise the version in packages/{name}/recipe.json to avoid blocking deployment of the whole feed.')
            print(f'::error file=packages/{name}/recipe.json,title=New version needed::{" ".join(message.split())}')
    print(f'Changed recipes: {changed}. At a version that Testing already serves: {taken}.')
    return 1 if taken else 0


if __name__ == '__main__':
    sys.exit(main())
