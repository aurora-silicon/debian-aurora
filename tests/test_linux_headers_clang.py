"""Tests that linux-headers pulls the matching Clang toolchain and defaults Kbuild to it."""

from pathlib import Path
import os
import re
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
LINUX_DEBIAN = ROOT / 'packages/linux-aurora/debian'
INSTALL_HEADERS = LINUX_DEBIAN / 'install-headers'

SAMPLE_MAKEFILE = """\
# SPDX-License-Identifier: GPL-2.0
VERSION = 7
PATCHLEVEL = 3
SUBLEVEL = 0
EXTRAVERSION =
NAME = Test Kernel

ifneq ($(LLVM),)
ifneq ($(filter %/,$(LLVM)),)
LLVM_PREFIX := $(LLVM)
else ifneq ($(filter -%,$(LLVM)),)
LLVM_SUFFIX := $(LLVM)
else ifneq ($(LLVM),1)
$(error Invalid value for LLVM)
endif
HOSTCC = $(LLVM_PREFIX)clang$(LLVM_SUFFIX)
CC = $(LLVM_PREFIX)clang$(LLVM_SUFFIX)
LD = $(LLVM_PREFIX)ld.lld$(LLVM_SUFFIX)
AR = $(LLVM_PREFIX)llvm-ar$(LLVM_SUFFIX)
else
HOSTCC = gcc
CC = gcc
LD = ld
AR = ar
endif

.PHONY: print-tc
print-tc:
\t@printf 'LLVM=%s HOSTCC=%s CC=%s LD=%s AR=%s\\n' "$(LLVM)" "$(HOSTCC)" "$(CC)" "$(LD)" "$(AR)"
"""


def _prepare_fake_tree(root: Path, config_text: str) -> tuple[Path, Path, Path, Path]:
    src = root / 'src'
    out = root / 'out'
    dest = root / 'dest'

    for d in (
        src / 'kernel',
        src / 'scripts',
        src / 'include',
        src / 'arch/arm64/include',
        src / 'drivers/md',
        src / 'net/mac80211',
        src / 'drivers/media/i2c',
        src / 'drivers/media/usb/dvb-usb',
        src / 'drivers/media/dvb-frontends',
        src / 'drivers/media/tuners',
        src / 'drivers/iio/common/hid-sensors',
        out / 'scripts',
        out / 'include',
        out / 'arch/arm64/kernel',
        out / 'arch/arm64/include',
    ):
        d.mkdir(parents=True, exist_ok=True)

    (src / 'Makefile').write_text(SAMPLE_MAKEFILE, encoding='utf-8')
    (src / 'kernel/Makefile').write_text('# kernel\n', encoding='utf-8')
    (src / 'arch/arm64/Makefile').write_text('# arm64\n', encoding='utf-8')
    (src / 'drivers/md/md.h').write_text('', encoding='utf-8')
    (src / 'net/mac80211/sta_info.h').write_text('', encoding='utf-8')
    (src / 'drivers/media/i2c/msp3400-driver.h').write_text('', encoding='utf-8')
    (src / 'drivers/media/usb/dvb-usb/dvb-usb.h').write_text('', encoding='utf-8')
    (src / 'drivers/media/dvb-frontends/dvb_frontend.h').write_text('', encoding='utf-8')
    (src / 'drivers/media/tuners/tuner-xc2028.h').write_text('', encoding='utf-8')
    (src / 'drivers/iio/common/hid-sensors/hid-sensor-trigger.h').write_text('', encoding='utf-8')

    (out / '.config').write_text(config_text, encoding='utf-8')
    (out / 'Module.symvers').write_text('', encoding='utf-8')
    (out / 'System.map').write_text('', encoding='utf-8')
    (out / 'vmlinux').write_bytes(b'dummy-vmlinux')
    (out / 'arch/arm64/kernel/asm-offsets.s').write_text('', encoding='utf-8')

    fake_bin = root / 'bin'
    fake_bin.mkdir()
    for tool in ('strip', 'file'):
        p = fake_bin / tool
        p.write_text('#!/bin/sh\nexit 0\n', encoding='utf-8')
        p.chmod(0o755)
    return src, out, dest, fake_bin


