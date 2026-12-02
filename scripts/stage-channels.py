#!/usr/bin/env python3
"""Choose and check the snapshot each channel of the apt repository site serves.

    stage-channels.py --releases FILE --keyring FILE --output DIR [--testing TAG] [--nightly TAG] [--stable TAG] [--edge TAG]

deploy-pages.yml runs this before it signs anything. For each channel it tries
the given tag, then the channel's releases newest first (tags
<channel>-YYYYMMDD.N with the channel's repository archive; the newest
TRIES of them), and stages the first one check-repository.py passes against the
channel's live Release file: signed for the channel, matching its indexes, and
not older than the snapshot the channel serves.

Stable changes only on request. Without --stable it stages the snapshot Stable
serves now, so that its Release file is signed again, and nothing if it serves
none. A --stable snapshot other than the served one is a promotion, which
deploy-pages.yml lets through only with the stable-promotion environment's
approval.

Edge serves only the Debian snapshot and source pair named by the adopted
central Edge train. --edge asserts that tag. Publishing a candidate by itself
does not select it for deployment.

A given tag or newer release that fails is reported, and the next one that
passes is staged instead, so one bad release does not stop every channel being
signed again. The deployment replaces the whole site, so a channel that is
served, or whose live Release file cannot be read, has to be staged: if it
cannot be, this exits 1 and nothing is deployed. Only a channel that is not
served (its live Release file answers 404) may be left out.

Writes DIR/<channel>/dists/<distribution>/InRelease for each staged channel
and prints {"tags": {channel: tag}, "failed": [...], "fatal": [channel...],
"stable-promotion": bool} as JSON; --releases is the repository's releases as
the GitHub API lists them.
"""
import argparse
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile

import edge

ROOT = Path(__file__).resolve().parents[1]
ASSET = 'debian-aurora-repository.tar'
TAG = re.compile(r'(?P<channel>[a-z]+)-(?P<date>[0-9]{8})\.(?P<sequence>[0-9]+)')
# Releases tried per channel after the given tag. A channel's served snapshot is
# normally its newest or next newest release.
TRIES = 10


