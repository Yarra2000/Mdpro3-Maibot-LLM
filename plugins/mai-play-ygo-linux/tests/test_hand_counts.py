"""Public hand counts through protocol -> recorder -> field state, no model/network.

MOVE followed by SET is grounded in the retained 0x1362 native fixture:
wire sequences 161/163, 178/180, 195/197 and 212/214. SET must not debit
the hand for a second time. Card identity is unnecessary for these counts.
"""
from pathlib import Path
import struct
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from duel.fieldstate import FieldState
from duel.protocol import CardLocation, DuelEvent, Frame, Msg, ProtocolError, Stoc, parse_game_message
from duel.recorder import DuelRecorder

HAND = int(CardLocation.HAND)
DECK = int(CardLocation.DECK)
MONSTER = int(CardLocation.MONSTER_ZONE)
SPELL = int(CardLocation.SPELL_ZONE)
GRAVE = int(CardLocation.GRAVE)
REMOVED = int(CardLocation.REMOVED)
CARD = 90000123


def feed(recorder, kind, payload=b""):
    recorder.feed("to_client", Frame(Stoc.GAME_MSG, bytes([int(kind)]) + payload))


def start(recorder, player=0):
    feed(recorder, Msg.START, struct.pack("<BBIIHHHH", player, 5, 8000, 8000, 40, 15, 40, 15))


def draw(recorder, player, codes):
    feed(recorder, Msg.DRAW, bytes([player, len(codes)]) + b"".join(struct.pack("<I", c) for c in codes))


def move(recorder, old, new, *, card=CARD):
    # card, previous controller/location/sequence/position, current tuple, reason
    payload = struct.pack("<I4B4BI", card, *old, 1, *new, 1, 0)
    feed(recorder, Msg.MOVE, payload)


def shuffle(recorder, player, count):
    feed(recorder, Msg.SHUFFLE_HAND, bytes([player, count]) + struct.pack("<I", CARD) * count)


def hands(recorder):
    return [recorder.field_state.players[i].hand for i in (0, 1)]


def test_counts_are_unknown_before_start_and_draw_does_not_invent_opening_hand():
    recorder = DuelRecorder()
    assert hands(recorder) == [None, None]
    draw(recorder, 0, [CARD])
    move(recorder, (0, DECK, 0), (0, HAND, 0))
    assert hands(recorder) == [None, None]
    feed(recorder, Msg.NEW_TURN, b"\x00")
    assert hands(recorder) == [None, None]


@pytest.mark.parametrize("player", [0, 1])
def test_valid_start_and_both_opening_draws_include_masked_opponent_cards(player):
    recorder = DuelRecorder()
    start(recorder, player)
    assert hands(recorder) == [0, 0]
    draw(recorder, 0, [CARD] * 5)
    draw(recorder, 1, [0] * 5)
    assert hands(recorder) == [5, 5]
    draw(recorder, 1, [0])
    assert hands(recorder) == [5, 6]
    start(recorder, player)
    assert hands(recorder) == [0, 0]


@pytest.mark.parametrize("player", [-1, 2, 7])
def test_unknown_or_observer_start_does_not_claim_empty_hands(player):
    state = FieldState()
    state.apply(DuelEvent("duel_start", player=0))
    state.apply(DuelEvent("draw", player=0, value=3))
    state.apply(DuelEvent("duel_start", player=player))
    assert [state.players[i].hand for i in (0, 1)] == [None, None]


@pytest.mark.parametrize("zone", [DECK, MONSTER, SPELL, GRAVE, REMOVED, int(CardLocation.EXTRA)])
def test_movement_into_and_out_of_hand_counts_current_cards_not_cumulative_draws(zone):
    recorder = DuelRecorder()
    start(recorder)
    move(recorder, (0, zone, 0), (0, HAND, 0))
    assert hands(recorder) == [1, 0]
    move(recorder, (0, HAND, 0), (0, zone, 0))
    assert hands(recorder) == [0, 0]


def test_reordering_one_hand_is_net_zero_and_transferring_to_other_hand_changes_both():
    recorder = DuelRecorder()
    start(recorder)
    draw(recorder, 0, [CARD, CARD])
    draw(recorder, 1, [0])
    move(recorder, (0, HAND, 0), (0, HAND, 1))
    assert hands(recorder) == [2, 1]
    move(recorder, (0, HAND, 1), (1, HAND, 1), card=0)
    assert hands(recorder) == [1, 2]


