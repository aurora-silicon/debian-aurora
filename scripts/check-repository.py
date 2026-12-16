#!/usr/bin/env python3
"""Check a signed snapshot of the apt repository before it is served for a channel or installed in an image.

    check-repository.py --repository DIR --channel testing --keyring FILE [--fresh] [--floor [URL|FILE]] [--hold]
    check-repository.py --repository DIR --image stable --keyring FILE
    check-repository.py --deploying JSON --keyring FILE
    check-repository.py --served DIR --keyring FILE [--wait SECONDS]

Refuses the snapshot unless:
- InRelease and Release.gpg verify with the keyring and sign the same Release;
- its only distribution is the channel's, and every signed identity field
  (Origin, Label, Suite, Codename, Description) names the channel;
- every index Release lists that is present matches it;
- with --fresh, its Release file is valid for most of scripts/sign-repository.py's
  VALID_FOR still;
- with --floor, its packages were signed no earlier than those of the Release
  file at --floor (by default the channel's live one), so a deployment never
  rolls a channel back. A .deb already served at the same package name,
  architecture and version must keep its SHA256. A missing floor
  sets no bound;
- with --hold as well, it is the snapshot the floor names, and there is one.

--image takes the snapshot's channel from its distribution and refuses one an
image of that channel must not install from: Stable and Edge images install
only their own channel's snapshot. Other images may also use Testing.

--deploying is deploy-pages.yml's last check before it replaces the whole site,
JSON mapping each channel the new site serves to its snapshot date. Every
channel the site serves must be no older than the one live now, and every
channel it leaves out must still not be served (its live Release file answers
404); a live Release file that cannot be read refuses the deployment too.

--served is deploy-pages.yml's check after a deployment. DIR holds each
channel's signed metadata as the site now serves it (DIR/<channel>/dists/<dist>/
InRelease). It waits until the public URL of every channel answers with exactly
that InRelease, both through any cache (what apt fetches) and past it, and
every package index that InRelease lists matches. A deployment is live only
then: a cache can keep serving the previous snapshot for a while after the
Pages deployment reports success (Debian M6 U-Boot, 2026-12-16).

Prints the channel, distribution, snapshot date and validity as JSON.
"""
import argparse
import datetime
import hashlib
import importlib.util
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

import edge

ROOT = Path(__file__).resolve().parents[1]


