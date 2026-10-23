"""Offline fixtures follow https://ygocdb.com/api (CID-keyed cards.json)."""
import asyncio
from contextlib import closing
import hashlib
import io
import json
import os
from pathlib import Path
import sqlite3
import sys
import threading
import time
import zipfile

import pytest

pytest.importorskip("maibot_sdk")
from test_plugin_lifecycle import make_plugin


@pytest.fixture
def plugin(tmp_path):
    return make_plugin(tmp_path / "data", {"plugin": {"enabled": True, "config_version": "1.9.0"},
        "webui": {"enabled": False}, "card_pool": {"auto_update": False}})


def cards(count=2, suffix=""):
    return {str(cid): {"id": cid, "cn_name": f"新卡{cid}{suffix}", "jp_name": f"新しい{cid}", "en_name": f"New card {cid}",
        "text": {"desc": f"卡文{suffix}", "pdesc": "灵摆效果"},
        "data": {"ot": 11, "type": 0x1000021, "atk": 2500, "def": 2000,
                 "level": (4 << 24) | 7, "race": 8192, "attribute": 32}}
        for cid in range(1, count + 1)}


def response(data):
    raw = json.dumps(data, ensure_ascii=False).encode()
    digest = hashlib.md5(raw, usedforsecurity=False).hexdigest()
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("cards.json", raw)
    return digest, out.getvalue()


def source(updater, data):
    digest, zipped = response(data)
    calls = []
    def fetch(url, **kwargs):
        calls.append(url)
        return digest.encode() if url.endswith(".md5") else zipped
    updater.fetch = fetch
    return calls


def test_build_validate_publish_restart_and_skip_unchanged(plugin):
    instance, _ = plugin
    updater = instance._card_pool_updater()
    calls = source(updater, cards())
    prepared = updater.prepare(threading.Event())
    assert updater.active_path is None  # Downloading/building cannot activate the pool.
    result = updater.publish(prepared)
    assert result["updated"] and result["count"] == 2
    assert len(calls) == 2
    with closing(sqlite3.connect(updater.active_path)) as connection:
        assert connection.execute("SELECT name,pdesc FROM texts WHERE id=1").fetchone() == ("新卡1", "灵摆效果")
    loaded = type(updater)(updater.directory, updater.endpoint, fetch=updater.fetch)
    assert loaded.active_path == updater.active_path
    unchanged = loaded.publish(loaded.prepare(threading.Event()))
    assert not unchanged["updated"] and len(calls) == 3
    assert unchanged["updated_at"] == result["updated_at"]


def test_md5_checks_json_not_zip_and_refuses_damage(plugin):
    instance, _ = plugin
    updater = instance._card_pool_updater()
    source(updater, cards())
    updater.publish(updater.prepare(threading.Event()))
    old_pointer = updater.state_file.read_bytes()
    digest, zipped = response(cards(suffix="新版"))
    wrong_digest = hashlib.md5(zipped, usedforsecurity=False).hexdigest()
    updater.fetch = lambda url, **kwargs: wrong_digest.encode() if url.endswith(".md5") else zipped
    with pytest.raises(ValueError, match="MD5 校验失败"):
        updater.prepare(threading.Event())
    assert updater.state_file.read_bytes() == old_pointer
    assert not list(updater.directory.glob("build-*.tmp"))


def test_live_api_json_quoted_checksum_and_plain_mirror_are_equivalent(plugin):
    updater = plugin[0]._card_pool_updater()
    digest, zipped = response(cards())
    updater.fetch = lambda url, **kwargs: json.dumps(digest.upper()).encode() if url.endswith(".md5") else zipped
    first = updater.publish(updater.prepare(threading.Event()))
    assert first["md5"] == digest
    updater.fetch = lambda url, **kwargs: digest.encode() if url.endswith(".md5") else pytest.fail("Unchanged pool must not redownload")
    assert not updater.publish(updater.prepare(threading.Event()))["updated"]


def test_live_archive_reference_only_entries_are_counted_and_excluded(plugin):
    updater = plugin[0]._card_pool_updater()
    data = cards()
    data["5297"] = {"cid": 5297, "id": 0, "jp_name": "遺言の札", "en_name": "Card of Last Will",
                    "text": {"types": "", "desc": "", "pdesc": ""}}
    source(updater, data)
    state = updater.publish(updater.prepare(threading.Event()))
    assert state["count"] == 2 and state["skipped"] == 1
    assert updater.publish(updater.prepare(threading.Event()))["skipped"] == 1


