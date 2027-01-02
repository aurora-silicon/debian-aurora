import datetime
import importlib.util
import io
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest

sys.dont_write_bytecode = True

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('track_sources', ROOT / 'scripts/track-sources.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
tl = module.tl
NEW = 'c' * 40
TODAY = datetime.date(2099, 10, 23)


def make_archive(path, root_dir, files):
    with tarfile.open(path, 'w:gz') as tar:
        for name, content in files.items():
            data = content.encode()
            info = tarfile.TarInfo(f'{root_dir}/{name}')
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))


class PairedSourceTests(unittest.TestCase):
    def test_aura_update_preserves_identical_stage1_source(self):
        source = {'commit': 'a' * 40, 'sha256': 'b' * 64}
        nested = {'extra_sources': {'aura-stage1': source}}
        for pair in ({**source, **nested}, {**nested, **source}):
            text = json.dumps({'aura': pair}, indent=2) + '\n'
            pins = json.loads(text)
            pins['aura'].update(commit='c' * 40, sha256='d' * 64)
            updated = module.tl.edit_pins_text(text, pins)
            self.assertEqual(updated, json.dumps(pins, indent=2) + '\n')
            self.assertEqual(json.loads(updated)['aura']['extra_sources']['aura-stage1'], source)


class DebianTrackerConfigTests(unittest.TestCase):
    def test_tracking_json_matches_sources_and_recipes(self):
        tracking = tl.load_tracking(ROOT)
        pins = tl.load_pins(ROOT)
        self.assertEqual(set(tracking['sources']), set(module.RECIPES))
        for key, entry in tracking['sources'].items():
            self.assertIn(key, pins)
            self.assertEqual(module.lib.repository_slug(pins[key]['repository']).lower(),
                             entry['repository'].lower())
            recipe_dir = ROOT / 'packages' / module.RECIPES[key]
            self.assertTrue((recipe_dir / 'recipe.json').is_file(), f'missing {recipe_dir}/recipe.json')

    def test_patch_paths_allow_every_tracked_recipe_and_refuse_workflows(self):
        allowed = module.PATCH_PATHS
        expected = [
            'sources.json',
            'packages/linux-aurora/recipe.json',
            'packages/linux-aurora/debian/control',
            'packages/aura/recipe.json',
            'packages/aura/debian/build-qualification.json',
            'packages/mesa/recipe.json',
            'packages/mesa-aurora-fex-guest/recipe.json',
            'packages/aurora-flatpak-gl/recipe.json',
            'packages/aurora-platform/recipe.json',
            'packages/fex-emu/recipe.json',
            'packages/aurora-steam-native/recipe.json',
            'packages/uboot-aurora/recipe.json',
            *(f'packages/{name}/recipe.json' for name in module.SIMPLE_RECIPES),
        ]
        for path in expected:
            self.assertTrue(any(re.fullmatch(pattern, path) for pattern in allowed),
                            f'{path} not allowed by PATCH_PATHS')
        for forbidden in ('.github/workflows/packages.yml', 'scripts/track-sources.py',
                          'packages/linux-aurora/debian/rules', 'packages/upower/recipe.json'):
            self.assertFalse(any(re.fullmatch(pattern, forbidden) for pattern in allowed),
                             f'{forbidden} must not be allowed by PATCH_PATHS')


class DebianRecipeAdapterTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        for name in set(module.RECIPES.values()) | set(module.MESA_CONSUMERS):
            shutil.copytree(ROOT / 'packages' / name, self.root / 'packages' / name)
        shutil.copy2(ROOT / 'sources.json', self.root / 'sources.json')
        self.pins = tl.load_pins(self.root)

    def prepare_item(self, key, **extra):
        item = {'key': key, 'old': self.pins[key]['commit'], 'new': NEW,
                'new_date': '2099-10-23T02:20:18Z', **extra}
        pins = tl.load_pins(self.root)
        info = {
            'source_url': f'https://codeload.github.com/aurora-silicon/{key}/tar.gz/{NEW}',
            'archive_root': f'{key}-{NEW}',
            'sha256': 'd' * 64,
            'nix_hash': 'sha256-test',
        }
        tl.update_pin(pins, key, item, info, version=item.get('version'))
        tl.write_pins(self.root, pins)
        return item

    def recipe_version(self, name):
        return json.loads((self.root / 'packages' / name / 'recipe.json').read_text())['version']

    def kernel_payload(self, release):
        return {'payload_release': release, 'payload_url': f'https://example.org/kernel-dist-{release}.tar.xz',
                'payload_sha256': 'e' * 64}

    def test_kernel_version_and_pin_follow_the_shared_build(self):
        # Always newer than the current pin, whichever kernel that is.
        major, minor = self.pins['kernel-aurora']['version'].split('.')[:2]
        following = f'{major}.{int(minor) + 1}.0'
        for release, version in ((f'{following}-aurora12', f'{following}-aurora12-1'),
                                 (f'{following}-rc1-aurora1', f'{following}~rc1-aurora1-1')):
            with self.subTest(release=release):
                self.setUp()
                payload = self.kernel_payload(release)
                item = self.prepare_item('kernel-aurora', version=following, upstream_version=following,
                                         payload=payload)
                self.assertEqual(module.update_recipe(self.root, item, TODAY), [])
                self.assertEqual(self.recipe_version('linux-aurora'), version)
                pin = tl.load_pins(self.root)['kernel-aurora']
                self.assertEqual({key: pin[key] for key in payload}, payload)
                control = (self.root / 'packages/linux-aurora/debian/control').read_text()
                for kind in ('image', 'headers'):
                    self.assertIn(f'\nPackage: linux-{kind}-{release}\n', control)
                    self.assertIn(f'\nDepends: linux-{kind}-{release} (= ${{binary:Version}})', control)
                self.assertEqual(set(re.findall(r'\d+\.\d+\.\d+\S*-aurora\d+', control)), {release})

    def test_tracker_takes_the_newest_released_kernel_and_no_test_build(self):
        tags = {'release-7.3.0-aurora9': 'a', 'release-7.3.0-aurora10': 'b', '7.4.0-aurora6': 'd', 'release-7.3.9': 'e'}

        def api(route, paginate=False):
            if paginate:
                self.assertTrue(route.endswith('/tags/dist-release-'), route)
                return [[{'ref': f'refs/tags/dist-{name}', 'object': {'sha': sha * 40}} for name, sha in tags.items()]]
            if '/releases/tags/' in route:
                name = f"kernel-dist-{route.rsplit('dist-release-', 1)[1]}.tar.xz"
                return {'assets': [{'name': name, 'digest': 'sha256:' + 'e' * 64, 'browser_download_url': name}]}
            return {'sha': route.rsplit('/', 1)[1], 'commit': {'committer': {'date': 'now'}, 'message': 'subject'}}

        self.assertEqual(tl.published_kernel('x/linux', api=api)['payload']['payload_release'], '7.3.0-aurora10')
        tags['release-7.4.0-aurora1'] = 'f'
        self.assertEqual(tl.published_kernel('x/linux', api=api)['sha'], 'f' * 40)

    def test_a_person_decides_about_every_new_kernel(self):
        kernels = [entry for entry in tl.load_tracking(ROOT)['sources'].values() if entry.get('published')]
        self.assertEqual([entry['merge'] for entry in kernels], ['manual'])

    def test_an_unavailable_diff_is_compared_on_the_tag_of_the_published_kernel(self):
        # The tag stays on its commit while main moves on.
        def run(*args):
            calls.append(args)
            if args[1] != 'graphql':
                raise RuntimeError('this diff is temporarily unavailable due to heavy server load')
            ref = {'target': {'oid': 'b' * 40}, 'compare': {'status': 'BEHIND', 'aheadBy': 0, 'behindBy': 1}}
            return subprocess.CompletedProcess(args, 0, json.dumps({'data': {'repository': {'ref': ref}}}), '')

        calls, seen = [], []
        tip = {'sha': 'b' * 40, 'date': 'now', 'subject': 's', 'ref': 'refs/tags/dist-release-7.9.0-aurora1', 'payload': {}}

        def compare(slug, base, head, branch):
            seen.append(branch)
            return tl.lib.compare(slug, base, head, branch, run=run)
        tracking = {'sources': {'kernel-aurora': {'repository': 'x/linux', 'branch': 'main', 'merge': 'review',
                                                  'published': True}}}
        pins = {'kernel-aurora': {'repository': 'https://github.com/x/linux', 'commit': 'a' * 40}}
        items = tl.plan(self.root, tracking, pins, compare=compare, published=lambda slug, branch: tip)
        self.assertEqual([item['status'] for item in items], ['update'])
        self.assertEqual(seen, [tip['ref']])
        self.assertIn(f"ref={tip['ref']}", calls[1])

    def test_mesa_syncs_guest_and_flatpak_and_preserves_extra_sources(self):
        ver = self.pins['mesa-aurora']['version']
        item = self.prepare_item('mesa-aurora', version=ver, upstream_version=f'{ver}-devel')
        module.update_recipe(self.root, item, TODAY)
        expected = f'{ver}~devel.209910230220.{NEW[:11]}-1'
        for pkg in ('mesa', 'mesa-aurora-fex-guest', 'aurora-flatpak-gl'):
            self.assertEqual(self.recipe_version(pkg), expected)
        pins = tl.load_pins(self.root)
        self.assertEqual(pins['mesa-aurora']['commit'], NEW)
        self.assertIn('extra_sources', pins['mesa-aurora'])
        self.assertEqual(pins['mesa-aurora-fex-guest']['commit'], NEW)
        self.assertEqual(pins['mesa-aurora-fex-guest']['sha256'], 'd' * 64)
        self.assertNotIn('extra_sources', pins['mesa-aurora-fex-guest'])
        self.assertIn(NEW[:11], (self.root / 'packages/mesa/recipe.json').read_text())

    def test_aura_updates_qualification_record_and_reads_upstream_version(self):
        qual_path = self.root / 'packages/aura/debian/build-qualification.json'
        seeded = json.loads(qual_path.read_text())
        seeded['hardware_tested'] = True
        seeded['evidence'] = {'native_build': {'passed': True, 'report': 'old'}}
        qual_path.write_text(json.dumps(seeded, indent=2) + '\n')

        # One beta past the pinned recipe, so the test keeps working as the pin moves.
        upstream, _ = module.split_deb_version(self.recipe_version('aura'))
        nxt = int(re.fullmatch(r'1\.0\.0~b(\d+)(?:\.\d+)?', upstream)[1]) + 1
        archive = self.root / 'aura.tar.gz'
        make_archive(archive, f'aura-{NEW}', {'VERSION': f'1.0.0b{nxt}\n'})
        item = self.prepare_item('aura', archive_path=str(archive))
        module.update_recipe(self.root, item, TODAY)
        self.assertEqual(self.recipe_version('aura'), f'1.0.0~b{nxt}-1')
        self.assertEqual(tl.load_pins(self.root)['aura']['version'], f'1.0.0b{nxt}')
        record = json.loads(qual_path.read_text())
        self.assertEqual(record['source_commit'], NEW)
        self.assertFalse(record['hardware_tested'])
        self.assertNotIn('evidence', record)
        subprocess.run([sys.executable, str(ROOT / 'packages/aura/debian/validate-qualification.py'),
                        '--build-only', str(qual_path), NEW], check=True)

    def test_aura_same_upstream_version_bumps_debian_revision(self):
        old_ver = self.recipe_version('aura')
        upstream, old_rev = module.split_deb_version(old_ver)
        item = self.prepare_item('aura')
        module.update_recipe(self.root, item, TODAY)
        self.assertEqual(self.recipe_version('aura'), f'{upstream}-{int(old_rev) + 1}')

    def test_aura_lagging_upstream_version_keeps_point_release_and_bumps_revision(self):
        self.assertEqual(module.deb_prerelease('1.0.0b23.1'), '1.0.0~b23.1')
        old_ver = self.recipe_version('aura')
        upstream, old_rev = module.split_deb_version(old_ver)
        old_pin_ver = tl.load_pins(self.root)['aura']['version']
        # Simulate aura main VERSION lagging behind a packaged hotfix point release
        # (e.g. recipe at 1.0.0~b23.1-1 while upstream VERSION still reads 1.0.0b23).
        base = int(re.fullmatch(r'1\.0\.0~b(\d+)(?:\.\d+)?', upstream)[1])
        lagging = f'1.0.0b{base}' if '.' in upstream.split('~b', 1)[1] else f'1.0.0b{base - 1}'
        archive = self.root / 'aura-lagging.tar.gz'
        make_archive(archive, f'aura-{NEW}', {'VERSION': f'{lagging}\n'})
        item = self.prepare_item('aura', archive_path=str(archive))
        module.update_recipe(self.root, item, TODAY)
        self.assertEqual(self.recipe_version('aura'), f'{upstream}-{int(old_rev) + 1}')
        self.assertEqual(tl.load_pins(self.root)['aura']['version'], old_pin_ver)

    def test_aura_dotted_point_release_advances_upstream_version(self):
        old_ver = self.recipe_version('aura')
        upstream, _ = module.split_deb_version(old_ver)
        match = re.fullmatch(r'1\.0\.0~b(\d+)(?:\.(\d+))?', upstream)
        nxt_point = f'1.0.0b{match[1]}.{int(match[2] or 0) + 1}'
        archive = self.root / 'aura-point.tar.gz'
        make_archive(archive, f'aura-{NEW}', {'VERSION': f'{nxt_point}\n'})
        item = self.prepare_item('aura', archive_path=str(archive))
        module.update_recipe(self.root, item, TODAY)
        self.assertEqual(self.recipe_version('aura'), f'{module.deb_prerelease(nxt_point)}-1')
        self.assertEqual(tl.load_pins(self.root)['aura']['version'], nxt_point)

    def test_uboot_fex_steam_and_simple_recipes(self):
        uboot_old = self.recipe_version('uboot-aurora')
        old_num = int(re.search(r'\.aurora(\d+)-', uboot_old)[1])
        module.update_recipe(self.root, self.prepare_item('uboot-aurora'), TODAY)
        self.assertEqual(self.recipe_version('uboot-aurora'),
                         re.sub(r'\.aurora\d+-.*$', f'.aurora{old_num + 1}-1', uboot_old))

        module.update_recipe(self.root, self.prepare_item('fex-emu'), TODAY)
        self.assertTrue(self.recipe_version('fex-emu').endswith(f'+git209910230220.{NEW[:11]}-1'))
        self.assertIn('extra_sources', tl.load_pins(self.root)['fex-emu'])

        module.update_recipe(self.root, self.prepare_item('aurora-steam-native'), TODAY)
        self.assertEqual(self.recipe_version('aurora-steam-native'),
                         f'1:0+git209910230220.{NEW[:11]}-1')

        for key in (*module.SIMPLE_RECIPES, 'aurora-firstboot'):
            pkg = module.RECIPES[key]
            before = self.recipe_version(pkg)
            up, rev = module.split_deb_version(before)
            module.update_recipe(self.root, self.prepare_item(key), TODAY)
            self.assertEqual(self.recipe_version(pkg), f'{up}-{int(rev) + 1}')


