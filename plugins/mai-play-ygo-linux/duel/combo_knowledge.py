"""只读加载版本绑定的 JSON 路线，为合法动作决策提供有限长度的参考资料。"""
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, FrozenSet, List, Mapping, Optional, Sequence, Tuple
from urllib.parse import urlparse
import hashlib
import json
import logging
import re
import sqlite3

from .cards import CardDatabase, CardDatabaseError, CardDetail
from .combo_routes import compile_plan, validate_plan


_KEY = re.compile(r"^[a-z][a-z0-9_-]{0,63}$")
_HASH = re.compile(r"^[a-f0-9]{64}$")
_ZONES = {"hand", "mine", "my_spell"}
_KINDS = {"idle_action", "select_card", "select_option", "select_yesno", "select_effectyn", "chain_choice", "chain_action", "sort_chain", "negate_gate", "battle_action", "select_sum"}
_PHASES = {1, 2, 4, 8, 16, 32, 64, 128, 256, 512}
_PHASE_TEXT = {str(value) for value in _PHASES}


def _selecting_available_sheou(question: Mapping[str, str]) -> bool:
    """A real extra-deck choice supersedes the 'cannot fuse' opening fallback.

    This only removes an inapplicable reference; it does not choose a target,
    infer a fusion effect, or assume the later material selection succeeded.
    """
    if question.get("kind") != "select_card" or question.get("hint") != "509":
        return False
    lines = str(question.get("option", "")).splitlines()
    if not 1 <= len(lines) <= 255:
        return False
    seen, available = set(), False
    for line in lines:
        fields = line.split(";")
        if (len(fields) < 8 or len(fields[0]) > 3 or not fields[0].isascii() or not fields[0].isdecimal()
                or not 0 < int(fields[0]) <= 255 or fields[0] in seen):
            return False
        seen.add(fields[0])
        available |= fields[1] == "24799107" and fields[5:7] == ["0", "64"]
    return available


def card_fingerprint(detail: CardDetail) -> str:
    """卡名、清洗后的卡文、类型与等级共同绑定，避免只凭卡名匹配。"""
    value = {"code": detail.card_id, "name": detail.name, "effect": detail.effect, "type": detail.type_text, "level": detail.level}
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def file_fingerprint(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _text(value: Any, maximum: int = 160) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > maximum or any(ord(c) < 32 for c in value):
        raise ValueError("文本为空、过长或含控制字符")
    return value


def _key(value: Any) -> str:
    if not isinstance(value, str) or not _KEY.fullmatch(value):
        raise ValueError("标识符无效")
    return value


def _integer(value: Any, minimum: int, maximum: int) -> int:
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError("整数类型或范围无效")
    return value


def _object(value: Any, fields: Sequence[str]) -> Dict[str, Any]:
    if not isinstance(value, dict) or set(value) != set(fields):
        raise ValueError("字段缺失或存在未知字段")
    return value


def _list(value: Any, minimum: int, maximum: int) -> list:
    if not isinstance(value, list) or not minimum <= len(value) <= maximum:
        raise ValueError("列表长度无效")
    return value


def _strings(value: Any, minimum: int, maximum: int) -> Tuple[str, ...]:
    return tuple(_text(item) for item in _list(value, minimum, maximum))


def _unique_object(pairs: list) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("JSON 包含重复字段")
        result[key] = value
    return result


def read_document(path: Path) -> Dict[str, Any]:
    if path.stat().st_size > 128 * 1024:
        raise ValueError("单份知识文件超过 128 KiB")
    try:
        document = json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=_unique_object)
    except RecursionError as exc:
        raise ValueError("JSON 嵌套过深") from exc
    if not isinstance(document, dict):
        raise ValueError("知识文件顶层必须是对象")
    pending = [(document, 0)]
    while pending:
        value, depth = pending.pop()
        if depth > 16:
            raise ValueError("JSON 嵌套超过 16 层")
        if isinstance(value, dict):
            pending.extend((child, depth + 1) for child in value.values())
        elif isinstance(value, list):
            pending.extend((child, depth + 1) for child in value)
    return document