def test_overlay_location_bits_do_not_masquerade_as_hand():
    recorder = DuelRecorder()
    start(recorder)
    draw(recorder, 0, [CARD] * 2)
    move(recorder, (0, 0x80 | HAND, 0), (0, GRAVE, 0))
    move(recorder, (0, MONSTER, 0), (0, 0x80 | HAND, 0))
    assert hands(recorder) == [2, 0]


@pytest.mark.parametrize("announcement,zone,position", [(Msg.SET, SPELL, 10), (Msg.SUMMONING, MONSTER, 1), (Msg.SPSUMMONING, MONSTER, 1)])
def test_move_plus_set_or_summon_announcement_debits_hand_only_once(announcement, zone, position):
    recorder = DuelRecorder()
    start(recorder)
    draw(recorder, 0, [CARD] * 5)
    move(recorder, (0, HAND, 0), (0, zone, 0))
    feed(recorder, announcement, struct.pack("<I4B", CARD, 0, zone, 0, position))
    assert hands(recorder) == [4, 0]


def test_inconsistent_negative_count_becomes_unknown_until_absolute_shuffle_sync():
    recorder = DuelRecorder()
    start(recorder)
    move(recorder, (0, HAND, 0), (0, GRAVE, 0))
    assert hands(recorder) == [None, 0]
    draw(recorder, 0, [CARD])
    assert hands(recorder) == [None, 0]
    shuffle(recorder, 0, 3)
    assert hands(recorder) == [3, 0]
    shuffle(recorder, 0, 0)
    assert hands(recorder) == [0, 0]


def test_shuffle_header_count_is_authoritative_without_recording_private_card_identity():
    payload = bytes([1, 2]) + struct.pack("<II", CARD, CARD + 1)
    event = parse_game_message(Msg.SHUFFLE_HAND, payload)
    assert (event.kind, event.player, event.value) == ("hand_count", 1, 2)
    assert event.card_id == 0 and not event.data
    recorder = DuelRecorder()
    recorder._apply(event)
    assert hands(recorder) == [None, 2]
    assert CARD not in recorder.field_state.seen_ids(1)


@pytest.mark.parametrize("payload", [b"", b"\x00", b"\x00\x01", b"\x01\x02" + b"\x00" * 4])
def test_truncated_shuffle_is_not_accepted_as_an_authoritative_count(payload):
    with pytest.raises(ProtocolError):
        parse_game_message(Msg.SHUFFLE_HAND, payload)


@pytest.mark.parametrize("kind,payload", [
    (Msg.RELOAD_FIELD, b""),
    (Msg.TAG_SWAP, bytes([0, 30, 0, 0, 7]) + b"\x00" * (4 + 7 * 4)),
])
def test_unimplemented_resynchronization_marks_both_counts_unknown(kind, payload):
    recorder = DuelRecorder()
    start(recorder)
    draw(recorder, 0, [CARD] * 5)
    draw(recorder, 1, [0] * 5)
    event = parse_game_message(kind, payload)
    assert event.kind == "hand_counts_unknown"
    feed(recorder, kind, payload)
    assert hands(recorder) == [None, None]
    shuffle(recorder, 1, 2)
    assert hands(recorder) == [None, 2]


def test_snapshot_maps_duel_player_one_to_self_and_never_discloses_hand_identity():
    recorder = DuelRecorder()
    recorder.feed("to_client", Frame(Stoc.TYPE_CHANGE, b"\x10"))  # lobby position 0
    for slot, name in [(0, "小蓝"), (1, "真人")]:
        recorder.feed("to_client", Frame(Stoc.HS_PLAYER_ENTER, name.encode("utf-16-le").ljust(40, b"\0") + bytes([slot])))
    start(recorder, 1)  # reordered duel player 1
    draw(recorder, 0, [0] * 3)
    draw(recorder, 1, [CARD] * 5)
    assert recorder.self_seat == 1
    text = recorder.field_snapshot()
    assert "小蓝" in text[0] and "手牌 5" in text[0]
    assert "真人" in text[1] and "手牌 3" in text[1]
    assert str(CARD) not in "\n".join(text)


