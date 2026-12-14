"""Verify Debian Mesa rules resolve asahi_clc under either src/asahi/clc or src/aurora/clc."""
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
        expected_def = "asahi_clc_target = $(if $(wildcard src/aurora/clc),src/aurora/clc/asahi_clc,src/asahi/clc/asahi_clc)"
        for rules in RULES:
            with self.subTest(rules=rules.relative_to(ROOT).as_posix()):
                text = rules.read_text()
                self.assertIn(expected_def, text)
                self.assertIn("$(TOOLS)/$(asahi_clc_target)", text)
                self.assertNotIn("$(TOOLS)/src/asahi/clc/asahi_clc", text)

    def test_make_selector_both_layouts(self):
        makefile = (
            "asahi_clc_target = $(if $(wildcard src/aurora/clc),src/aurora/clc/asahi_clc,src/asahi/clc/asahi_clc)\n"
            "print:\n"
            "\t@printf '%s' '$(asahi_clc_target)'\n"
        )
        for subdir, expected in [
            ("src/asahi/clc", "src/asahi/clc/asahi_clc"),
            ("src/aurora/clc", "src/aurora/clc/asahi_clc"),
        ]:
            with self.subTest(layout=subdir), tempfile.TemporaryDirectory() as tmp:
                (Path(tmp) / subdir).mkdir(parents=True)
                (Path(tmp) / "Makefile").write_text(makefile)
                out = subprocess.check_output(["make", "-s", "print"], cwd=tmp, text=True)
                self.assertEqual(out, expected)


if __name__ == "__main__":
    unittest.main()
