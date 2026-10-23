"""OCG port contracts using the real MaiBot SDK and synthetic card resources."""
import asyncio
import base64
import importlib.util
import io
import json
from pathlib import Path
import re
import sqlite3
import sys
from types import SimpleNamespace

import pytest
from PIL import Image

pytest.importorskip("maibot_sdk")

from test_plugin_lifecycle import make_cards_cdb, make_plugin


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("ocg_catalog_test", ROOT / "ocg_catalog.py")
catalog_module = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(catalog_module)


@pytest.fixture
def plugin(tmp_path):
    cdb = make_cards_cdb(tmp_path / "cards.cdb", list(range(1, 14)))
    with sqlite3.connect(cdb) as connection:
        connection.execute("UPDATE texts SET name='青眼白龙',desc='传说中的龙' WHERE id=1")
        connection.execute("UPDATE texts SET name='幻影骑士团 无声靴' WHERE id=2")
    instance, context = make_plugin(tmp_path / "data", {
        "plugin": {"enabled": True, "config_version": "1.9.0"},
        "paths": {"cards_cdb": str(cdb), "ygopro_dir": str(tmp_path), "card_art_dir": str(tmp_path / "art")},
        "ocg": {"random_cd": 0, "guess_cd": 0,"legacy_qq":False}, "webui": {"enabled": False},
    })
    return instance, context


def test_catalog_alias_parameterization_paging_and_readonly(plugin):
    instance, _ = plugin
    catalog = instance._ocg_catalog()
    assert catalog.search("无语靴")["cards"][0]["id"] == 2
    assert catalog.search("青眼白龙")["cards"][0]["id"] == 1
    assert catalog.search("1")["cards"][0]["id"] == 1
    assert catalog.search("' OR 1=1 --")["total"] == 0
    assert catalog.search("%")["total"] == 0
    result = catalog.search("测试卡", 2)
    assert result["total"] == 11 and result["pages"] == 3 and len(result["cards"]) == 5
    with pytest.raises(ValueError):
        catalog.search("青眼", 0)
    with catalog._connection() as connection:
        with pytest.raises(sqlite3.OperationalError):
            connection.execute("DELETE FROM texts")


def test_daily_persists_china_date_and_state_outside_source(plugin):
    instance, context = plugin
    catalog = instance._ocg_catalog()
    first = catalog.daily("qq:alice", "2026-10-23")
    fresh = catalog_module.OcgCatalog(catalog.cdb, catalog.data_dir, ROOT / "ocg_nicknames.json")
    assert fresh.daily("qq:alice", "2026-10-23") == first
    assert fresh.daily("qq:alice", "2026-10-24")["date"] == "2026-10-24"
    assert catalog.state_path.is_relative_to(context.paths.data_dir)
    assert catalog_module.SHANGHAI.utcoffset(None).total_seconds() == 8 * 3600


def test_sdk_registers_unique_tools_types_and_protected_admin(plugin):
    instance, _ = plugin
    components = instance.get_components()
    names = [c["name"] for c in components]
    assert len(names) == len(set(names))
    tools = {c["name"]: c for c in components if c["type"] == "TOOL"}
    assert {"ygo_card_search", "ygo_card_image", "ygo_ocg", "ygo_duel_start"} <= tools.keys()
    tool = tools["ygo_ocg"]
    schema = instance.tool_ocg.__maibot_component_info__.get_parameters_schema()
    assert schema["properties"]["operation"]["enum"] == instance.tool_ocg.__globals__["OPERATIONS"]
    assert schema["properties"]["page"]["type"] == "integer"
    assert tool["metadata"]["visibility"] == "visible"
    admin = next(c for c in components if c["name"] == "ygo_cmd_ocg_admin")
    assert admin["metadata"]["permission"] == "operator"
    pattern = next(c for c in components if c["name"] == "ygo_cmd_ocg")["metadata"]["command_pattern"]
    for command in ("/查卡 青眼白龙", "查卡 青眼白龙 2", "/CK 1", "/随机一卡", "/猜卡提示", "/卡组查卡 2 龙", "/查卡价 青眼", "/下一页"):
        assert re.fullmatch(pattern, command)
    for text in ("我想查卡 青眼白龙", "/查卡青眼白龙", "/开房", "/加卡组 foo", "/抽卡功能 off"):
        assert not re.fullmatch(pattern, text)