@pytest.mark.parametrize("bad", [{}, {"x": {"id": 1}}, {"x": {"id": 0, "data": {}, "text": {}}},
    {"x": {"id": 1, "cn_name": "X", "text": {}, "data": {"type": "怪兽"}}}])
def test_invalid_dataset_never_activates(plugin, bad):
    updater = plugin[0]._card_pool_updater()
    source(updater, bad)
    with pytest.raises(ValueError):
        updater.prepare(threading.Event())
    assert updater.active_path is None and not updater.state_file.exists()


def test_zip_path_and_duplicate_member_are_rejected_without_extraction(plugin):
    updater = plugin[0]._card_pool_updater()
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        archive.writestr("../../cards.json", "{}")
    updater.fetch = lambda url, **kwargs: b"0" * 32 if url.endswith(".md5") else out.getvalue()
    with pytest.raises(ValueError, match="cards.json"):
        updater.prepare(threading.Event())
    assert not updater.directory.exists()


def test_retains_previous_version_and_rejects_large_shrink(plugin):
    updater = plugin[0]._card_pool_updater()
    source(updater, cards(20))
    updater.publish(updater.prepare(threading.Event()))
    old = updater.active_path
    source(updater, cards(20, "v2"))
    updater.publish(updater.prepare(threading.Event()))
    assert old.is_file() and updater.state["previous_file"] == old.name
    latest = updater.active_path
    source(updater, cards(2))
    with pytest.raises(ValueError, match="减少超过"):
        updater.prepare(threading.Event())
    assert updater.active_path == latest


def test_rejects_invalid_pointer_and_source(plugin):
    updater = plugin[0]._card_pool_updater()
    updater.directory.mkdir(parents=True)
    updater.state_file.write_text(json.dumps({"file": "../cards.cdb"}))
    reloaded = type(updater)(updater.directory)
    assert reloaded.active_path is None
    with pytest.raises(ValueError, match="HTTPS"):
        type(updater)(updater.directory, "http://example.com")
    with pytest.raises(ValueError, match="HTTPS"):
        type(updater)(updater.directory, "https://example.com?query=1")


def test_repairs_corrupt_snapshot_and_prunes_only_old_managed_files(plugin):
    updater = plugin[0]._card_pool_updater()
    source(updater, cards())
    updater.publish(updater.prepare(threading.Event()))
    corrupt = updater.active_path
    corrupt.write_bytes(b"damaged sqlite")
    prepared = updater.prepare(threading.Event())
    assert prepared.temporary is not None
    updater.publish(prepared)
    assert updater.active_path != corrupt
    for suffix in ("v2", "v3"):
        source(updater, cards(suffix=suffix))
        updater.publish(updater.prepare(threading.Event()))
    old = time.time() - 90000
    unrelated = updater.directory / "do-not-delete.cdb"
    unrelated.write_text("outside managed snapshots")
    os.utime(unrelated, (old, old))
    for path in updater.directory.glob("pool-*.cdb"):
        os.utime(path, (old, old))
    updater._prune_snapshots()
    assert unrelated.exists()
    assert {p.name for p in updater.directory.glob("pool-*.cdb")} == {updater.state["file"], updater.state["previous_file"]}


def test_duplicate_card_ids_and_decompression_limit_fail_safely(plugin, monkeypatch):
    updater = plugin[0]._card_pool_updater()
    data = cards()
    data["2"]["id"] = 1
    source(updater, data)
    with pytest.raises(ValueError, match="重复卡号"):
        updater.prepare(threading.Event())
    source(updater, cards())
    monkeypatch.setattr(sys.modules[type(updater).__module__], "MAX_JSON", 10)
    with pytest.raises(ValueError, match="解压体积"):
        updater.prepare(threading.Event())
    assert not updater.state_file.exists()