def validate_document(document: Any) -> None:
    """运行期不依赖 jsonschema；与随仓库 schema 保持相同字段和引用约束。"""
    data = _object(document, ("schema_version", "id", "enabled", "mode", "revision", "card_database_sha256", "cards", "rules", "recipes"))
    if data["schema_version"] not in ("1.0.0", "1.1.0") or data["mode"] != "advisory" or type(data["enabled"]) is not bool:
        raise ValueError("不支持的知识格式、模式或开关")
    _key(data["id"])
    _integer(data["revision"], 1, 1000000)
    if not isinstance(data["card_database_sha256"], str) or not _HASH.fullmatch(data["card_database_sha256"]):
        raise ValueError("缺少卡库 SHA-256")
    cards = data["cards"]
    if not isinstance(cards, dict) or not 1 <= len(cards) <= 32:
        raise ValueError("卡片数量无效")
    codes = set()
    for key, card in cards.items():
        _key(key)
        _object(card, ("code", "name", "fingerprint"))
        code = _integer(card["code"], 1, 2147483647)
        if code in codes:
            raise ValueError("卡号重复")
        codes.add(code)
        _text(card["name"], 80)
        if not isinstance(card["fingerprint"], str) or not _HASH.fullmatch(card["fingerprint"]):
            raise ValueError("卡文指纹无效")
    _strings(data["rules"], 0, 5)
    ids = set()
    for recipe in _list(data["recipes"], 1, 32):
        fields = ("id", "title", "priority", "kinds", "turn_player", "phases", "entry", "uses", "steps", "guards", "sources")
        _object(recipe, fields + (("plan",) if data["schema_version"] == "1.1.0" else ()))
        identifier = _key(recipe["id"])
        if identifier in ids:
            raise ValueError("路线标识重复")
        ids.add(identifier)
        _text(recipe["title"], 80)
        _integer(recipe["priority"], 0, 1000)
        kinds = _strings(recipe["kinds"], 1, len(_KINDS))
        if len(set(kinds)) != len(kinds) or not set(kinds) <= _KINDS:
            raise ValueError("问题类型无效或重复")
        if recipe["turn_player"] not in ("self", "opponent", "either"):
            raise ValueError("行动方无效")
        phases = _list(recipe["phases"], 1, len(_PHASES))
        if any(type(value) is not int or value not in _PHASES for value in phases) or len(set(phases)) != len(phases):
            raise ValueError("阶段无效或重复")
        uses = _strings(recipe["uses"], 1, 32)
        if len(set(uses)) != len(uses) or not set(uses) <= cards.keys():
            raise ValueError("路线引用未知卡片或重复引用")
        if "plan" in recipe:
            validate_plan(recipe["plan"], set(uses))
        for requirement in _list(recipe["entry"], 1, 8):
            _object(requirement, ("cards", "zones", "min"))
            refs = _strings(requirement["cards"], 1, 32)
            zones = _strings(requirement["zones"], 1, 3)
            if not set(refs) <= set(uses) or len(set(refs)) != len(refs) or not set(zones) <= _ZONES or len(set(zones)) != len(zones):
                raise ValueError("入口卡片或区域无效")
            _integer(requirement["min"], 1, 10)
        _strings(recipe["steps"], 1, 8)
        _strings(recipe["guards"], 1, 5)
        for source in _strings(recipe["sources"], 1, 6):
            url = urlparse(source)
            if url.scheme != "https" or url.netloc != "www.db.yugioh-card.com" or not url.path.startswith("/yugiohdb/"):
                raise ValueError("来源需要官方卡片数据库 HTTPS 链接")


@dataclass(frozen=True)
class Requirement:
    codes: FrozenSet[int]
    zones: Tuple[str, ...]
    minimum: int


@dataclass(frozen=True)
class Recipe:
    identifier: str
    title: str
    priority: int
    kinds: FrozenSet[str]
    turn_player: str
    phases: FrozenSet[int]
    entry: Tuple[Requirement, ...]
    steps: Tuple[str, ...]
    guards: Tuple[str, ...]
    rules: Tuple[str, ...]
    plan: str = ""