async def test_native_lookup_offline_and_decode_type_bits(plugin, monkeypatch):
    instance, _ = plugin
    async def no_network(*args):
        pytest.fail("Local lookup should not use the network")
    monkeypatch.setattr(instance, "_ocg_json", no_network)
    result = await instance.search_card("1")
    assert result["success"] and result["results"][0]["name"] == "青眼白龙"
    assert "青眼白龙" in result["content"]
    wiki = sys.modules[type(instance).__module__ + ".wiki"]
    assert wiki.decode_type(0x4000001) == ["怪兽", "连接"]
    assert "通常" in wiki.decode_type(0x11)
    assert "效果" in wiki.decode_type(0x21)
    assert wiki.decode_race(0x2000000) == "幻想魔"
    assert "★★★★" in wiki.format_card_info({"data": {"type": 1, "level": (8 << 24) | 4}})


async def test_query_pages_modes_and_selection_are_per_caller(plugin, monkeypatch):
    instance, context = plugin
    monkeypatch.setattr(instance, "_ocg_image", empty_image)
    await instance.cmd_ocg(text="/查卡 测试卡", stream_id="s", user_id="a")
    assert "第 1/3 页" in context.send.messages[-1]
    await instance.cmd_ocg(text="/下一页", stream_id="s", user_id="b")
    assert "请先" in context.send.messages[-1]
    await instance.cmd_ocg(text="/下一页", stream_id="s", user_id="a")
    assert "第 2/3 页" in context.send.messages[-1]
    await instance.cmd_ocg(text="/查卡方式 2", stream_id="s", user_id="a")
    await instance.cmd_ocg(text="/查卡 青眼", stream_id="s", user_id="a")
    assert "传说中的龙" not in context.send.messages[-1]
    await instance.cmd_ocg(text="/选卡 1", stream_id="s", user_id="a")
    assert "传说中的龙" in context.send.messages[-1]


async def empty_image(*args):
    return ""


async def test_cooldowns_shared_by_tool_and_command_and_preferences_persist(plugin):
    instance, context = plugin
    await instance.cmd_ocg_admin(text="/抽卡cd 120", stream_id="s")
    results = await asyncio.gather(*(instance.tool_ocg("random", stream_id="s", user_id="a") for _ in range(2)))
    assert sum(r["success"] for r in results) == 1
    await instance.cmd_ocg(text="/随机一卡", stream_id="s", user_id="a")
    assert "冷却" in context.send.messages[-1]
    assert (await instance.tool_ocg("random", stream_id="t", user_id="a"))["success"]
    await instance.cmd_ocg_admin(text="/抽卡功能 off", stream_id="s")
    assert not (await instance.tool_ocg("random", stream_id="s", user_id="b"))["success"]
    instance._ocg_catalog_instance = None
    assert not (await instance.tool_ocg("random", stream_id="s", user_id="b"))["success"]
    assert not (await instance.tool_ocg("daily"))["success"]


def puzzle_image():
    out = io.BytesIO()
    Image.new("RGB", (421, 614), "blue").save(out, format="PNG")
    return base64.b64encode(out.getvalue()).decode()


async def setup_guess(instance, monkeypatch):
    monkeypatch.setattr(instance._ocg_catalog(), "random_card", lambda: instance._ocg_catalog().search("1")["cards"][0])
    async def image(*args):
        return puzzle_image()
    monkeypatch.setattr(instance, "_ocg_image", image)
    return await instance.tool_ocg("guess", stream_id="s", user_id="a")


async def test_guess_hides_answers_has_three_attempts_and_cleans_up(plugin, monkeypatch):
    instance, context = plugin
    try:
        result = await setup_guess(instance, monkeypatch)
        assert result["success"] and len(context.send.images) == 1
        assert "青眼" not in json.dumps(result, ensure_ascii=False) and "card_id" not in result
        assert not (await instance.tool_ocg("guess", stream_id="s", user_id="a"))["success"]
        assert not (await instance.tool_ocg("answer", "1", stream_id="t", user_id="a"))["success"]
        assert not (await instance.tool_ocg("answer", "1", stream_id="s", user_id="b"))["success"]
        hint = await instance.tool_ocg("answer", "提示", stream_id="s", user_id="a")
        assert hint["remaining"] == 3 and "青眼" not in hint["content"]
        for remaining in (2, 1):
            answer = await instance.tool_ocg("answer", "wrong", stream_id="s", user_id="a")
            assert answer["remaining"] == remaining
        answer = await instance.tool_ocg("answer", "wrong", stream_id="s", user_id="a")
        assert answer["finished"] and answer["card_id"] == 1
        assert not instance._ocg_rounds and not instance._ocg_timers
        await setup_guess(instance, monkeypatch)
        assert (await instance.tool_ocg("answer", "青眼白龙", stream_id="s", user_id="a"))["correct"]
    finally:
        await instance._ocg_shutdown()


