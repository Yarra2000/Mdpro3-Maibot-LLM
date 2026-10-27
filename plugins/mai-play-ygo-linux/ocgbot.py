"""Native MaiBot port of ocgbot-v2, mixed into the existing duel plugin.

No NoneBot runtime, adapter or startup downloads are required. See OCGBOT.md
and dependency-notes/ocgbot-v2.LICENSE for provenance and compatibility notes.
"""
from __future__ import annotations

import asyncio
import base64
from collections import Counter
from dataclasses import dataclass
from datetime import datetime
import html
import io
import json
import logging
from pathlib import Path
import random
import re
import sqlite3
import tempfile
import time
from typing import Any
from urllib.parse import urlencode

from maibot_sdk import Command, Field, PluginConfigBase, Tool
from maibot_sdk.types import ToolParameterInfo, ToolParamType

from .duel.deckcode import parse_deck_code
from .duel.netguard import guarded_request
from .duel.remote import load_banlist
from .ocg_catalog import OcgCatalog, SHANGHAI, normal_name, parse_metagame, parse_prices
from .wiki import format_card_info


logger = logging.getLogger("mai-play-ygo.ocgbot")
ROOT = Path(__file__).resolve().parent
PRICE_URL = "https://api.jihuanshe.com/api/market/search/match-product"
META_URL = "https://sapi.moecube.com:444/ygopro/analytics/deck/type"
BANLIST_URL = "https://raw.githubusercontent.com/Fluorohydride/ygopro/master/lflist.conf"
OPERATIONS = ["search", "inspect", "random", "daily", "guess", "answer", "price", "meta", "banlist", "deck"]
HELP = (
    "【游戏王 · OCG 卡查】\n"
    "/查卡 <卡名/卡号> [页码]（别名 /ck）；/上一页、/下一页、/选卡 <1～5>\n"
    "/卡图 <卡名/卡号>；/查卡方式 <1|2|3>：详细文本/简表/文本加卡图\n"
    "/随机一卡（/抽一张卡）；/今日卡运（/今日游戏王、/今日牌运）\n"
    "/猜一张卡；/猜卡 <卡名或卡号>；/猜卡提示；/猜卡 跳过；/猜卡重置\n"
    "猜卡按当前会话和玩家隔离，三次机会，超时自动揭晓。\n"
    "/查卡价 <关键词> [页码]；/查询饼图\n"
    "/禁卡表 [卡名/卡号]；/卡组查卡 <卡组列表编号> [卡名]\n"
    "/卡池状态；/禁卡表状态；管理员 /更新卡池；默认每 12 小时自动同步资料卡池和查卡禁限标记\n"
    "管理员：/抽卡功能 on|off、/猜卡功能 on|off、/抽卡cd <秒>、/猜卡cd <秒>、/更新禁卡表\n"
    "抽卡开关和 CD 按会话保存；每日卡运为娱乐，同一玩家北京时间当天结果固定。\n"
    "查卡、卡图和卡组查卡共用打牌插件的卡库、卡图与卡组池。/打牌帮助 查看开房命令。"
)


class OcgConfig(PluginConfigBase):
    __ui_label__ = "OCG 卡查与小游戏"
    __ui_icon__ = "gamepad"
    __ui_order__ = 9

    enabled: bool = Field(default=True, description="启用 OCG 查卡、抽卡、卡运和猜卡")
    legacy_qq: bool = Field(default=True, description="使用上游原版 QQ 指令、交互与图片样式")
    banlist_auto_update: bool = Field(default=True, description="后台自动更新原版查卡显示的禁限标记")
    banlist_interval_hours: int = Field(default=12, ge=1, le=168, description="禁限标记自动检查间隔（小时）")
    static_path: str = Field(default="", description="原版 static 资源目录；留空使用默认原版资源和数据目录缓存")
    use_web_pic: bool = Field(default=False, description="原版 USE_WEB_PIC：缺少整卡图片时在线补齐")
    random_cd: int = Field(default=10, ge=0, le=86400, description="默认抽卡冷却秒数")
    guess_cd: int = Field(default=20, ge=0, le=86400, description="默认猜卡冷却秒数")
    guess_timeout: int = Field(default=30, ge=10, le=1800, description="猜卡超时秒数")
    price_endpoint: str = Field(default=PRICE_URL, description="集换社兼容查询接口")
    meta_endpoint: str = Field(default=META_URL, description="萌卡卡组使用统计接口")


@dataclass
class GuessRound:
    card: dict
    remaining: int
    deadline: float