class TrackerSafetyTests(unittest.TestCase):
    def _init_git_pair(self, tmp):
        origin = tmp / 'origin.git'
        work = tmp / 'work'
        subprocess.run(['git', 'init', '--bare', '-b', 'main', str(origin)], check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        subprocess.run(['git', 'clone', str(origin), str(work)], check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        env = {'GIT_AUTHOR_NAME': 'Maintainer', 'GIT_AUTHOR_EMAIL': 'm@example.com',
               'GIT_COMMITTER_NAME': 'Maintainer', 'GIT_COMMITTER_EMAIL': 'm@example.com'}
        (work / 'tracking.json').write_text(json.dumps({
            'schema': 1, 'branch': 'auto/track-sources',
            'sources': {'aura': {'repository': 'aurora-silicon/aura', 'branch': 'main', 'merge': 'auto'}},
        }))
        (work / 'sources.json').write_text(json.dumps({'aura': {'commit': 'a' * 40}}) + '\n')
        subprocess.run(['git', '-C', str(work), 'add', '.'], check=True)
        subprocess.run(['git', '-C', str(work), 'commit', '-m', 'init'], check=True,
                       env=env, stdout=subprocess.DEVNULL)
        subprocess.run(['git', '-C', str(work), 'push', '-u', 'origin', 'main'], check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return origin, work, env

    def _make_plan(self, work, plan_dir, new_commit):
        base = subprocess.check_output(['git', '-C', str(work), 'rev-parse', 'origin/main'], text=True).strip()
        (work / 'sources.json').write_text(json.dumps({'aura': {'commit': new_commit}}) + '\n')
        patch = subprocess.check_output(['git', '-C', str(work), 'diff', '--binary'], text=True)
        subprocess.run(['git', '-C', str(work), 'checkout', '--', 'sources.json'], check=True)
        plan_dir.mkdir(parents=True, exist_ok=True)
        (plan_dir / 'sources').mkdir(exist_ok=True)
        (plan_dir / 'changes.patch').write_text(patch)
        (plan_dir / 'summary.md').write_text('summary\n')
        (plan_dir / 'result.json').write_text(json.dumps({
            'schema': 1, 'repository': 'aurora-silicon/debian-aurora', 'base': base,
            'changes': True, 'items': [{'key': 'aura', 'status': 'update', 'old': 'a' * 40,
                                        'new': new_commit, 'repository': 'aurora-silicon/aura',
                                        'branch': 'main', 'sha256': '0' * 64, 'nix_hash': 'sha256-x'}],
            'auto_merge': True, 'reasons': [], 'ci': {}, 'title': f'Track upstream: aura {new_commit[:7]}',
            'paths': [r'sources\.json'],
        }))
        return base

    def test_open_pr_fast_forwards_without_force_and_protects_maintainer_branches(self):
        self.assertNotRegex((ROOT / 'scripts/trackerlib.py').read_text(), r"'push'[^\n]*--force")
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            origin, work, env = self._init_git_pair(tmp)
            orig_root = tl.ROOT
            orig_open_pr = tl.open_pr
            orig_head_bot = tl.head_commit_is_bot
            orig_ci_state = tl.ci_state
            orig_dispatch = tl.dispatch
            orig_gh = tl.lib.gh
            try:
                tl.ROOT = work
                tl.ci_state = lambda *a, **kw: ('success', {})
                tl.dispatch = lambda *a, **kw: None

                class Args:
                    repository = 'aurora-silicon/debian-aurora'
                    force = True
                    input = ''

                # 1. Existing branch with no open PR and a maintainer commit must be left untouched.
                subprocess.run(['git', '-C', str(work), 'checkout', '-b', 'auto/track-sources'],
                               check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                (work / 'sources.json').write_text('{"maintainer": true}\n')
                subprocess.run(['git', '-C', str(work), 'commit', '-am', 'maintainer wip'],
                               check=True, env=env, stdout=subprocess.DEVNULL)
                maintainer_sha = subprocess.check_output(['git', '-C', str(work), 'rev-parse', 'HEAD'], text=True).strip()
                subprocess.run(['git', '-C', str(work), 'push', 'origin', 'HEAD:refs/heads/auto/track-sources'],
                               check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                subprocess.run(['git', '-C', str(work), 'checkout', 'main'],
                               check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

                plan1 = tmp / 'plan1'
                self._make_plan(work, plan1, 'b' * 40)
                Args.input = str(plan1)
                tl.open_pr = lambda *a: None
                tl.head_commit_is_bot = lambda repo, sha: sha != maintainer_sha
                tl.open_pr_command(Args, ['checks.yml'])
                remote_sha = subprocess.check_output(
                    ['git', '-C', str(origin), 'rev-parse', 'refs/heads/auto/track-sources'], text=True).strip()
                self.assertEqual(remote_sha, maintainer_sha)

                # 2. If the branch is bot-owned and main advances, open_pr_command fast-forwards cleanly.
                subprocess.run(['git', '-C', str(origin), 'branch', '-D', 'auto/track-sources'],
                               check=True, stdout=subprocess.DEVNULL)
                created = []
                tl.lib.gh = lambda *a, **kw: type('R', (), {'stdout': 'https://github.com/o/r/pull/99\n'})()
                tl.head_commit_is_bot = lambda *a: True
                tl.open_pr_command(Args, ['checks.yml'])
                first_head = subprocess.check_output(
                    ['git', '-C', str(origin), 'rev-parse', 'refs/heads/auto/track-sources'], text=True).strip()
                # Advance main, replan, and update the existing bot PR fast-forward.
                subprocess.run(['git', '-C', str(work), 'checkout', 'main'],
                               check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                (work / 'README.md').write_text('moved main\n')
                subprocess.run(['git', '-C', str(work), 'add', 'README.md'], check=True)
                subprocess.run(['git', '-C', str(work), 'commit', '-m', 'main moves'],
                               check=True, env=env, stdout=subprocess.DEVNULL)
                subprocess.run(['git', '-C', str(work), 'push', 'origin', 'main'],
                               check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                new_main = subprocess.check_output(['git', '-C', str(work), 'rev-parse', 'main'], text=True).strip()
                plan2 = tmp / 'plan2'
                self._make_plan(work, plan2, 'c' * 40)
                Args.input = str(plan2)
                tl.open_pr = lambda *a: {
                    'number': 99, 'head': {'sha': first_head}, 'updated_at': '2026-01-01T00:00:00Z',
                    'body': f'<!-- {tl.MARKER} {json.dumps({"head": first_head, "base": "old", "targets": {}})} -->',
                }
                tl.open_pr_command(Args, ['checks.yml'])
                second_head = subprocess.check_output(
                    ['git', '-C', str(origin), 'rev-parse', 'refs/heads/auto/track-sources'], text=True).strip()
                # Strictly fast-forward over first_head AND incorporates new_main.
                self.assertEqual(subprocess.run(
                    ['git', '-C', str(origin), 'merge-base', '--is-ancestor', first_head, second_head]).returncode, 0)
                self.assertEqual(subprocess.run(
                    ['git', '-C', str(origin), 'merge-base', '--is-ancestor', new_main, second_head]).returncode, 0)
                final_sources = subprocess.check_output(
                    ['git', '-C', str(origin), 'show', f'{second_head}:sources.json'], text=True)
                self.assertEqual(json.loads(final_sources)['aura']['commit'], 'c' * 40)
                self.assertEqual(created, [])
            finally:
                tl.ROOT = orig_root
                tl.open_pr = orig_open_pr
                tl.head_commit_is_bot = orig_head_bot
                tl.ci_state = orig_ci_state
                tl.dispatch = orig_dispatch
                tl.lib.gh = orig_gh

    def test_workflow_mode_requires_track_sources_opt_in_for_all_live_paths(self):
        workflow = (ROOT / '.github/workflows/track-sources.yml').read_text()
        match = re.search(r'(?ms)live=false\n(.*?)echo "live=\$live"', workflow)
        self.assertIsNotNone(match)
        snippet = 'live=false\n' + match[1] + 'printf "%s" "$live"\n'
        cases = [
            # (ref, event, dry_run, enabled, expected_live)
            ('refs/heads/main', 'workflow_dispatch', 'false', '', 'false'),
            ('refs/heads/main', 'workflow_dispatch', 'false', 'false', 'false'),
            ('refs/heads/main', 'workflow_dispatch', 'true', 'true', 'false'),
            ('refs/heads/main', 'workflow_dispatch', 'false', 'true', 'true'),
            ('refs/heads/main', 'schedule', '', '', 'false'),
            ('refs/heads/main', 'schedule', '', 'true', 'true'),
            ('refs/pull/46/merge', 'pull_request', 'false', 'true', 'false'),
        ]
        for ref, event, dry_run, enabled, expected in cases:
            out = subprocess.check_output(
                ['bash', '-c', snippet], text=True,
                env={'GITHUB_REF': ref, 'EVENT': event, 'DRY_RUN': dry_run, 'ENABLED': enabled})
            self.assertEqual(out, expected, f'failed for {(ref, event, dry_run, enabled)}')

    def test_workflow_merge_dispatches_packages_yml_under_default_token(self):
        workflow = (ROOT / '.github/workflows/track-sources.yml').read_text()
        self.assertIn("PUBLISH_WORKFLOW: ${{ steps.app.outputs.token == '' && 'packages.yml' || '' }}", workflow)
        self.assertIn('merge --publish-workflow "$PUBLISH_WORKFLOW"', workflow)


if __name__ == '__main__':
    unittest.main()
