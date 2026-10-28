"""编译并运行真实 WindBot DLL 的局面契约探针；仅使用合成卡库、假模型和本地文件。"""

from pathlib import Path

import argparse
import asyncio
import contextlib
import hashlib
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from duel.board_state import parse_board_state  # noqa: E402
from duel.brain_bridge import BrainBridge, parse_question  # noqa: E402
from duel.decision_audit import execution_report
from duel.cards import CardDatabase  # noqa: E402
from duel.deck_preview import DeckPreview  # noqa: E402
from duel.combo_knowledge import ComboKnowledge, Recipe  # noqa: E402

SDK = "mcr.microsoft.com/dotnet/sdk@sha256:738f72aff955d5c5690e06b6fc8ecd1b90ead564099a257ac528ff720b8da85f"


def synthetic_route_book():
    """A transport fixture only, not a validated real-card Combo or deck binding."""
    expected = {"cards": {"refs": [1012], "zones": ["monster"], "min": 1, "max": 100}}
    plan = {"entry": {"all": []}, "start": "summon", "nodes": [{
        "id": "summon", "title": "合成夹具：匹配第12项召唤，等待真实场面确认",
        "requires": {"all": []}, "complete": expected, "next": "done", "on_blocked": "stop", "protect": [], "branches": [],
        "actions": [{"kinds": ["idle_action"], "cards": [1012], "operation": "Summon", "source": [], "hints": [], "locations": [], "descriptions": [], "when": {"all": []}, "confirm": expected, "optional": False}]}]}
    recipe = Recipe("fixture/late-menu", "合成路线通道测试", 999, frozenset({"idle_action"}), "self", frozenset({4}), (), ("仅验证通信，不代表真实策略",), (), (), json.dumps(plan))
    return ComboKnowledge((recipe,), "synthetic-route-fixture", max_recipes=1)


def synthetic_database(path: Path) -> None:
    cache = []
    with sqlite3.connect(path) as connection:
        connection.execute("CREATE TABLE datas (id INTEGER PRIMARY KEY,ot INTEGER,alias INTEGER,setcode INTEGER,type INTEGER,atk INTEGER,def INTEGER,level INTEGER,race INTEGER,attribute INTEGER,category INTEGER)")
        connection.execute("CREATE TABLE texts (id INTEGER PRIMARY KEY,name TEXT,desc TEXT,str1 TEXT,str2 TEXT,str3 TEXT)")
        codes = [101, 102, 103, 104, 105, 106, 107, 202, 203, 204, 205, 206, 207, 300, 777, 778, 888, 889, 890, 900, 14558127, 97268402, 25311006, 94145021, 94145022] + list(range(1001, 1026))
        private = {203: "SECRET_SET", 205: "SECRET_BANISH", 777: "SECRET_MOVE", 778: "FUTURE_REVEAL", 888: "SECRET_HAND", 889: "SECRET_DECK", 890: "SECRET_MY_DECK"}
        for code in codes:
            name = private.get(code, f"公开合成卡{code}")
            connection.execute("INSERT INTO datas VALUES(?,1,0,0,33,1000,1000,4,1,1,0)", (code,))
            connection.execute("INSERT INTO texts VALUES(?,?,?,?,?,?)", (code, name, f"合成测试卡文{code}，不代表真实卡片效果。", f"合成效果提示{code}第一项", f"合成效果提示{code}第二项", f"合成效果提示{code}第三项"))
            cache.append({"id": code, "name": name, "desc": f"合成测试卡文{code}，不代表真实卡片效果。"})
    path.with_suffix(".json").write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")