async def test_guess_timeout_and_unload_cancel_tasks(plugin, monkeypatch):
    instance, context = plugin
    try:
        await setup_guess(instance, monkeypatch)
        key, round_ = next(iter(instance._ocg_rounds.items()))
        task = instance._ocg_timers[key]
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        round_.deadline = 0
        await instance._ocg_expire(key, round_)
        assert "猜卡超时" in context.send.messages[-1]
        await setup_guess(instance, monkeypatch)
        task = next(iter(instance._ocg_timers.values()))
        await instance.on_unload()
        assert task.done() and not instance._ocg_timers and not instance._ocg_rounds
    finally:
        await instance._ocg_shutdown()


async def test_guess_without_image_or_failed_send_does_not_create_round(plugin, monkeypatch):
    instance, context = plugin
    monkeypatch.setattr(instance, "_ocg_image", empty_image)
    assert not (await instance.tool_ocg("guess", stream_id="s", user_id="a"))["success"]
    assert not instance._ocg_rounds
    async def failed_send(*args):
        return False
    monkeypatch.setattr(context.send, "image", failed_send)
    result = await setup_guess(instance, monkeypatch)
    assert not result["success"] and not instance._ocg_rounds


async def test_shutdown_while_guess_download_is_pending_cannot_resurrect_round(plugin, monkeypatch):
    instance, _ = plugin
    started, release = asyncio.Event(), asyncio.Event()
    async def pending_image(*args):
        started.set()
        await release.wait()
        return puzzle_image()
    monkeypatch.setattr(instance, "_ocg_image", pending_image)
    task = asyncio.create_task(instance.tool_ocg("guess", stream_id="s", user_id="a"))
    await started.wait()
    await instance._ocg_shutdown()
    release.set()
    result = await task
    assert not result["success"] and not instance._ocg_rounds and not instance._ocg_timers


async def test_missing_local_database_uses_all_online_pages(plugin, monkeypatch):
    instance, _ = plugin
    wiki = sys.modules[type(instance).__module__ + ".wiki"]
    cards = [{"id": i, "cn_name": f"online{i}"} for i in range(12)]
    async def online(*args):
        return cards
    monkeypatch.setattr(wiki.YugiohWikiTools, "_search_cards", online)
    instance.config.paths.cards_cdb = str(instance._resolve_cards_cdb().parent / "missing.cdb")
    result = await instance.search_card("online", 3)
    assert result["success"] and result["total"] == 12 and result["pages"] == 3
    assert [row["id"] for row in result["results"]] == [10, 11]
    assert not (await instance.search_card("online", 4))["success"]


def test_random_excludes_tokens_and_alternate_art_ids(plugin):
    instance, _ = plugin
    catalog = instance._ocg_catalog()
    with sqlite3.connect(catalog.cdb) as connection:
        connection.execute("UPDATE datas SET alias=1 WHERE id=12")
        connection.execute("UPDATE datas SET type=16385 WHERE id=13")
    selected = {catalog.random_card(str(i))["id"] for i in range(50)}
    assert 12 not in selected and 13 not in selected
    assert len(selected) > 1


async def test_external_parsing_errors_and_pie_render_fallback(plugin, monkeypatch):
    instance, context = plugin
    async def response(url, params):
        if "jihuanshe" in url:
            assert params["keyword"] == "青眼&白龙"
            return {"data": [{"number": "X-1", "rarity": "SR", "min_price": "1.50", "name_cn": "青眼"}], "total": 1, "current_page": 2, "last_page": 2}
        return [{"name": "<script>test</script>", "count": "30", "recent_time": "2026-10-22"}, {"name": "龙女仆", "count": 70}]
    monkeypatch.setattr(instance, "_ocg_json", response)
    price = await instance.tool_ocg("price", "青眼&白龙", 2)
    assert price["success"] and price["page"] == 2 and "1.50元" in price["content"] and price["queried_at"].endswith("+08:00")
    meta = await instance.tool_ocg("meta", stream_id="s")
    assert meta["success"] and meta["total"] == 100 and meta["results"][0]["share"] == .7
    assert "<script>" not in context.render.pages[-1]
    assert meta["image_sent"]
    context.render.fail = True
    meta = await instance.tool_ocg("meta", stream_id="s")
    assert meta["success"] and not meta["image_sent"] and "70.0%" in meta["content"]
    async def unavailable(*args):
        raise ValueError("服务不可用")
    monkeypatch.setattr(instance, "_ocg_json", unavailable)
    assert not (await instance.tool_ocg("price", "青眼"))["success"]


