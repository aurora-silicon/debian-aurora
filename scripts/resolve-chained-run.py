#!/usr/bin/env python3
"""Resolve inputs for opt-in workflow_run chaining in debian-aurora.

Three subcommands:
- `images`: given a completed `packages.yml` run, verify it published and
  deployed a Testing snapshot (skipping Edge or non-publish runs) and resolve
  that exact `testing-YYYYMMDD.<run_number>` release tag for building all three
  Debian image variants (`debian-kde`, `debian-gnome`, `debian-minimal`) in
  parallel.
- `payload`: given a completed `images.yml` run, verify it was not an Edge image
  build and list the non-expired `*-candidate` profiles produced by that run so
  `publish-payload.yml` publishes only the built variants in parallel.
- `nightly`: for the daily schedule (the Nightly channel), resolve the newest
  published `testing-*` snapshot and the image variants that have no
  `payload-<profile>-*` release published since it. Nothing new means no build.
"""
import argparse
from datetime import datetime
import json
from pathlib import Path
import re
import subprocess
import sys

PROFILES = ('debian-kde', 'debian-gnome', 'debian-minimal')
EDGE_STEP_NAME = 'Attest Edge image proof'


def _gh_json(path):
    return json.loads(subprocess.check_output(['gh', 'api', path], text=True))


def resolve_images(jobs, releases, head_sha, run_number):
    publish_ok = any(
        job.get('name') == 'publish' and job.get('conclusion') == 'success'
        for job in jobs
    )
    if not publish_ok:
        return {
            'should_build': False,
            'profiles': [],
            'release_tag': '',
            'reason': 'packages run did not complete the publish job',
        }
    deploy_ok = any(
        (job.get('name') == 'deploy' or (job.get('name') or '').startswith('deploy / '))
        and job.get('conclusion') == 'success'
        for job in jobs
    )
    if not deploy_ok:
        return {
            'should_build': False,
            'profiles': [],
            'release_tag': '',
            'reason': 'packages run did not deploy to Testing (for example an Edge run); skipping automatic image builds',
        }
    tag_re = re.compile(rf'^testing-[0-9]{{8}}\.{re.escape(str(run_number))}$')
    matches = [
        (release.get('published_at') or release.get('created_at') or '', release['tag_name'])
        for release in releases
        if not release.get('draft')
        and tag_re.fullmatch(release.get('tag_name') or '')
        and release.get('target_commitish') == head_sha
    ]
    if not matches:
        raise ValueError(
            f'packages run #{run_number} published for {head_sha}, '
            f'but no matching testing-*.{run_number} release was found'
        )
    matches.sort(reverse=True)
    tag = matches[0][1]
    return {
        'should_build': True,
        'profiles': list(PROFILES),
        'release_tag': tag,
        'reason': f'resolved published Debian Testing snapshot {tag} for {len(PROFILES)} image variants',
    }


def resolve_payloads(jobs, artifacts):
    for job in jobs:
        for step in job.get('steps') or []:
            if step.get('name') == EDGE_STEP_NAME and step.get('conclusion') == 'success':
                return {
                    'should_publish': False,
                    'profiles': [],
                    'reason': 'Edge image run uses Edge train adoption rather than automatic plain payload publication',
                }
    available = {
        artifact.get('name')
        for artifact in artifacts
        if not artifact.get('expired')
    }
    profiles = [profile for profile in PROFILES if f'{profile}-candidate' in available]
    if not profiles:
        return {
            'should_publish': False,
            'profiles': [],
            'reason': 'image run produced no non-expired candidate artifacts',
        }
    return {
        'should_publish': True,
        'profiles': profiles,
        'reason': f'resolved {len(profiles)} candidate profile(s): {", ".join(profiles)}',
    }


NIGHTLY_TAG_RE = re.compile(r'^testing-[0-9]{8}\.[0-9]+$')
PAYLOAD_RE = re.compile(r'^payload-(debian-(?:kde|gnome|minimal))-[0-9]+(?:-.+)?$')