async def run(args, work: Path) -> dict:
    runtime = args.windbot_dir.resolve()
    if not (runtime / "WindBot.dll").is_file():
        raise ValueError("找不到待测 WindBot.dll")
    shutil.copytree(ROOT / "tools/windbot_state_contract", work / "probe")
    synthetic_database(work / "cards.cdb")
    name = "xiaolan-state-contract-" + uuid.uuid4().hex[:12]
    if args.docker:
        common = ["docker", "run", "--rm", "--pull=never", "--network=none", "--cpus=1", "--memory=1g", "--cap-drop=ALL", "--cap-add=DAC_OVERRIDE", "--security-opt=no-new-privileges", "-e", "HOME=/tmp", "-e", "DOTNET_CLI_HOME=/tmp", "-e", "DOTNET_CLI_TELEMETRY_OPTOUT=1", "-e", "LD_LIBRARY_PATH=/runtime", "-v", f"{runtime}:/runtime:ro", "-v", f"{work}:/work", "-w", "/work"]
        build = common + ["--name", name + "-build", SDK, "sh", "-c", 'umask 000; exec dotnet "$@"', "dotnet", "build", "probe/Probe.csproj", "-c", "Release", "-o", "out", "-p:WindBotRuntimeDir=/runtime", "--ignore-failed-sources"]
        command = common + ["--name", name + "-run", SDK, "dotnet", "out/Probe.dll", "/work/brain", "/work/cards.json"]
    else:
        build = ["dotnet", "build", str(work / "probe/Probe.csproj"), "-c", "Release", "-o", str(work / "out"), f"-p:WindBotRuntimeDir={runtime}", "--ignore-failed-sources"]
        command = ["dotnet", str(work / "out/Probe.dll"), str(work / "brain"), str(work / "cards.json")]
    async def process(arguments, timeout):
        child = await asyncio.create_subprocess_exec(*arguments, cwd=str(work), stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
        try:
            output, _ = await asyncio.wait_for(child.communicate(), timeout=timeout)
        except BaseException:
            if child.returncode is None:
                child.kill()
                await child.communicate()
            raise
        if child.returncode:
            raise ValueError("探针进程失败：\n" + output.decode("utf-8", errors="replace")[-5000:])
        return output.decode("utf-8", errors="replace")
    try:
        await process(build, 90)
        samples = []
        identity_samples = []
        effect_context_errors = []
        selection_context_errors = []
        control_errors = []
        prefix = work / "brain"
        with CardDatabase(work / "cards.cdb") as database:
            async def generate(prompt):
                question = parse_question(Path(f"{prefix}.q").read_text(encoding="utf-8-sig"))
                if question is not None and question["kind"] == "select_turn_order":
                    if "state" in question or "hand" in question or "当前实时局面" in prompt or "PREGAME_FULL_CARD_TEXT" not in prompt:
                        raise ValueError("先后攻选择误用局面或遗漏卡组卡文")
                    samples.append({"kind": "select_turn_order", "pregame_no_hand": True, "full_deck_in_prompt": True})
                    n = sum(s["kind"] == "select_turn_order" for s in samples)
                    return {1: "1", 2: "2", 3: None, 4: "9"}[n]
                if question is None or "state" not in question:
                    raise ValueError("实际 DLL 没有发送局面快照")
                state = parse_board_state(question["state"])
                raw = Path(f"{prefix}.q").read_text(encoding="utf-8-sig")
                if any(secret in raw or secret in prompt for secret in ("SECRET_", "FUTURE_REVEAL")):
                    raise ValueError("隐藏身份进入问答或提示")
                if "【当前实时局面" not in prompt or "合成测试卡文204" not in prompt:
                    raise ValueError("墓地卡文没有进入模型提示")
                counts = state.data["players"][1]["counts"]
                if counts["hand"] != 4 or counts["deck"] != 35 or counts["extra"] != 14:
                    raise ValueError("区域数量没有正确传递")
                samples.append({"kind": question["kind"], "snapshot_digest": state.digest, "opponent_counts": counts, "grave_card_text_in_prompt": True, "hidden_identity_absent": True})
                for player in state.data['players']:
                    for cards in player['zones'].values():
                        for card in cards:
                            if not card['known']:
                                assert 'attribute' not in card and 'race' not in card
                for card in state.data['players'][0]['zones']['monster']:
                    if card['code'] == 102 and card.get('attack') == 2300:
                        assert card['attribute'] == 0x30 and card['race'] == 0x2001
                        assert '当前属性光／暗/种族战士族／龙族' in prompt
                        assert '卡库原始属性地／种族战士族' in prompt
                        identity_samples.append(question['kind'])
                if question['kind'] == 'select_position':
                    n = sum(s['kind'] == 'select_position' for s in samples)
                    expected_card = [1001, 1002, 0][n - 1]
                    assert question.get('position_card_id') == str(expected_card)
                    assert 'card' not in question and 'effect_player' not in question
                    assert all(card['code'] not in {1001, 1002}
                               for player in state.data['players'] for zone in player['zones'].values()
                               for card in zone)
                    assert '【本次选择表示形式的怪兽】' in prompt
                    if expected_card:
                        assert f'卡号 {expected_card}' in prompt and f'合成测试卡文{expected_card}' in prompt
                    else:
                        assert '服务器未提供有效的怪兽卡号' in prompt
                    samples[-1].update(position_card_id=expected_card, target_from_packet=True)
                    return '1' if n == 1 else '2'
                if question['kind'] == 'select_card' and question.get('hint') == '505':
                    n = sum(s['kind'] == 'select_card' and bool(s.get('wire_fixture')) for s in samples)
                    samples[-1]['wire_fixture'] = True
                    return ['2', '1', '3', '99'][n]
                if question['kind'] == 'select_card' and question.get('hint') == '503':
                    n = sum(bool(s.get('activation_lifecycle')) for s in samples)
                    status, code, link = [
                        ('activating', '102', '1'), ('activating', '102', '1'),
                        ('unknown', None, None), ('activating', '107', '3'),
                        ('resolving', '103', '2'), ('unknown', None, None),
                        ('unknown', None, None),
                    ][n]
                    assert question.get('selection_source_status') == status
                    assert question.get('selection_source_card') == code
                    assert question.get('selection_source_chain_index') == link
                    if code:
                        assert f'合成测试卡文{code}' in prompt and f'连锁项 {link}' in prompt
                    if status == 'activating':
                        assert '正在发动的来源（发动手续尚未完成）' in prompt
                        assert '不能据此断言是代价或已执行操作' in prompt
                        assert '处理中的来源：' not in prompt
                    elif status == 'resolving':
                        assert '处理中的来源：' in prompt and '正在发动的来源' not in prompt
                    else:
                        assert '没有可靠的处理来源' in prompt
                    samples[-1].update(activation_lifecycle=n + 1, source_status=status, source_card=code, source_link=link)
                    return '1'
                if question['kind'] == 'sort_chain':
                    n = sum(s['kind'] == 'sort_chain' for s in samples)
                    assert question.get('order_semantics') == 'chain_link_ascending'
                    assert '结算顺序相反' in prompt and '没有具体效果描述编号' in prompt
                    values = question.get('ordering_card', '').splitlines()
                    assert len(values) == len(question['option'].splitlines())
                    if n == 1:
                        assert len(values) == 3 and '合成测试卡文102' in prompt
                        return '2,3,1'
                    if n == 2:
                        assert [v.split(';')[1] for v in values] == ['102', '102']
                        assert [v.split(';')[4] for v in values] == ['0', '3']
                        return '2,1'
                    if n == 3:
                        assert values[0].split(';')[1] == '0' and '身份未知' in prompt
                        return '2,1'
                    return None  # Deliberate failure tests default-order fallback.
                if question['kind'] == 'chain_action':
                    n = sum(s['kind'] == 'chain_action' for s in samples)
                    if n <= 4:
                        assert state.data['turn_player'] == 1 and not state.data['chain']
                    else:
                        assert state.data['turn_player'] == 0 and state.data['chain']
                        assert '可以接在自己的效果后继续连锁' in prompt
                        return '2' if n == 5 else '0'
                    assert '不会交回脚本擅自发动' in prompt if n != 3 else '必须选择标记为强制' in prompt
                    samples[-1]['controlled_window'] = n
                    return None if n == 4 else ('0' if n == 1 else '2')
                if question['kind'] == 'idle_action' and 'action_card' in question:
                    n = sum(s['kind'] == 'idle_action' and bool(s.get('complete_actions')) for s in samples) + 1
                    samples[-1]['complete_actions'] = n
                    if n == 1:
                        assert len(question['option'].splitlines()) == 14 and '合成测试卡文1012' in prompt
                        assert '【Combo路线引擎：当前步骤】' in prompt and '序号12，卡号1012' in prompt
                        return '12'
                    if n == 2:
                        assert '改变表示形式' in prompt
                        return '1'
                    assert '合成效果提示1001第一项' in prompt and '合成效果提示1001第二项' in prompt
                    return '2'
                if question['kind'] == 'select_card' and question.get('hint') in {'504', '501'}:
                    resolving = question['hint'] == '504'
                    values = [line.split(';') for line in question['option'].splitlines()]
                    expected_source = '102' if resolving else None
                    valid = (all(len(parts) == 8 for parts in values)
                             and question.get('selection_source_status') == ('resolving' if resolving else 'unknown')
                             and question.get('selection_source_card') == expected_source)
                    if not valid:
                        selection_context_errors.append('Selection context omitted source or candidate location')
                        raise ValueError(selection_context_errors[0])
                    if resolving and ('从我方卡组定向送墓' not in prompt or '卡号 102' not in prompt):
                        raise ValueError('Deck mill task/source missing from prompt')
                    if not resolving and ('丢弃手牌' not in prompt or '没有可靠的处理来源' not in prompt):
                        raise ValueError('Discard task inherited stale effect source')
                    pick = '25' if len(values) == 25 else ('2' if resolving else '1')
                    if len(values) == 25 and '合成测试卡文1025' not in prompt:
                        raise ValueError('Candidate text after first twelve omitted')
                    samples[-1].update(selection_hint=question['hint'], source_card=expected_source,
                                       candidate_count=len(values), all_candidate_locations=True)
                    return pick
                if question["kind"] == "select_effectyn":
                    n = sum(s['kind'] == 'select_effectyn' for s in samples)
                    expected_card = 102 if n <= 2 else 104
                    expected_desc = (102 << 4) + n - 1 if n <= 2 else 221
                    if int(question.get('card', '0')) != expected_card or int(question.get('effect_description', '-999')) != expected_desc:
                        effect_context_errors.append('Effect confirmation omitted source card or description')
                        raise ValueError('Effect confirmation omitted source card or description')
                    if question.get('effect_player') != '0' or question.get('effect_location') != ('4' if n <= 2 else '16'):
                        raise ValueError('Effect source controller/location incorrect')
                    if f'卡号 {expected_card}' not in prompt or '【本次询问的效果来源】' not in prompt:
                        raise ValueError('Effect source missing from model prompt')
                    if n <= 2 and f"合成效果提示102{'第一项' if n == 1 else '第二项'}" not in prompt:
                        raise ValueError('Specific effect description missing from model prompt')
                    samples[-1].update(source_card=expected_card, effect_description=expected_desc, source_in_prompt=True)
                    return '2' if n == 2 else '1'
                if question["kind"] == "select_option":
                    if question.get('option_description') != '1;404976096\n2;404976097\n3;404976098' or '合成效果提示25311006第二项' not in prompt:
                        control_errors.append('Effect menu descriptions missing')
                        raise ValueError(control_errors[-1])
                    return str(sum(s["kind"] == "select_option" for s in samples))
                return "1,2" if question["kind"] == "select_card" else "1"
            async def checked_generate(prompt):
                try:
                    return await generate(prompt)
                except Exception as exc:
                    control_errors.append(str(exc))
                    raise
            # Repeated option menus deliberately receive different test choices.
            preview = DeckPreview(fingerprint="synthetic", roster="主卡组：40 张，额外卡组：15 张（合成构筑）", card_texts="PREGAME_FULL_CARD_TEXT")
            bridge = BrainBridge(prefix=prefix, generate=checked_generate, card_db=database, timeout=2.0, poll_interval=0.005, cache_size=0, deck_preview=preview, combo_knowledge=synthetic_route_book())
            task = asyncio.create_task(bridge.run())
            try:
                output = await process(command, 40)
            except ValueError:
                if control_errors:
                    raise ValueError(control_errors[0]) from None
                if selection_context_errors:
                    raise ValueError(selection_context_errors[0]) from None
                if effect_context_errors:
                    raise ValueError(effect_context_errors[0]) from None
                raise
            finally:
                bridge.stop()
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
            marker = next((line.partition("=")[2] for line in output.splitlines() if line.startswith("STATE_CONTRACT_RESULT=")), None)
            if marker is None:
                raise ValueError("没有收到探针结果")
            result = json.loads(marker)
            ledger_path = Path(f"{prefix}.turn-effects.json")
            ledger_evidence = json.loads(ledger_path.read_text(encoding="utf-8"))
            assert ledger_evidence["passed"] and len(ledger_evidence["packets"]) > 2500
            rendered_ledgers = {}
            for name, snapshot in ledger_evidence["snapshots"].items():
                parsed = parse_board_state(json.dumps(snapshot, ensure_ascii=False))
                assert parsed is not None and "turn_effects" in parsed.data, name
                rendered_ledgers[name] = parsed.render(database)
            retained = ledger_evidence["snapshots"]["resolved_after_30_events"]
            assert len(retained["events"]) == 12 and len(retained["turn_effects"]["entries"]) == 2
            assert "公开合成卡103" in rendered_ledgers["resolved_after_30_events"]
            assert "发动被无效" in rendered_ledgers["both_negation_types"] and "效果被无效" in rendered_ledgers["both_negation_types"]
            assert "溢出" in rendered_ledgers["overflow_explicit"]
            assert rendered_ledgers["overflow_explicit"].count("｜发动位置") == 512
            result.update(turn_effect_ledger_protocol_lifecycle=True, turn_effect_ledger_survives_event_truncation=True,
                          turn_effect_ledger_negation_distinct=True, turn_effect_ledger_unknown_and_overflow=True,
                          turn_effect_ledger_render_verified=True, turn_effect_ledger_evidence=ledger_evidence,
                          turn_effect_ledger_evidence_sha256=hashlib.sha256(ledger_path.read_bytes()).hexdigest())
            assert identity_samples, '未验证真实 DLL 当前属性/种族进入提示'
            for flag in ('attribute_race_query_lifecycle', 'identity_query_values', 'identity_unknown_not_static', 'identity_move_reset',
                         'identity_hidden_redaction', 'identity_composite_masks', 'identity_position_reset'):
                assert result.get(flag) is True, 'DLL 属性/种族生命周期缺少验证：' + flag
            result.update(identity_metadata_in_prompt=True, identity_prompt_samples=len(identity_samples))
            expected_hash = hashlib.sha256((runtime / "WindBot.dll").read_bytes()).hexdigest()
            if result["windbot_sha256"] != expected_hash or bridge.stats.answered != 40 or bridge.stats.state_snapshots != 41 or bridge.stats.failed != 5 or bridge.stats.asked != 45 or bridge.stats.state_missing:
                raise ValueError("DLL 身份或完整问答数量不符")
            guided = [row for row in bridge.history() if row.get("combo_route", {}).get("recommendations")]
            assert len(guided) == 1 and guided[0]["answer"] == "12" and guided[0]["combo_route"]["status"] == "awaiting_confirmation"
            result.update(route_guidance_actual_dll=True, route_guidance_waits_for_confirmation=True)
            audit = execution_report(prefix)
            confirmed = [d for d in audit['decisions'] if d['status'] == 'client_selection_submitted']
            assert len(confirmed) >= 3
            latest = confirmed[-3:]
            assert [d['wire_payload_hex'] for d in latest] == ['0101', '0100', '0102']
            assert [d['final_selection']['selected'][0]['controller'] for d in latest] == [1, 0, 1]
            assert latest[-1]['final_selection']['selected'][0]['sequence'] == 3
            assert any(f['reason'] == 'turn_budget_exhausted' for f in audit['fallbacks'])
            assert not any(d['server_acceptance_confirmed'] for d in audit['decisions'])
            result.update(execution_audit=audit, stats=bridge.stats.as_dict(), samples=samples, model_calls=0, game_server_connections=0)
            return result
    finally:
        if args.docker:
            child = await asyncio.create_subprocess_exec("docker", "rm", "-f", name + "-build", name + "-run", stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
            await child.wait()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--windbot-dir", type=Path, required=True)
    parser.add_argument("--docker", action="store_true")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    try:
        with tempfile.TemporaryDirectory(prefix="xiaolan-state-contract-") as temporary:
            result = asyncio.run(run(args, Path(temporary)))
        text = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
        if args.output:
            args.output.write_text(text, encoding="utf-8")
        print(text)
        return 0
    except (OSError, ValueError, asyncio.TimeoutError) as exc:
        print("FAIL " + str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
