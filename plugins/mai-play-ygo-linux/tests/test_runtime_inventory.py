"""只读依赖采集的回归测试，不依赖 MaiBot 或客户端数据。"""
from pathlib import Path
import importlib.util
import json
import tempfile
import unittest

MODULE_PATH = Path(__file__).resolve().parents[1] / "tools/runtime_inventory.py"
SPEC = importlib.util.spec_from_file_location("runtime_inventory", MODULE_PATH)
inventory = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(inventory)


class RuntimeInventoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / "_manifest.json").write_text(json.dumps({"id": "test", "version": "1.0"}), encoding="utf-8")
        (self.root / "config.toml.example").write_text('[remote]\nenabled=false\n[paths]\nwindbot_executable="clients/windbot/WindBot"\n', encoding="utf-8")

    def test_template_is_not_reported_as_live_config(self):
        result = inventory.collect(self.root)
        self.assertFalse(result["configuration"]["production_file_observed"])
        self.assertIsNone(result["card_databases_equal"])
        self.assertEqual(result["configuration"]["mode"], "local_0x1361")

    def test_secrets_are_not_exported_and_inputs_stay_unchanged(self):
        config = '[remote]\nenabled=true\npassword="DO_NOT_EXPORT_PASSWORD"\nwindbot_executable="clients/windbot-0x1362/WindBot"\n[webui]\napi_key="DO_NOT_EXPORT_KEY"\n'
        path = self.root / "config.toml"
        path.write_text(config, encoding="utf-8")
        before = {p.relative_to(self.root): p.read_bytes() for p in self.root.rglob("*") if p.is_file()}
        result = inventory.collect(self.root)
        self.assertNotIn("DO_NOT_EXPORT", json.dumps(result))
        self.assertEqual(result["configuration"]["mode"], "public_0x1362")
        self.assertEqual(before, {p.relative_to(self.root): p.read_bytes() for p in self.root.rglob("*") if p.is_file()})

    def test_hashes_distinguish_card_database_versions(self):
        for relative in ["clients/ygopro/cards.cdb", "clients/windbot/cards.cdb", "clients/windbot-0x1362/cards.cdb"]:
            path = self.root / relative
            path.parent.mkdir(parents=True)
            path.write_bytes(b"same")
        self.assertTrue(inventory.collect(self.root)["card_databases_equal"])
        (self.root / "clients/windbot-0x1362/cards.cdb").write_bytes(b"different")
        self.assertFalse(inventory.collect(self.root)["card_databases_equal"])

    def test_public_mode_does_not_use_local_build(self):
        (self.root / "config.toml").write_text('[remote]\nenabled=true\nwindbot_executable="clients/windbot-0x1362/WindBot"\n[paths]\nwindbot_src_dir="source"\n', encoding="utf-8")
        public = self.root / "clients/windbot-0x1362/WindBot"
        public.parent.mkdir(parents=True)
        public.write_bytes(b"public")
        build = self.root / "source/bin/Release/WindBot.exe"
        build.parent.mkdir(parents=True)
        build.write_bytes(b"local")
        result = inventory.collect(self.root)
        self.assertEqual(result["selected_executable"]["sha256"], inventory.digest(public))


if __name__ == "__main__":
    unittest.main()
