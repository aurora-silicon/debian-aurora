# SPDX-License-Identifier: MIT
"""aurora-secboot ships the shared UKI pipeline with its EFI stub dependency."""
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
CONTROL = (ROOT / 'packages/aurora-platform/debian/control').read_text()
RULES = (ROOT / 'packages/aurora-platform/debian/rules').read_text()
HOOK = (ROOT / 'packages/aurora-platform/debian/zz-aurora-secboot').read_text()


class SecbootPackageTests(unittest.TestCase):
    def stanza(self):
        match = re.search(r'(?ms)^Package:\s+aurora-secboot\n.*?(?=\nPackage:|\Z)', CONTROL)
        self.assertIsNotNone(match, 'Package: aurora-secboot stanza missing from debian/control')
        return match.group(0)

    def test_depends_on_signing_tools_and_efi_stub(self):
        stanza = self.stanza()
        match = re.search(r'(?m)^Depends:\s*(.+?)(?:\n\S|\Z)', stanza, re.S)
        self.assertIsNotNone(match, 'Depends header missing from aurora-secboot stanza')
        deps = [item.strip() for item in re.sub(r'\s+', ' ', match.group(1)).split(',')]
        for pkg in ('python3', 'systemd', 'systemd-ukify', 'systemd-boot-efi', 'sbsigntool', 'openssl'):
            self.assertIn(pkg, deps)

    def test_rules_install_secboot_and_kernel_hooks(self):
        self.assertIn('$(call INSTALL,aurora-secboot) install-secboot', RULES)
        self.assertIn('etc/kernel/postinst.d/zz-aurora-secboot', RULES)
        self.assertIn('etc/kernel/postrm.d/zz-aurora-secboot', RULES)
        self.assertIn('90-aurora-secboot.preset', RULES)

    def test_kernel_hook_delegates_to_aurora_secboot(self):
        self.assertIn('exec /usr/bin/aurora-secboot hook remove "$version"', HOOK)
        self.assertIn('exec /usr/bin/aurora-secboot hook add "$version" --image "$image" --initrd "/boot/initrd.img-$version"', HOOK)

    def test_kernel_removal_keeps_standard_output_free_for_debconf(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / 'postrm.d').mkdir()
            (root / 'secboot.conf').touch()
            tool = root / 'aurora-secboot'
            tool.write_text('#!/bin/sh\necho "$*: nothing to remove"\n')
            hook = root / 'postrm.d/zz-aurora-secboot'
            hook.write_text(HOOK.replace('/etc/aurora/secboot.conf', str(root / 'secboot.conf'))
                            .replace('/usr/bin/aurora-secboot', str(tool)))
            for path in (tool, hook):
                path.chmod(0o755)
            result = subprocess.run([str(hook), '7.3.0-10-aurora'], capture_output=True, text=True, check=True)
            self.assertEqual(result.stdout, '')
            self.assertIn('hook remove 7.3.0-10-aurora: nothing to remove', result.stderr)


if __name__ == '__main__':
    unittest.main()
