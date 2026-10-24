"""Send existing pool decks as real QQ files, with confirmed delivery results."""
from __future__ import annotations

import asyncio
import base64
import hashlib
import logging
from pathlib import Path
import re
import time
import unicodedata

from maibot_sdk import Command, HookHandler, Tool
from maibot_sdk.types import HookMode, HookOrder, ToolParameterInfo, ToolParamType

from .duel.deckcode import parse_deck_code


logger = logging.getLogger('mai-play-ygo.deck-files')
MAX_DECK_BYTES = 2 * 1024 * 1024
UPLOAD_UNCONFIRMED = '未取得 QQ 文件发送成功回执，不能确认已发送。请如实说明，不要改为文字卡表或自动重复上传。'


def name_key(value):
    return ''.join(unicodedata.normalize('NFKC', str(value)).casefold().split())


def deck_filename(name):
    clean = re.sub(r'[<>:"/\\|?*\x00-\x1f\x7f]', '_', str(name)).strip(' .')
    if clean.lower().endswith('.ydk'):
        clean = clean[:-4]
    return (clean[:90].strip(' .') or '游戏王卡组') + '.ydk'


def read_deck_file(path):
    path = Path(path)
    if path.suffix.lower() != '.ydk':
        raise ValueError('卡组池中的文件不是 .ydk。')
    with path.open('rb') as handle:
        raw = handle.read(MAX_DECK_BYTES + 1)
    if not raw or len(raw) > MAX_DECK_BYTES:
        raise ValueError('卡组文件为空或超过 2 MiB。')
    parsed = parse_deck_code(raw.decode('utf-8-sig'))
    if parsed.source_format != 'ydk' or not parsed.main:
        raise ValueError('卡组文件缺少有效主卡组。')
    return raw, {'main': len(parsed.main), 'extra': len(parsed.extra), 'side': len(parsed.side)}


