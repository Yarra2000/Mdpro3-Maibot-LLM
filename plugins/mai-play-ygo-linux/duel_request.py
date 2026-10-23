"""Require a fresh, explicit human request before the model can open a room."""
from __future__ import annotations

from dataclasses import dataclass
import math
import re
import time
import unicodedata

from maibot_sdk import HookHandler
from maibot_sdk.types import HookMode, HookOrder


REQUEST_TTL = 90.0
START_COMMAND = re.compile(r"(?i)^\s*/(?:开房|开局)(?:\s+(?:mdpro3|ygomobile))?\s*$")
BOT_NAMES = ("小蓝", "洗衣龙女", "洗衣龙女仆", "半龙女仆·洗衣龙女", "半龙女仆洗衣龙女")
_PREFIX = r"(?:(?:请|麻烦你|麻烦|劳驾|帮我们|帮我|给我们|给我|你|现在|直接|马上|立刻|能不能|能|可不可以|可以)[\s,]*)*"
_DECK = r"(?:(?:用|使用)[\w·-]{1,24}?(?:卡组)?[\s,]*)?"
_ROOM = r"(?:(?:开|建|创建)(?:(?:一|1)?(?:个|间))?(?:游戏王)?(?:联机)?房(?:间)?|开(?:一|1)?局游戏王(?:对战|决斗)?)"
_ENDING = r"(?:[\s,。.!！?？~～]|吧|呀|啊|啦|哦|一下|好吗|好不好|可以吗|行吗|吗|谢谢你|谢谢|拜托了|等我一下|等我)*"
_CLIENT = r"(?:(?:我用|用|使用)?(?:mdpro3|ygomobile)(?:客户端)?)?"
_REQUEST = re.compile(_PREFIX + _DECK + _PREFIX + _ROOM + _ENDING + _CLIENT + _ENDING, re.IGNORECASE)
_QUOTED = re.compile(r"[\r\n\"'`“”‘’「」『』<>]")
_NEGATED = re.compile(r"别|不要|不用|无需|不必|不想|不打|不来|不开|不约|不是|没想|没有|取消|算了")
_PLAY = r"(?:打(?:一|1)?(?:局|把|场|盘)(?:游戏王|牌)?|打(?:游戏王|牌)|决斗)"
_ONE_GAME = r"(?:一|1)局(?:游戏王)?"
_INVITE_PREFIX = r"(?:(?:请|麻烦你|现在|马上|直接|你|我们|咱们)[\s,]*)*"
_INVITE_ACTION = (r"(?:来(?:一起)?(?:" + _PLAY + "|" + _ONE_GAME + r")|"
                  r"一起(?:来)?(?:" + _PLAY + "|" + _ONE_GAME + r")|"
                  r"(?:和|跟|陪)我(?:一起)?(?:来)?(?:" + _PLAY + "|" + _ONE_GAME + "))")
_DIRECT_INVITE = re.compile(_INVITE_PREFIX + _INVITE_ACTION + _ENDING + _CLIENT + _ENDING, re.IGNORECASE)
_TARGET_PREFIX = r"(?:(?:我来|我要|我想|我|来|现在来)?找|(?:我要|我想|我来|我)?(?:和|跟))"


def _is_direct_invitation(text, addressed, mentioned_bot, names):
    # A play invitation must identify this bot, either by a real @/addressee
    # or as the opponent. A bare "来打牌" never identifies who should open.
    if (addressed or mentioned_bot) and _DIRECT_INVITE.fullmatch(text):
        return True
    targets = [re.escape(unicodedata.normalize("NFKC", name).strip()) for name in names if name.strip()]
    if not targets:
        return False
    return bool(re.fullmatch(_TARGET_PREFIX + '(?:' + '|'.join(targets) + r")[\s,]*(?:来)?(?:" +
                             _PLAY + '|' + _ONE_GAME + ')' + _ENDING + _CLIENT + _ENDING, text, re.IGNORECASE))


def is_explicit_room_request(text: str, *, mentioned_bot=False, mentioned_other=False, names=BOT_NAMES) -> bool:
    """Recognize direct room requests and bot-targeted invitations, not general play talk."""
    text = unicodedata.normalize("NFKC", text).strip()
    if not text or len(text) > 160 or _QUOTED.search(text) or mentioned_other:
        return False
    if START_COMMAND.fullmatch(text):
        return True
    # A deck phrase must not swallow "别/不要" and turn a refusal into a grant.
    if _NEGATED.search(text):
        return False
    addressed = False
    for name in sorted(set(names), key=len, reverse=True):
        name = unicodedata.normalize("NFKC", name).strip()
        if name and text.startswith(name):
            # "小蓝：来打一局" can be an attributed line of dialogue.
            # A comma/space or a real @ is unambiguous addressing here.
            if text[len(name):].lstrip().startswith(':'):
                return False
            text = text[len(name):].lstrip(" ,:!~")
            addressed = True
            break
    if _is_direct_invitation(text, addressed, mentioned_bot, names):
        return True
    # Bare imperatives such as "开个房" are explicit too. Capability questions
    # without an addressee ("能不能开房") are ordinary discussion, not requests.
    if not addressed and not mentioned_bot and re.match(r"(?:你|能|可以|可不可以)", text):
        return False
    if re.match(r"(?:你)?(?:能|可以|可不可以)", text) and not re.search(r"帮我|给我|帮我们|给我们|请|麻烦", text):
        return False
    if re.search(r"(?:吗|么|好不好|是否)[?？]*$|[?？]$", text) and not re.search(r"帮我|给我|帮我们|给我们|请|麻烦", text):
        return False
    return bool(_REQUEST.fullmatch(text))


