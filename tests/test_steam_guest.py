import unittest
from email.parser import Parser
from pathlib import Path


class SteamGuestTests(unittest.TestCase):
    def _launcher_stanza(self):
        root = Path(__file__).resolve().parents[1]
        control = (root / "packages/aurora-steam-native/debian/control").read_text()
        packages = [Parser().parsestr(p) for p in control.split("\n\n")]
        return next(p for p in packages if p["Package"] == "aurora-steam-native")

    def test_launcher_upgrade_pulls_guest_for_native_x86_games(self):
        launcher = self._launcher_stanza()
        depends = [dep.strip() for dep in launcher["Depends"].split(",")]
        self.assertIn("mesa-aurora-fex-guest", depends)
        self.assertNotIn("mesa-aurora-fex-guest", launcher.get("Recommends", ""))

    def test_launcher_depends_on_proton_vulkan_fex_steam_and_play_gtk(self):
        launcher = self._launcher_stanza()
        depends = {dep.strip() for dep in launcher["Depends"].split(",")}
        recommends = {dep.strip() for dep in launcher.get("Recommends", "").split(",") if dep.strip()}
        required = {
            "aurora-proton",
            "fex-emu-steam",
            "gir1.2-adw-1",
            "gir1.2-gtk-4.0",
            "mesa-aurora-fex-guest",
            "mesa-vulkan-drivers",
            "python3-gi",
        }
        self.assertTrue(required <= depends, f"missing from Depends: {sorted(required - depends)}")
        self.assertFalse(required & recommends, f"still in Recommends: {sorted(required & recommends)}")

    def test_launcher_depends_on_fex_rootfs(self):
        launcher = self._launcher_stanza()
        depends = [dep.strip() for dep in launcher["Depends"].split(",") if dep.strip()]
        recommends = launcher.get("Recommends", "")
        suggests = launcher.get("Suggests", "")
        self.assertIn("fex-emu-rootfs-debian | fex-emu-rootfs", depends)
        self.assertNotIn("fex-emu-rootfs", recommends)
        self.assertNotIn("fex-emu-rootfs", suggests)
