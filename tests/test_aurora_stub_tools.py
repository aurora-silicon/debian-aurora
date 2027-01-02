from pathlib import Path
import os
import subprocess
import tempfile
import unittest


REPO_ROOT = Path(__file__).resolve().parents[1]
PKG_DEBIAN = REPO_ROOT / "packages/aurora-stub-tools/debian"
POSTINST = PKG_DEBIAN / "aurora-stub-tools.postinst"
RULES = PKG_DEBIAN / "rules"


class AuroraStubToolsPackagingTests(unittest.TestCase):
    def _run_postinst(self, root: Path, *args: str):
        env = os.environ.copy()
        env["DPKG_ROOT"] = str(root)
        res = subprocess.run(
            ["sh", str(POSTINST), *args],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(res.returncode, 0, res.stderr)

    def _seed_root(self, root: Path):
        default_dir = root / "usr/share/aurora-stub"
        default_dir.mkdir(parents=True, exist_ok=True)
        (default_dir / "channel.default").write_text("beta\n")

    def test_rules_moves_channel_default_and_preserves_running_finish_service(self):
        rules = RULES.read_text()
        control = (PKG_DEBIAN / "control").read_text()
        self.assertIn("install -Dm644 $(PKG)/etc/aurora/channel $(PKG)/usr/share/aurora-stub/channel.default", rules)
        self.assertIn("rm -f $(PKG)/etc/aurora/channel", rules)
        self.assertIn("dh_installsystemd --no-start --no-stop-on-upgrade aurora-stub-finish.service", rules)
        self.assertIn("TMPDIR=$(CURDIR)/debian/.tmp cargo test", rules)
        self.assertIn("-p apfuse-cli", rules)
        self.assertIn("stage1_catalog tss upgrade_host", rules)
        self.assertIn("$(MAKE) -C $(UPGRADE) check", rules)
        self.assertIn("$(MAKE) -C kmod mount.apfs CC=$(DEB_HOST_GNU_TYPE)-gcc", rules)
        self.assertIn("install -Dm755 kmod/mount.apfs $(PKG)/usr/sbin/mount.apfs", rules)
        build_dep_line = next(line for line in control.splitlines() if line.startswith("Build-Depends:"))
        for dep in ("curl", "gcc", "openssl (>= 3.5)", "zstd"):
            self.assertIn(dep, build_dep_line)

    def test_postinst_seeds_channel_only_when_absent_on_first_configure(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            self._seed_root(root)
            chan = root / "etc/aurora/channel"
            self._run_postinst(root, "configure", "")
            self.assertEqual(chan.read_text(), "beta\n")
            self.assertEqual(chan.stat().st_mode & 0o777, 0o644)

    def test_postinst_preserves_existing_files_and_symlinks(self):
        for label, content in [
            ("stable", "stable\n"),
            ("beta", "beta\n"),
            ("custom", "custom-channel\n"),
            ("empty", ""),
        ]:
            with self.subTest(case=label), tempfile.TemporaryDirectory() as td:
                root = Path(td)
                self._seed_root(root)
                chan = root / "etc/aurora/channel"
                chan.parent.mkdir(parents=True)
                chan.write_text(content)
                self._run_postinst(root, "configure", "")
                self.assertEqual(chan.read_text(), content)

        # Live symlink
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            self._seed_root(root)
            target = root / "etc/aurora/custom.target"
            target.parent.mkdir(parents=True)
            target.write_text("stable\n")
            chan = root / "etc/aurora/channel"
            chan.symlink_to(target)
            self._run_postinst(root, "configure", "")
            self.assertTrue(chan.is_symlink())
            self.assertEqual(chan.readlink(), target)
            self.assertEqual(target.read_text(), "stable\n")

        # Dangling symlink
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            self._seed_root(root)
            chan = root / "etc/aurora/channel"
            chan.parent.mkdir(parents=True)
            chan.symlink_to("/nonexistent/channel")
            self._run_postinst(root, "configure", "")
            self.assertTrue(chan.is_symlink())
            self.assertEqual(str(chan.readlink()), "/nonexistent/channel")

    def test_postinst_preserves_deliberate_removal_on_upgrade(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            self._seed_root(root)
            chan = root / "etc/aurora/channel"
            # Upgrade from 0.1.0-1 with /etc/aurora/channel deliberately removed
            self._run_postinst(root, "configure", "0.1.0-1")
            self.assertFalse(chan.exists())
            self.assertFalse(chan.is_symlink())


if __name__ == "__main__":
    unittest.main()