def test_retained_native_move_set_sequence_matches_complete_client_board_counts():
    """Deterministic public counts from native fixture, excluding all hand IDs."""
    recorder = DuelRecorder()
    start(recorder, 1)
    draw(recorder, 0, [0] * 5)
    draw(recorder, 1, [0] * 5)
    move(recorder, (0, HAND, 0), (0, SPELL, 0), card=0)
    move(recorder, (0, HAND, 0), (0, MONSTER, 0), card=0)
    draw(recorder, 1, [0])
    for index in range(4):
        move(recorder, (1, HAND, 0), (1, SPELL, index), card=0)
        feed(recorder, Msg.SET, struct.pack("<I4B", 0, 1, SPELL, index, 10))
    move(recorder, (1, HAND, 0), (1, MONSTER, 0), card=0)
    move(recorder, (1, HAND, 0), (1, MONSTER, 1), card=0)
    assert hands(recorder) == [3, 0]
    assert "手牌 0" in recorder.field_snapshot()[0]


def hand_update(player, *blocks):
    """Query block length includes its own four bytes; data is deliberately opaque."""
    return bytes([player, HAND]) + b"".join(struct.pack("<I", 4 + len(block)) + block for block in blocks)


def test_full_hand_region_update_recovers_missing_start_without_disclosing_card_data():
    recorder = DuelRecorder()
    # A four-byte empty query entry still represents one physical hand card;
    # the second block has arbitrary query data, which the counter must not read.
    payload = hand_update(1, b"", struct.pack("<II", 1, CARD))
    event = parse_game_message(Msg.UPDATE_DATA, payload)
    assert (event.kind, event.player, event.value) == ("hand_count", 1, 2)
    assert event.card_id == 0 and not event.data and not event.blocks
    feed(recorder, Msg.UPDATE_DATA, payload)
    assert hands(recorder) == [None, 2]
    assert CARD not in recorder.field_state.seen_ids(1)


def test_full_hand_region_update_replaces_count_and_two_byte_empty_region_clears_it():
    recorder = DuelRecorder()
    start(recorder)
    draw(recorder, 0, [CARD] * 5)
    feed(recorder, Msg.UPDATE_DATA, hand_update(0, b"", b"", b""))
    assert hands(recorder) == [3, 0]  # absolute count, never 5 + 3
    feed(recorder, Msg.UPDATE_DATA, bytes([0, HAND]))
    assert hands(recorder) == [0, 0]


@pytest.mark.parametrize("blocks", [
    struct.pack("<I", 0),
    struct.pack("<I", 3),
    struct.pack("<I", 8),
    struct.pack("<I", 4) + b"\x00",
    struct.pack("<I", 4) + struct.pack("<I", 12) + b"\x01\x00\x00\x00",
])
def test_bad_hand_region_update_rejects_whole_packet_without_partial_count_override(blocks):
    payload = bytes([0, HAND]) + blocks
    with pytest.raises(ProtocolError):
        parse_game_message(Msg.UPDATE_DATA, payload)
    recorder = DuelRecorder()
    start(recorder)
    draw(recorder, 0, [CARD] * 3)
    before = recorder.unparsed_frames
    feed(recorder, Msg.UPDATE_DATA, payload)
    assert hands(recorder) == [3, 0]
    assert recorder.unparsed_frames == before + 1


@pytest.mark.parametrize("location", [DECK, MONSTER, SPELL, GRAVE, REMOVED, int(CardLocation.EXTRA)])
def test_other_region_query_blocks_never_become_hand_counts(location):
    recorder = DuelRecorder()
    start(recorder)
    draw(recorder, 0, [CARD] * 3)
    # Empty query entries are common for fixed field slots and do not imply hands.
    feed(recorder, Msg.UPDATE_DATA, bytes([0, location]) + struct.pack("<I", 4) * 7)
    assert hands(recorder) == [3, 0]


@pytest.mark.parametrize("reset", [Msg.RELOAD_FIELD, Msg.TAG_SWAP])
def test_region_update_resynchronizes_each_side_after_unsupported_field_reload(reset):
    recorder = DuelRecorder()
    start(recorder)
    draw(recorder, 0, [CARD] * 5)
    draw(recorder, 1, [0] * 5)
    feed(recorder, reset)
    assert hands(recorder) == [None, None]
    feed(recorder, Msg.UPDATE_DATA, hand_update(0, b"", b"", b""))
    assert hands(recorder) == [3, None]
    feed(recorder, Msg.UPDATE_DATA, hand_update(1))
    assert hands(recorder) == [3, 0]
