"""Verify fex-emu-steam builds, validates, and safely packages Vulkan thunks."""
import json
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
FEX_DIR = ROOT / 'packages/fex-emu'
CONTROL = FEX_DIR / 'debian/control'
RULES = FEX_DIR / 'debian/rules'
RECIPE = FEX_DIR / 'recipe.json'

AARCH64_ELF = b'\x7fELF\x02\x01\x01' + bytes(9) + b'\x03\x00\xb7\x00'
X86_64_ELF = b'\x7fELF\x02\x01\x01' + bytes(9) + b'\x03\x00\x3e\x00'


class FexSteamVulkanThunksTests(unittest.TestCase):
    def test_recipe_version_matches_fex_pin(self):
        recipe = json.loads(RECIPE.read_text())
        self.assertEqual(recipe['source'], 'fex-emu')
        upstream, _, rev = recipe['version'].rpartition('-')
        pin = json.loads((ROOT / 'sources.json').read_text())['fex-emu']
        release, _, snapshot = upstream.partition('+git')
        self.assertEqual(release, pin['version'])
        stamp, _, commit = snapshot.partition('.')
        self.assertRegex(stamp, r'^[0-9]{12}$')
        self.assertEqual(commit, pin['commit'][:11])
        self.assertGreaterEqual(int(rev), 1)

    def test_control_declares_native_thunk_build_depends(self):
        control = CONTROL.read_text()
        for dep in (
            'g++-x86-64-linux-gnu <!cross>',
            'libclang-cpp-dev <!cross>',
            'libclang-dev <!cross>',
            'libgl-dev <!cross>',
            'libssl-dev <!cross>',
            'libwayland-dev <!cross>',
            'libx11-dev <!cross>',
            'libxcb1-dev <!cross>',
            'libxrandr-dev <!cross>',
            'libxrender-dev <!cross>',
            'llvm-dev <!cross>',
            'pkgconf',
        ):
            with self.subTest(dep=dep):
                self.assertIn(dep, control)

    def test_rules_build_and_install_steam_vulkan_thunks(self):
        rules = RULES.read_text()
        for snippet in (
            'add_subdirectory("$(CURDIR)/External/fmt" fmt)',
            'add_subdirectory("$(CURDIR)/ThunkLibs/Generator" generator)',
            'add_compile_definitions(ARCHITECTURE_arm64=1)',
            'add_subdirectory("$(CURDIR)/ThunkLibs/HostLibs" hostlibs)',
            'env -u CFLAGS -u CXXFLAGS -u CPPFLAGS -u LDFLAGS',
            '-DCMAKE_TOOLCHAIN_FILE=$(CURDIR)/Data/CMake/toolchain_x86_64.cmake',
            '-DENABLE_CLANG_THUNKS=ON',
            '-DBITNESS=64',
            'cmake --build thunkgen-build --target thunkgen',
            'cmake --build host-thunks-build --target vulkan-host-64',
            'cmake --build guest-thunks-build --target vulkan-guest',
            'debian/fex-emu-steam/$(STEAM_TOOL)/usr/lib/aarch64-linux-gnu/fex-emu/HostThunks/libvulkan-host.so',
            'debian/fex-emu-steam/$(STEAM_TOOL)/usr/share/fex-emu/GuestThunks/libvulkan-guest.so',
            '@FEX_COMPAT_TOOL@/usr/lib/aarch64-linux-gnu/fex-emu/HostThunks',
            '@FEX_COMPAT_TOOL@/usr/share/fex-emu/GuestThunks',
            'Library soname: [libvulkan.so.1]',
        ):
            with self.subTest(snippet=snippet):
                self.assertIn(snippet, rules)

    def test_rules_exclude_foreign_guest_thunks_from_debhelper(self):
        rules = RULES.read_text()
        self.assertRegex(rules, r'(?m)^override_dh_dwz:\s*$')
        self.assertRegex(rules, r'(?m)^override_dh_strip:\n\tdh_strip -XGuestThunks -XGuestCompat\s*$')
        self.assertRegex(rules, r'(?m)^override_dh_makeshlibs:\n\tdh_makeshlibs -XGuestThunks -XHostThunks -XGuestCompat\s*$')
        self.assertRegex(rules, r'(?m)^override_dh_shlibdeps:\n\tdh_shlibdeps -XGuestThunks -XGuestCompat\s*$')

    def test_make_gates_thunks_on_native_non_cross_build(self):
        rules = RULES.read_text()
        match = re.search(
            r'(ifneq \(\,\$\(filter cross,\$\(DEB_BUILD_PROFILES\)\)\).*?^endif)',
            rules,
            re.MULTILINE | re.DOTALL,
        )
        self.assertIsNotNone(match)
        snippet = match.group(1) + "\nprint:\n\t@printf '%s:%s' '$(FEXCONFIG)' '$(BUILD_VULKAN_THUNKS)'\n"
        cases = [
            ({'DEB_BUILD_ARCH': 'arm64', 'DEB_HOST_ARCH': 'arm64', 'DEB_BUILD_PROFILES': ''}, 'ON:ON'),
            ({'DEB_BUILD_ARCH': 'arm64', 'DEB_HOST_ARCH': 'arm64', 'DEB_BUILD_PROFILES': 'cross'}, 'OFF:OFF'),
            ({'DEB_BUILD_ARCH': 'amd64', 'DEB_HOST_ARCH': 'arm64', 'DEB_BUILD_PROFILES': ''}, 'OFF:OFF'),
            ({'DEB_BUILD_ARCH': 'amd64', 'DEB_HOST_ARCH': 'arm64', 'DEB_BUILD_PROFILES': 'cross'}, 'OFF:OFF'),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            makefile = Path(tmp) / 'Makefile'
            makefile.write_text(snippet)
            for vars_map, expected in cases:
                with self.subTest(vars=vars_map):
                    args = ['make', '-s', '-f', str(makefile), 'print'] + [f'{k}={v}' for k, v in vars_map.items()]
                    out = subprocess.check_output(args, text=True)
                    self.assertEqual(out, expected)

    def test_elf_architecture_check_accepts_valid_pair_and_rejects_bad_inputs(self):
        rules = RULES.read_text()
        match = re.search(r"python3 -c '(import os, struct, sys;.*?)'", rules, re.DOTALL)
        self.assertIsNotNone(match)
        py_code = match.group(1).replace('\\\n', '')
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            host = root / 'libvulkan-host.so'
            guest = root / 'libvulkan-guest.so'
            host.write_bytes(AARCH64_ELF)
            guest.write_bytes(X86_64_ELF)

            ok = subprocess.run(['python3', '-c', py_code, str(host), str(guest)], check=False)
            self.assertEqual(ok.returncode, 0)

            swapped = subprocess.run(['python3', '-c', py_code, str(guest), str(host)],
                                     stderr=subprocess.DEVNULL, check=False)
            self.assertNotEqual(swapped.returncode, 0)

            link = root / 'link-guest.so'
            link.symlink_to(guest)
            symlinked = subprocess.run(['python3', '-c', py_code, str(host), str(link)],
                                       stderr=subprocess.DEVNULL, check=False)
            self.assertNotEqual(symlinked.returncode, 0)


if __name__ == '__main__':
    unittest.main()