async def test_update_switches_only_reference_catalog_and_clears_stale_search(plugin):
    instance, _ = plugin
    original_path = instance._resolve_cards_cdb()
    original_db = instance._card_db
    updater = instance._card_pool_updater()
    source(updater, cards())
    instance._ocg_state()
    instance._ocg_searches[("s", "u")] = ("old", 1, [])
    result = await instance._request_card_pool_update()
    assert result["success"] and result["updated"]
    assert instance._resolve_cards_cdb() == original_path and instance._card_db is original_db
    assert not instance._ocg_searches
    found = await instance.search_card("新卡1")
    assert found["success"] and found["source"] == "自动更新资料卡池"
    assert "灵摆效果" in found["content"]
    assert (await instance.search_card("New card 1"))["success"]
    status = await instance.tool_card_pool_status()
    assert status["count"] == 2 and "客户端配套脚本" in status["content"]


async def test_failure_preserves_working_pool_and_persists_status(plugin):
    instance, _ = plugin
    updater = instance._card_pool_updater()
    source(updater, cards())
    assert (await instance._request_card_pool_update())["success"]
    old = updater.active_path
    def offline(*args, **kwargs):
        raise OSError("offline fixture")
    updater.fetch = offline
    result = await instance._request_card_pool_update()
    assert not result["success"] and updater.active_path == old
    assert (await instance.search_card("新卡1"))["success"]
    assert "offline fixture" in (await instance.tool_card_pool_status())["last_error"]
    reloaded = type(updater)(updater.directory)
    assert reloaded.active_path == old and reloaded.state["last_error"]


async def test_concurrent_requests_share_one_download(plugin):
    instance, _ = plugin
    updater = instance._card_pool_updater()
    calls = source(updater, cards())
    results = await asyncio.gather(*(instance._request_card_pool_update() for _ in range(4)))
    assert all(result["success"] for result in results) and len(calls) == 2


async def test_unload_cancels_blocked_download_and_cannot_publish_late(plugin):
    instance, _ = plugin
    updater = instance._card_pool_updater()
    started, release = threading.Event(), threading.Event()
    digest, zipped = response(cards())
    def slow(url, **kwargs):
        if url.endswith(".md5"):
            started.set()
            release.wait(timeout=5)
            return digest.encode()
        return zipped
    updater.fetch = slow
    task = asyncio.create_task(instance._request_card_pool_update())
    try:
        assert await asyncio.to_thread(started.wait, 2)
        await asyncio.wait_for(instance._stop_card_pool_updates(), .5)
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        await asyncio.sleep(.05)
        assert updater.active_path is None and not updater.state_file.exists()
    finally:
        release.set()


async def test_scheduler_defaults_permissions_commands_and_stops_on_reload(plugin, monkeypatch):
    instance, context = plugin
    assert instance.config.card_pool.interval_hours == 12
    monkeypatch.delenv("MAIPLAYYGO_NO_POOL_FETCH", raising=False)
    instance.config.card_pool.auto_update = True
    await instance._restart_card_pool_updates()
    timer = instance._card_pool_loop_task
    assert timer is not None and not timer.done()
    instance.config.card_pool.auto_update = False
    await instance._restart_card_pool_updates()
    assert timer.done() and instance._card_pool_loop_task is None
    components = {item["name"]: item for item in instance.get_components()}
    assert components["ygo_cmd_card_pool_update"]["metadata"]["permission"] == "operator"
    assert components["ygo_card_pool_status"]["type"] == "TOOL"
    source(instance._card_pool_updater(), cards())
    await instance.cmd_card_pool_update(stream_id="s")
    assert "共 2 张" in context.send.messages[-1]
    await instance.cmd_card_pool_status(stream_id="s")
    assert "已同步：2 张" in context.send.messages[-1]


async def test_cancel_after_worker_build_cleans_up_unpublished_file(plugin, monkeypatch):
    instance, _ = plugin
    updater = instance._card_pool_updater()
    source(updater, cards())
    prepared = updater.prepare(threading.Event())
    started, release = threading.Event(), threading.Event()
    def build_late(*args, **kwargs):
        started.set()
        release.wait(timeout=5)
        return prepared
    monkeypatch.setattr(updater, "prepare", build_late)
    task = asyncio.create_task(instance._request_card_pool_update())
    try:
        assert await asyncio.to_thread(started.wait, 2)
        await instance._stop_card_pool_updates()
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        for _ in range(50):
            if not prepared.temporary.exists():
                break
            await asyncio.sleep(.01)
        assert not prepared.temporary.exists() and not updater.state_file.exists()
    finally:
        release.set()
