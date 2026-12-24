"""Verify that apt installs each new kernel beside the one before it.

Every kernel build has its own packages behind `linux-image-aurora`, as in
Debian itself: `apt upgrade` and `apt full-upgrade` install the new kernel and
keep the running one until `apt autoremove`. Plain `apt-get upgrade` never
installs new packages, so it holds the kernel back.
"""

from __future__ import annotations

import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]

# The last kernel built in this repository, and one that uboot-aurora breaks.
BASELINE_KERNEL_VERSION = '7.3.0-27'
OLD_KERNEL_VERSION = '7.3.0-10'
BASELINE_KERNEL_RELEASE = '7.3.0-10-aurora'
BASELINE_AURA_VERSION = '1.0.0~b20-3'
BASELINE_UBOOT_VERSION = '2026.07.aurora13-3'

DUMMY_DEPS = (
    ('kmod', '33+20240816-2'),
    ('dracut', '106-1'),
    ('aurora-audio', '4.1.aurora2-6'),
    ('avd-fw', '1.0-1'),
    ('aurora-stage2-trial', '1.0-1'),
    ('make', '4.4.1-2'),
    ('pahole', '1.29-1'),
    ('clang', '1:21.1.8-74'),
    ('lld', '1:21.1.8-74'),
    ('llvm', '1:21.1.8-74'),
    # The first version that never boots a kernel without its initrd (debian-aurora#352).
    ('update-aura', '20261023-18'),
)


def parse_control_stanzas(text: str) -> list[dict[str, str]]:
    stanzas: list[dict[str, str]] = []
    for block in re.split(r'\n\s*\n', text.strip()):
        fields: dict[str, str] = {}
        key: str | None = None
        for line in block.splitlines():
            if line.startswith('#'):
                continue
            if line[:1] in (' ', '\t') and key:
                fields[key] += ' ' + line.strip()
            elif ':' in line:
                key, value = line.split(':', 1)
                fields[key.strip()] = value.strip()
        if fields:
            stanzas.append(fields)
    return stanzas


def expand_depends(raw: str, version: str) -> str:
    expanded = raw.replace('${binary:Version}', version).replace('${source:Version}', version)
    items = [item.strip() for item in expanded.split(',')]
    kept = [item for item in items if item and not item.startswith('${')]
    return ', '.join(kept)


def format_stanza(fields: dict[str, str]) -> str:
    return '\n'.join(f'{k}: {v}' for k, v in fields.items() if v) + '\n'


def build_candidate_packages(kernel_version: str, kernel_control_text: str, aura_version: str, uboot_version: str) -> str:
    stanzas: list[str] = []
    for stanza in parse_control_stanzas(kernel_control_text):
        pkg = stanza.get('Package')
        if not pkg:
            continue
        entry = {
            'Package': pkg,
            'Version': kernel_version,
            'Architecture': 'arm64',
            'Maintainer': 'Aurora Silicon <noreply@aurorasilicon.org>',
            'Filename': f'pool/main/{pkg}_{kernel_version}_arm64.deb',
            'Size': '1024',
            'SHA256': '0' * 64,
            'Description': stanza.get('Description', pkg),
        }
        for field in ('Pre-Depends', 'Depends'):
            deps = expand_depends(stanza.get(field, ''), kernel_version)
            if deps:
                entry[field] = deps
        for field in ('Provides', 'Breaks'):
            if field in stanza:
                entry[field] = stanza[field]
        stanzas.append(format_stanza(entry))

    uboot_control = (ROOT / 'packages/uboot-aurora/debian/control').read_text()
    uboot = next(s for s in parse_control_stanzas(uboot_control) if s.get('Package') == 'uboot-aurora')
    # Only aura's U-Boot relation: the simulation has no update-aura.
    aura_control = (ROOT / 'packages/aura/debian/control').read_text()
    aura = next(s for s in parse_control_stanzas(aura_control) if s.get('Package') == 'aura')
    aura_uboot = [d.strip() for d in aura['Depends'].split(',') if d.split()[:1] == ['uboot-aurora']]
    for pkg, ver, control in (
        ('aura', aura_version, {'Depends': ', '.join(aura_uboot)}),
        ('uboot-aurora', uboot_version, uboot),
    ):
        stanzas.append(format_stanza({
            'Package': pkg,
            'Version': ver,
            'Architecture': 'arm64',
            'Maintainer': 'Aurora Silicon <noreply@aurorasilicon.org>',
            'Depends': expand_depends(control.get('Depends', ''), ver),
            'Breaks': control.get('Breaks', ''),
            'Filename': f'pool/main/{pkg}_{ver}_arm64.deb',
            'Size': '1024',
            'SHA256': '0' * 64,
            'Description': pkg,
        }))
    return '\n'.join(stanzas)


