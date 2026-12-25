"""Checks for persistent linux-aurora ccache, build-root cache, and nproc defaults."""
from pathlib import Path
import os
import re
import subprocess
import tempfile
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]


class KernelBuildCacheTests(unittest.TestCase):
    def test_build_package_defaults_to_nproc_logs_parallelism_and_supports_sbuildrc(self):
        script = (ROOT / 'scripts/build-package').read_text()
        self.assertIn('jobs=${AURORA_BUILD_JOBS:-$(nproc)}', script)
        self.assertNotIn('jobs=${AURORA_BUILD_JOBS:-10}', script)
        self.assertIn('echo "Build parallelism: $jobs jobs (nproc=$(nproc))"', script)
        self.assertIn('AURORA_SBUILDRC', script)
        self.assertIn('export SBUILD_CONFIG="$AURORA_SBUILDRC"', script)

        syntax = subprocess.run(['bash', '-n', str(ROOT / 'scripts/build-package')],
                                capture_output=True, text=True)
        self.assertEqual(syntax.returncode, 0, syntax.stderr)

    def test_kernel_sbuildrc_sets_ccache_tuning_and_single_word_wrappers(self):
        path = ROOT / '.github/ci/kernel.sbuildrc'
        text = path.read_text()
        self.assertNotIn('Only the trusted GCP kernel driver', text)
        self.assertIn("$manual_depends = ['ccache:native'];", text)
        self.assertIn("$dsc_dir = 'linux-aurora';", text)
        self.assertIn("CCACHE_MAXSIZE => '5G',", text)
        self.assertIn("CCACHE_COMPRESSION => 'true',", text)
        self.assertIn("CCACHE_COMPRESSIONLEVEL => '6',", text)
        self.assertIn("CCACHE_COMPILERCHECK => 'content',", text)
        self.assertIn("CCACHE_NOHASHDIR => 'true',", text)
        self.assertIn(
            "CCACHE_SLOPPINESS => 'time_macros,include_file_mtime,include_file_ctime,random_seed',",
            text,
        )
        self.assertIn("CCACHE_NAMESPACE => $ENV{'AURORA_KERNEL_TOOLCHAIN'} || 'linux-aurora',", text)
        self.assertIn(
            "GNUMAKEFLAGS => 'CC=/usr/lib/ccache/clang-23 HOSTCC=/usr/lib/ccache/clang-23 HOSTCXX=/usr/lib/ccache/clang++-23',",
            text,
        )
        # Single-word wrappers only (multi-word HOSTCC breaks rust/Makefile).
        self.assertNotRegex(text, r'HOSTCC="[^"]*ccache\s+')
        self.assertNotRegex(text, r'CC="[^"]*ccache\s+')

        # Verify valid Perl syntax when evaluating with and without AURORA_KERNEL_TOOLCHAIN.
        for env_val in ('', 'abc123'):
            code = (
                'our ($manual_depends, $dsc_dir, $unshare_bind_mounts, $external_commands, $build_environment); '
                f"$ENV{{AURORA_KERNEL_TOOLCHAIN}} = '{env_val}'; "
                f"do '{path}' or die $@; "
                "die 'bad maxsize' unless $build_environment->{CCACHE_MAXSIZE} eq '5G'; "
                "die 'bad ns' unless length($build_environment->{CCACHE_NAMESPACE});"
            )
            res = subprocess.run(['perl', '-e', code], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stderr)

    def test_package_level_workflow_wires_buildroot_and_kernel_ccache(self):
        workflow_path = ROOT / '.github/workflows/package-level.yml'
        workflow = yaml.safe_load(workflow_path.read_text())
        steps = workflow['jobs']['build']['steps']

        buildroot_steps = [
            s for s in steps
            if s.get('uses', '').startswith('actions/cache@')
            and s.get('with', {}).get('path') == 'cache/build-root-*'
        ]
        self.assertEqual(len(buildroot_steps), 1)
        self.assertEqual(
            buildroot_steps[0]['with']['key'],
            "deb-buildroot-v1-${{ matrix.package.runner }}-${{ hashFiles('images/base.json') }}",
        )

        restore_steps = [
            s for s in steps
            if s.get('uses', '').startswith('actions/cache/restore@')
            and 'aurora-kernel-ccache' in s.get('with', {}).get('path', '')
        ]
        self.assertEqual(len(restore_steps), 1)
        restore = restore_steps[0]
        self.assertEqual(restore['if'], "steps.reuse.outputs.hit != 'true' && matrix.package.name == 'linux-aurora'")
        # A new configuration or rules file must not drop the whole cache.
        prefix = "deb-kernel-ccache-v1-${{ runner.arch }}-${{ hashFiles('images/base.json') }}-"
        self.assertEqual(restore['with']['key'], prefix + '${{ github.run_id }}')
        self.assertEqual(restore['with']['restore-keys'].strip(), prefix)

        save_steps = [
            s for s in steps
            if s.get('uses', '').startswith('actions/cache/save@')
            and 'aurora-kernel-ccache' in s.get('with', {}).get('path', '')
        ]
        self.assertEqual(len(save_steps), 1)
        save = save_steps[0]
        self.assertIn('success()', save['if'])
        self.assertIn("matrix.package.name == 'linux-aurora'", save['if'])
        self.assertIn("github.ref == 'refs/heads/main'", save['if'])
        self.assertIn("github.event_name != 'pull_request'", save['if'])
        self.assertIn("steps.build.outputs.ccache-outdated == 'true'", save['if'])
        self.assertEqual(restore['id'], 'ccache')
        self.assertEqual(save['with']['key'], '${{ steps.ccache.outputs.cache-primary-key }}')
        self.assertEqual(save['with']['path'], restore['with']['path'])

        # The job that copies it to GitHub's cache must use the same key and path,
        # or the builds of a branch do not find it.
        packages = yaml.safe_load((ROOT / '.github/workflows/packages.yml').read_text())
        copy_job = packages['jobs']['kernel-ccache']
        self.assertEqual(copy_job['runs-on'], 'ubuntu-24.04-arm')
        self.assertIn("github.ref == 'refs/heads/main'", copy_job['if'])
        copy = next(s for s in copy_job['steps'] if s.get('uses', '').startswith('actions/cache/save@'))
        self.assertEqual(copy['with'], {key: restore['with'][key] for key in ('path', 'key')})
        for name, job in packages['jobs'].items():
            self.assertNotIn('kernel-ccache', job.get('needs', []), name)

        build_steps = [s for s in steps if s.get('name') == 'Build natively in a Debian testing container']
        self.assertEqual(len(build_steps), 1)
        build_run = build_steps[0]['run']
        self.assertIn('AURORA_BUILD_JOBS="$(nproc)"', build_run)
        self.assertIn('SBUILD_CONFIG=/src/.github/ci/kernel.sbuildrc', build_run)
        self.assertIn('AURORA_KERNEL_TOOLCHAIN="$AURORA_KERNEL_TOOLCHAIN"', build_run)
        self.assertIn('/var/cache/aurora-kernel', build_run)
        self.assertIn('/run/aurora-kernel-ccache', build_run)
        self.assertIn('ccache --show-log-stats', build_run)
        self.assertEqual(build_steps[0]['env']['AURORA_KERNEL_TOOLCHAIN'],
                         "${{ matrix.package.name == 'linux-aurora' && hashFiles('images/base.json') || '' }}")
        # The unshare backend uses the first subordinate ID of each kind.
        # Restored files enter as the runner and must go back to that owner.
        mounts = '/var/cache/aurora-kernel /run/aurora-kernel-ccache'
        handoff = build_run.index(f'chown -R "$root_uid:$root_gid" {mounts}')
        self.assertLess(build_run.index('getsubids builder'), handoff)
        self.assertLess(build_run.index('getsubids -g builder'), handoff)
        self.assertLess(build_run.index('trap cleanup_cache_perms EXIT'), handoff)
        self.assertLess(handoff, build_run.index('runuser -u builder'))
        self.assertIn(f'chown -R "$BUILDER_UID:$BUILDER_GID" {mounts}', build_run)

    def test_only_main_saves_the_upstream_inputs(self):
        workflow = yaml.safe_load((ROOT / '.github/workflows/package-level.yml').read_text())
        steps = [s for s in workflow['jobs']['build']['steps']
                 if 'cache/sources' == s.get('with', {}).get('path')]
        self.assertEqual([s['uses'].split('@')[0] for s in steps], ['actions/cache/restore', 'actions/cache/save'])
        restore, save = steps
        self.assertEqual(restore['id'], 'sources')
        self.assertEqual(save['with']['key'], '${{ steps.sources.outputs.cache-primary-key }}')
        for condition in ("github.ref == 'refs/heads/main'", "github.event_name != 'pull_request'",
                          "steps.sources.outputs.cache-hit != 'true'", "steps.source.outputs.key != ''"):
            self.assertIn(condition, save['if'])

    def test_a_cache_is_outdated_when_over_5_percent_of_the_compiles_were_new(self):
        workflow = yaml.safe_load((ROOT / '.github/workflows/package-level.yml').read_text())
        run = next(s['run'] for s in workflow['jobs']['build']['steps'] if s.get('id') == 'build')
        # The container script is one single-quoted argument.
        program = run.replace("""'"'"'""", "'").split("--print-log-stats | awk '")[1].split("' &&")[0]
        for misses, direct, preprocessed, outdated in (
                (0, 1000, 0, False), (50, 940, 10, False), (51, 940, 9, True), (1000, 0, 0, True), (0, 0, 0, False)):
            stats = (f'cache_miss\t{misses}\ndirect_cache_hit\t{direct}\ndirect_cache_miss\t999\n'
                     f'preprocessed_cache_hit\t{preprocessed}\n')
            with self.subTest(misses=misses):
                result = subprocess.run(['awk', program], input=stats, text=True)
                self.assertEqual(result.returncode, 0 if outdated else 1)

    def test_github_gets_a_copy_when_it_has_none_or_the_objects_are_new(self):
        workflow = yaml.safe_load((ROOT / '.github/workflows/package-level.yml').read_text())
        step = next(s for s in workflow['jobs']['build']['steps'] if s.get('id') == 'ccache-copy')
        for condition in ("runner.environment == 'self-hosted'", "github.ref == 'refs/heads/main'",
                          "github.event_name != 'pull_request'", "steps.build.outcome == 'success'"):
            self.assertIn(condition, step['if'])
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / 'aurora-kernel-ccache').mkdir()
            gh = root / 'gh'
            gh.write_text('#!/bin/sh\necho "$2" >> "$RUNNER_TEMP/queries"\n[ "$COPIES" != fail ] && echo "$COPIES"\n')
            gh.chmod(0o755)
            for outdated, copies, key, needed in (
                    ('', '1', 'prefix-', False), ('', '0', 'prefix-', True), ('true', '0', 'prefix-42', True),
                    ('true', '1', 'prefix-42', False), ('', 'fail', 'prefix-', True)):
                with self.subTest(outdated=outdated, copies=copies):
                    for name in ('queries', 'kernel-ccache.tar'):
                        (root / name).unlink(missing_ok=True)
                    (root / 'output').write_text('')
                    subprocess.run(['bash', '-eo', 'pipefail', '-c', step['run']], check=True, env={
                        **os.environ, 'PATH': f'{root}:{os.environ["PATH"]}', 'RUNNER_TEMP': temporary,
                        'GITHUB_OUTPUT': str(root / 'output'), 'GITHUB_REPOSITORY': 'o/r', 'GITHUB_RUN_ID': '42',
                        'KEY': 'prefix-42', 'OUTDATED': outdated, 'COPIES': copies})
                    self.assertEqual((root / 'queries').read_text(),
                                     f'repos/o/r/actions/caches?ref=refs/heads/main&key={key}\n')
                    self.assertEqual((root / 'output').read_text(), 'needed=true\n' if needed else '')
                    self.assertEqual((root / 'kernel-ccache.tar').exists(), needed)


if __name__ == '__main__':
    unittest.main()
