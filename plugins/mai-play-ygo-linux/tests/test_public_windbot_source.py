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


if __name__ == "__main__":
    unittest.main()