def build_installed_status(include_headers: bool, kernel: str = BASELINE_KERNEL_VERSION) -> str:
    entries = []
    for pkg, ver in DUMMY_DEPS:
        entries.append(format_stanza({
            'Package': pkg,
            'Status': 'install ok installed',
            'Architecture': 'arm64',
            'Version': ver,
            'Description': pkg,
        }))

    installed_pkgs = [
        ('aura', BASELINE_AURA_VERSION, '', ''),
        ('uboot-aurora', BASELINE_UBOOT_VERSION, '', ''),
        ('aurora-userpages', kernel, '', ''),
        (
            f'linux-image-{BASELINE_KERNEL_RELEASE}',
            kernel,
            'kmod, dracut, aura (>= 1.0.0~b12), aurora-audio (>= 4.1.aurora2-5), avd-fw, aurora-stage2-trial, aurora-userpages',
            'linux-image, wireguard-modules (= 1.0.0), aurora-ctxr-execmem',
        ),
        (
            'linux-image-aurora',
            kernel,
            f'linux-image-{BASELINE_KERNEL_RELEASE}',
            '',
        ),
    ]
    if include_headers:
        installed_pkgs.extend([
            (f'linux-headers-{BASELINE_KERNEL_RELEASE}', kernel, 'pahole', ''),
            ('linux-headers-aurora', kernel, f'linux-headers-{BASELINE_KERNEL_RELEASE}', ''),
        ])

    for pkg, ver, deps, provides in installed_pkgs:
        entries.append(format_stanza({
            'Package': pkg,
            'Status': 'install ok installed',
            'Architecture': 'arm64',
            'Version': ver,
            'Depends': deps,
            'Provides': provides,
            'Description': pkg,
        }))
    return '\n'.join(entries)


def run_apt_sim(status_text: str, packages_text: str, *command: str) -> tuple[dict[str, str], list[str], list[str], str]:
    with tempfile.TemporaryDirectory(prefix='aurora-apt-sim-') as tmp:
        root = Path(tmp)
        repo = root / 'repo'
        repo.mkdir()
        (repo / 'Packages').write_text(packages_text, encoding='utf-8')
        (root / 'status').write_text(status_text, encoding='utf-8')
        (root / 'sources.list').write_text(f'deb [trusted=yes] file://{repo} ./\n', encoding='utf-8')
        for sub in ('lists/partial', 'cache/archives/partial', 'etc/apt/apt.conf.d', 'etc/apt/preferences.d'):
            (root / sub).mkdir(parents=True, exist_ok=True)

        common = [
            '-o', 'APT::Architecture=arm64',
            '-o', 'APT::Architectures::=arm64',
            '-o', f'Dir::State::status={root / "status"}',
            '-o', f'Dir::Etc::sourcelist={root / "sources.list"}',
            '-o', f'Dir::Etc::sourceparts={root / "etc/apt/sources.list.d"}',
            '-o', f'Dir::Etc::parts={root / "etc/apt/apt.conf.d"}',
            '-o', f'Dir::Etc::preferencesparts={root / "etc/apt/preferences.d"}',
            '-o', f'Dir::State::lists={root / "lists"}',
            '-o', f'Dir::Cache={root / "cache"}',
            '-o', 'Debug::NoLocking=1',
        ]
        subprocess.run(['apt-get', *common, 'update'], check=True, capture_output=True, text=True)
        res = subprocess.run(
            ['apt-get', *common, '-s', *command],
            check=True,
            capture_output=True,
            text=True,
        )
        out = res.stdout
        installed: dict[str, str] = {}
        for m in re.finditer(r'^Inst (\S+)(?: \[[^\]]+\])? \(([^ )]+)', out, re.M):
            installed[m.group(1)] = m.group(2)
        removed = re.findall(r'^Remv (\S+)', out, re.M)
        kept_back: list[str] = []
        m = re.search(r'The following packages have been kept back:\n((?:  .+\n)+)', out)
        if m:
            kept_back = m.group(1).split()
        return installed, kept_back, removed, out