class LinuxHeadersClangTests(unittest.TestCase):
    def test_headers_package_depends_on_matching_llvm_toolchain(self):
        rules = (LINUX_DEBIAN / 'rules').read_text(encoding='utf-8')
        control = (LINUX_DEBIAN / 'control').read_text(encoding='utf-8')

        m = re.search(r'\bLLVM=-(\d+)\b', rules)
        self.assertIsNotNone(m, 'expected LLVM=-<major> in packages/linux-aurora/debian/rules')
        major = m.group(1)

        stanzas = control.strip().split('\n\n')
        headers_stanza = next(
            s for s in stanzas
            if re.search(r'^Package:\s+linux-headers-\d', s, re.M)
        )
        toolchain_lines = '\n'.join(
            line for line in headers_stanza.splitlines()
            if line.startswith(('Depends:', 'Recommends:'))
        )
        for pkg in (f'clang-{major}', f'lld-{major}', f'llvm-{major}'):
            self.assertRegex(toolchain_lines, rf'\b{re.escape(pkg)}\b')

    def test_install_headers_defaults_makefile_llvm_for_clang_kernel(self):
        with tempfile.TemporaryDirectory() as td:
            src, out, dest, fake_bin = _prepare_fake_tree(
                Path(td),
                'CONFIG_CC_IS_CLANG=y\nCONFIG_CLANG_VERSION=230107\n',
            )
            env = dict(os.environ, PATH=f'{fake_bin}:{os.environ["PATH"]}')
            res = subprocess.run(
                ['bash', str(INSTALL_HEADERS), str(out), str(dest), 'echo 7.3.0-10-aurora'],
                cwd=src,
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res.returncode, 0, res.stderr + res.stdout)

            installed = (dest / 'Makefile').read_text(encoding='utf-8')
            # Top version lines stay untouched for external Makefile parsers.
            self.assertTrue(installed.startswith('# SPDX-License-Identifier: GPL-2.0\nVERSION = 7\n'))

            def eval_make(*args: str) -> str:
                r = subprocess.run(
                    ['make', '-s', '-C', str(dest), 'print-tc', *args],
                    capture_output=True,
                    text=True,
                    check=True,
                )
                return r.stdout.strip()

            # Unset LLVM and DKMS's LLVM=1 both select the kernel's Clang 23 toolchain.
            self.assertEqual(
                eval_make(),
                'LLVM=-23 HOSTCC=clang-23 CC=clang-23 LD=ld.lld-23 AR=llvm-ar-23',
            )
            self.assertEqual(
                eval_make('LLVM=1'),
                'LLVM=-23 HOSTCC=clang-23 CC=clang-23 LD=ld.lld-23 AR=llvm-ar-23',
            )
            # Explicit version or prefix overrides are preserved.
            self.assertEqual(
                eval_make('LLVM=-22'),
                'LLVM=-22 HOSTCC=clang-22 CC=clang-22 LD=ld.lld-22 AR=llvm-ar-22',
            )
            self.assertEqual(
                eval_make('LLVM=/opt/llvm/bin/'),
                'LLVM=/opt/llvm/bin/ HOSTCC=/opt/llvm/bin/clang CC=/opt/llvm/bin/clang '
                'LD=/opt/llvm/bin/ld.lld AR=/opt/llvm/bin/llvm-ar',
            )

    def test_install_headers_leaves_non_clang_makefile_unchanged(self):
        with tempfile.TemporaryDirectory() as td:
            src, out, dest, fake_bin = _prepare_fake_tree(Path(td), 'CONFIG_CC_IS_GCC=y\n')
            env = dict(os.environ, PATH=f'{fake_bin}:{os.environ["PATH"]}')
            res = subprocess.run(
                ['bash', str(INSTALL_HEADERS), str(out), str(dest), 'echo 7.3.0-10-aurora'],
                cwd=src,
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
            r = subprocess.run(
                ['make', '-s', '-C', str(dest), 'print-tc'],
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertEqual(r.stdout.strip(), 'LLVM= HOSTCC=gcc CC=gcc LD=ld AR=ar')


if __name__ == '__main__':
    unittest.main()
