"""构建输入检查必须发现丢失、改动和额外编译文件。"""
from pathlib import Path
import hashlib
import importlib.util
import tempfile
import unittest


SPEC = importlib.util.spec_from_file_location("check_public_source", Path(__file__).resolve().parents[1] / "tools/check_public_windbot_source.py")
checker = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(checker)


class PublicSourceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / "Test.cs").write_bytes(b"class Test {}\r\n")
        self.manifest = {"files": [{"path": "Test.cs", "sha256_lf": hashlib.sha256(b"class Test {}\n").hexdigest()}]}

    def test_line_endings_are_equivalent(self):
        result = checker.check_source(self.root, self.manifest)
        self.assertFalse(result["changed"])
        self.assertFalse(result["missing"])

    def test_missing_input(self):
        (self.root / "Test.cs").unlink()
        self.assertEqual(checker.check_source(self.root, self.manifest)["missing"], ["Test.cs"])

    def test_changed_input(self):
        (self.root / "Test.cs").write_bytes(b"class Other {}\n")
        self.assertEqual(checker.check_source(self.root, self.manifest)["changed"], ["Test.cs"])

    def test_extra_build_input_is_rejected(self):
        (self.root / "Directory.Build.targets").write_text("<Project/>", encoding="utf-8")
        generated = self.root / "obj"
        generated.mkdir()
        (generated / "generated.cs").write_text("class Generated {}", encoding="utf-8")
        wrapper = self.root / "BotWrapper"
        wrapper.mkdir()
        (wrapper / "Wrapper.cs").write_text("class Wrapper {}", encoding="utf-8")
        result = checker.check_source(self.root, self.manifest)
        self.assertEqual(result["unexpected_build_inputs"], ["Directory.Build.targets"])

    def test_board_overlay_binds_old_and_new_files(self):
        self.manifest["patch_sha256"] = "a" * 64
        overlay = {"format_version": 1, "base_patch_sha256": "a" * 64, "files": [
            {"path": "Test.cs", "before_sha256_lf": self.manifest["files"][0]["sha256_lf"], "sha256_lf": "b" * 64},
            {"path": "State.cs", "before_sha256_lf": None, "sha256_lf": "c" * 64},
        ]}
        merged = checker.with_board_snapshot(self.manifest, overlay)
        self.assertEqual(len(merged["files"]), 2)
        self.assertEqual(merged["files"][0]["sha256_lf"], "b" * 64)
        self.assertNotEqual(self.manifest["files"][0]["sha256_lf"], "b" * 64)
        overlay["files"][0]["before_sha256_lf"] = "d" * 64
        with self.assertRaises(ValueError):
            checker.with_board_snapshot(self.manifest, overlay)

    def test_board_overlay_rejects_wrong_baseline_and_path(self):
        self.manifest["patch_sha256"] = "a" * 64
        overlay = {"format_version": 1, "base_patch_sha256": "x" * 64, "files": []}
        with self.assertRaises(ValueError):
            checker.with_board_snapshot(self.manifest, overlay)
        overlay.update(base_patch_sha256="a" * 64, files=[{"path": "../outside.cs", "before_sha256_lf": None, "sha256_lf": "c" * 64}])
        with self.assertRaises(ValueError):
            checker.with_board_snapshot(self.manifest, overlay)

    def test_turn_effect_overlay_preserves_historical_layers_and_binds_parent(self):
        self.manifest["patch_sha256"] = "a" * 64
        board = {"format_version": 1, "base_patch_sha256": "a" * 64, "patch_sha256": "b" * 64, "files": [
            {"path": "Test.cs", "before_sha256_lf": self.manifest["files"][0]["sha256_lf"], "sha256_lf": "c" * 64},
        ]}
        ledger = {"format_version": 1, "base_patch_sha256": "b" * 64, "patch_sha256": "d" * 64, "files": [
            {"path": "Test.cs", "before_sha256_lf": "c" * 64, "sha256_lf": "e" * 64},
            {"path": "TurnEffectLedger.cs", "before_sha256_lf": None, "sha256_lf": "f" * 64},
        ]}
        merged = checker.with_turn_effects(self.manifest, board, ledger)
        self.assertEqual(merged["patch_sha256"], "d" * 64)
        self.assertEqual(len(merged["files"]), 2)
        self.assertEqual(merged["files"][0]["sha256_lf"], "e" * 64)
        self.assertEqual(board["files"][0]["sha256_lf"], "c" * 64)
        ledger["base_patch_sha256"] = "a" * 64
        with self.assertRaises(ValueError):
            checker.with_turn_effects(self.manifest, board, ledger)


if __name__ == "__main__":
    unittest.main()
