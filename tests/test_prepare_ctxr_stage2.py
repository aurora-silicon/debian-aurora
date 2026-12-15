import gzip
import importlib.util
from pathlib import Path
import struct
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


def load_prepare():
    spec = importlib.util.spec_from_file_location("prepare_ctxr_stage2", ROOT / "scripts/prepare-ctxr-stage2.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


prepare_ctxr = load_prepare()


def device_tree(compatible):
    value = b"\0".join(item.encode("ascii") for item in compatible) + b"\0"
    strings = b"compatible\0"
    pad = (-len(value)) & 3
    struct_block = (
        struct.pack(">I", 1) + b"\0\0\0\0"
        + struct.pack(">III", 3, len(value), 0) + value + b"\0" * pad
        + struct.pack(">II", 2, 9)
    )
    header_size = 40
    rsvmap = b"\0" * 16
    struct_offset = header_size + len(rsvmap)
    strings_offset = struct_offset + len(struct_block)
    total = strings_offset + len(strings)
    header = struct.pack(
        ">10I",
        0xD00DFEED, total, struct_offset, strings_offset, header_size,
        17, 16, 0, len(strings), len(struct_block),
    )
    return header + rsvmap + struct_block + strings


def board_image(board, chip):
    return b"AURA" + device_tree([f"apple,{board}", f"apple,{chip}", "apple,arm-platform"]) + gzip.compress(b"UBOOT", mtime=0)


class PrepareCtxrStage2Tests(unittest.TestCase):
    def test_j_and_k_board_stage2_files_get_ctxr_copies(self):
        boards = {
            "j274": "t8103",
            "j700": "t8140",
            "j616s": "t6040",
            "j614s": "t6040",
            "k114s": "t6050",
            "k114c": "t6051",
            "k116s": "t6050",
            "k116c": "t6051",
        }
        with tempfile.TemporaryDirectory() as tmp:
            m1n1 = Path(tmp) / "esp/m1n1"
            m1n1.mkdir(parents=True)
            (m1n1 / "boot.bin").write_bytes(b"combined")
            for board, chip in boards.items():
                (m1n1 / f"boot-{board}.bin").write_bytes(board_image(board, chip))

            written = prepare_ctxr.prepare(m1n1, m1n1)

            self.assertEqual(
                sorted(written),
                [
                    "boot-ctxr-j614s.bin",
                    "boot-ctxr-j616s.bin",
                    "boot-ctxr-j700.bin",
                    "boot-ctxr-k114c.bin",
                    "boot-ctxr-k114s.bin",
                    "boot-ctxr-k116c.bin",
                    "boot-ctxr-k116s.bin",
                    "boot-ctxr.bin",
                ],
            )
            self.assertFalse((m1n1 / "boot-ctxr-j274.bin").exists())
            for board in ("j700", "j616s", "j614s", "k114s", "k114c", "k116s", "k116c"):
                self.assertEqual(
                    (m1n1 / f"boot-ctxr-{board}.bin").read_bytes(),
                    (m1n1 / f"boot-{board}.bin").read_bytes(),
                )


if __name__ == "__main__":
    unittest.main()
