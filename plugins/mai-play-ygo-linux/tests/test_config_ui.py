"""配置页必须使用真实 SDK 导出，同时保持旧配置可读和写回路径不变。"""
import importlib.util
import asyncio
from pathlib import Path
import sys
import tomllib

import pytest

from maibot_sdk.config import generate_plugin_config_schema


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("ygo_config_ui_tests", ROOT / "plugin.py", submodule_search_locations=[str(ROOT)])
plugin = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = plugin
SPEC.loader.exec_module(plugin)


def test_tabs_cover_each_real_config_section_once():
    schema = plugin.MaiPlayYgo.build_config_schema(plugin_id="mai-play-ygo-linux", plugin_version="test")
    assert schema["plugin_id"] == "mai-play-ygo-linux"
    assert schema["plugin_info"]["version"] == "test"
    names = [name for tab in schema["layout"]["tabs"] for name in tab["sections"]]
    assert schema["layout"]["type"] == "tabs"
    assert len(names) == len(set(names)) == len(schema["sections"])
    assert set(names) == set(plugin.MaiPlayYgoConfig.model_fields)
    assert all(key == section["name"] for key, section in schema["sections"].items())


def test_all_visible_fields_have_labels_and_rendered_help():
    schema = plugin.MaiPlayYgo.build_config_schema()
    for section in schema["sections"].values():
        for name, field in section["fields"].items():
            if field["hidden"]:
                continue
            assert field["label"] != name
            assert field["hint"] and field["hint"] == field["description"]
    assert "宿主任务名" in schema["sections"]["llm"]["fields"]["decision_model"]["hint"]


def test_export_keeps_defaults_types_and_hidden_legacy_keys():
    raw = generate_plugin_config_schema(plugin.MaiPlayYgoConfig)
    improved = plugin.MaiPlayYgo.build_config_schema()
    for name, section in raw["sections"].items():
        assert set(section["fields"]) == set(improved["sections"][name]["fields"])
        for key, field in section["fields"].items():
            after = improved["sections"][name]["fields"][key]
            assert (after["default"], after["type"], after["required"]) == (field["default"], field["type"], field["required"])
    assert improved["sections"]["duel"]["fields"]["max_concurrent_rooms"]["hidden"]
    assert improved["sections"]["plugin"]["fields"]["config_version"]["hidden"]
    assert raw["sections"]["llm"]["fields"]["decision_model"]["hint"] is None


def test_secrets_templates_and_advanced_sections_use_correct_controls():
    schema = plugin.MaiPlayYgo.build_config_schema()["sections"]
    for section, name in [("webui", "api_key"), ("remote", "password"), ("llm", "decision_api_key")]:
        assert schema[section]["fields"][name]["ui_type"] == "password"
    for name in ["summary_prompt", "open_message"]:
        assert schema["duel"]["fields"][name]["ui_type"] == "textarea"
        assert schema["duel"]["fields"][name]["rows"] >= 4
    assert schema["duel"]["fields"]["taunt_lines"]["ui_type"] == "list"
    assert schema["paths"]["collapsed"] and schema["training"]["collapsed"]


def test_old_config_values_round_trip_without_migration():
    original = {"plugin": {"enabled": True, "config_version": "1.9.0"},
                "duel": {"brain_idle_choice": True, "brain_enabled": False, "inject_to_planner": True, "listen_port": 17920},
                "remote": {"enabled": True, "password": "synthetic-room"},
                "llm": {"decision_model": "custom_task", "decision_style": "激进", "decision_timeout_ms": 8000},
                "webui": {"api_key": "synthetic-key"}}
    before = plugin.MaiPlayYgoConfig.model_validate(original).model_dump()
    instance = plugin.create_plugin()
    instance.get_webui_config_schema()
    after = plugin.MaiPlayYgoConfig.model_validate(before).model_dump()
    assert before == after
    for name, values in original.items():
        assert all(after[name][k] == value for k, value in values.items())


def test_supported_style_aliases_remain_selectable_and_schema_is_fresh():
    schema = plugin.MaiPlayYgo.build_config_schema()
    choices = schema["sections"]["llm"]["fields"]["decision_style"]["choices"]
    assert {"保守", "平常", "激进", "conservative", "normal", "aggressive"} <= set(choices)
    schema["sections"]["duel"]["fields"]["bot_name"]["label"] = "mutated"
    assert plugin.MaiPlayYgo.build_config_schema()["sections"]["duel"]["fields"]["bot_name"]["label"] == "游戏内昵称"


def test_decision_memory_defaults_and_example_remain_opt_in():
    old = plugin.MaiPlayYgoConfig.model_validate({"llm": {"decision_model": "existing-task"}})
    example = tomllib.loads((ROOT / "config.toml.example").read_text(encoding="utf-8"))
    fields = plugin.MaiPlayYgo.build_config_schema()["sections"]["llm"]["fields"]
    for name in ("decision_feedback_enabled", "decision_plan_enabled"):
        assert getattr(old.llm, name) is False
        assert example["llm"][name] is False
        assert fields[name]["default"] is False
        assert not fields[name]["hidden"]
        assert "默认关闭" in fields[name]["hint"]
    assert "不等于" in fields["decision_feedback_enabled"]["hint"]
    assert "不是永久记忆或模型训练" in fields["decision_plan_enabled"]["hint"]


@pytest.mark.parametrize("feedback,plan", [(False, False), (True, False), (False, True), (True, True)])
def test_decision_memory_switches_round_trip_independently(feedback, plan):
    config = plugin.MaiPlayYgoConfig.model_validate({"llm": {
        "decision_feedback_enabled": feedback,
        "decision_plan_enabled": plan,
        "decision_timeout_ms": 8000,
    }})
    restored = plugin.MaiPlayYgoConfig.model_validate(config.model_dump())
    assert restored.llm.decision_feedback_enabled is feedback
    assert restored.llm.decision_plan_enabled is plan
    assert restored.llm.decision_timeout_ms == 8000
    assert restored.combo_knowledge.protect_core_monsters is True


@pytest.mark.parametrize("feedback,plan", [(True, False), (False, True)])
def test_room_brain_receives_memory_switches(tmp_path, monkeypatch, feedback, plan):
    from test_plugin_lifecycle import FakeContext

    captured = {}

    class CapturingBridge:
        style = "normal"

        def __init__(self, **kwargs):
            captured.update(kwargs)

        async def run(self):
            await asyncio.Event().wait()

    async def no_warmup(_stream_id):
        return None

    async def exercise():
        instance = plugin.create_plugin()
        instance._set_context(FakeContext(tmp_path))
        instance.set_plugin_config({
            "plugin": {"config_version": plugin.MaiPlayYgoConfig().plugin.config_version},
            "llm": {"decision_feedback_enabled": feedback, "decision_plan_enabled": plan,
                    "deck_preview_enabled": False},
            "combo_knowledge": {"enabled": False},
        })
        monkeypatch.setattr(plugin, "BrainBridge", CapturingBridge)
        monkeypatch.setattr(instance, "_warmup_brain", no_warmup)
        try:
            assert await instance._start_room_brain("test-memory-room") is not None
            assert captured["decision_feedback_enabled"] is feedback
            assert captured["decision_plan_enabled"] is plan
            assert captured["protect_core_monsters"] is True
        finally:
            entry = instance._brains.pop("test-memory-room", None)
            if entry is not None:
                entry[1].cancel()
                await asyncio.gather(entry[1], return_exceptions=True)

    asyncio.run(exercise())
