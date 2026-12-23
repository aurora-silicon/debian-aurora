#!/usr/bin/env python3
"""Refuse a changed recipe whose version Testing already serves.

    check-served-versions.py --base REV --keyring FILE --releases FILE [--floor URL|FILE]

Pull requests build no packages, so a recipe changed without a new version
passes the other checks. After the merge its packages are built again, and
check-repository.py refuses the whole feed ("Different .deb at the same
version") until the version goes up. This asks before the merge, for each
recipe that differs between REV and HEAD: does Testing serve its version,
built from another packages/<recipe> or sources.json pin?

A version that Testing does not serve yet passes, even if main has it already.
So does a recipe put back to what Testing serves, because its served .debs are
kept (reuse-served-debs.py, which also describes --releases).

When it cannot read the feed, this warns and exits 0: the deployment still
refuses the change, and an outage of the site must not stop every pull request.
"""
import argparse
import http.client
import importlib.util
import json
from pathlib import Path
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
    """The commit the served snapshot was built from, or None if unknown, and its {(source, version)}."""
    snapshot = reuse.check.served_snapshot(floor, keyring, CHANNEL)
    if snapshot is None:
        raise SystemExit(f'nothing is served at {floor}')
    _, signed_at, release, _ = snapshot
    records = reuse.served_package_records(
        release, lambda name: reuse.check.read_floor(urllib.parse.urljoin(floor, name), CHANNEL))
    versions = {(source, version) for (_, _, version), (_, _, source) in records.items()}
    return reuse.snapshot_commit(releases, CHANNEL, signed_at), versions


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
        if (source, version) in versions and not (commit and reuse.recipe_unchanged(commit, name, pin)):
            taken += 1
            print(f'::error file=packages/{name}/recipe.json,title=New version needed::{name} changed, but Testing '
                  f'already serves {version}. Raise the version in packages/{name}/recipe.json, or the deployment '
                  'refuses the whole feed after the merge.')
    print(f'Changed recipes: {changed}. At a version that Testing already serves: {taken}.')
    return 1 if taken else 0


if __name__ == '__main__':
    sys.exit(main())
