"""Tests for scripts/check-deb-scripts.py."""

import importlib.util
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "check_deb_scripts", ROOT / "scripts/check-deb-scripts.py"
)
assert SPEC and SPEC.loader
MOD = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MOD)


class CheckDebScriptsTests(unittest.TestCase):
    def test_rejects_plasmalogin_stop_in_preinst(self):
        script = (
            "#!/bin/sh\n"
            "if [ -z \"$DPKG_ROOT\" ] && [ \"$1\" = upgrade ] && [ -d /run/systemd/system ] ; then\n"
            "\tdeb-systemd-invoke stop 'plasmalogin.service' >/dev/null || true\n"
            "fi\n"
        )
        violations = MOD.check_script_text("preinst", script)
        self.assertEqual(len(violations), 1)
        self.assertIn("plasmalogin.service", violations[0])

    def test_rejects_gdm_and_sddm_restart_in_postinst(self):
        for unit in ("gdm.service", "gdm3.service", "sddm.service", "display-manager.service", "systemd-logind.service"):
            script = f"#!/bin/sh\ndeb-systemd-invoke $_dh_action '{unit}' >/dev/null || true\n"
            violations = MOD.check_script_text("postinst", script)
            self.assertTrue(violations, f"expected violation for {unit}")

    def test_allows_plasmalogin_stop_on_remove_only_in_prerm(self):
        script = (
            "#!/bin/sh\n"
            "if [ -z \"$DPKG_ROOT\" ] && [ \"$1\" = remove ] && [ -d /run/systemd/system ] ; then\n"
            "\tdeb-systemd-invoke stop 'plasmalogin.service' >/dev/null || true\n"
            "fi\n"
        )
        self.assertEqual(MOD.check_script_text("prerm", script), [])

    def test_service_name_before_action(self):
        for command in (
            "invoke-rc.d dbus restart || true",
            "/usr/sbin/invoke-rc.d --quiet 'gdm3' stop",
            'service "sddm" stop >/dev/null',
            "service display-manager reload-or-restart",
        ):
            with self.subTest(command=command):
                self.assertEqual(len(MOD.check_script_text("postinst", command)), 1)

    def test_service_name_before_action_exclusions(self):
        for command in ("invoke-rc.d dbus reload", "service unrelated restart", "service sddm status"):
            self.assertEqual(MOD.check_script_text("postinst", command), [])
        script = 'if [ "$1" = "remove" ]; then\n  invoke-rc.d dbus stop\nfi\n'
        self.assertEqual(MOD.check_script_text("prerm", script), [])

    def test_allows_dbus_reload(self):
        script = "#!/bin/sh\ndeb-systemd-invoke reload dbus || true\n"
        self.assertEqual(MOD.check_script_text("postinst", script), [])

    def test_allows_ordinary_service_restart(self):
        script = "#!/bin/sh\ndeb-systemd-invoke try-restart 'aurora-kbd-light.service' >/dev/null || true\n"
        self.assertEqual(MOD.check_script_text("postinst", script), [])


if __name__ == "__main__":
    unittest.main()