@dataclass(frozen=True)
class ComboKnowledge:
    recipes: Tuple[Recipe, ...]
    revision: str
    max_recipes: int = 2
    max_chars: int = 1800

    def render(self, question: Mapping[str, str]) -> Tuple[str, Tuple[str, ...]]:
        """每次只根据本题自方已知卡片匹配，不缓存对手隐藏信息或假设墓地内容。"""
        phase = str(question.get("phase", ""))
        player = question.get("my_phase")
        if phase not in _PHASE_TEXT or player not in ("0", "1"):
            return "", ()
        zones = {}
        for zone in _ZONES:
            known = []
            for line in str(question.get(zone, "")).splitlines()[:80]:
                code = line.partition(";")[0].strip()
                if code.isascii() and code.isdecimal() and len(code) <= 10 and int(code) > 0:
                    known.append(int(code))
            zones[zone] = known
        header = (
            "【本地 Combo 参考资料；不是动作指令】\n"
            "仅用当前合法候选行动，不能改答复格式；未结算不算成功。入口只证明已知卡片存在，"
            "不证明效果未用、通召尚存或后续卡片可用。缺条件、被无效或局面变化时重新判断。\n"
            f"资料版本：{self.revision[:12]}\n"
        )
        result, selected = header, []
        for recipe in self.recipes:
            if recipe.identifier == "dragonmaid-basic/chamber-tidying" and _selecting_available_sheou(question):
                continue
            if question.get("kind") not in recipe.kinds or int(phase) not in recipe.phases:
                continue
            if recipe.turn_player != "either" and (recipe.turn_player == "self") != (player == "1"):
                continue
            if any(sum(code in requirement.codes for zone in requirement.zones for code in zones[zone]) < requirement.minimum for requirement in recipe.entry):
                continue
            block = f"\n路线 {recipe.identifier}：{recipe.title}\n"
            block += "\n".join(f"{index}. {step}" for index, step in enumerate(recipe.steps, 1))
            block += "\n限制：" + "；".join(recipe.guards)
            if not selected and recipe.rules:
                block += "\n共同原则：" + "；".join(recipe.rules)
            block += "\n"
            if len(result) + len(block) > self.max_chars:
                continue
            result += block
            selected.append(recipe.identifier)
            if len(selected) >= self.max_recipes:
                break
        return (result, tuple(selected)) if selected else ("", ())


def load_knowledge(directory: Path, card_db: Optional[CardDatabase], *, logger: Optional[logging.Logger] = None, max_recipes: int = 2, max_chars: int = 1800) -> Optional[ComboKnowledge]:
    """每局开始时固定一份不可变快照；坏文件或卡库不匹配时保留原决策流程。"""
    if card_db is None or not card_db.available or card_db.path is None:
        if logger:
            logger.warning("Combo 知识未启用：卡库不可用")
        return None
    try:
        database_hash = file_fingerprint(card_db.path)
        paths = sorted(directory.glob("*.json"))
        if not paths or len(paths) > 32:
            raise ValueError("知识目录为空或超过 32 份文件")
    except (OSError, ValueError) as exc:
        if logger:
            logger.warning("Combo 知识加载失败：%s", exc)
        return None
    recipes, revisions, identifiers = [], [], set()
    for path in paths:
        try:
            document = read_document(path)
            validate_document(document)
            if not document["enabled"]:
                continue
            if document["card_database_sha256"] != database_hash:
                raise ValueError("卡库 SHA-256 与知识文件不一致")
            cards = document["cards"]
            details = card_db.card_details([value["code"] for value in cards.values()])
            for value in cards.values():
                detail = details.get(value["code"])
                if detail is None or detail.name != value["name"] or card_fingerprint(detail) != value["fingerprint"]:
                    raise ValueError("卡号、卡名或卡文指纹与卡库不一致")
            pending = []
            for value in document["recipes"]:
                identifier = document["id"] + "/" + value["id"]
                if identifier in identifiers:
                    raise ValueError("跨文件路线标识重复")
                entry = tuple(Requirement(frozenset(cards[key]["code"] for key in item["cards"]), tuple(item["zones"]), item["min"]) for item in value["entry"])
                pending.append(Recipe(identifier, value["title"], value["priority"], frozenset(value["kinds"]), value["turn_player"], frozenset(value["phases"]), entry, tuple(value["steps"]), tuple(value["guards"]), tuple(document["rules"]), compile_plan(value["plan"], cards) if "plan" in value else ""))
            recipes.extend(pending)
            identifiers.update(item.identifier for item in pending)
            revisions.append(json.dumps(document, ensure_ascii=False, sort_keys=True, separators=(",", ":")))
        except (OSError, UnicodeError, ValueError, CardDatabaseError, sqlite3.Error) as exc:
            if logger:
                logger.warning("跳过 Combo 知识 %s：%s", path.name, exc)
    if not recipes:
        return None
    recipes.sort(key=lambda recipe: (-recipe.priority, recipe.identifier))
    revision = hashlib.sha256("\n".join(revisions).encode("utf-8")).hexdigest()
    return ComboKnowledge(tuple(recipes), revision, min(max(int(max_recipes), 1), 3), min(max(int(max_chars), 512), 4000))