def load_signer():
    spec = importlib.util.spec_from_file_location('sign_repository', ROOT / 'scripts/sign-repository.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


signer = load_signer()


def live_floor(channel):
    return f'{signer.PAGES}/{channel}/dists/{signer.distribution(channel)}/InRelease'


def read_floor(floor, channel):
    """The InRelease or package index at floor (a URL or a file), or None when there is none."""
    if '://' not in floor:
        path = Path(floor)
        return path.read_bytes() if path.exists() else None
    if not floor.startswith('https://'):
        raise SystemExit(f'refusing a floor that is not https: {floor}')
    for attempt in range(3):
        try:
            with urllib.request.urlopen(floor, timeout=60) as response:
                return response.read()
        except urllib.error.HTTPError as error:
            if error.code == 404:
                return None
            failure = error
        except urllib.error.URLError as error:
            failure = error
        time.sleep(10 * (attempt + 1))
    kind = 'Packages' if floor.endswith('/Packages') else 'Release'
    raise SystemExit(f"cannot read the {channel} channel's live {kind} file {floor}: {failure}")


def served_snapshot(floor, keyring, channel):
    """Return the snapshot date, signed Release text and index location, or None."""
    signed = read_floor(floor, channel)
    if signed is None:
        return None
    with tempfile.TemporaryDirectory() as temporary:
        path = Path(temporary) / 'InRelease'
        path.write_bytes(signed)
        output = Path(temporary) / 'Release'
        signer.gpgv(keyring, '--output', output, path)
        release = output.read_text()
    fields = signer.parse_release(release)
    signer.check_identity(fields, channel)
    return (*signer.snapshot_date(fields), release, floor)


def package_hashes(release, fetch):
    """Read only package indexes authenticated by this snapshot's Release."""
    sums = release.partition('\nSHA256:\n')[2]
    found = {}
    indexes = set()
    for line in sums.splitlines():
        if not line.startswith(' '):
            break
        parts = line.split()
        if len(parts) != 3 or not parts[1].isdigit():
            raise SystemExit('invalid SHA256 entry in Release')
        digest, size, name = parts
        if not re.fullmatch(r'main/binary-(arm64|all)/Packages', name):
            continue
        if name in indexes:
            raise SystemExit(f'duplicate index {name} in Release')
        indexes.add(name)
        data = fetch(name)
        if data is None or len(data) != int(size) or hashlib.sha256(data).hexdigest() != digest:
            raise SystemExit(f'{name} missing or does not match signed Release')
        for stanza in data.decode().strip().split('\n\n'):
            if not stanza:
                continue
            fields = {}
            for field in stanza.splitlines():
                key, _, value = field.partition(':')
                if key in ('Package', 'Architecture', 'Version', 'SHA256'):
                    if key in fields:
                        raise SystemExit(f'{name} repeats {key} in a package record')
                    fields[key] = value.strip()
            if len(fields) != 4 or not all(fields.values()) or not re.fullmatch('[0-9a-f]{64}', fields['SHA256']):
                raise SystemExit(f'incomplete package identity or SHA256 in {name}')
            identity = fields['Package'], fields['Architecture']
            # apt-ftparchive can include Architecture: all in both indexes.
            versions = found.setdefault(identity, {})
            if versions.setdefault(fields['Version'], fields['SHA256']) != fields['SHA256']:
                raise SystemExit(f'conflicting builds of {identity} at {fields["Version"]}')
    if not indexes:
        raise SystemExit('Release does not list a signed Packages index')
    return found


def check_rebuilds(dists, release, served, channel):
    """APT skips an installed version even if its package bytes have changed."""
    _, _, previous, floor = served

    def fetch(name):
        if '://' in floor:
            return read_floor(urllib.parse.urljoin(floor, name), channel)
        return read_floor(str(Path(floor).parent / name), channel)

    before = package_hashes(previous, fetch)
    after = package_hashes(release, lambda name: read_floor(str(dists / name), channel))
    conflicts = []
    for package, arch in sorted(before.keys() & after.keys()):
        for version, digest in before[package, arch].items():
            for candidate, new_digest in after[package, arch].items():
                if digest == new_digest:
                    continue
                if candidate != version:
                    # Debian also considers versions such as 1.0 and 1.0-0 equal.
                    result = subprocess.run(['dpkg', '--compare-versions', candidate, 'eq', version])
                    if result.returncode == 1:
                        continue
                    result.check_returncode()
                conflicts.append(f'{package}:{arch} {version} -> {candidate} ({digest} -> {new_digest})')
    if conflicts:
        raise SystemExit('Different .deb at the same version on ' + channel
                         + '. Increase the package revision or reuse the served file.\n' + '\n'.join(conflicts))


def check(repository, channel, keyring, fresh=False, floor=None, now=None, served=None, hold=False,
          edge_tag=None, edge_pair=None):
    """Check repository as channel's snapshot. served, if given, is served_snapshot()'s answer for floor."""
    now = now or datetime.datetime.now(datetime.timezone.utc)
    dist = signer.distribution(channel)
    found = sorted(path.name for path in (repository / 'dists').iterdir()) if (repository / 'dists').is_dir() else []
    if found != [dist]:
        raise SystemExit(f'{repository} has distributions {found}; the {channel} channel serves only {dist}')
    dists = repository / 'dists' / dist
    release = signer.verified_release(dists, keyring)
    fields = signer.parse_release(release)
    signer.check_identity(fields, channel)
    signer.check_indexes(dists, release)
    if edge_tag is not None:
        if channel != 'edge':
            raise ValueError('an Edge snapshot requires the Edge suite')
        record = edge.read_record(repository, fields, edge_tag, edge_pair)
        edge.package_paths(repository, record['packages'])
    signed_at, snapshot = signer.snapshot_date(fields)
    valid_until = None
    if 'Valid-Until' in fields:
        valid_until = signer.parse_date(fields['Valid-Until'], 'Valid-Until')
    if fresh:
        if valid_until is None:
            raise SystemExit(f'the {channel} Release file has no Valid-Until')
        if valid_until - now < signer.VALID_FOR - datetime.timedelta(days=1):
            raise SystemExit(f'the {channel} Release file is valid only until {fields["Valid-Until"]}; '
                             'it has to be signed again')
        if signer.parse_date(fields['Date'], 'Date') > now + datetime.timedelta(minutes=10):
            raise SystemExit(f'the {channel} Release file is dated in the future: {fields["Date"]}')
    if floor and served is None:
        served = served_snapshot(floor, keyring, channel)
    if served is not None and snapshot < served[1]:
        raise SystemExit(f'the {channel} snapshot signed {signed_at} is older than the one served, '
                         f'signed {served[0]}; a channel does not roll back')
    if hold and (served is None or snapshot != served[1]):
        raise SystemExit(f'the {channel} snapshot signed {signed_at} is not the one the channel serves '
                         f'({served[0] if served else "none"})')
    if served is not None:
        check_rebuilds(dists, release, served, channel)
    return {'channel': channel, 'distribution': dist, 'snapshot-date': signed_at,
            'valid-until': fields.get('Valid-Until'), 'served-snapshot-date': served[0] if served else None}


def check_not_behind(channel, keyring, snapshot_date, floor):
    """Refuse when the Release file at floor was signed for a newer snapshot than the one of snapshot_date."""
    snapshot = signer.parse_date(snapshot_date, 'snapshot date')
    served = served_snapshot(floor, keyring, channel)
    if served is not None and snapshot < served[1]:
        raise SystemExit(f'the {channel} channel now serves a snapshot signed {served[0]}, newer than this '
                         f'one, signed {snapshot_date}; a channel does not roll back')
    return {'channel': channel, 'snapshot-date': snapshot_date, 'served-snapshot-date': served[0] if served else None}


def check_deployment(snapshots, keyring, floors=None):
    """Check a site serving snapshots ({channel: snapshot date}) against the channels' live Release files."""
    unknown = sorted(set(snapshots) - set(signer.CHANNELS))
    if unknown:
        raise SystemExit(f'the site serves unknown channels {unknown}')
    checked = {}
    for channel in signer.CHANNELS:
        floor = (floors or {}).get(channel) or live_floor(channel)
        if channel in snapshots:
            checked[channel] = check_not_behind(channel, keyring, snapshots[channel], floor)
            continue
        served = served_snapshot(floor, keyring, channel)
        if served is not None:
            raise SystemExit(f'the {channel} channel is served now (signed {served[0]}), and this deployment '
                             'would remove it')
        checked[channel] = None
    return checked


def public_get(url, bust=False):
    """GET url from the public site, or None on 404. bust asks past any cache."""
    if not url.startswith('https://'):
        raise SystemExit(f'refusing a URL that is not https: {url}')
    headers = {}
    if bust:
        url += ('&' if '?' in url else '?') + f'served-check={time.time_ns()}'
        headers = {'Cache-Control': 'no-cache', 'Pragma': 'no-cache'}
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=60) as response:
            return response.read()
    except urllib.error.HTTPError as error:
        if error.code == 404:
            return None
        raise