class DeckFileTools:
    async def _deck_file_target(self, stream):
        result = await self.ctx.chat.get_all_streams(platform='qq')
        if isinstance(result, dict):
            if not result.get('success'):
                raise ValueError('无法取得当前 QQ 会话，尚未发送文件。')
            result = result.get('streams', [])
        matches = [row for row in result if isinstance(row, dict)
                   and str(row.get('session_id') or row.get('stream_id') or '') == stream
                   and str(row.get('platform') or '').lower() == 'qq'] if isinstance(result, list) else []
        if len(matches) != 1:
            raise ValueError('没有找到唯一的当前 QQ 会话，尚未发送文件。')
        row = matches[0]
        if row.get('is_group_session') is True:
            kind, target = 'group', str(row.get('group_id') or '')
        elif row.get('is_group_session') is False and not row.get('group_id'):
            kind, target = 'private', str(row.get('user_id') or '')
        else:
            raise ValueError('当前 QQ 会话类型不明确，尚未发送文件。')
        if not re.fullmatch(r'[1-9][0-9]{0,19}', target):
            raise ValueError('当前 QQ 会话缺少有效的接收方，尚未发送文件。')
        return kind, target

    def _deck_file_choices(self, query, stream):
        pool = getattr(self, '_deck_pool', None)
        decks = pool.list_decks(stream) if pool is not None else []
        numbered = list(enumerate(decks, 1))
        if not numbered:
            return [], '卡组池尚未准备好或没有卡组。'
        key = name_key(query)
        if key in ('当前固定', '固定卡组'):
            fixed = pool.fixed_deck()
            choices = [(n, d) for n, d in numbered if fixed is not None and d.deck_id == fixed.deck_id]
        elif re.fullmatch(r'#?[0-9]+', key):
            choices = [(n, d) for n, d in numbered if n == int(key.lstrip('#'))]
        elif key:
            choices = [(n, d) for n, d in numbered if name_key(d.display_name) == key]
            if not choices:
                choices = [(n, d) for n, d in numbered if key in name_key(d.display_name)]
        else:
            return [], '请提供卡组名称或 /卡组列表 中的编号。'
        return choices, '未找到这副卡组，请调用 ygo_deck_list 查看现有卡组。'

    def _remember_deck_file_result(self, stream, result):
        now = time.monotonic()
        records = {key: value for key, value in getattr(self, '_deck_file_results', {}).items()
                   if value[0] > now}
        if stream:
            records[stream] = (now + 300, str(result.get('content') or ''))
        while len(records) > 128:
            records.pop(next(iter(records)))
        self._deck_file_results = records
        return result

    @Tool('ygo_deck_send', brief_description='用户索要游戏王卡组时，直接发送现有卡组的 .ydk 文件到当前 QQ 群或私聊。',
          detailed_description='用户说“发我卡组”“把这套卡组给我”“要卡组文件”时使用。按名称或 ygo_deck_list 的列表编号选择，'
          '也可指定“当前固定”。不确定名称时先查列表；候选不唯一则确认所需版本。不要用纯文字卡表、卡组码或口头承诺代替发送。'
          '本工具读取已有文件并实际上传，只有 file_sent=true 才可说明已发送。只讨论构筑/打法时无需发送文件。',
          parameters=[ToolParameterInfo(name='deck', param_type=ToolParamType.STRING,
                       description='现有卡组名称、列表编号（不是数据库ID），或“当前固定”。', required=True)],
          visibility='visible', chat_scope='all', timeout_ms=90000)
    async def tool_send_deck(self, deck: str, **kwargs):
        stream = str(kwargs.get('chat_id') or kwargs.get('stream_id') or kwargs.get('session_id') or '')
        result = {'success': False, 'file_sent': False, 'notice_sent': False}
        upload_started = False
        try:
            if not stream or (kwargs.get('chat_id') and kwargs.get('stream_id') and str(kwargs['chat_id']) != str(kwargs['stream_id'])):
                raise ValueError('当前会话信息不一致或缺失，尚未发送文件。')
            choices, error = self._deck_file_choices(str(deck).strip(), stream)
            if not choices:
                raise ValueError(error)
            if len(choices) != 1:
                result.update(requires_selection=True,
                    candidates=[{'number': n, 'name': d.display_name} for n, d in choices[:20]],
                    content='找到多副卡组，请先确认列表编号：\n' + '\n'.join(f'{n}. {d.display_name}' for n, d in choices[:20]))
                return self._remember_deck_file_result(stream, result)
            number, stored = choices[0]
            # Only pool entries supply paths; model arguments never supply a path or recipient.
            raw, counts = await asyncio.to_thread(read_deck_file, stored.ydk_path)
            kind, target = await self._deck_file_target(stream)
            filename = deck_filename(stored.display_name)
            params = {('group_id' if kind == 'group' else 'user_id'): target,
                      'file': 'base64://' + base64.b64encode(raw).decode('ascii'), 'name': filename}
            upload_started = True
            response = await asyncio.wait_for(self.ctx.api.call(
                f'adapter.napcat.file.upload_{kind}_file', params=params), timeout=60)
            # Host api.call wraps the adapter's raw OneBot response in success/result.
            if isinstance(response, dict) and 'success' in response:
                if response.get('success') is not True:
                    raise RuntimeError('麦麦宿主未确认文件上传 API 成功')
                response = response.get('result')
            if not isinstance(response, dict) or str(response.get('status') or '').lower() != 'ok' or response.get('retcode', 0) != 0:
                raise RuntimeError('QQ 未返回文件上传成功回执')
            result.update(success=True, file_sent=True, notice_sent=True, filename=filename,
                deck_number=number, deck_name=stored.display_name, counts=counts,
                sha256=hashlib.sha256(raw).hexdigest(),
                content=f'已向当前 QQ {"群" if kind == "group" else "私聊"}发送卡组文件「{filename}」。'
                        '可简短确认，无需再次列出整份卡表或重复发送。')
        except (ValueError, OSError, UnicodeError) as exc:
            logger.warning('Deck file not sent: %s', type(exc).__name__)
            if upload_started:
                result.update(delivery_status='unconfirmed', content=UPLOAD_UNCONFIRMED)
            else:
                result['content'] = str(exc) if isinstance(exc, ValueError) and not isinstance(exc, UnicodeError) else '卡组文件读取失败，请检查卡组池文件。'
        except Exception:
            logger.warning('Deck upload not confirmed', exc_info=True)
            result.update(delivery_status='unconfirmed' if upload_started else 'not_sent',
                          content=UPLOAD_UNCONFIRMED if upload_started else '卡组文件发送准备失败，尚未上传，请稍后重试。')
        return self._remember_deck_file_result(stream, result)

    @Command('ygo_cmd_deck_send', description='发送现有卡组的 .ydk 文件', pattern=r'^/(?:发卡组|导出卡组)(?:\s+.*)?$')
    async def cmd_send_deck(self, text='', stream_id='', **kwargs):
        parts = text.strip().split(maxsplit=1)
        result = await self.tool_send_deck(parts[1] if len(parts) > 1 else '', stream_id=stream_id, **kwargs)
        if not result['file_sent']:
            await self.ctx.send.text(result['content'], stream_id)
        return True, result['content'], 1

    @HookHandler('maisaka.planner.before_request', name='ygo_deck_file_planner_context',
                 description='索要游戏王卡组时优先使用实际文件发送工具',
                 mode=HookMode.BLOCKING, order=HookOrder.LATE, timeout_ms=1000)
    async def on_deck_file_planner_context(self, messages=None, tool_definitions=None, **kwargs):
        if not isinstance(messages, list) or not isinstance(tool_definitions, list) or not any(
            isinstance(item, dict) and isinstance(item.get('function'), dict)
            and item['function'].get('name') == 'ygo_deck_send' for item in tool_definitions
        ):
            return None
        note = ('[游戏王卡组文件能力] 当用户索要卡组时，使用 ygo_deck_send 将已有 .ydk 文件发到当前会话；'
                '不确定哪副时先用 ygo_deck_list 查名称/编号，重名则确认版本。不要用一大段卡表、卡组码或“稍后发你”代替实际发送。'
                '只有工具 file_sent=true 才能说已发送；用户只询问卡组打法或构筑建议时正常文字回答，无需发文件。')
        return {'action': 'continue', 'modified_kwargs': {'messages': [*messages, {'role': 'system', 'content': note}]}}

    @HookHandler('maisaka.replyer.before_request', name='ygo_deck_file_reply_context',
                 description='回复时使用卡组文件上传的实际结果',
                 mode=HookMode.BLOCKING, order=HookOrder.LATE, timeout_ms=1000)
    async def on_deck_file_reply_context(self, session_id='', extra_prompt='', **kwargs):
        record = getattr(self, '_deck_file_results', {}).get(str(session_id))
        if not record or record[0] <= time.monotonic():
            return None
        note = '[最近一次卡组文件发送结果，仅对应该次操作] ' + record[1]
        return {'action': 'continue', 'modified_kwargs': {'extra_prompt': '\n\n'.join(p for p in (str(extra_prompt or ''), note) if p)}}
