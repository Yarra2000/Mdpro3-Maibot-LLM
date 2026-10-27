"""Read-only facts for local daily study; no client, chat, or deck mutations."""
from __future__ import annotations

import hashlib
import json
from collections import Counter

from maibot_sdk import API


class DailyStudyAPI:
    @API("xiaolan_ygo_study", public=True, version="1", description=(
        "小蓝日常研读资料，只读。action=status返回卡组目录和资料可用性；deck读取deck_number对应真实卡表与卡文，"
        "0跟随固定卡组；review读取已保存的电脑练习结果和复盘建议。不开房、不发消息、不更改卡组或复盘库。"))
    async def xiaolan_ygo_study(self, action: str = "status", deck_number: int = 0):
        pool = getattr(self, "_deck_pool", None)
        cards = getattr(self, "_card_db", None)
        numbered = dict(pool.numbered_decks("")) if pool else {}
        card_ready = bool(cards and getattr(cards,"available",False))
        if action == "status":
            history = self._daily_read().get("history", [])
            return {"ready": bool(numbered and card_ready), "deck_ready": bool(numbered and card_ready),
                    "review_ready": bool(history or (getattr(self,"_lessons",None) and self._lessons.search("",limit=1))), "read_only": True,
                    "decks": [{"number": n, "name": d.display_name} for n, d in list(numbered.items())[:100]]}
        if action == "deck":
            if isinstance(deck_number, bool) or not isinstance(deck_number, int) or deck_number < 0:
                return {"success": False, "error": "卡组编号必须是非负整数"}
            if not numbered or not card_ready:return {"success": False, "error": "真实卡组或卡库尚未就绪"}
            deck = numbered.get(deck_number) if deck_number else (pool.fixed_deck() or next(iter(numbered.values())))
            if deck is None:return {"success": False, "error": "卡组编号不在目录中"}
            main, extra = self._stored_deck_cards(deck)
            if not main:return {"success": False, "error": "无法读取真实卡表，未提供推测内容"}
            counts = Counter((*main, *extra))
            details = cards.card_details(list(counts))
            sources = []
            for card_id, detail in list(details.items())[:60]:
                sources.append({"id": "card:" + str(card_id), "kind": "card_database", "card_id": card_id,
                    "name": detail.name, "count": counts[card_id], "type": detail.type_text,
                    "stats": detail.stats, "effect": detail.effect[:2200]})
            fingerprint = hashlib.sha256(json.dumps([list(main), list(extra)]).encode()).hexdigest()
            return {"success": bool(sources), "read_only": True,
                    "deck": {"number": next((n for n,d in numbered.items() if d==deck), 0),
                        "name": deck.display_name, "main_count": len(main), "extra_count": len(extra),
                        "fingerprint": fingerprint}, "sources": sources,
                    "missing_card_ids": [i for i in counts if i not in details]}
        if action == "review":
            sources = []
            for record in self._daily_read().get("history", [])[-5:]:
                if not record.get("run_id"):continue
                sources.append({"id": "game:" + str(record["run_id"]), "kind": "practice_record",
                    **{k:record[k] for k in ["status", "deck", "opponent", "started_at", "finished_at", "note"] if k in record},
                    "result": {k:v for k,v in (record.get("result") or {}).items()
                               if k in ["winner_is_self", "turns", "duration_seconds"]}})
            lessons = getattr(self, "_lessons", None)
            if lessons:
                for item in lessons.search("", limit=5):
                    sources.append({"id": "lesson:" + str(item.lesson_id), "kind": "model_review_suggestion",
                        "deck": item.deck, "lesson": item.lesson[:2200], "validated": bool(item.validated),
                        "interpretation_not_proven_optimal": True})
            return {"success": True, "read_only": True, "sources": sources,
                    "scope": "保存的电脑练习与模型复盘建议，不代表全部真人对局"}
        return {"success": False, "error": "仅支持 status、deck、review；本接口不能开房或发消息"}
