"""Versioned, offline rule reminders with exact applicability filters.

Retrieval similarity only orders eligible documents. It cannot waive a kind,
phase, selection purpose or effect-source restriction, and it cannot create a
legal game action. General rules describe conditional mechanics, not a claim
that their conditions are fulfilled by the current board.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Iterable, Mapping
from urllib.parse import urlparse

from .knowledge_retrieval import RetrievalDocument
from .selection_context import source


_KINDS = frozenset({
    "idle_action", "select_card", "select_option", "select_yesno", "select_effectyn",
    "chain_choice", "chain_action", "sort_chain", "negate_gate", "battle_action",
    "select_sum", "select_position", "attack_target", "disable_target", "select_place",
    "select_turn_order", "select_counter", "sort_card", "announce_number", "announce_card",
})
_PHASES = frozenset({1, 2, 4, 8, 16, 32, 64, 128, 256, 512})
_OFFICIAL_HOSTS = frozenset({"www.yugioh-card.com", "img.yugioh-card.com", "www.db.yugioh-card.com"})
_ID = re.compile(r"^ocg-[a-z0-9]+(?:-[a-z0-9]+)*$")
_FIELDS = frozenset({"id", "title", "text", "source_url", "source_section", "ruleset", "revision", "kinds", "phases", "tags"})
_OPTIONAL_FIELDS = frozenset({"source_card_ids", "hints"})


def _integer(value) -> int | None:
    if type(value) is int:
        return value
    if isinstance(value, str) and re.fullmatch(r"[0-9]{1,10}", value):
        return int(value)
    return None


def _unique_object(pairs: list) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate rule JSON field")
        result[key] = value
    return result


def _strings(value, *, maximum: int, item_maximum: int = 100) -> bool:
    return (isinstance(value, list) and len(value) <= maximum
            and all(isinstance(v, str) and 0 < len(v) <= item_maximum
                    and not any(ord(c) < 32 for c in v) for v in value)
            and len(set(value)) == len(value))


def _official_url(value) -> bool:
    if not isinstance(value, str) or len(value) > 500:
        return False
    try:
        url = urlparse(value)
        return (url.scheme == "https" and url.hostname in _OFFICIAL_HOSTS
                and url.username is None and url.password is None and url.port is None
                and url.path.startswith(("/japan/", "/asia/", "/yugiohdb/")))
    except ValueError:
        return False


def load_rule_documents(path: str | Path, ruleset: str = "ocg") -> list[RetrievalDocument]:
    """Load a reviewed rule pack, or raise ValueError for corrupt/unbound input.

    This release supports OCG only. TCG/Rush/custom rules must not silently
    inherit OCG reminders. Loading never makes network requests.
    """
    if ruleset != "ocg":
        return []
    path = Path(path)
    if path.stat().st_size > 256 * 1024:
        raise ValueError("rule pack exceeds 256 KiB")
    try:
        pack = json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=_unique_object)
    except (UnicodeError, RecursionError) as exc:
        raise ValueError("invalid rule pack encoding or nesting") from exc
    if not isinstance(pack, dict) or pack.get("schema_version") != 1 or pack.get("ruleset") != "ocg":
        raise ValueError("unsupported rule pack schema or ruleset")
    records = pack.get("documents")
    if not isinstance(records, list) or not 1 <= len(records) <= 100:
        raise ValueError("rule pack needs 1..100 documents")
    result, seen = [], set()
    for item in records:
        if (not isinstance(item, dict) or not _FIELDS <= item.keys()
                or set(item) - (_FIELDS | _OPTIONAL_FIELDS)):
            raise ValueError("rule record fields missing or unknown")
        if not isinstance(item["id"], str) or not _ID.fullmatch(item["id"]) or item["id"] in seen:
            raise ValueError("invalid or duplicate rule id")
        if item["ruleset"] != ruleset or not _official_url(item["source_url"]):
            raise ValueError("rule must bind matching ruleset and official source")
        for field, maximum in (("title", 100), ("text", 800), ("revision", 100), ("source_section", 200)):
            value = item[field]
            if (not isinstance(value, str) or not value.strip() or len(value) > maximum
                    or any(ord(c) < 32 for c in value)):
                raise ValueError("invalid rule text metadata")
        if not _strings(item["kinds"], maximum=len(_KINDS)) or not item["kinds"] or not set(item["kinds"]) <= _KINDS:
            raise ValueError("unsupported rule decision kind")
        if not _strings(item["tags"], maximum=20):
            raise ValueError("invalid rule tags")
        phases = item["phases"]
        if (not isinstance(phases, list) or any(type(v) is not int or v not in _PHASES for v in phases)
                or len(set(phases)) != len(phases)):
            raise ValueError("unsupported rule phase")
        for field in ("source_card_ids", "hints"):
            if field in item:
                values = item[field]
                if (not isinstance(values, list) or not 1 <= len(values) <= 32
                        or any(type(v) is not int or not 0 < v <= 0xFFFFFFFF for v in values)
                        or len(set(values)) != len(values)):
                    raise ValueError("invalid rule source or purpose restriction")
        seen.add(item["id"])
        metadata = {key: value for key, value in item.items() if key not in {"id", "text"}}
        metadata["source_type"] = "rule"
        result.append(RetrievalDocument(id=item["id"], text=item["text"], metadata=metadata))
    return result


def _phase(question: Mapping) -> int | None:
    explicit = _integer(question.get("phase"))
    if "phase" in question and explicit not in _PHASES:
        return None
    if "state" not in question:
        return explicit
    try:
        state = question["state"]
        state = json.loads(state) if isinstance(state, str) else state
        if not isinstance(state, dict):
            return None
        state_phase = _integer(state.get("phase"))
    except (ValueError, TypeError, RecursionError):
        return None
    # A supplied snapshot with missing/unknown/conflicting phase is not evidence.
    if state_phase not in _PHASES or (explicit is not None and explicit != state_phase):
        return None
    return state_phase


def eligible_rules(documents: Iterable[RetrievalDocument], question: Mapping,
                   ruleset: str = "ocg") -> list[RetrievalDocument]:
    """Apply exact restrictions before lexical/vector ranking, fail closed.

    Metadata `source_card_ids` binds the protocol's explicitly identified
    activating/resolving effect source, never arbitrary cards present on board.
    An empty `phases` list means a phase-independent general rule; missing phase
    only excludes phase-restricted rules. `my_phase` is not a phase identifier.
    """
    if ruleset != "ocg" or not isinstance(question, Mapping):
        return []
    kind = question.get("kind")
    if not isinstance(kind, str) or kind not in _KINDS:
        return []
    if question.get("ruleset", ruleset) != ruleset:
        return []
    phase = _phase(question)
    hint = _integer(question.get("hint"))
    # selection_context.source supplies provenance checks; reject lossy integer
    # coercions (bool/float) before allowing any card-specific document.
    source_card = source(question)["card"] if _integer(question.get("selection_source_card")) else 0
    if question.get("selection_source_status") == "activating" and any(
        _integer(question.get(key)) is None for key in (
            "selection_source_chain_index", "selection_source_player", "selection_source_location"
        )
    ):
        source_card = 0
    result = []
    for doc in documents:
        meta = doc.metadata
        if meta.get("source_type") != "rule" or meta.get("ruleset") != ruleset:
            continue
        if kind not in meta.get("kinds", ()):
            continue
        phases = meta.get("phases")
        if not isinstance(phases, (list, tuple)) or (phases and phase not in phases):
            continue
        if "hints" in meta and hint not in meta["hints"]:
            continue
        if "source_card_ids" in meta and (source_card <= 0 or source_card not in meta["source_card_ids"]):
            continue
        result.append(doc)
    return result