def served_now(channel, signed, keyring, fetch):
    """None when channel's public URL serves exactly signed (an InRelease) and its indexes; else why not."""
    base = f'{signer.PAGES}/{channel}/dists/{signer.distribution(channel)}/'
    for bust in (False, True):
        try:
            answer = fetch(base + 'InRelease', bust)
        except (urllib.error.URLError, OSError) as error:
            return f'cannot read {base}InRelease: {error}'
        if answer != signed:
            digest = hashlib.sha256(answer).hexdigest()[:16] if answer is not None else 'nothing'
            return (f'{base}InRelease {"past the cache " if bust else ""}serves {digest}, '
                    f'not {hashlib.sha256(signed).hexdigest()[:16]}')
    with tempfile.TemporaryDirectory() as temporary:
        path = Path(temporary) / 'InRelease'
        path.write_bytes(signed)
        output = Path(temporary) / 'Release'
        signer.gpgv(keyring, '--output', output, path)
        release = output.read_text()

    def index(name):
        try:
            return fetch(base + name, False)
        except (urllib.error.URLError, OSError):
            return None
    try:
        package_hashes(release, index)
    except SystemExit as error:
        return f'{base}: {error}'
    return None


def check_served(site, keyring, wait=2700, interval=30, fetch=public_get, sleep=time.sleep, clock=time.monotonic):
    """Wait until the public site serves every channel's InRelease under site, and its indexes."""
    pending = {}
    for channel in signer.CHANNELS:
        found = sorted((site / channel / 'dists').glob('*/InRelease'))
        if len(found) > 1:
            raise SystemExit(f'{site / channel} has more than one distribution')
        if found:
            if found[0].parent.name != signer.distribution(channel):
                raise SystemExit(f'{found[0]} is not the {channel} channel\'s distribution')
            pending[channel] = found[0].read_bytes()
    if not pending:
        raise SystemExit(f'{site} holds no channel metadata')
    deadline = clock() + wait
    served = {}
    while True:
        reasons = {}
        for channel, signed in pending.items():
            if channel in served:
                continue
            reason = served_now(channel, signed, keyring, fetch)
            if reason is None:
                served[channel] = hashlib.sha256(signed).hexdigest()
                print(f'{channel}: the public site serves InRelease {served[channel][:16]} and its indexes',
                      file=sys.stderr)
            else:
                reasons[channel] = reason
        if not reasons:
            return served
        if clock() >= deadline:
            raise SystemExit('the public site does not serve this deployment yet:\n' + '\n'.join(reasons.values()))
        sleep(interval)


