"""Regression tests for plasma-login-manager packaging (no DM stop on upgrade)."""

from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]
PATCH = ROOT / "packages/plasma-login-manager/packaging.patch"


def _added_rules_lines() -> list[str]:
    text = PATCH.read_text(encoding="utf-8")
    in_rules = False
    added: list[str] = []
    for line in text.splitlines():
        if line.startswith("--- "):
            in_rules = line == "--- a/debian/rules"
            continue
        if in_rules and line.startswith("+") and not line.startswith("+++ "):
            added.append(line[1:])
    return added


class PlasmaLoginManagerPackagingTests(unittest.TestCase):
    def test_plasmalogin_never_stops_on_upgrade(self):
        added = "\n".join(_added_rules_lines())
        m = re.search(r"^\tdh_installsystemd\b.*plasmalogin\.service.*$", added, re.M)
        self.assertIsNotNone(
            m,
            "packaging.patch must override dh_installsystemd for plasmalogin.service",
        )
        cmd = m.group(0)
        self.assertIn("--no-start", cmd)
        self.assertTrue(
            "--no-stop-on-upgrade" in cmd or " -r " in cmd or cmd.endswith(" -r"),
            f"dh_installsystemd must pass --no-stop-on-upgrade (or -r) so preinst never stops the active desktop on upgrade: {cmd}",
        )

    def test_plasmalogin_user_units_never_restart_on_upgrade(self):
        added = "\n".join(_added_rules_lines())
        m = re.search(r"^\tdh_installsystemduser\b.*$", added, re.M)
        self.assertIsNotNone(
            m,
            "packaging.patch must override dh_installsystemduser so postinst does not restart greeter user units on upgrade",
        )
        cmd = m.group(0)
        self.assertTrue(
            "--no-scripts" in cmd or " -n " in cmd or cmd.endswith(" -n"),
            f"dh_installsystemduser must pass --no-scripts (or -n): {cmd}",
        )


if __name__ == "__main__":
    unittest.main()