def load_checker():
    spec = importlib.util.spec_from_file_location('check_repository', ROOT / 'scripts/check-repository.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


checker = load_checker()


def asset_name(channel):
    return edge.ASSET if channel == 'edge' else ASSET


def releases_of(releases, channel):
    """channel's release tags with a snapshot, newest first."""
    found = []
    for release in releases:
        match = TAG.fullmatch(release.get('tag_name') or '')
        if release.get('draft') or not match or match['channel'] != channel:
            continue
        if any(asset.get('name') == asset_name(channel) for asset in release.get('assets') or ()):
            found.append((int(match['date']), int(match['sequence']), match.string))
    return [tag for _, _, tag in sorted(found, reverse=True)]


def download(tag, directory):
    """The snapshot archive of release tag, downloaded into directory."""
    asset = asset_name(tag.split('-', 1)[0])
    subprocess.run(['gh', 'release', 'download', tag, '--repo', os.environ['GITHUB_REPOSITORY'],
                    '--dir', str(directory), '--pattern', asset], check=True, capture_output=True, text=True)
    return directory / asset


def stage(channel, explicit, releases, keyring, output, download=download, floor=None, adopted_edge=None):
    """Stage channel's snapshot.

    Returns (tag or None, check result, failures, fatal, whether Stable is promoted). A channel that is
    served, or whose live Release file could not be read, must be staged: the deployment replaces the
    whole site, and leaving it out would take it away from the systems that follow it. fatal says that
    one could not be.
    """
    try:
        served = checker.served_snapshot(floor or checker.live_floor(channel), keyring, channel)
    except SystemExit as error:
        return None, None, [f'{channel}: cannot tell what the channel serves: {error}'], True, False
    if channel == 'stable' and not explicit and served is None:
        return None, None, [], False, False
    failures = []
    if channel == 'edge':
        tag, pair = adopted_edge or (None, None)
        if explicit and explicit != tag:
            return None, None, [f'edge: {explicit} is not the adopted Edge snapshot'], True, False
        if tag is None and served is not None:
            return None, None, ['edge: the live feed has no adopted snapshot'], True, False
        if tag is not None and tag not in releases_of(releases, channel):
            return None, None, [f'edge: the adopted snapshot {tag} is not published'], True, False
        candidates = [tag] if tag else []
    else:
        candidates = ([explicit] if explicit else []) + [tag for tag in releases_of(releases, channel)[:TRIES]
                                                          if tag != explicit]
    for tag in candidates:
        match = TAG.fullmatch(tag)
        if not match or match['channel'] != channel:
            failures.append(f'{channel}: {tag} is not a {channel} release tag')
            continue
        # Stable keeps what it serves unless the given tag passes; the
        # releases it is not serving are not failures.
        hold = channel == 'stable' and tag != explicit
        if hold and served is None:
            break
        with tempfile.TemporaryDirectory(prefix=f'stage-{channel}-') as work:
            try:
                archive = download(tag, Path(work))
                repository = Path(work) / 'repository'
                with tarfile.open(archive) as snapshot:
                    snapshot.extractall(repository, filter='data')
                edge_selection = {'edge_tag': tag, 'edge_pair': pair} if channel == 'edge' else {}
                result = checker.check(repository, channel, keyring, served=served, hold=hold, **edge_selection)
            except subprocess.CalledProcessError as error:
                if not hold:
                    failures.append(f'{channel}: {tag}: {" ".join(error.cmd[:3])} failed: '
                                    f'{(error.stderr or "").strip()}')
                continue
            except (SystemExit, tarfile.TarError, OSError, ValueError, KeyError, TypeError) as error:
                if not hold:
                    failures.append(f'{channel}: {tag}: {error}')
                continue
            staged = output / channel / 'dists' / result['distribution']
            staged.mkdir(parents=True)
            shutil.copy2(repository / 'dists' / result['distribution'] / 'InRelease', staged / 'InRelease')
        snapshot = checker.signer.parse_date(result['snapshot-date'], 'snapshot date')
        promoted = channel == 'stable' and not hold and (served is None or snapshot != served[1])
        return tag, result, failures, False, promoted
    if channel == 'edge' and adopted_edge is not None:
        return None, None, failures, True, False
    if served is not None:
        return None, None, failures + [f'{channel}: no release of the snapshot it serves (signed {served[0]}) or '
                                       'a newer one passed'], True, False
    if candidates:
        failures.append(f'{channel}: no release passed; the channel stays unserved')
    return None, None, failures, False, False


def stage_all(explicit, releases, keyring, output, download=download, floors=None, adopted_edge=None):
    """Stage every channel; explicit and floors map channels to a given tag and a floor."""
    summary = {'tags': {}, 'failed': [], 'fatal': [], 'stable-promotion': False, 'snapshots': {}}
    for channel in checker.signer.CHANNELS:
        tag, result, failures, fatal, promoted = stage(channel, explicit.get(channel), releases, keyring, output,
                                                       download, (floors or {}).get(channel), adopted_edge)
        summary['failed'] += failures
        if fatal:
            summary['fatal'].append(channel)
        if tag:
            summary['tags'][channel] = tag
            summary['snapshots'][channel] = result
            summary['stable-promotion'] |= promoted
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--releases', type=Path, required=True)
    parser.add_argument('--keyring', type=Path, required=True, help='the archive key, dearmored')
    parser.add_argument('--output', type=Path, required=True)
    for channel in checker.signer.CHANNELS:
        parser.add_argument(f'--{channel}', default='', metavar='TAG', help=f'the release {channel} serves')
    args = parser.parse_args()
    if args.output.exists():
        sys.exit(f'{args.output} exists; use a new directory')
    releases = json.loads(args.releases.read_text())
    explicit = {channel: getattr(args, channel) for channel in checker.signer.CHANNELS}
    try:
        adopted_edge = edge.live_adoption()
    except (ValueError, TypeError, KeyError, OSError) as error:
        sys.exit(f'cannot read the adopted Edge train: {error}')
    summary = stage_all(explicit, releases, args.keyring, args.output, adopted_edge=adopted_edge)
    summary['edge-adoption'] = adopted_edge if 'edge' in summary['tags'] else None
    for failure in summary['failed']:
        print(failure, file=sys.stderr)
    print(json.dumps(summary))
    if summary['fatal']:
        print(f'not deploying: {", ".join(summary["fatal"])} would leave the site', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