@dataclass(frozen=True)
class RoomRequest:
    user_id: str
    group_id: str
    message_id: str
    sent_at: float
    deadline: float


class DuelRequestTools:
    def _reset_duel_requests(self):
        self._room_requests = {}
        self._room_request_seen = {}

    def _prune_duel_requests(self):
        if not hasattr(self, "_room_requests"):
            self._reset_duel_requests()
        now = time.monotonic()
        self._room_requests = {key: value for key, value in self._room_requests.items() if value.deadline > now}
        self._room_request_seen = {key: deadline for key, deadline in self._room_request_seen.items() if deadline > now}

    def _take_duel_request(self, stream_id: str, group_id: str = "") -> bool:
        self._prune_duel_requests()
        request = self._room_requests.get(stream_id)
        if request is None or (group_id and group_id != request.group_id):
            return False
        # No await between checking and consuming: parallel model calls cannot
        # reuse one request, even if starting the room later fails.
        self._room_requests.pop(stream_id, None)
        return True

    @HookHandler("chat.receive.before_process", name="ygo_duel_request_guard",
                 description="记录群友明确开房或直接向小蓝约战的请求，拒绝普通聊天触发模型开房",
                 mode=HookMode.BLOCKING, order=HookOrder.EARLY, timeout_ms=1000)
    async def on_duel_request_guard(self, message=None, **kwargs):
        self._prune_duel_requests()
        if not isinstance(message, dict) or message.get("is_notify"):
            return None
        info = message.get("message_info") or message.get("message_base_info") or {}
        if str(message.get("platform") or info.get("platform") or "").lower() != "qq":
            return None
        user = str((info.get("user_info") or {}).get("user_id") or "")
        group = str((info.get("group_info") or {}).get("group_id") or "")
        stream = str(message.get("session_id") or message.get("stream_id") or kwargs.get("stream_id") or "")
        message_id = str(message.get("message_id") or info.get("message_id") or "")
        bot_id = str((info.get("additional_config") or {}).get("self_id") or "")
        if not (user.isdecimal() and group and stream and message_id) or user == bot_id:
            return None
        try:
            sent_at = float(message["timestamp"])
        except (KeyError, ValueError, TypeError):
            return None
        age = time.time() - sent_at
        if not math.isfinite(sent_at) or not -10 <= age < REQUEST_TTL:
            return None
        now = time.monotonic()
        seen_key = (stream, message_id)
        if seen_key in self._room_request_seen:
            return None
        self._room_request_seen[seen_key] = now + REQUEST_TTL
        # Bound memory in large deployments without retaining a chat history.
        while len(self._room_request_seen) > 2048:
            self._room_request_seen.pop(next(iter(self._room_request_seen)))
        request = self._room_requests.get(stream)
        if request is not None and sent_at < request.sent_at:
            return None
        raw = message.get("raw_message")
        text = ""; mentioned_bot = mentioned_other = False
        if isinstance(raw, str):
            text = raw
        elif isinstance(raw, list):
            fragments = []
            for segment in raw:
                if not isinstance(segment, dict):
                    return None
                kind = segment.get("type")
                data = segment.get("data", "")
                if kind == "text":
                    fragments.append(str(data.get("text", "")) if isinstance(data, dict) else str(data))
                elif kind == "at":
                    target = str(data.get("target_user_id") or data.get("qq") or "") if isinstance(data, dict) else str(data)
                    if bot_id and target == bot_id:mentioned_bot = True
                    else:mentioned_other = True
                elif kind != "reply":
                    # Do not interpret OCR, forwards, files or quoted content as
                    # a new request. A normal reply's own text remains usable.
                    if request is not None and request.user_id == user:
                        self._room_requests.pop(stream, None)
                    return None
            text = "".join(fragments).strip()
        names = (*BOT_NAMES, str(self.config.duel.bot_name or ""))
        # Commands have their own direct path and must not leave a second grant
        # for the model to reuse after the command has already been handled.
        if START_COMMAND.fullmatch(text):
            self._room_requests.pop(stream, None)
        elif is_explicit_room_request(text, mentioned_bot=mentioned_bot, mentioned_other=mentioned_other, names=names):
            self._room_requests[stream] = RoomRequest(user, group, message_id, sent_at, now + REQUEST_TTL - max(0, age))
            while len(self._room_requests) > 256:
                self._room_requests.pop(next(iter(self._room_requests)))
        elif request is not None and request.user_id == user:
            # A later message by the requester supersedes their pending request,
            # including "算了", "别开房" and a switch to an unrelated topic.
            self._room_requests.pop(stream, None)
        return None