@unittest.skipUnless(shutil.which('apt-get'), 'apt-get is required for APT upgrade simulation')
class KernelAptUpgradeTests(unittest.TestCase):
    def setUp(self):
        self.kernel_version = json.loads((ROOT / 'packages/linux-aurora/recipe.json').read_text())['version']
        self.aura_version = json.loads((ROOT / 'packages/aura/recipe.json').read_text())['version']
        self.uboot_version = json.loads((ROOT / 'packages/uboot-aurora/recipe.json').read_text())['version']
        self.kernel_control = (ROOT / 'packages/linux-aurora/debian/control').read_text()
        self.release = self.kernel_version.rsplit('-', 1)[0].replace('~rc', '-rc')

    def simulate(self, *command, kernel=BASELINE_KERNEL_VERSION, headers=False, uboot=None):
        packages = build_candidate_packages(self.kernel_version, self.kernel_control, self.aura_version,
                                            uboot or self.uboot_version)
        return run_apt_sim(build_installed_status(headers, kernel), packages, *command)

    def test_packages_are_named_after_the_release(self):
        names = [s['Package'] for s in parse_control_stanzas(self.kernel_control) if 'Package' in s]
        self.assertEqual(names, [f'linux-image-{self.release}', f'linux-headers-{self.release}',
                                 'linux-image-aurora', 'linux-headers-aurora', 'aurora-userpages'])

    def test_upgrade_installs_the_new_kernel_beside_the_old_one(self):
        for command in (('upgrade', '--with-new-pkgs'), ('dist-upgrade',)):  # apt upgrade, apt full-upgrade
            for headers in (False, True):
                with self.subTest(command=command, headers=headers):
                    upgraded, kept_back, removed, out = self.simulate(*command, headers=headers)
                    self.assertEqual((kept_back, removed), ([], []), out)
                    self.assertEqual(upgraded.get(f'linux-image-{self.release}'), self.kernel_version, out)
                    self.assertEqual(upgraded.get('linux-image-aurora'), self.kernel_version, out)
                    self.assertEqual(f'linux-headers-{self.release}' in upgraded, headers, out)
                    self.assertNotIn(f'linux-image-{BASELINE_KERNEL_RELEASE}', upgraded, out)
                    self.assertEqual(upgraded.get('aura'), self.aura_version, out)
                    self.assertEqual(upgraded.get('uboot-aurora'), self.uboot_version, out)

    def test_headers_bring_the_compiler_dkms_calls(self):
        headers = next(s for s in parse_control_stanzas(self.kernel_control)
                       if s.get('Package') == f'linux-headers-{self.release}')
        depends = {item.split()[0] for item in headers['Depends'].split(',')}
        self.assertLessEqual({'clang', 'lld', 'llvm', 'make', 'pahole'}, depends)

    def test_plain_apt_get_upgrade_only_holds_the_kernel_back(self):
        upgraded, kept_back, removed, out = self.simulate('upgrade')
        self.assertEqual((kept_back, removed), (['linux-image-aurora'], []), out)
        self.assertNotIn(f'linux-image-{self.release}', upgraded, out)

    def test_uboot_waits_until_a_kernel_that_cannot_adopt_live_mtp_is_gone(self):
        for command in (('upgrade', '--with-new-pkgs'), ('dist-upgrade',)):
            with self.subTest(command=command):
                upgraded, kept_back, removed, out = self.simulate(*command, kernel=OLD_KERNEL_VERSION)
                self.assertIn('uboot-aurora', kept_back, out)
                self.assertEqual(removed, [], out)
                self.assertEqual(upgraded.get(f'linux-image-{self.release}'), self.kernel_version, out)

    def test_upgrade_holds_aura_until_its_uboot_is_available(self):
        # 2026.07.aurora16-1 is the first e03891d1 build; aurora15-2 (2b7cca5b) is older.
        upgraded, kept_back, removed, out = self.simulate('upgrade', '--with-new-pkgs', uboot='2026.07.aurora15-2')
        self.assertIn('aura', kept_back, out)
        self.assertNotIn('aura', upgraded, out)
        self.assertEqual(upgraded.get('uboot-aurora'), '2026.07.aurora15-2', out)
        self.assertEqual(removed, [], out)


    def simulate_update_aura(self, offered: str) -> tuple[dict[str, str], list[str], list[str], str]:
        """An installed update-aura without the initrd check, and `offered` in the repository."""
        packages = build_candidate_packages(self.kernel_version, self.kernel_control, self.aura_version, self.uboot_version)
        packages += '\n' + format_stanza({
            'Package': 'update-aura', 'Version': offered, 'Architecture': 'arm64',
            'Maintainer': 'Aurora Silicon <noreply@aurorasilicon.org>',
            'Filename': f'pool/main/update-aura_{offered}_arm64.deb', 'Size': '1024',
            'SHA256': '0' * 64, 'Description': 'update-aura',
        })
        status = build_installed_status(False)
        current = format_stanza({'Package': 'update-aura', 'Status': 'install ok installed', 'Architecture': 'arm64',
                                 'Version': dict(DUMMY_DEPS)['update-aura'], 'Description': 'update-aura'})
        self.assertIn(current, status)
        return run_apt_sim(status.replace(current, current.replace(dict(DUMMY_DEPS)['update-aura'], '20261023-17')),
                           packages, 'dist-upgrade')

    def test_update_aura_is_configured_before_the_kernel_is_unpacked(self):
        # Until the new update-aura is configured, the kernel would be the default without its initrd.
        upgraded, _, removed, out = self.simulate_update_aura('20261023-18')
        self.assertEqual(upgraded.get('update-aura'), '20261023-18', out)
        self.assertIn(f'linux-image-{self.release}', upgraded, out)
        self.assertLess(out.index('\nConf update-aura '), out.index(f'\nInst linux-image-{self.release} '), out)
        self.assertEqual(removed, [], out)

    def test_the_kernel_waits_for_an_update_aura_with_the_initrd_check(self):
        upgraded, _, removed, out = self.simulate_update_aura('20261023-17')
        self.assertFalse([name for name in upgraded if name.startswith('linux-image-')], out)
        self.assertEqual(removed, [], out)

    def test_a_signed_boot_image_is_made_by_an_aurora_secboot_that_selects_apparmor(self):
        fixed = re.search(r'aurora-secboot \(<< ([^)]+)\)', self.kernel_control)[1]
        shipped = json.loads((ROOT / 'packages/aurora-platform/recipe.json').read_text())['version']
        subprocess.run(['dpkg', '--compare-versions', shipped, 'ge', fixed], check=True)
        secboot = {'Package': 'aurora-secboot', 'Architecture': 'arm64', 'Description': 'aurora-secboot',
                   'Maintainer': 'Aurora Silicon <noreply@aurorasilicon.org>'}
        status = build_installed_status(False) + '\n' + format_stanza(
            {**secboot, 'Status': 'install ok installed', 'Version': '0.1.13-20'})
        for offered in ('0.1.13-20', fixed):
            with self.subTest(offered=offered):
                packages = build_candidate_packages(self.kernel_version, self.kernel_control, self.aura_version,
                                                    self.uboot_version) + '\n' + format_stanza(
                    {**secboot, 'Version': offered, 'Filename': 'pool/main/aurora-secboot.deb', 'Size': '1024',
                     'SHA256': '0' * 64})
                upgraded, _, removed, out = run_apt_sim(status, packages, 'upgrade', '--with-new-pkgs')
                self.assertEqual(removed, [], out)
                self.assertEqual(f'linux-image-{self.release}' in upgraded, offered == fixed, out)
                if offered == fixed:
                    self.assertLess(out.index('\nInst aurora-secboot '), out.index(f'\nInst linux-image-{self.release} '), out)


if __name__ == '__main__':
    unittest.main()
