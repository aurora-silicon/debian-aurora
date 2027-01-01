import configparser
from pathlib import Path
import re
import shlex
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
PKG = ROOT / "packages/aurora-m5-platform-config"
UNIT = PKG / "aurora-m5-sleep-policy.service"


def ini(path):
    parser = configparser.ConfigParser(interpolation=None, strict=False)
    parser.optionxform = str
    parser.read_string(path.read_text())
    return parser


def exec_start():
    lines = [line for line in UNIT.read_text().splitlines() if line.startswith("ExecStart=")]
    assert len(lines) == 1, lines
    return lines[0][len("ExecStart="):]


class M5PlatformConfigTests(unittest.TestCase):
    def test_policy_unit_runs_on_every_mac_before_logind(self):
        unit = ini(UNIT)
        self.assertNotIn("ConditionFirmware", unit["Unit"])
        self.assertEqual(unit["Service"]["Type"], "oneshot")
        self.assertEqual(unit["Service"]["RemainAfterExit"], "yes")
        self.assertIn("systemd-logind.service", unit["Unit"]["Before"].split())
        self.assertNotIn("Install", unit)
        rules = (PKG / "debian/rules").read_text()
        self.assertIn(
            "ln -s ../aurora-m5-sleep-policy.service "
            "debian/aurora-m5-platform-config/usr/lib/systemd/system/sysinit.target.wants/aurora-m5-sleep-policy.service",
            rules,
        )

    def test_the_lid_suspends_and_the_sleep_mode_is_left_to_the_kernel(self):
        lid = ini(PKG / "01-aurora-m5-lid.conf")["Login"]
        self.assertEqual(
            dict(lid),
            {
                "HandleLidSwitch": "suspend",
                "HandleLidSwitchExternalPower": "suspend",
            },
        )
        self.assertNotIn("HandleLidSwitchDocked", lid)
        for gone in ("50-aurora-m5-rtc-safety", "90-aurora-m5-deep.conf", "90-aurora-m5-lid.conf", "aurora-m5-sleep.conf"):
            self.assertFalse((PKG / gone).exists(), gone)
        maintscript = (PKG / "debian/aurora-m5-platform-config.maintscript").read_text()
        self.assertIn("rm_conffile /etc/aurora-m5-sleep.conf", maintscript)

    def test_policy_only_when_the_kernel_selected_deep(self):
        argv = shlex.split(exec_start())
        self.assertEqual(argv[:2], ["/usr/bin/sh", "-ec"])
        for mem_sleep, installed in (
            ("s2idle [deep]\n", True),
            ("[s2idle] deep\n", False),
            ("[s2idle]\n", False),
            (None, False),
        ):
            with self.subTest(mem_sleep=mem_sleep), tempfile.TemporaryDirectory() as tmp:
                tmp = Path(tmp)
                share = tmp / "share"
                share.mkdir()
                (share / "01-aurora-m5-lid.conf").write_text((PKG / "01-aurora-m5-lid.conf").read_text())
                if mem_sleep is not None:
                    (tmp / "mem_sleep").write_text(mem_sleep)
                legacy_lid = tmp / "run/logind.conf.d/90-aurora-m5-lid.conf"
                legacy_lid.parent.mkdir(parents=True)
                legacy_lid.write_text("[Login]\nHandleLidSwitch=suspend\n")
                legacy_deep = tmp / "run/sleep.conf.d/90-aurora-m5-deep.conf"
                legacy_deep.parent.mkdir(parents=True)
                legacy_deep.write_text("[Sleep]\nMemorySleepMode=deep\n")
                script = (
                    argv[2]
                    .replace("/sys/power/mem_sleep", str(tmp / "mem_sleep"))
                    .replace("/usr/share/aurora-m5-platform-config", str(share))
                    .replace("/run/systemd", str(tmp / "run"))
                )
                result = subprocess.run(["sh", "-ec", script], capture_output=True, text=True, timeout=30)
                self.assertEqual(result.returncode, 0, result.stderr)
                dropin = tmp / "run/logind.conf.d/01-aurora-m5-lid.conf"
                self.assertEqual(dropin.exists(), installed)
                self.assertFalse(legacy_lid.exists())
                self.assertFalse(legacy_deep.exists())

    def test_any_other_lid_setting_wins(self):
        name = "01-aurora-m5-lid.conf"
        self.assertIn("/run/systemd/logind.conf.d/" + name, exec_start())
        shipped = {
            m
            for f in ROOT.glob("packages/*/debian/*")
            if f.is_file()
            for m in re.findall(r"logind\.conf\.d/([A-Za-z0-9._-]+\.conf)", f.read_text(errors="replace"))
        } - {name, "90-aurora-m5-lid.conf"}
        for other in sorted(shipped):
            self.assertLess(name, other)

    def test_postinst_reloads_cleans_legacy_and_restarts_unit(self):
        postinst_path = PKG / "debian/postinst"
        syntax = subprocess.run(["sh", "-n", str(postinst_path)], capture_output=True, text=True, timeout=30)
        self.assertEqual(syntax.returncode, 0, syntax.stderr)
        postinst = postinst_path.read_text()
        self.assertIn("rm -f /run/systemd/logind.conf.d/90-aurora-m5-lid.conf", postinst)
        self.assertIn("systemctl daemon-reload", postinst)
        self.assertIn("systemctl restart aurora-m5-sleep-policy.service", postinst)
        self.assertLess(
            postinst.index("systemctl daemon-reload"),
            postinst.index("systemctl restart aurora-m5-sleep-policy.service"),
        )
        self.assertIn("aurora-m5-platform-config", (ROOT / "packages/aurora-boot/debian/control").read_text())


if __name__ == "__main__":
    unittest.main()
