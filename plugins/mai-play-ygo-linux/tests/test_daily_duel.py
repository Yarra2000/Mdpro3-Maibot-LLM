"""Computer-practice integration: no network, no group sends, real persisted records."""
import asyncio
import dataclasses
import importlib
import logging
import sys
import types
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock
from zoneinfo import ZoneInfo
import pytest

pkg=types.ModuleType('daily_ygo_test');pkg.__path__=[str(Path(__file__).resolve().parent.parent)]
sys.modules['daily_ygo_test']=pkg
m=importlib.import_module('daily_ygo_test.daily_duel')
from daily_ygo_test.duel.session import SessionConfig


@pytest.fixture
def host(tmp_path):
    h=m.DailyDuelTools()
    a=NS(deck_id=77,display_name='龙女仆',main_count=40,extra_count=15,windbot_deck='DoEveryThing')
    b=NS(deck_id=99,display_name='青眼',main_count=40,extra_count=15,windbot_deck='Blue-Eyes')
    h.ctx=NS(paths=NS(data_dir=tmp_path),send=NS(text=AsyncMock(),image=AsyncMock()))
    h.config=NS(daily_practice=NS(enabled=True,max_games_per_day=3,max_duration_seconds=600))
    h._duel_slot=None;h._rooms={};h._unloading=False;h._brains={};h._card_db=None
    h._logger=logging.getLogger('daily-test')
    h._deck_pool=NS(numbered_decks=lambda _: [(1,a),(2,b)],fixed_deck=lambda:None)
    h.training_runner=lambda:None;h._check_ready=lambda:''
    h._with_current_style=lambda deck:deck;h._pick_deck=lambda *_:(a,'');h._fallback_deck_style=lambda:'Blue-Eyes'
    h._prepare_remote_deck=lambda deck:tmp_path/(deck.display_name+'.ydk')
    return h


@pytest.mark.asyncio
async def test_busy_refuses_without_sending(host):
    host._duel_slot=object()
    r=await host.xiaolan_ygo('practice')
    assert not r['ok'] and r['busy']
    host.ctx.send.text.assert_not_called()


@pytest.mark.asyncio
async def test_numbers_are_list_positions(host):
    r=await host.xiaolan_ygo('decks')
    assert [x['number'] for x in r['decks']]==[1,2]
    assert 'deck_id' not in r['decks'][0]
    assert not (await host.xiaolan_ygo('practice',deck_number=77))['ok']
    assert not (await host.xiaolan_ygo('practice',deck_number=-1))['ok']
    assert not (await host.xiaolan_ygo('practice',deck_number=True))['ok']


@pytest.mark.asyncio
async def test_limit_and_restart_records_are_preserved(host):
    today=datetime.now(ZoneInfo('Asia/Shanghai')).date().isoformat()
    host._daily_write({'history':[{'day':today},{'day':today}],
                       'current':{'day':today,'status':'playing','run_id':'stale'}})
    status=await host.xiaolan_ygo('status')
    assert status['games_today']==3 and not status['ready']
    assert host._daily_read()['history'][-1]['status']=='interrupted'
    assert not (await host.xiaolan_ygo('practice'))['ok']


@pytest.mark.asyncio
async def test_shared_slot_and_user_fixed_deck(host):
    chosen=[]
    async def run(slot,deck,opponent,current):
        chosen.append((deck.display_name,opponent.display_name))
        try:await asyncio.Event().wait()
        finally:host._duel_slot=None
    host._run_daily_practice=run
    host._deck_pool.fixed_deck=lambda:host._deck_pool.numbered_decks('')[0][1]
    first=await host.xiaolan_ygo('practice',deck_number=2)
    second=await host.xiaolan_ygo('practice')
    assert first['started'] and not second['ok']
    await asyncio.sleep(0)
    assert chosen==[('龙女仆','青眼')]
    assert await host._yield_daily_practice()
    assert host._duel_slot is None
    host.ctx.send.text.assert_not_called()


@pytest.mark.asyncio
async def test_cancel_never_stops_someone_elses_duel(host):
    host._duel_slot=object();host._daily_slot=object()
    host._daily_task=NS(done=lambda:False,cancel=Mock())
    assert not (await host.xiaolan_ygo('cancel'))['cancelled']
    host._daily_task.cancel.assert_not_called()


@pytest.mark.asyncio
async def test_cancel_before_background_task_starts_releases_slot(host):
    async def run(*args):await asyncio.Event().wait()
    async def close(slot):host._duel_slot=None
    host._run_daily_practice=run
    host._close_duel_slot=AsyncMock(side_effect=close)
    assert (await host.xiaolan_ygo('practice'))['started']
    assert await host._yield_daily_practice()
    assert host._duel_slot is None and host._daily_read()['current'] is None
    assert host._daily_read()['history'][-1]['status']=='cancelled'
    assert len(host._daily_read()['history'])==1


@pytest.mark.asyncio
@pytest.mark.parametrize('outcome,finished,fail_cpu',[('finished',True,False),('timeout',False,False),('error',False,True)])
async def test_run_reuses_brain_and_cleans_both_clients(host,monkeypatch,outcome,finished,fail_cpu):
    cfg=SessionConfig(Path('server'),Path('.'),Path('WindBot'),Path('.'),remote_host='test.invalid',remote_port=888)
    host._build_session_config=lambda *_:cfg
    host._start_room_brain=AsyncMock(return_value=Path('brain-prefix'))
    host._wait_deck_accepted=AsyncMock(return_value=True)
    async def close(slot):host._duel_slot=None;host._rooms.clear()
    host._close_duel_slot=AsyncMock(side_effect=close)
    session=NS(start=AsyncMock(return_value=NS(password='private-room',port=10000)),
               finished=finished,wait_finished=AsyncMock(return_value=outcome),
               result_dict=lambda:{'winner_is_self':True if finished else None},summary_lines=lambda:['真实结果'])
    monkeypatch.setattr(m,'DuelSession',Mock(return_value=session))
    cpu=NS(start=AsyncMock(side_effect=RuntimeError('cpu failed') if fail_cpu else None),stop=AsyncMock())
    constructor=Mock(return_value=cpu);monkeypatch.setattr(m,'WindBotProcess',constructor)
    r=await host.xiaolan_ygo('practice')
    await host._daily_task
    history=host._daily_read()['history']
    assert history[-1]['status']==outcome
    assert host._daily_read()['current'] is None
    host._start_room_brain.assert_awaited_once()
    cpu.stop.assert_awaited_once();host._close_duel_slot.assert_awaited_once()
    host.ctx.send.text.assert_not_called();host.ctx.send.image.assert_not_called()
    assert not constructor.call_args.args[2].chat
    actual=m.DuelSession.call_args.args[0]
    assert actual.brain_file==Path('brain-prefix') and not actual.taunt_enabled and not actual.in_game_chat


def test_shutdown_kills_only_daily_opponent(host):
    host._daily_task=NS(done=lambda:False,cancel=Mock())
    host._daily_opponent=NS(kill_now=Mock())
    host._daily_shutdown_now()
    host._daily_task.cancel.assert_called_once();host._daily_opponent.kill_now.assert_called_once()
