from pathlib import Path
import os
import subprocess
import tempfile
import time
import unittest


REPO_ROOT = Path(__file__).resolve().parents[1]
OFFER_SCRIPT = REPO_ROOT / "packages/update-aura/debian/aurora-upgrade-offer.sh"


class UpgradeOfferTests(unittest.TestCase):
    def _run(self, dt_files, *, forced=False, shell="sh", user_defer=None, sys_defer=None, check_no_leak=False):
        with tempfile.TemporaryDirectory() as td:
            chosen = Path(td) / "chosen"
            chosen.mkdir()
            for key, value in dt_files.items():
                (chosen / key).write_bytes(value.encode() + b"\0")
            state = Path(td) / "state"
            state.mkdir()
            u_defer = Path(td) / "user-defer"
            if user_defer is not None:
                u_defer.write_text(user_defer)
            if sys_defer is not None:
                (state / "offer-deferred").write_text(sys_defer)
            env = os.environ.copy()
            env["AURORA_OFFER_CHOSEN_DIR"] = str(chosen)
            env["AURORA_OFFER_STATE_DIR"] = str(state)
            env["AURORA_OFFER_USER_DEFER"] = str(u_defer)
            if forced:
                cmd = f'(AURORA_OFFER_FORCE=1 . "{OFFER_SCRIPT}")'
                args = [shell, "-c", cmd]
            else:
                cmd = f'. "{OFFER_SCRIPT}"'
                if check_no_leak:
                    cmd += '; type aura_ge_b23 >/dev/null 2>&1 && echo LEAK_FN; [ -n "${os_fw:-}" ] && echo LEAK_VAR; true'
                args = [shell, "-i", "-c", cmd]
            res = subprocess.run(args, env=env, capture_output=True, text=True, check=False)
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertNotIn("convert", res.stdout.lower())
            self.assertNotIn("LEAK_", res.stdout)
            return res.stdout

    def test_non_apple_silent_and_no_shell_leak(self):
        for forced in (False, True):
            out = self._run({}, forced=forced, check_no_leak=not forced)
            self.assertEqual(out, "")

    def test_missing_stage2_tag_both_paths_no_update_or_reboot(self):
        dt = {
            "aurora,os-fw-version": "27.2",
            "aurora,system-fw-version": "27.2",
            "aurora,aura-stage1-version": "1.0.0b23",
        }
        for forced in (False, True):
            out = self._run(dt, forced=forced)
            low = out.lower()
            self.assertIn("unavailable", low)
            self.assertIn("cannot be determined", low)
            self.assertIn("boot configuration", low)
            for forbidden in ("sudo", "update-aura", "upgrade-aura", "reboot", "restart"):
                self.assertNotIn(forbidden, low, f"forced={forced}: unexpected {forbidden!r} in {out!r}")

    def test_known_stale_stage2_tag_both_paths(self):
        dt = {
            "aurora,os-fw-version": "27.2",
            "aurora,system-fw-version": "27.2",
            "aurora,aura-stage1-version": "1.0.0b23",
            "aurora,aura-stage2-version": "1.0.0b22.1",
        }
        for forced in (False, True):
            out = self._run(dt, forced=forced)
            self.assertIn("Stage 2 update needed", out)
            self.assertIn("1.0.0b22.1", out)
            self.assertIn("update-aura refreshes Stage 2 from installed packages", out)
            self.assertIn("next-boot trial", out)
            self.assertIn("aurora-stage2-commit.service", out)
            self.assertNotIn("upgrade-aura", out)
            self.assertNotIn("reboot", out.lower())

    def test_matched_b23_pair_silent_both_paths(self):
        dt = {
            "aurora,os-fw-version": "27.2",
            "aurora,system-fw-version": "27.2",
            "aurora,aura-stage1-version": "1.0.0b23",
            "aurora,aura-stage2-version": "1.0.0b23",
        }
        for forced in (False, True):
            self.assertEqual(self._run(dt, forced=forced), "")

    def test_b21_point_release_and_asahi_legacy_offer_upgrade(self):
        for dt, expect_ver in [
            ({"aurora,os-fw-version": "27.10", "aurora,aura-stage1-version": "1.0.0b21.2"}, "1.0.0b21.2"),
            ({"asahi,os-fw-version": "27.2", "asahi,m1n1-stage1-version": "v1.4.14"}, "v1.4.14"),
        ]:
            for forced in (False, True):
                out = self._run(dt, forced=forced)
                self.assertIn("sudo aurora-stub upgrade-aura --version beta", out)
                self.assertIn("keeps your configured channel unchanged", out)
                self.assertIn("Stage 2 may arm independently", out)
                self.assertIn(expect_ver, out)
                self.assertNotIn("unknown", out)

    def test_stub_upgrade_offer_prints_version_beta_both_paths(self):
        dt = {"aurora,os-fw-version": "26.6.2", "aurora,system-fw-version": "27.2"}
        for forced in (False, True):
            out = self._run(dt, forced=forced)
            self.assertIn("sudo aurora-stub upgrade-stub --version beta", out)
            self.assertIn("keeps your configured channel unchanged", out)
            self.assertIn("Stage 2 may arm independently", out)

    def test_sysfw_floor_and_timed_deferral(self):
        now = int(time.time())
        dt = {"aurora,os-fw-version": "26.6.2", "aurora,system-fw-version": "26.6.2"}
        for forced in (False, True):
            out = self._run(dt, forced=forced)
            self.assertIn("Update macOS first", out)
            self.assertIn("sudo aurora-stub upgrade-stub --version beta", out)
            self.assertIn("keeps your configured channel unchanged", out)
            self.assertIn("Stage 2 may arm independently", out)
            self.assertEqual(self._run(dt, forced=forced, sys_defer=str(now + 3600)), "")
            self.assertIn("Update macOS first", self._run(dt, forced=forced, sys_defer=str(now - 60)))

    def test_boot_packages_declare_activate_noawait_and_kernel_hook_coalesces(self):
        for rel in (
            "packages/aura/debian/aura.triggers",
            "packages/uboot-aurora/debian/uboot-aurora.triggers",
        ):
            text = (REPO_ROOT / rel).read_text()
            self.assertIn("activate-noawait /usr/lib/aurora-boot\n", text)

        hook_src = (REPO_ROOT / "packages/update-aura/debian/zz-aurora-update-aura").read_text()
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "bin").mkdir()
            (root / "postinst.d").mkdir()
            (root / "postrm.d").mkdir()
            log = root / "calls.log"
            (root / "bin/uname").write_text("#!/bin/sh\necho aarch64\n")
            (root / "bin/update-aura").write_text(f'#!/bin/sh\necho "update-aura" >> "{log}"\n')
            (root / "bin/dpkg-trigger").write_text(f'#!/bin/sh\necho "dpkg-trigger $*" >> "{log}"\nexit "${{MOCK_TRIGGER_RC:-0}}"\n')
            for p in (root / "bin/uname", root / "bin/update-aura", root / "bin/dpkg-trigger"):
                p.chmod(0o755)
            patched = hook_src.replace("/usr/bin/update-aura", str(root / "bin/update-aura"))
            pi_hook = root / "postinst.d/zz-aurora-update-aura"
            pr_hook = root / "postrm.d/zz-aurora-update-aura"
            for h in (pi_hook, pr_hook):
                h.write_text(patched)
                h.chmod(0o755)

            base_env = os.environ.copy()
            base_env["PATH"] = f'{root / "bin"}:{base_env["PATH"]}'

            # 1. dpkg kernel postinst queues shared trigger (no direct update-aura).
            env = dict(base_env, DPKG_MAINTSCRIPT_PACKAGE="linux-image-7.3.0-17-aurora", DPKG_MAINTSCRIPT_NAME="postinst")
            res = subprocess.run([str(pi_hook)], env=env, capture_output=True, text=True, check=False)
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertEqual(log.read_text().splitlines(), ["dpkg-trigger --no-await /usr/lib/aurora-boot"])

            # 2. dpkg kernel postrm runs update-aura directly.
            log.unlink()
            env = dict(base_env, DPKG_MAINTSCRIPT_PACKAGE="linux-image-7.3.0-17-aurora", DPKG_MAINTSCRIPT_NAME="postrm")
            res = subprocess.run([str(pr_hook)], env=env, capture_output=True, text=True, check=False)
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertEqual(log.read_text().splitlines(), ["update-aura"])

            # 3. Manual invocation (no DPKG_MAINTSCRIPT_PACKAGE) runs update-aura directly.
            log.unlink()
            env = {k: v for k, v in base_env.items() if not k.startswith("DPKG_MAINTSCRIPT_")}
            res = subprocess.run([str(pi_hook)], env=env, capture_output=True, text=True, check=False)
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertEqual(log.read_text().splitlines(), ["update-aura"])

            # 4. Trigger failure falls back to direct update-aura.
            log.unlink()
            env = dict(base_env, DPKG_MAINTSCRIPT_PACKAGE="linux-image-7.3.0-17-aurora", DPKG_MAINTSCRIPT_NAME="postinst", MOCK_TRIGGER_RC="1")
            res = subprocess.run([str(pi_hook)], env=env, capture_output=True, text=True, check=False)
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertEqual(log.read_text().splitlines(), [
                "dpkg-trigger --no-await /usr/lib/aurora-boot",
                "update-aura",
            ])

    def test_kernel_hook_keeps_standard_output_free_for_debconf(self):
        # dpkg --purge of a kernel with debconf runs the hook with debconf on
        # standard output: any line there is read as a command.
        hook_src = (REPO_ROOT / "packages/update-aura/debian/zz-aurora-update-aura").read_text()
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "bin").mkdir()
            (root / "postrm.d").mkdir()
            (root / "bin/uname").write_text("#!/bin/sh\necho aarch64\n")
            hook = root / "postrm.d/zz-aurora-update-aura"
            hook.write_text(hook_src.replace("/usr/bin/update-aura", str(root / "bin/update-aura")))
            env = dict(os.environ, PATH=f'{root / "bin"}:{os.environ["PATH"]}',
                       DPKG_MAINTSCRIPT_PACKAGE="linux-image-7.3.0-17-aurora", DPKG_MAINTSCRIPT_NAME="postrm")
            for rc in (0, 1):
                (root / "bin/update-aura").write_text(f'#!/bin/sh\necho "Stage 2 verified"\nexit {rc}\n')
                for p in (root / "bin/uname", root / "bin/update-aura", hook):
                    p.chmod(0o755)
                res = subprocess.run([str(hook)], env=env, capture_output=True, text=True, check=False)
                self.assertEqual(res.returncode, 0, res.stderr)
                self.assertEqual(res.stdout, "")
                self.assertIn("Stage 2 verified", res.stderr)


if __name__ == "__main__":
    unittest.main()
