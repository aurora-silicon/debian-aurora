"""aurora-system-fixes has systemd-oomd watch what the user runs, not the desktop."""
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
PKG = ROOT / 'packages/aurora-system-fixes'
PROTECT = '50-aurora-session-protect.conf'


class SessionProtectTests(unittest.TestCase):
    def installed(self, unit, name):
        """The settings of a drop-in, read from where debian/rules installs it."""
        for line in (PKG / 'debian/rules').read_text().splitlines():
            if line.startswith('\tinstall -Dm644 ') and line.endswith(f' $(SYSTEMD)/{unit}.d/{name}'):
                text = (PKG / line.split()[2]).read_text()
                return [line for line in text.splitlines() if '=' in line and not line.startswith('#')]
        self.fail(f'{unit}.d/{name} is not installed')

    def test_oomd_watches_applications_not_the_desktop(self):
        self.assertEqual(self.installed('user/app.slice', '50-aurora-oomd.conf'), [
            'ManagedOOMMemoryPressure=kill',
            'ManagedOOMMemoryPressureLimit=50%',
            'ManagedOOMSwap=kill',
        ])
        # The stock 10-oomd-user-service-defaults.conf watches the compositor
        # too, and it is also what starts systemd-oomd where its unit is off.
        user = self.installed('system/user@.service', PROTECT)
        self.assertIn('ManagedOOMMemoryPressure=auto', user)
        self.assertIn('Wants=systemd-oomd.service', user)
        # Only GNOME's packages bring it along; Plasma's do not.
        self.assertIn('\nRecommends: systemd-oomd\n', (PKG / 'debian/control').read_text())
        self.assertGreater(PROTECT, '10-oomd-user-service-defaults.conf')

    def test_neighbours_of_app_slice_are_candidates_when_swap_is_full(self):
        # Rootless podman puts its containers in the user manager's user.slice.
        # Unwatched, a program there that fills the memory costs the
        # applications in app.slice their lives. A pressure rule would also end
        # a container that only reaches its own memory limit.
        for unit in ('user/user.slice', 'user/background.slice'):
            with self.subTest(unit=unit):
                self.assertEqual(self.installed(unit, '50-aurora-oomd.conf'), ['ManagedOOMSwap=kill'])

    def test_memory_protection_reaches_the_session(self):
        # A cgroup gets no more protection than every cgroup above it.
        for unit in ('system/user.slice', 'system/user-.slice', 'system/user@.service', 'user/session.slice'):
            with self.subTest(unit=unit):
                settings = self.installed(unit, PROTECT)
                self.assertIn('MemoryMin=256M', settings)
                self.assertIn('MemoryLow=512M', settings)


if __name__ == '__main__':
    unittest.main()