async def test_deck_link_uses_list_numbers_counts_and_card_details(plugin):
    instance, _ = plugin
    path = instance._ocg_catalog().data_dir / "deck.ydk"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#main\n1\n1\n2\n#extra\n3\n!side\n4\n", encoding="utf-8")
    # Internal deck ID deliberately differs from the public list number.
    stored = SimpleNamespace(deck_id=87, display_name="小蓝测试卡组", ydk_path=path)
    instance._deck_pool = SimpleNamespace(list_decks=lambda group: [stored])
    from duel.cards import CardDatabase
    instance._card_db = CardDatabase(instance._resolve_cards_cdb())
    try:
        result = await instance.tool_ocg("deck", deck_number=1)
        assert result["success"] and result["deck_number"] == 1
        assert "青眼白龙（1）×2" in result["content"] and len(result["results"]) == 4
        filtered = await instance.tool_ocg("deck", "白龙", deck_number=1)
        assert len(filtered["results"]) == 1 and "传说中的龙" in filtered["content"]
        assert not (await instance.tool_ocg("deck", deck_number=87))["success"]
    finally:
        instance._card_db.close()


async def test_banlist_uses_actual_duel_table_and_download_is_reference_only(plugin, monkeypatch):
    instance, context = plugin
    path = instance._resolve_cards_cdb().parent / "Data" / "lflist.conf"
    path.parent.mkdir()
    path.write_text("!OCG fixture\n1 1\n2 0\n!Other\n1 3\n", encoding="utf-8")
    result = await instance.tool_ocg("banlist", "1")
    assert result["success"] and "限制1" in result["content"] and result["banlist"] == "OCG fixture"
    module = sys.modules[type(instance).__module__ + ".ocgbot"]
    monkeypatch.setattr(module, "guarded_request", lambda *args, **kwargs: b"!New reference\n1 0\n")
    await instance.cmd_ocg_admin(text="/更新禁卡表", stream_id="s")
    assert (instance._ocg_catalog().data_dir / "lflist.reference.conf").is_file()
    assert "1 1" in path.read_text() and "参考副本" in context.send.messages[-1]
    monkeypatch.setattr(module, "guarded_request", lambda *args, **kwargs: b"<html>bad</html>")
    await instance.cmd_ocg_admin(text="/更新禁卡表", stream_id="s")
    assert "New reference" in (instance._ocg_catalog().data_dir / "lflist.reference.conf").read_text()


async def test_disable_and_invalid_inputs(plugin):
    instance, context = plugin
    instance.config.ocg.enabled = False
    assert not (await instance.tool_ocg("random", stream_id="s", user_id="a"))["success"]
    await instance.cmd_ocg(text="/查卡 1", stream_id="s", user_id="a")
    assert "关闭" in context.send.messages[-1]
    instance.config.ocg.enabled = True
    assert not (await instance.tool_ocg("invalid"))["success"]
    await instance.cmd_ocg_admin(text="/抽卡cd -1", stream_id="s")
    assert "0～86400" in context.send.messages[-1]
    assert not (await instance.search_card("测试卡", page=0))["success"]
    assert not (await instance.search_card("测试卡", page=100))["success"]


def test_price_and_meta_reject_bad_shapes_and_aggregate_other():
    with pytest.raises(ValueError):
        catalog_module.parse_prices({"error": "authentication required"})
    with pytest.raises(ValueError):
        catalog_module.parse_metagame({})
    with pytest.raises(ValueError):
        catalog_module.parse_metagame([])
    with pytest.raises(ValueError):
        catalog_module.parse_metagame([{"name": "bad", "count": -1}])
    data = catalog_module.parse_metagame([{"name": str(i), "count": i + 1} for i in range(15)])
    assert len(data["results"]) == 11
    assert data["results"][-1]["name"] == "其他"
    assert sum(row["count"] for row in data["results"]) == data["total"]
