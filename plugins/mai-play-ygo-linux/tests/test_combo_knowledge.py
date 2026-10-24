"""覆盖知识匹配边界、卡库绑定、快照和真实问答文件通道。"""
from pathlib import Path
import asyncio
import copy
import json
import sqlite3
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from duel.brain_bridge import BrainBridge
from duel.cards import CardDatabase
from duel.combo_knowledge import card_fingerprint, file_fingerprint, load_knowledge, read_document, validate_document


SHIPPED = ROOT / "knowledge/dragonmaid-basic.json"
CHAMBER = 32600024
LORPAR = 15848542


class ComboKnowledgeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.directory = self.root / "knowledge"
        self.directory.mkdir()
        self.profile = json.loads(SHIPPED.read_text(encoding="utf-8"))
        database_path = self.root / "cards.cdb"
        with sqlite3.connect(database_path) as connection:
            connection.executescript("CREATE TABLE texts(id INTEGER PRIMARY KEY,name TEXT,desc TEXT); CREATE TABLE datas(id INTEGER PRIMARY KEY,type INTEGER,atk INTEGER,def INTEGER,level INTEGER);")
            for value in self.profile["cards"].values():
                connection.execute("INSERT INTO texts VALUES(?,?,?)", (value["code"], value["name"], "合成测试卡文，不代表真实效果"))
                connection.execute("INSERT INTO datas VALUES(?,?,?,?,?)", (value["code"], 33, 500, 500, 4))
        connection.close()
        self.database = CardDatabase(database_path)
        self.addCleanup(self.database.close)
        self.profile["card_database_sha256"] = file_fingerprint(database_path)
        details = self.database.card_details([value["code"] for value in self.profile["cards"].values()])
        for value in self.profile["cards"].values():
            value["fingerprint"] = card_fingerprint(details[value["code"]])
        self.write_profile()

    def write_profile(self):
        (self.directory / "profile.json").write_text(json.dumps(self.profile, ensure_ascii=False), encoding="utf-8")

    def question(self, **changes):
        result = {"id": "1", "kind": "idle_action", "phase": "4", "my_phase": "1", "hand": f"{CHAMBER};寝室;500;1800;2\n{LORPAR};天风;2700;1700;2", "mine": "（空）", "option": "1;召唤寝室\n2;结束回合"}
        result.update(changes)
        return result

    def test_shipped_data_matches_schema_and_runtime_contract(self):
        from jsonschema import Draft202012Validator
        document = json.loads(SHIPPED.read_text(encoding="utf-8"))
        schema = json.loads((ROOT / "knowledge/schema/combo-knowledge.schema.json").read_text(encoding="utf-8"))
        Draft202012Validator.check_schema(schema)
        Draft202012Validator(schema).validate(document)
        validate_document(document)

    def test_realistic_own_hand_matches_prioritized_recipes(self):
        book = load_knowledge(self.directory, self.database)
        context, selected = book.render(self.question())
        self.assertEqual(selected[0], "dragonmaid-basic/chamber-sheou")
        self.assertLessEqual(len(selected), 2)
        self.assertIn("合法候选", context)
        self.assertLessEqual(len(context), 1800)

    def test_opponent_information_does_not_satisfy_entry(self):
        book = load_knowledge(self.directory, self.database)
        self.assertEqual(book.render(self.question(hand="（空）", theirs=f"{CHAMBER};寝室\n{LORPAR};天风")), ("", ()))
        self.assertEqual(book.render(self.question(hand="0;未知\n0;未知")), ("", ()))
        self.assertEqual(book.render(self.question(hand="²;无效卡号\n0;未知")), ("", ()))

    def test_missing_phase_or_player_and_wrong_window_do_not_match(self):
        book = load_knowledge(self.directory, self.database)
        for changes in ({"phase": ""}, {"phase": "²"}, {"phase": "4" * 5000}, {"my_phase": ""}, {"phase": "512"}, {"my_phase": "0"}, {"kind": "attack_target"}):
            self.assertEqual(book.render(self.question(**changes)), ("", ()))

    def test_standby_uses_actual_sheou_on_own_field(self):
        book = load_knowledge(self.directory, self.database)
        _, selected = book.render(self.question(hand="（空）", mine="24799107;耀光;3500;2000;1", phase="2", my_phase="0", kind="select_card"))
        self.assertEqual(selected, ("dragonmaid-basic/sheou-standby",))

    def test_counts_preserve_distinct_same_code_cards(self):
        self.profile["recipes"] = self.profile["recipes"][:1]
        self.profile["recipes"][0]["entry"][0]["min"] = 2
        self.write_profile()
        book = load_knowledge(self.directory, self.database)
        self.assertEqual(book.render(self.question()), ("", ()))
        _, selected = book.render(self.question(hand=self.question()["hand"] + f"\n{CHAMBER};第二张寝室"))
        self.assertTrue(selected)

    def test_file_edit_only_changes_next_snapshot(self):
        old = load_knowledge(self.directory, self.database)
        self.profile["recipes"][0]["title"] = "已修改标题"
        self.profile["revision"] += 1
        self.write_profile()
        new = load_knowledge(self.directory, self.database)
        self.assertNotEqual(old.revision, new.revision)
        self.assertNotIn("已修改标题", old.render(self.question())[0])
        self.assertIn("已修改标题", new.render(self.question())[0])

    def test_activation_and_chain_order_receive_existing_routes(self):
        book = load_knowledge(self.directory, self.database)
        for kind in ('chain_action', 'sort_chain'):
            context, selected = book.render(self.question(kind=kind))
            self.assertEqual(selected[0], 'dragonmaid-basic/chamber-sheou')
            self.assertIn('合法候选', context)
            _, standby = book.render(self.question(kind=kind, phase='2', my_phase='0', hand='（空）', mine='24799107;耀光;3500;2000;1'))
            self.assertEqual(standby, ('dragonmaid-basic/sheou-standby',))
            self.assertEqual(book.render(self.question(kind=kind, phase='512')), ('', ()))

    def test_actual_chain_bridge_injects_and_validates_full_order(self):
        async def scenario():
            seen=[]
            async def generate(prompt):
                seen.append(prompt)
                return '2,1'
            prefix=self.root/'chain-brain'
            bridge=BrainBridge(prefix=prefix,generate=generate,card_db=self.database,combo_knowledge=load_knowledge(self.directory,self.database))
            question=self.question(kind='sort_chain',option='1;寝室\n2;天风',ordering_card=f'1;{CHAMBER};0;4;0\n2;{LORPAR};0;4;1')
            Path(str(prefix)+'.q').write_text('\n'.join(f'{k}={line}' for k,v in question.items() for line in v.splitlines()),encoding='utf-8')
            await bridge._tick()
            self.assertEqual(Path(str(prefix)+'.a').read_text(),'id=1\nanswer=2,1\n')
            self.assertIn('dragonmaid-basic/chamber-sheou',seen[0])
            self.assertIn('结算顺序相反',seen[0])
            self.assertEqual(bridge.stats.knowledge_injected,1)
        asyncio.run(scenario())

    def test_budget_and_recipe_limits_are_enforced(self):
        book = load_knowledge(self.directory, self.database, max_recipes=1, max_chars=700)
        context, selected = book.render(self.question())
        self.assertLessEqual(len(context), 700)
        self.assertLessEqual(len(selected), 1)
        self.assertTrue(context)

    def test_wrong_database_hash_disables_profile(self):
        self.profile["card_database_sha256"] = "0" * 64
        self.write_profile()
        self.assertIsNone(load_knowledge(self.directory, self.database))

    def test_wrong_card_fingerprint_or_name_disables_profile(self):
        original = copy.deepcopy(self.profile)
        for field, value in (("fingerprint", "0" * 64), ("name", "错误卡名")):
            self.profile = copy.deepcopy(original)
            self.profile["cards"]["chamber"][field] = value
            self.write_profile()
            self.assertIsNone(load_knowledge(self.directory, self.database))

    def test_disabled_profile_or_unavailable_database_is_not_loaded(self):
        self.profile["enabled"] = False
        self.write_profile()
        self.assertIsNone(load_knowledge(self.directory, self.database))
        self.assertIsNone(load_knowledge(self.directory, None))

    def test_bad_profile_does_not_prevent_valid_profile_loading(self):
        (self.directory / "broken.json").write_text('{"not":"knowledge"}', encoding="utf-8")
        self.assertEqual(len(load_knowledge(self.directory, self.database).recipes), 8)

    def test_graveyard_text_route_uses_visible_cards_not_a_zone_count(self):
        from test_combo_routes import board
        book = load_knowledge(self.directory, self.database)
        raw = self.question(phase="512", hand=f"{CHAMBER};寝室", grave_mine="57416183")
        self.assertEqual(book.render(raw), ("", ()))
        state = board(phase=512, hand=["chamber"], grave=["tidying"])
        question = state.question(raw)
        self.assertEqual(question["grave_mine"], "1")
        self.assertIn("dragonmaid-basic/tidying-recover", book.render(question)[1])
        state.data["players"][0]["zones"]["grave"][0].update(known=False, code=0)
        self.assertEqual(book.render(state.question(raw)), ("", ()))
        raw["state"] = "invalid"
        raw["grave_mine"] = "57416183;整理"
        self.assertEqual(book.render(raw), ("", ()))

    def test_recovery_text_does_not_claim_a_missing_enabler(self):
        book = load_knowledge(self.directory, self.database)
        self.assertEqual(book.render(self.question(phase="512", hand=f"{CHAMBER};寝室")), ("", ()))
        self.assertEqual(book.render(self.question(phase="512", hand="76782778;地慈")), ("", ()))

    def test_invalid_references_duplicate_ids_and_boolean_priority_are_rejected(self):
        for mutation in ("reference", "id", "priority", "unknown", "card_code"):
            document = copy.deepcopy(self.profile)
            if mutation == "reference": document["recipes"][0]["uses"].append("unknown")
            elif mutation == "id": document["recipes"][1]["id"] = document["recipes"][0]["id"]
            elif mutation == "priority": document["recipes"][0]["priority"] = True
            elif mutation == "unknown": document["execute"] = "anything"
            else: document["cards"]["lorpar"]["code"] = CHAMBER
            with self.assertRaises(ValueError):
                validate_document(document)

    def test_duplicate_json_keys_and_oversized_files_are_rejected(self):
        path = self.directory / "bad.json"
        path.write_bytes(b"\xef\xbb\xbf" + json.dumps(self.profile).encode("utf-8"))
        self.assertEqual(read_document(path)["id"], self.profile["id"])
        for value in ('{"id":"one","id":"two"}', " " * (128 * 1024 + 1), "[" * 2000 + "0" + "]" * 2000):
            path.write_text(value, encoding="utf-8")
            with self.assertRaises(ValueError):
                read_document(path)

    def test_bridge_injects_context_and_records_evidence(self):
        async def scenario():
            prompts = []
            async def generate(prompt):
                prompts.append(prompt)
                return "1"
            prefix = self.root / "brain"
            bridge = BrainBridge(prefix=prefix, generate=generate, card_db=self.database, combo_knowledge=load_knowledge(self.directory, self.database))
            question = self.question()
            Path(str(prefix) + ".q").write_text("\n".join(f"{key}={line}" for key, value in question.items() for line in value.splitlines()), encoding="utf-8")
            await bridge._tick()
            self.assertEqual(Path(str(prefix) + ".a").read_text(encoding="utf-8"), "id=1\nanswer=1\n")
            self.assertIn("dragonmaid-basic/chamber-sheou", prompts[0])
            self.assertEqual(bridge.stats.knowledge_injected, 1)
            self.assertEqual(bridge.history()[0]["combo_recipe_ids"][0], "dragonmaid-basic/chamber-sheou")
            self.assertTrue(bridge.history()[0]["combo_revision"])
        asyncio.run(scenario())

    def test_knowledge_does_not_bypass_legal_candidate_validation(self):
        async def scenario():
            async def generate(prompt):
                return "999"
            prefix = self.root / "invalid-answer"
            bridge = BrainBridge(prefix=prefix, generate=generate, card_db=self.database, combo_knowledge=load_knowledge(self.directory, self.database))
            question = self.question()
            Path(str(prefix) + ".q").write_text("\n".join(f"{key}={line}" for key, value in question.items() for line in value.splitlines()), encoding="utf-8")
            await bridge._tick()
            self.assertFalse(Path(str(prefix) + ".a").exists())
            self.assertEqual(bridge.stats.failed, 1)
            self.assertEqual(bridge.stats.answered, 0)
        asyncio.run(scenario())


if __name__ == "__main__":
    unittest.main()