def snapshot_channel(repository):
    """The channel whose distribution is repository's only one."""
    found = sorted(path.name for path in (repository / 'dists').iterdir()) if (repository / 'dists').is_dir() else []
    channels = [channel for channel in signer.CHANNELS if [signer.distribution(channel)] == found]
    if not channels:
        raise SystemExit(f'{repository} has distributions {found}, not one channel\'s')
    return channels[0]


def check_image_source(repository, image, keyring, edge_tag=None):
    """Check repository as the snapshot an image of channel image installs from."""
    channel = snapshot_channel(repository)
    if channel != image and (image in ('stable', 'edge') or channel != 'testing'):
        raise SystemExit(f'an image of the {image} channel does not install from a snapshot of the {channel} channel')
    if image == 'edge' and edge_tag is None:
        raise ValueError('an Edge image requires its immutable snapshot tag')
    return dict(check(repository, channel, keyring, edge_tag=edge_tag), image=image)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument('--repository', type=Path)
    source.add_argument('--served', metavar='DIR', type=Path,
                        help="each channel's signed metadata the site was just deployed with")
    source.add_argument('--deploying', metavar='JSON', type=json.loads,
                        help='the snapshot date of each channel a new site serves, as a JSON object')
    purpose = parser.add_mutually_exclusive_group()
    purpose.add_argument('--channel', choices=signer.CHANNELS, help='the channel that will serve the snapshot')
    purpose.add_argument('--image', choices=signer.CHANNELS, help='the channel an image built from it follows')
    parser.add_argument('--keyring', type=Path, required=True, help='the archive key, dearmored')
    parser.add_argument('--fresh', action='store_true', help='require a freshly signed Release file')
    parser.add_argument('--floor', nargs='?', const='live',
                        help="the InRelease the snapshot may not be older than (a URL or file; default the "
                             "channel's live one)")
    parser.add_argument('--hold', action='store_true', help='require the snapshot --floor names')
    parser.add_argument('--edge-tag', help='require the signed Edge receipt to name this snapshot')
    parser.add_argument('--wait', type=int, default=2700, help='with --served, how long to wait, in seconds')
    args = parser.parse_args()
    if args.served is not None and (args.channel or args.image or args.fresh or args.floor or args.hold
                                    or args.edge_tag):
        parser.error('--served takes only --keyring and --wait')
    if args.image and (args.fresh or args.floor or args.hold):
        parser.error('--image takes no --fresh, --floor or --hold')
    if args.hold and not args.floor:
        parser.error('--hold needs --floor')
    if args.deploying is not None and (args.channel or args.image or args.fresh or args.floor or args.hold or args.edge_tag):
        parser.error('--deploying takes only --keyring')
    if args.edge_tag and (args.channel or args.image) != 'edge':
        parser.error('--edge-tag requires --channel edge or --image edge')
    if args.repository and not (args.channel or args.image):
        parser.error('--repository needs --channel or --image')
    try:
        if args.served is not None:
            result = check_served(args.served, args.keyring, args.wait)
        elif args.deploying is not None:
            result = check_deployment(args.deploying, args.keyring)
        elif args.image:
            result = check_image_source(args.repository, args.image, args.keyring, args.edge_tag)
        else:
            floor = live_floor(args.channel) if args.floor == 'live' else args.floor
            result = check(args.repository, args.channel, args.keyring, args.fresh, floor, hold=args.hold,
                           edge_tag=args.edge_tag)
    except subprocess.CalledProcessError as error:
        sys.exit(f'{" ".join(map(str, error.cmd))} failed:\n{(error.stderr or b"").decode(errors="replace")}')
    except (ValueError, TypeError, KeyError, OSError) as error:
        sys.exit(str(error))
    print(json.dumps(result))


if __name__ == '__main__':
    main()
