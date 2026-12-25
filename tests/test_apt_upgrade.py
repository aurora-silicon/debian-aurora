"""Verify that an update installs the new kernel beside the one before.

Every kernel is published under a name of its own (ABINUM). `apt upgrade`, which
is `apt-get upgrade --with-new-pkgs`, installs it and leaves the old one alone,
so the start menu keeps a kernel that worked. Plain `apt-get upgrade` never
installs a new name: it leaves the kernel as it is.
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

# An installed system with a kernel from before the names changed.
BASELINE_KERNEL_VERSION = '7.3.0-39'
BASELINE_KERNEL_RELEASE = '7.3.0-10-aurora'
BASELINE_AURA_VERSION = '1.0.0~b20-3'
BASELINE_UBOOT_VERSION = '2026.07.aurora13-3'

DUMMY_DEPS = (
    ('kmod', '33+20240816-2'),
    ('dracut', '106-1'),
    ('aurora-audio', '4.1.aurora2-6'),
    ('avd-fw', '1.0-1'),
    ('aurora-stage2-trial', '1.0-1'),
    ('pahole', '1.29-1'),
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
        if 'Depends' in stanza:
            deps = expand_depends(stanza['Depends'], kernel_version)
            if deps:
                entry['Depends'] = deps
        if 'Provides' in stanza:
            entry['Provides'] = stanza['Provides']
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


def build_installed_status(include_headers: bool) -> str:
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
        ('aurora-userpages', BASELINE_KERNEL_VERSION, '', ''),
        (
            f'linux-image-{BASELINE_KERNEL_RELEASE}',
            BASELINE_KERNEL_VERSION,
            'kmod, dracut, aura (>= 1.0.0~b12), aurora-audio (>= 4.1.aurora2-5), avd-fw, aurora-stage2-trial, aurora-userpages',
            'linux-image, wireguard-modules (= 1.0.0), aurora-ctxr-execmem',
        ),
        (
            'linux-image-aurora',
            BASELINE_KERNEL_VERSION,
            f'linux-image-{BASELINE_KERNEL_RELEASE}',
            '',
        ),
    ]
    if include_headers:
        installed_pkgs.extend([
            (f'linux-headers-{BASELINE_KERNEL_RELEASE}', BASELINE_KERNEL_VERSION, 'pahole', ''),
            ('linux-headers-aurora', BASELINE_KERNEL_VERSION, f'linux-headers-{BASELINE_KERNEL_RELEASE}', ''),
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


def run_apt_get_upgrade_sim(status_text: str, packages_text: str, *options: str) -> tuple[dict[str, str], list[str], list[str], str]:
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
            ['apt-get', *common, '-s', 'upgrade', *(options or ('--with-new-pkgs',))],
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
        self.release = re.search(r'(?m)^Package: linux-image-(\d\S+)$', self.kernel_control)[1]

    def test_apt_upgrade_adds_kernel_with_headers(self):
        status = build_installed_status(include_headers=True)
        packages = build_candidate_packages(self.kernel_version, self.kernel_control, self.aura_version, self.uboot_version)
        upgraded, kept_back, removed, out = run_apt_get_upgrade_sim(status, packages)
        self.assertEqual(kept_back, [], f'packages held back by apt upgrade:\n{out}')
        self.assertEqual(removed, [], f'packages removed by apt upgrade:\n{out}')
        self.assertEqual(upgraded.get('linux-image-aurora'), self.kernel_version, out)
        self.assertEqual(upgraded.get(f'linux-image-{self.release}'), self.kernel_version, out)
        self.assertNotIn(f'linux-image-{BASELINE_KERNEL_RELEASE}', upgraded, out)
        self.assertEqual(upgraded.get('linux-headers-aurora'), self.kernel_version, out)
        self.assertEqual(upgraded.get(f'linux-headers-{self.release}'), self.kernel_version, out)
        self.assertNotIn(f'linux-headers-{BASELINE_KERNEL_RELEASE}', upgraded, out)
        self.assertEqual(upgraded.get('aura'), self.aura_version, out)
        self.assertEqual(upgraded.get('uboot-aurora'), self.uboot_version, out)

    def test_apt_upgrade_adds_kernel_image_only(self):
        status = build_installed_status(include_headers=False)
        packages = build_candidate_packages(self.kernel_version, self.kernel_control, self.aura_version, self.uboot_version)
        upgraded, kept_back, removed, out = run_apt_get_upgrade_sim(status, packages)
        self.assertEqual(kept_back, [], f'packages held back by apt upgrade:\n{out}')
        self.assertEqual(removed, [], f'packages removed by apt upgrade:\n{out}')
        self.assertEqual(upgraded.get('linux-image-aurora'), self.kernel_version, out)
        self.assertEqual(upgraded.get(f'linux-image-{self.release}'), self.kernel_version, out)
        self.assertNotIn(f'linux-image-{BASELINE_KERNEL_RELEASE}', upgraded, out)
        self.assertNotIn('linux-headers-aurora', upgraded, out)

    def test_upgrade_holds_uboot_while_a_kernel_that_cannot_adopt_live_mtp_stays(self):
        # uboot-aurora breaks kernels before 7.3.0-17, and they are kept now.
        with mock.patch(f'{__name__}.BASELINE_KERNEL_VERSION', '7.3.0-10'):
            status = build_installed_status(include_headers=False)
        packages = build_candidate_packages(self.kernel_version, self.kernel_control, self.aura_version, self.uboot_version)
        upgraded, kept_back, removed, out = run_apt_get_upgrade_sim(status, packages)
        self.assertEqual(upgraded.get('linux-image-aurora'), self.kernel_version, out)
        self.assertIn('uboot-aurora', kept_back, out)
        self.assertNotIn('uboot-aurora', upgraded, out)
        self.assertEqual(removed, [], out)

    def test_upgrade_holds_aura_until_its_uboot_is_available(self):
        # 2026.07.aurora16-1 is the first e03891d1 build; aurora15-2 (2b7cca5b) is older.
        status = build_installed_status(include_headers=False)
        packages = build_candidate_packages(self.kernel_version, self.kernel_control, self.aura_version,
                                            '2026.07.aurora15-2')
        upgraded, kept_back, removed, out = run_apt_get_upgrade_sim(status, packages)
        self.assertIn('aura', kept_back, out)
        self.assertNotIn('aura', upgraded, out)
        self.assertEqual(upgraded.get('uboot-aurora'), '2026.07.aurora15-2', out)
        self.assertEqual(removed, [], out)

    def test_rules_abinum_matches_control_and_baseline(self):
        rules = (ROOT / 'packages/linux-aurora/debian/rules').read_text()
        m = re.search(r'(?m)^ABINUM\s*:=\s*(\d+)\s*$', rules)
        self.assertIsNotNone(m, 'ABINUM := <int> missing from debian/rules')
        upstream = self.kernel_version.rsplit('-', 1)[0]
        release = f'{upstream}-{m.group(1)}-aurora'
        self.assertIn(f'Package: linux-image-{release}', self.kernel_control)
        self.assertIn(f'Package: linux-headers-{release}', self.kernel_control)

    def test_plain_apt_get_upgrade_leaves_the_kernel_as_it_is(self):
        status = build_installed_status(include_headers=True)
        packages = build_candidate_packages(self.kernel_version, self.kernel_control, self.aura_version, self.uboot_version)
        upgraded, kept_back, removed, out = run_apt_get_upgrade_sim(status, packages, '--without-new-pkgs')
        self.assertIn('linux-image-aurora', kept_back, out)
        self.assertNotIn('linux-image-aurora', upgraded, out)
        self.assertEqual(removed, [], out)

    def test_a_kernel_under_the_old_name_would_replace_it(self):
        control = self.kernel_control.replace(self.release, BASELINE_KERNEL_RELEASE)
        status = build_installed_status(include_headers=True)
        packages = build_candidate_packages(self.kernel_version, control, self.aura_version, self.uboot_version)
        upgraded, _kept_back, _removed, out = run_apt_get_upgrade_sim(status, packages)
        self.assertEqual(upgraded.get(f'linux-image-{BASELINE_KERNEL_RELEASE}'), self.kernel_version, out)


if __name__ == '__main__':
    unittest.main()