class OcgBotTools:
    def _ocg_catalog(self) -> OcgCatalog:
        path = self._ocg_pool_path()
        catalog = getattr(self, "_ocg_catalog_instance", None)
        if catalog is None or catalog.cdb != path:
            catalog = OcgCatalog(path, Path(self.ctx.paths.data_dir) / "ocgbot", ROOT / "ocg_nicknames.json")
            self._ocg_catalog_instance = catalog
        return catalog

    def _ocg_state(self) -> None:
        if not hasattr(self, "_ocg_rounds"):
            self._ocg_rounds: dict[tuple[str, str], GuessRound] = {}
            self._ocg_timers: dict[tuple[str, str], asyncio.Task] = {}
            self._ocg_searches: dict[tuple[str, str], tuple[str, int, list]] = {}
            self._ocg_lock = asyncio.Lock()
            self._ocg_generation = 0

    async def _ocg_shutdown(self) -> None:
        await self._legacy_shutdown()
        self._ocg_state()
        self._ocg_generation += 1
        tasks = list(self._ocg_timers.values())
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._ocg_timers.clear()
        self._ocg_rounds.clear()
        self._ocg_searches.clear()

    async def _search_cards(self, keyword: str) -> list[dict]:
        """Existing card-image tool also gains local, offline and nickname lookup."""
        try:
            cards = await asyncio.to_thread(self._ocg_catalog().search, keyword)
            if cards["cards"]:
                return cards["cards"]
        except (ValueError, sqlite3.Error, OSError):
            pass
        return await super()._search_cards(keyword)

    async def _ocg_search(self, keyword: str, page: int = 1) -> dict:
        if not keyword.strip() or len(keyword) > 150 or not 1 <= page <= 10000:
            raise ValueError("请输入卡名/卡号，页码范围 1～10000。")
        try:
            result = await asyncio.to_thread(self._ocg_catalog().search, keyword, page)
            if result["total"]:
                if page > result["pages"]:
                    raise ValueError(f"页码超出最大值 {result['pages']}。")
                if self._ocg_pool_path() != self._resolve_cards_cdb():
                    result["source"] = "自动更新资料卡池"
                return result
        except (sqlite3.Error, OSError):
            pass
        except ValueError as exc:
            if "页码" in str(exc):
                raise
        # Reuse the guarded remote query/cache, retaining all pages.
        cards = await super()._search_cards(keyword)
        pages = (len(cards) + 4) // 5
        if cards and page > pages:
            raise ValueError(f"页码超出最大值 {pages}。")
        return {"cards": cards[(page - 1) * 5:page * 5], "total": len(cards),
                "page": page, "pages": pages, "source": "ygocdb 在线查询"}

    @Tool(
        "ygo_card_search", brief_description="缺少回答所需的关键卡片事实时查询游戏王资料；默认静默，不向群里发图。",
        detailed_description="优先使用当前会话已有的 OCG 资料；普通群聊、吐槽或提到卡名不需要逢卡必查。"
        "仅缺关键事实时查询一次，返回结构化候选卡名、卡号与完整资料；拿到完整资料后不要串联 search/inspect/image 重复查询同一卡。"
        "默认只取资料。群友明确要求查卡或看图时才设 show_to_chat=true；问题需要实际外观且尚无视觉结果时才设 read_image=true。"
        "候选不唯一时仅在缺少必要信息或需要看图时按具体卡号继续；无法判断用户指哪张卡则先确认。"
        "外观只能根据 visual.status=recognized 的 description 回答。notice_sent=true 表示展示已发送，勿重复发图。",
        parameters=[
            ToolParameterInfo(name="keyword", param_type=ToolParamType.STRING, description="卡名、俗称或卡号", required=True),
            ToolParameterInfo(name="page", param_type=ToolParamType.INTEGER, description="页码，从 1 开始", required=False),
            ToolParameterInfo(name="show_to_chat", param_type=ToolParamType.BOOLEAN, description="默认 false；仅群友明确让你查卡或看图时设 true，向当前会话发送展示并识图", required=False),
            ToolParameterInfo(name="read_image", param_type=ToolParamType.BOOLEAN, description="默认 false；仅回答实际外观需要识图时设 true，可静默读取卡图", required=False),
        ], chat_scope="all", visibility="visible", timeout_ms=90000,
    )
    async def search_card(self, keyword: str, page: int = 1, show_to_chat: bool = False,
                          read_image: bool = False, **kwargs: Any) -> dict:
        if not self.config.ocg.enabled:
            return {"success": False, "message": "OCG 卡查功能已关闭。", "results": []}
        if (self.config.ocg.legacy_qq and self._session_from(kwargs)) or show_to_chat or read_image:
            return await self._legacy_lookup_tool(keyword,page,show_to_chat=show_to_chat,read_image=read_image,**kwargs)
        try:
            result = await self._ocg_search(keyword.strip(), int(page))
            cards = result.pop("cards")
            rows = [{"id": c["id"], "name": c.get("cn_name") or c.get("sc_name"),
                     "type": c.get("data", {}).get("type", 0), "info": format_card_info(c)} for c in cards]
            content = "\n\n".join(r["info"] for r in rows)
            return {**result, "success": bool(cards), "results": rows, "count": len(rows), "notice_sent": False,
                    "visual": {"status": "not_requested", "description": ""},
                    "message": f"找到 {result['total']} 张卡，第 {result['page']}/{result['pages']} 页" if cards else "没有找到相关卡片。",
                    "content": content, "full_text": content}
        except Exception as exc:
            return {"success": False, "message": str(exc), "results": []}

    @Tool('ygo_card_inspect',brief_description='需要实际卡片外观时，按准确卡名或卡号识图；默认静默。',
        detailed_description='优先复用当前会话已有资料和视觉结果；普通聊天、吐槽不需要调用。'
        '只在回答实际外观需要识图、且尚无结果时调用；完整 search/inspect/image 返回后不要再串联同义工具。'
        '输入具体卡号取得资料与视觉描述。仅群友明确要求查卡或看图时设 show_to_chat=true。'
        'visual.status=recognized 才表示视觉识别成功；失败时可回答资料，但不能编造外观。',
        parameters=[ToolParameterInfo(name='keyword',param_type=ToolParamType.STRING,description='准确卡名或查卡返回的卡号',required=True),
                    ToolParameterInfo(name='show_to_chat',param_type=ToolParamType.BOOLEAN,description='默认 false；仅群友明确让你查卡或看图时设 true，向当前会话发送展示',required=False)],
        chat_scope='all',visibility='visible',timeout_ms=90000)
    async def inspect_card(self,keyword: str,show_to_chat: bool = False,**kwargs: Any) -> dict:
        return await self._legacy_lookup_tool(keyword,1,show_to_chat=show_to_chat,read_image=True,**kwargs)

    @Tool('ygo_card_image',brief_description='实际读取游戏王卡图；仅明确要求展示时发送，默认静默。',
        detailed_description='优先复用已有卡片资料和视觉结果；普通群聊、吐槽或只提到卡名不要调用。'
        '本工具与 ygo_card_inspect 功能相同，完整返回后不要串联 search/inspect/image 重复查询。'
        '支持准确卡名或卡号，返回资料与 visual 结果；仅群友明确要求查卡或看图时设 show_to_chat=true。'
        '只有 visual.status=recognized 才能据 description 描述画面，notice_sent 表示图片已发出，勿重复发图。',
        parameters=[ToolParameterInfo(name='card_name',param_type=ToolParamType.STRING,description='准确卡名或卡号',required=True),
                    ToolParameterInfo(name='show_to_chat',param_type=ToolParamType.BOOLEAN,description='默认 false；仅群友明确让你查卡或看图时设 true，向当前会话发送展示',required=False)],
        chat_scope='all',visibility='visible',timeout_ms=90000)
    async def get_card_image(self,card_name: str,show_to_chat: bool = False,**kwargs: Any) -> dict:
        return await self._legacy_lookup_tool(card_name,1,show_to_chat=show_to_chat,read_image=True,**kwargs)

    async def _ocg_json(self, url: str, params: dict) -> Any:
        if not url.startswith("https://") or "?" in url or "#" in url:
            raise ValueError("接口必须是没有查询串的 HTTPS 地址。")
        def fetch():
            body = guarded_request(url + "?" + urlencode(params), timeout=min(20, self.config.wiki.timeout),
                                   max_bytes=2 * 1024 * 1024, headers={"Accept": "application/json", "User-Agent": "MaiBot-OCG/1.0"})
            return json.loads(body.decode("utf-8"))
        return await asyncio.to_thread(fetch)

    @Tool(
        "ygo_ocg", brief_description="游戏王抽卡、今日卡运、猜卡、卡价、萌卡饼图、禁卡表和小蓝卡组查卡。",
        detailed_description="operation: search 默认静默查资料；inspect 读取单卡并识图，默认静默；random 随机一卡；daily 个人卡运；guess 开始猜卡并发送裁剪图；"
        "answer 用 keyword 提交答案/提示/跳过；price 集换社卡价；meta 萌卡使用统计；banlist 本地禁限表；"
        "deck 按 deck_number 查询当前小蓝卡组池的卡片。玩家与会话身份由宿主提供。"
        "卡运是娱乐。价格和统计可能过期，须保留来源与采样/查询时间。guess 返回值不会泄露答案。"
        "random 返回抽中卡的卡名、类型、效果和完整资料；命令和工具抽卡成功后都会将游戏王 OCG 抽卡记录同步到当前会话。"
        "抽卡记录意味着你已知道这次抽到什么，可据此回答卡名和效果；卡图的画面细节以实际识图结果为准。"
        "search/inspect 优先复用会话已有 OCG 资料，普通群聊、吐槽或提到卡名不要逢卡必查；缺关键事实才查一次。"
        "完整返回后不要串联同义 search/inspect/image；仅群友明确要求查卡或看图时设 show_to_chat=true，只有外观问题才需要 read_image。"
        "抽卡等其他功能保留原版展示；notice_sent=true 表示本次展示已发送，避免当场复述或重复发图，后续用户追问时按已知资料正常回答。",
        parameters=[
            ToolParameterInfo(name="operation", param_type=ToolParamType.STRING, description="功能", required=True, enum_values=OPERATIONS),
            ToolParameterInfo(name="keyword", param_type=ToolParamType.STRING, description="查卡/卡价关键词、猜卡答案、提示或跳过", required=False),
            ToolParameterInfo(name="page", param_type=ToolParamType.INTEGER, description="查询页码", required=False),
            ToolParameterInfo(name="deck_number", param_type=ToolParamType.INTEGER, description="/卡组列表 中的编号", required=False),
            ToolParameterInfo(name="show_to_chat", param_type=ToolParamType.BOOLEAN, description="仅 search/inspect 使用，默认 false；群友明确要求查卡或看图时才发送展示", required=False),
            ToolParameterInfo(name="read_image", param_type=ToolParamType.BOOLEAN, description="仅 search 使用，默认 false；需要实际外观时静默识图，inspect 始终识图", required=False),
        ], chat_scope="all", visibility="visible", timeout_ms=90000,
    )
    async def tool_ocg(self, operation: str, keyword: str = "", page: int = 1,
                       deck_number: int = 0, show_to_chat: bool = False, read_image: bool = False, **kwargs: Any) -> dict:
        if operation=='inspect':
            return await self._legacy_lookup_tool(keyword,page,show_to_chat=show_to_chat,read_image=True,**kwargs)
        if operation=='search':
            return await self.search_card(keyword,page,show_to_chat=show_to_chat,read_image=read_image,**kwargs)
        if self.config.ocg.legacy_qq and operation in ("random","daily","guess","answer","price","meta","search"):
            return await self._legacy_tool(operation,keyword,page,**kwargs)
        self._ocg_state()
        if not self.config.ocg.enabled:
            return {"success": False, "message": "OCG 卡查功能已关闭。"}
        stream = self._session_from(kwargs)
        # Never substitute a model supplied target/user for the injected caller.
        user = str(kwargs.get("user_id") or "")
        platform = str(kwargs.get("platform") or "")
        identity = f"{platform}:{user}" if user else ""
        key = (stream, identity)
        try:
            page, deck_number = int(page), int(deck_number)
            keyword = keyword.strip()
            if len(keyword) > 150 or not 1 <= page <= 10000:
                raise ValueError("关键词最多 150 字，页码范围 1～10000。")
            catalog = self._ocg_catalog()
            if operation in ("random", "guess", "answer", "daily") and not identity:
                raise ValueError("缺少宿主提供的玩家身份，请使用对应命令。")
            if operation in ("random", "guess", "answer") and not stream:
                raise ValueError("缺少当前会话信息。")
            if operation == "random":
                async with self._ocg_lock:
                    self._ocg_check_cd(catalog, "random", key)
                    card = await asyncio.to_thread(catalog.random_card)
                    self._ocg_mark_cd(catalog, "random", key)
                return {"success": True, "card_id": card["id"], "content": format_card_info(card)}
            if operation == "daily":
                data = await asyncio.to_thread(catalog.daily, identity)
                content = (f"【今日卡运 · {data['date']} · 北京时间】\n卡运值：{data['score']}/100\n"
                           f"宜：{'、'.join(data['good']) or '保持平常心'}\n忌：{'、'.join(data['avoid']) or '过度较真'}\n"
                           f"今日一卡：{data['card']['cn_name']}（{data['card']['id']}）\n娱乐结果，打牌要保持良好心态。")
                return {"success": True, **data, "card_id": data["card"]["id"], "content": content}
            if operation in ("guess", "answer"):
                async with self._ocg_lock:
                    return await self._ocg_guess(operation, keyword, key, catalog)
            if operation == "price":
                if not keyword:
                    raise ValueError("用法：/查卡价 <关键词> [页码]")
                data = parse_prices(await self._ocg_json(self.config.ocg.price_endpoint,
                    {"game_key": "ygo", "game_sub_key": "ocg", "type": "card_version", "keyword": keyword, "page": page}))
                queried_at = datetime.now(SHANGHAI).isoformat(timespec="seconds")
                rows = [f"{r['number']} {r['rarity']} {r['min_price']}元起\n{r['name_cn']} {r['name_origin']}" for r in data["results"]]
                return {"success": True, **data, "source": self.config.ocg.price_endpoint, "queried_at": queried_at,
                        "content": "【集换社卡价】\n" + ("\n\n".join(rows) or "没有找到报价。") +
                        f"\n第 {data['page']}/{data['pages']} 页；查询时间：{queried_at}；报价以平台实时页面为准。"}
            if operation == "meta":
                data = parse_metagame(await self._ocg_json(self.config.ocg.meta_endpoint,
                                                         {"type": "day", "source": "mycard-athletic"}))
                content = "【萌卡竞技 · 日使用统计】\n" + "\n".join(f"{r['name']}：{r['count']}（{r['share']:.1%}）" for r in data["results"])
                content += f"\n样本计数：{data['total']}；更新时间：{'、'.join(data['updated']) or '接口未提供'}\n来源：萌卡 mycard-athletic；不是全部 OCG 环境或胜率。"
                result = {"success": True, **data, "source": self.config.ocg.meta_endpoint, "content": content,
                          "queried_at": datetime.now(SHANGHAI).isoformat(timespec="seconds")}
                if stream:
                    result["image_sent"] = await self._ocg_pie(result, stream)
                return result
            if operation == "banlist":
                return await asyncio.to_thread(self._ocg_banlist, keyword)
            if operation == "deck":
                return await self._ocg_deck(deck_number, keyword)
            raise ValueError("不支持的 OCG 功能。")
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("OCG %s failed: %s", operation, exc)
            return {"success": False, "message": f"查询/操作失败：{exc}"}

    def _ocg_check_cd(self, catalog: OcgCatalog, kind: str, key: tuple[str, str]) -> None:
        settings = catalog.load("settings:" + key[0], {})
        if not settings.get(kind + "_enabled", True):
            raise ValueError("本会话的抽卡功能已关闭。" if kind == "random" else "本会话的猜卡功能已关闭。")
        cd = settings.get(kind + "_cd", getattr(self.config.ocg, kind + "_cd"))
        last = catalog.load("cooldown:" + json.dumps([kind, *key]), 0)
        remaining = float(last) + cd - time.time()
        if remaining > 0:
            raise ValueError(f"冷却中，请 {int(remaining) + 1} 秒后再试。")

    @staticmethod
    def _ocg_mark_cd(catalog: OcgCatalog, kind: str, key: tuple[str, str]) -> None:
        catalog.save("cooldown:" + json.dumps([kind, *key]), time.time())

    async def _ocg_image(self, card_id: int) -> str:
        image = await asyncio.to_thread(self._local_card_image, card_id)
        return image or await self._fetch_card_image_online(card_id)

    @staticmethod
    def _ocg_crop(encoded: str) -> str:
        from PIL import Image
        with Image.open(io.BytesIO(base64.b64decode(encoded))) as image:
            if image.width < 30 or image.height < 30 or image.width * image.height > 16000000:
                raise ValueError("卡图尺寸异常。")
            # Restrict to art: neither card name nor password is visible.
            art = image.crop((int(image.width * .16), int(image.height * .23),
                              int(image.width * .84), int(image.height * .53)))
            w, h = art.size
            x, y = random.randrange(max(1, w // 2)), random.randrange(max(1, h // 2))
            cropped = art.crop((x, y, x + w // 2, y + h // 2)).resize((320, 200))
            out = io.BytesIO()
            cropped.convert("RGB").save(out, format="PNG")
        return base64.b64encode(out.getvalue()).decode("ascii")

    def _ocg_end_round(self, key: tuple[str, str]) -> None:
        self._ocg_rounds.pop(key, None)
        timer = self._ocg_timers.pop(key, None)
        if timer and timer is not asyncio.current_task():
            timer.cancel()

    async def _ocg_guess(self, operation: str, answer: str, key: tuple[str, str], catalog: OcgCatalog) -> dict:
        round_ = self._ocg_rounds.get(key)
        if round_ and time.monotonic() >= round_.deadline:
            self._ocg_end_round(key)
            return {"success": True, "finished": True, "card_id": round_.card["id"],
                    "content": f"猜卡超时，答案是【{round_.card['cn_name']}】（{round_.card['id']}）。"}
        if operation == "guess":
            generation = self._ocg_generation
            if round_:
                return {"success": False, "message": "你在本会话还有一轮猜卡，请先回答或 /猜卡 跳过。"}
            self._ocg_check_cd(catalog, "guess", key)
            card = await asyncio.to_thread(catalog.random_card)
            encoded = await self._ocg_image(card["id"])
            if not encoded:
                raise ValueError("抽到的卡片没有可用卡图，无法开始猜卡；未扣除冷却。")
            crop = await asyncio.to_thread(self._ocg_crop, encoded)
            if generation != self._ocg_generation:
                raise ValueError("插件配置或生命周期已改变，请重新开始猜卡。")
            sent = await self.ctx.send.image(crop, key[0])
            if not sent:
                raise ValueError("猜卡图片发送失败，未开始计时。")
            if generation != self._ocg_generation:
                raise ValueError("插件配置或生命周期已改变，请重新开始猜卡。")
            round_ = GuessRound(card, 3, time.monotonic() + self.config.ocg.guess_timeout)
            self._ocg_rounds[key] = round_
            self._ocg_mark_cd(catalog, "guess", key)
            self._ocg_timers[key] = asyncio.create_task(self._ocg_expire(key, round_))
            return {"success": True, "remaining": 3, "image_sent": True,
                    "content": f"猜卡已开始，你有三次机会，{self.config.ocg.guess_timeout} 秒后揭晓。用 /猜卡 <卡名或卡号> 回答，/猜卡提示 查看提示。"}
        if not round_:
            raise ValueError("你在本会话没有进行中的猜卡，请先 /猜一张卡。")
        card = round_.card
        if answer == "提示":
            from .wiki import decode_type, decode_attribute, decode_race
            data = card["data"]
            hint = "/".join(decode_type(data["type"]))
            if data["type"] & 1:
                hint += "，" + decode_attribute(data["attribute"]) + "/" + decode_race(data["race"])
            return {"success": True, "remaining": round_.remaining, "content": "提示：" + hint}
        if not answer:
            raise ValueError("用法：/猜卡 <卡名或卡号>，也可输入 提示 或 跳过。")
        names = {normal_name(card["cn_name"]), str(card["id"])}
        names.update(normal_name(a["nick_name"]) for a in catalog.aliases
                     if a["nk_type"] == 0 and normal_name(a["name"]) == normal_name(card["cn_name"]))
        correct = normal_name(answer) in names
        if answer in ("跳过", "重置") or correct:
            self._ocg_end_round(key)
            return {"success": True, "finished": True, "correct": correct, "card_id": card["id"],
                    "content": ("答对了！" if correct else "本轮结束，") + f"答案是【{card['cn_name']}】（{card['id']}）。"}
        round_.remaining -= 1
        if round_.remaining <= 0:
            self._ocg_end_round(key)
            return {"success": True, "finished": True, "correct": False, "card_id": card["id"],
                    "content": f"机会用完，答案是【{card['cn_name']}】（{card['id']}）。"}
        return {"success": True, "correct": False, "remaining": round_.remaining,
                "content": f"没有猜中，还有 {round_.remaining} 次机会。/猜卡提示 可以查看提示。"}

    async def _ocg_expire(self, key: tuple[str, str], round_: GuessRound) -> None:
        try:
            await asyncio.sleep(max(0, round_.deadline - time.monotonic()))
            if self._ocg_rounds.get(key) is round_:
                self._ocg_rounds.pop(key, None)
                await self.ctx.send.text(f"猜卡超时，答案是【{round_.card['cn_name']}】（{round_.card['id']}）。", key[0])
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Failed to publish guess timeout")
        finally:
            if self._ocg_timers.get(key) is asyncio.current_task():
                self._ocg_timers.pop(key, None)

    def _ocg_banlist(self, keyword: str) -> dict:
        path = self._lflist_path()
        if path is None:
            raise ValueError("没有找到打牌客户端使用的 lflist.conf。")
        limits = load_banlist(path)
        label = next((line[1:].strip() for line in path.read_text(encoding="utf-8-sig").splitlines() if line.startswith("!")), "首张表")
        if keyword:
            found = self._ocg_catalog().search(keyword)["cards"]
            lines = [f"{c['cn_name']}（{c['id']}）：{['禁止', '限制1', '准限制2', '无限制3'][limits.get(c['id'], 3)]}" for c in found]
            if not lines:
                raise ValueError("本地卡库未找到该卡，无法核对禁限。")
        else:
            counts = Counter(limits.values())
            lines = [f"禁止 {counts[0]}，限制 {counts[1]}，准限制 {counts[2]}。", "/禁卡表 <卡名或卡号> 查看具体卡片。"]
        return {"success": True, "banlist": label, "source": "当前打牌客户端的首张禁限表",
                "content": f"【本地禁限表 · {label}】\n" + "\n".join(lines) + "\n公共服以服务端禁限表为准。"}

    async def _ocg_deck(self, number: int, keyword: str) -> dict:
        pool = self._deck_pool
        decks = pool.list_decks("") if pool is not None else []
        if not 1 <= number <= len(decks):
            raise ValueError("卡组编号无效，请先 /卡组列表 查看当前编号。")
        stored = decks[number - 1]
        deck = parse_deck_code(stored.ydk_path.read_text(encoding="utf-8"))
        database = self._card_db
        if database is None:
            raise ValueError("本地卡库尚未准备好。")
        # Resolve all cards once in a worker; deck-pool connection stays on its owning thread.
        details = await asyncio.to_thread(database.card_details, list(deck.main + deck.extra + deck.side))
        sections = []
        rows = []
        for label, ids in (("主卡组", deck.main), ("额外卡组", deck.extra), ("副卡组", deck.side)):
            lines = []
            for card_id, count in Counter(ids).items():
                detail = details.get(card_id)
                name = detail.name if detail else f"未知卡({card_id})"
                if keyword and keyword.casefold() not in name.casefold() and keyword != str(card_id):
                    continue
                info = f"{name}（{card_id}）×{count}"
                if keyword and detail:
                    info += "\n" + detail.type_text + " " + detail.stats + "\n" + detail.effect
                lines.append(info)
                rows.append({"id": card_id, "name": name, "count": count, "section": label,
                             "effect": detail.effect if detail else ""})
            if lines:
                sections.append(label + "\n" + "\n".join(lines))
        return {"success": True, "deck_number": number, "deck_name": stored.display_name, "results": rows,
                "content": f"【卡组 #{number} · {stored.display_name}】\n" + ("\n\n".join(sections) or "该卡组中没有匹配的卡片。")}

    async def _ocg_reply(self, result: dict, stream: str, *, image: bool = False) -> tuple[bool, str, int]:
        text = str(result.get("content") or result.get("message") or "操作完成。")
        sent = await self.ctx.send.text(text, stream)
        if image and result.get("card_id") and result.get("success"):
            try:
                encoded = await self._ocg_image(int(result["card_id"]))
                if encoded:
                    await self.ctx.send.image(encoded, stream)
            except Exception:
                logger.warning("OCG card image unavailable", exc_info=True)
        return bool(sent), text.splitlines()[0], 1

    @Command("ygo_cmd_ocg_help", description="OCG 卡查与小游戏帮助", pattern=r"^\s*/?(?:ocg帮助|卡查帮助)\s*$")
    async def cmd_ocg_help(self, stream_id: str = "", **kwargs: Any) -> tuple[bool, str, int]:
        if self.config.ocg.legacy_qq:
            return await self._legacy_command("ocg帮助",stream_id,str(kwargs.get("user_id") or ""))
        return await self._ocg_reply({"content": HELP}, stream_id)

    @Command("ygo_cmd_ocg", description="OCG 查卡、分页、卡运、猜卡、卡价、饼图与卡组联动",
             pattern=r"^\s*/?(?:(?:查卡|(?i:ck)|卡图|查卡方式|选卡|查卡价|价格查询|查价格|查询价格|集换社查询|禁卡表|卡组查卡|猜卡)(?:\s+.*)?|随机一卡|抽一张卡|今日卡运|今日牌运|今日游戏王|猜一张卡|游戏王猜卡|猜卡提示|猜卡重置|下一页|上一页|查询饼图|查饼图|饼图查询)\s*$")
    async def cmd_ocg(self, text: str = "", stream_id: str = "", user_id: str = "", **kwargs: Any) -> tuple[bool, str, int]:
        if self.config.ocg.legacy_qq and self.config.ocg.enabled:
            handled=await self._legacy_command(text,stream_id,user_id,group=bool(kwargs.get("group_id",True)))
            if handled:return handled
        self._ocg_state()
        if not self.config.ocg.enabled:
            return await self._ocg_reply({"message": "OCG 卡查功能已关闭。"}, stream_id)
        parts = text.strip().lstrip("/").split(maxsplit=1)
        if not parts:
            return await self._ocg_reply({"content": HELP}, stream_id)
        command, arg = parts[0].lower(), parts[1].strip() if len(parts) > 1 else ""
        identity = (stream_id, str(kwargs.get("platform") or "") + ":" + user_id)
        caller = {**kwargs, "stream_id": stream_id, "user_id": user_id}
        try:
            if command == "查卡方式":
                if arg not in ("1", "2", "3"):
                    raise ValueError("查卡方式：1 详细文本，2 简表，3 文本加卡图。")
                self._ocg_catalog().save("mode:" + stream_id, int(arg))
                return await self._ocg_reply({"content": f"查卡方式已设为 {arg}。"}, stream_id)
            if command in ("查卡", "ck", "上一页", "下一页", "选卡"):
                if command in ("上一页", "下一页", "选卡"):
                    previous = self._ocg_searches.get(identity)
                    if previous is None:
                        raise ValueError("请先 /查卡 <卡名>。")
                    keyword, page, cards = previous
                    if command == "选卡":
                        if not arg.isdecimal() or not 1 <= int(arg) <= len(cards):
                            raise ValueError("请输入本页中的卡片序号。")
                        card = cards[int(arg) - 1]
                        return await self._ocg_reply({"success": True, "card_id": card["id"], "content": format_card_info(card)}, stream_id, image=True)
                    page += 1 if command == "下一页" else -1
                else:
                    keyword, page = self._ocg_page_arg(arg)
                result = await self._ocg_search(keyword, page)
                cards = result["cards"]
                if not cards:
                    raise ValueError("没有找到相关卡片。")
                self._ocg_searches[identity] = (keyword, page, cards)
                mode = self._ocg_catalog().load("mode:" + stream_id, 1)
                lines = [f"第 {page}/{result['pages']} 页，共 {result['total']} 张；{result['source']}"]
                lines.extend(f"{i}. " + (f"{c.get('cn_name') or c.get('sc_name')}（{c['id']}）" if mode == 2 else format_card_info(c)) for i, c in enumerate(cards, 1))
                lines.append("/下一页、/上一页 翻页；/选卡 <序号> 看详情和卡图。")
                return await self._ocg_reply({"success": True, "content": "\n\n".join(lines), "card_id": cards[0]["id"]}, stream_id, image=mode == 3)
            if command == "卡图":
                result = await super().get_card_image(arg, show_to_chat=True, **caller)
                return await self._ocg_reply(result, stream_id)
            if command in ("随机一卡", "抽一张卡"):
                return await self._ocg_reply(await self.tool_ocg("random", **caller), stream_id, image=True)
            if command in ("今日卡运", "今日牌运", "今日游戏王"):
                return await self._ocg_reply(await self.tool_ocg("daily", **caller), stream_id, image=True)
            if command in ("猜一张卡", "游戏王猜卡", "猜卡", "猜卡提示", "猜卡重置"):
                operation = "guess" if command in ("猜一张卡", "游戏王猜卡") else "answer"
                answer = {"猜卡提示": "提示", "猜卡重置": "重置"}.get(command, arg)
                return await self._ocg_reply(await self.tool_ocg(operation, answer, **caller), stream_id, image=operation == "answer" and answer != "提示")
            if command in ("查卡价", "价格查询", "查价格", "查询价格", "集换社查询"):
                keyword, page = self._ocg_page_arg(arg)
                return await self._ocg_reply(await self.tool_ocg("price", keyword, page, **caller), stream_id)
            if command in ("查询饼图", "查饼图", "饼图查询"):
                result = await self.tool_ocg("meta", **caller)
                return await self._ocg_reply(result, stream_id)
            if command == "禁卡表":
                return await self._ocg_reply(await self.tool_ocg("banlist", arg, **caller), stream_id)
            if command == "卡组查卡":
                args = arg.split(maxsplit=1)
                if not args or not args[0].isdecimal():
                    raise ValueError("用法：/卡组查卡 <卡组列表编号> [卡名]")
                return await self._ocg_reply(await self.tool_ocg("deck", args[1] if len(args) > 1 else "", deck_number=int(args[0]), **caller), stream_id)
            raise ValueError("用法见 /ocg帮助。")
        except Exception as exc:
            return await self._ocg_reply({"message": str(exc)}, stream_id)

    @staticmethod
    def _ocg_page_arg(arg: str) -> tuple[str, int]:
        parts = arg.rsplit(maxsplit=1)
        if len(parts) == 2 and re.fullmatch(r"(?:page)?[0-9]+", parts[1]):
            return parts[0], int(parts[1].removeprefix("page"))
        return arg, 1

    async def _ocg_pie(self, result: dict, stream: str) -> bool:
        """Render through the existing host capability; always retain the text table."""
        try:
            colors = ["#346beb", "#00a991", "#f0a23c", "#9a62db", "#e65c7b", "#55a8ce", "#8ca346", "#bd8260", "#7484aa", "#c25bcb", "#999999"]
            start, stops, legend = 0.0, [], []
            for index, row in enumerate(result["results"]):
                end = start + row["share"] * 100
                color = colors[index % len(colors)]
                stops.append(f"{color} {start:.3f}% {end:.3f}%")
                legend.append(f'<p><b style="color:{color}">●</b> {html.escape(row["name"])} {row["share"]:.1%}</p>')
                start = end
            page = ('<html><meta charset="utf-8"><body style="font-family:sans-serif;padding:28px;background:#f6f8fc">'
                    '<h2>萌卡竞技 · 日卡组使用统计</h2><div style="display:flex;gap:32px;align-items:center">'
                    f'<div style="width:340px;height:340px;border-radius:50%;background:conic-gradient({",".join(stops)})"></div>'
                    f'<div>{"".join(legend)}</div></div><p>样本计数：{result["total"]}；来源：mycard-athletic</p>'
                    f'<p>更新时间：{html.escape("、".join(result["updated"]) or "接口未提供")}</p></body></html>')
            rendered = await self.ctx.render.html2png(page, width=860, height=660)
            if rendered.get("image_base64"):
                return bool(await self.ctx.send.image(rendered["image_base64"], stream))
        except Exception:
            logger.warning("Unable to render metagame pie; text retained", exc_info=True)
        return False

    @Command("ygo_cmd_ocg_admin", description="设置会话抽卡/猜卡开关和冷却，或立即更新查卡禁限标记", permission="operator", timeout_ms=120000,
             pattern=r"^\s*/?(?:(?:抽卡功能|猜卡功能|抽卡cd|猜卡cd)\s+\S+|更新禁卡表)\s*$")
    async def cmd_ocg_admin(self, text: str = "", stream_id: str = "", **kwargs: Any) -> tuple[bool, str, int]:
        if self.config.ocg.legacy_qq and self.config.ocg.enabled:
            if not await self._legacy_admin_allowed(str(kwargs.get('user_id') or ''),str(kwargs.get('group_id') or ''),str(kwargs.get('platform') or 'qq')):
                return False,'无管理权限',1
            return await self._legacy_admin(text,stream_id)
        try:
            if not self.config.ocg.enabled:
                raise ValueError("OCG 卡查功能已关闭。")
            parts = text.strip().lstrip("/").split()
            catalog = self._ocg_catalog()
            if parts == ["更新禁卡表"]:
                await asyncio.to_thread(self._ocg_update_banlist)
                return await self._ocg_reply({"content": "已下载 YGOPro 上游禁限表参考副本到插件数据目录 ocgbot/lflist.reference.conf。\n对局使用的本地表未替换；确认规则和生效日期后由部署者更新客户端 Data/lflist.conf。/禁卡表 始终读取实际对局表。"}, stream_id)
            if len(parts) != 2:
                raise ValueError("用法：/抽卡功能 on|off、/猜卡功能 on|off、/抽卡cd <秒>、/猜卡cd <秒>")
            command, value = parts
            kind = "random" if command.startswith("抽卡") else "guess"
            settings = catalog.load("settings:" + stream_id, {})
            if command.endswith("功能"):
                if value.lower() not in ("on", "off"):
                    raise ValueError("开关参数必须是 on 或 off。")
                settings[kind + "_enabled"] = value.lower() == "on"
            else:
                if not value.isdecimal() or not 0 <= int(value) <= 86400:
                    raise ValueError("冷却秒数必须在 0～86400 之间。")
                settings[kind + "_cd"] = int(value)
            catalog.save("settings:" + stream_id, settings)
            return await self._ocg_reply({"content": f"本会话的{command}已设为 {value}。"}, stream_id)
        except Exception as exc:
            return await self._ocg_reply({"message": str(exc)}, stream_id)

    def _ocg_update_banlist(self) -> None:
        data = guarded_request(BANLIST_URL, timeout=min(20, self.config.wiki.timeout), max_bytes=512 * 1024)
        text = data.decode("utf-8-sig")
        if not any(line.startswith("!") for line in text.splitlines()):
            raise ValueError("上游没有返回有效的禁限表，原文件保留。")
        directory = self._ocg_catalog().data_dir
        directory.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=directory,
                                         prefix="lflist.", suffix=".tmp", delete=False) as handle:
            handle.write(text)
            temporary = Path(handle.name)
        try:
            load_banlist(temporary)
            temporary.replace(directory / "lflist.reference.conf")
        finally:
            temporary.unlink(missing_ok=True)
