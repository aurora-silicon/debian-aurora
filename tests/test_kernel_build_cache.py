"""Checks for persistent linux-aurora ccache, build-root cache, and nproc defaults."""
from pathlib import Path
import re
import subprocess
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
        expected_hash = "hashFiles('packages/linux-aurora/debian/config', 'packages/linux-aurora/debian/rules', 'images/base.json')"
        self.assertIn(expected_hash, restore['with']['key'])
        self.assertIn('${{ runner.arch }}', restore['with']['key'])
        self.assertIn('${{ github.run_id }}', restore['with']['key'])
        self.assertIn(expected_hash, restore['with']['restore-keys'])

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
        self.assertEqual(save['with']['key'], restore['with']['key'])

        build_steps = [s for s in steps if s.get('name') == 'Build natively in a Debian testing container']
        self.assertEqual(len(build_steps), 1)
        build_run = build_steps[0]['run']
        self.assertIn('AURORA_BUILD_JOBS="$(nproc)"', build_run)
        self.assertIn('SBUILD_CONFIG=/src/.github/ci/kernel.sbuildrc', build_run)
        self.assertIn('AURORA_KERNEL_TOOLCHAIN="$AURORA_KERNEL_TOOLCHAIN"', build_run)
        self.assertIn('/var/cache/aurora-kernel', build_run)
        self.assertIn('/run/aurora-kernel-ccache', build_run)
        self.assertIn('ccache --show-log-stats', build_run)
        # The unshare backend uses the first subordinate ID of each kind.
        # Restored files enter as the runner and must go back to that owner.
        mounts = '/var/cache/aurora-kernel /run/aurora-kernel-ccache'
        handoff = build_run.index(f'chown -R "$root_uid:$root_gid" {mounts}')
        self.assertLess(build_run.index('getsubids builder'), handoff)
        self.assertLess(build_run.index('getsubids -g builder'), handoff)
        self.assertLess(build_run.index('trap cleanup_cache_perms EXIT'), handoff)
        self.assertLess(handoff, build_run.index('runuser -u builder'))
        self.assertIn(f'chown -R "$BUILDER_UID:$BUILDER_GID" {mounts}', build_run)


if __name__ == '__main__':
    unittest.main()
