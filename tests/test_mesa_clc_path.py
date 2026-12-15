"""Verify Debian Mesa rules select canonical aurora/asahi driver options and asahi_clc paths."""
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
RULES = [
    ROOT / "packages/mesa/debian/rules",
    ROOT / "packages/mesa-aurora-fex-guest/debian/rules",
]


class MesaClcPathTests(unittest.TestCase):
    def test_rules_support_both_asahi_and_aurora_clc_layouts(self):
        expected_drv = "agx_driver = $(if $(wildcard src/aurora/clc),aurora,asahi)"
        expected_def = "asahi_clc_target = $(if $(wildcard src/aurora/clc),src/aurora/clc/asahi_clc,src/asahi/clc/asahi_clc)"
        for rules in RULES:
            with self.subTest(rules=rules.relative_to(ROOT).as_posix()):
                text = rules.read_text()
                self.assertIn(expected_drv, text)
                self.assertIn(expected_def, text)
                self.assertIn("-Dgallium-drivers=$(agx_driver),", text)
                self.assertIn("-Dtools=$(agx_driver)", text)
                self.assertNotIn("-Dgallium-drivers=asahi", text)
                self.assertNotIn("-Dvulkan-drivers=asahi", text)
                self.assertNotIn("-Dtools=asahi", text)
                self.assertIn("$(TOOLS)/$(asahi_clc_target)", text)
                self.assertNotIn("$(TOOLS)/src/asahi/clc/asahi_clc", text)

    def test_make_selector_both_layouts(self):
        makefile = (
            "agx_driver = $(if $(wildcard src/aurora/clc),aurora,asahi)\n"
            "asahi_clc_target = $(if $(wildcard src/aurora/clc),src/aurora/clc/asahi_clc,src/asahi/clc/asahi_clc)\n"
            "print:\n"
            "\t@printf '%s:%s' '$(agx_driver)' '$(asahi_clc_target)'\n"
        )
        for subdir, expected in [
            ("src/asahi/clc", "asahi:src/asahi/clc/asahi_clc"),
            ("src/aurora/clc", "aurora:src/aurora/clc/asahi_clc"),
        ]:
            with self.subTest(layout=subdir), tempfile.TemporaryDirectory() as tmp:
                (Path(tmp) / subdir).mkdir(parents=True)
                (Path(tmp) / "Makefile").write_text(makefile)
                out = subprocess.check_output(["make", "-s", "print"], cwd=tmp, text=True)
                self.assertEqual(out, expected)

    def test_mesa_27_vulkan_layers_and_fex_guest_commit_check(self):
        mesa_rules = (ROOT / "packages/mesa/debian/rules").read_text()
        self.assertNotIn("anti-lag", mesa_rules)
        self.assertIn("-Dvulkan-layers=device-select,overlay,screenshot", mesa_rules)

        fex_rules = (ROOT / "packages/mesa-aurora-fex-guest/debian/rules").read_text()
        self.assertIn('grep -F "(git-$(shell printf %.10s $(MESA_COMMIT)))" b64/src/git_sha1.h', fex_rules)
        self.assertIn("libgallium-*.so", fex_rules)
        self.assertIn('strings $$vk | grep -F "), Borealis"', fex_rules)
        self.assertNotIn('grep -F "(git-$(shell printf %.10s $(MESA_COMMIT))), Borealis"', fex_rules)


if __name__ == "__main__":
    unittest.main()