def _published(release):
    value = release.get('published_at')
    if release.get('draft') or not value:
        return None
    return datetime.fromisoformat(value.replace('Z', '+00:00'))


def resolve_nightly(releases):
    snapshots = [(_published(r), r.get('tag_name') or '') for r in releases
                 if _published(r) and NIGHTLY_TAG_RE.fullmatch(r.get('tag_name') or '')]
    if not snapshots:
        return {'should_build': False, 'profiles': [], 'release_tag': '',
                'reason': 'no published testing-* snapshot'}
    published, tag = max(snapshots)
    built = set()
    for release in releases:
        match = PAYLOAD_RE.fullmatch(release.get('tag_name') or '')
        when = _published(release)
        if match and when is not None and when >= published:
            built.add(match[1])
    profiles = [profile for profile in PROFILES if profile not in built]
    if not profiles:
        return {'should_build': False, 'profiles': [], 'release_tag': tag,
                'reason': f'every image variant already has a payload since {tag}'}
    return {'should_build': True, 'profiles': profiles, 'release_tag': tag,
            'reason': f'nightly: {tag} for {", ".join(profiles)}'}


def _write_outputs(path, values):
    if not path:
        return
    with Path(path).open('a') as stream:
        for key, value in values.items():
            stream.write(f'{key}={value}\n')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='mode', required=True)

    p_img = sub.add_parser('images')
    p_img.add_argument('--repository', required=True)
    p_img.add_argument('--run-id', required=True)
    p_img.add_argument('--run-number', required=True)
    p_img.add_argument('--head-sha', required=True)
    p_img.add_argument('--github-output', type=Path, default=None)

    p_night = sub.add_parser('nightly')
    p_night.add_argument('--repository', required=True)
    p_night.add_argument('--github-output', type=Path, default=None)

    p_pay = sub.add_parser('payload')
    p_pay.add_argument('--repository', required=True)
    p_pay.add_argument('--run-id', required=True)
    p_pay.add_argument('--github-output', type=Path, default=None)

    args = parser.parse_args(argv)
    if args.mode == 'nightly':
        result = resolve_nightly(_gh_json(f'repos/{args.repository}/releases?per_page=100'))
        _write_outputs(args.github_output, {
            'should-build': 'true' if result['should_build'] else 'false',
            'profiles': json.dumps(result['profiles']),
            'release-tag': result['release_tag'],
            'channel': 'testing',
        })
        print(f"Nightly images: {result['reason']}")
        return 0
    if not re.fullmatch(r'[0-9]+', args.run_id):
        parser.error('expected a numeric workflow run ID')

    if args.mode == 'images':
        if not re.fullmatch(r'[0-9]+', args.run_number):
            parser.error('expected a numeric workflow run number')
        jobs = _gh_json(f'repos/{args.repository}/actions/runs/{args.run_id}/jobs').get('jobs', [])
        releases = _gh_json(f'repos/{args.repository}/releases?per_page=30')
        result = resolve_images(jobs, releases, args.head_sha, args.run_number)
        _write_outputs(args.github_output, {
            'should-build': 'true' if result['should_build'] else 'false',
            'profiles': json.dumps(result['profiles']),
            'release-tag': result['release_tag'],
            'channel': 'testing',
        })
        print(f"Auto-chain images: {result['reason']}")
        return 0

    jobs = _gh_json(f'repos/{args.repository}/actions/runs/{args.run_id}/jobs').get('jobs', [])
    artifacts = _gh_json(f'repos/{args.repository}/actions/runs/{args.run_id}/artifacts').get('artifacts', [])
    result = resolve_payloads(jobs, artifacts)
    _write_outputs(args.github_output, {
        'should-publish': 'true' if result['should_publish'] else 'false',
        'profiles': json.dumps(result['profiles']),
        'image-run': args.run_id,
        'delivery-revision': '',
        'edge-train-revision': '',
    })
    print(f"Auto-chain payload: {result['reason']}")
    return 0


if __name__ == '__main__':
    sys.exit(main())
