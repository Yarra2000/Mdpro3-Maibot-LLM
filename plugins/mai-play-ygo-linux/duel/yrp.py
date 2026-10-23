"""Bounded response-replay decoding and legacy OCG message framing.

Wire layouts: Fluorohydride/ygopro gframe/replay.h, replay.cpp and replay_mode.cpp.
No native code, uploaded scripts or inferred answers are executed by this module.
"""
from dataclasses import dataclass
import lzma
import struct

MAX_DATA = 512 * 1024


@dataclass(frozen=True)
class ResponseReplay:
    version: int
    flags: int
    seeds: tuple
    names: tuple
    parameters: tuple
    decks: tuple
    responses: tuple


def decode_yrp(data):
    if len(data) < 32 or data[:4] not in (b'yrp1', b'yrp2'):
        raise ValueError('不是支持的YRP应答式录像')
    version, flags, seed, size = struct.unpack_from('<4I', data, 4)
    if flags & ~0x11:
        raise ValueError('暂不支持双打、残局或其他扩展录像标记')
    header_size = 80 if data[:4] == b'yrp2' else 32
    if len(data) < header_size or not 0x12d0 <= version <= 0x1362:
        raise ValueError('录像头部或内核协议版本暂不支持')
    if version >= 0x1353 and not flags & 16:
        raise ValueError('录像缺少UNIFORM协议标记')
    if header_size == 80:
        if struct.unpack_from('<4I', data, 64) != (0, 0, 0, 0) and struct.unpack_from('<4I', data, 64) != (1, 0, 0, 0):
            raise ValueError('不支持的扩展头部版本')
        seeds = struct.unpack_from('<8I', data, 32)
    else:
        seeds = (seed,)
    body = data[header_size:]
    if flags & 1:
        if not 1 <= size <= MAX_DATA:
            raise ValueError('录像解压大小超过上限或无效')
        prop = data[24]
        dictionary = struct.unpack_from('<I', data, 25)[0]
        lc, lp, pb = prop % 9, (prop // 9) % 5, prop // 45
        if prop >= 225 or lc + lp > 4 or not 4096 <= dictionary <= 32 * 1024 * 1024:
            raise ValueError('录像LZMA参数不支持或内存需求过大')
        try:
            decoder = lzma.LZMADecompressor(format=lzma.FORMAT_RAW, filters=[{
                'id': lzma.FILTER_LZMA1, 'dict_size': dictionary, 'lc': lc, 'lp': lp, 'pb': pb}])
            body = decoder.decompress(body, max_length=size + 1)
        except lzma.LZMAError as exc:
            raise ValueError('录像LZMA数据损坏') from exc
        if len(body) != size or decoder.unused_data:
            raise ValueError('录像解压长度不符或含额外数据')
        # Some liblzma writers omit the end marker; the declared size is then authoritative.
    elif not 96 <= len(body) <= MAX_DATA or size and size != len(body):
        raise ValueError('录像正文长度不符')
    cursor = 0
    def take(n):
        nonlocal cursor
        if n < 0 or cursor + n > len(body):
            raise ValueError('录像数据被截断')
        result = body[cursor:cursor+n]
        cursor += n
        return result
    names = tuple(take(40).decode('utf-16-le', errors='replace').split('\0', 1)[0] for _ in range(2))
    params = struct.unpack('<4I', take(16))
    if not 1 <= params[0] <= 1000000 or params[1] > 60 or params[2] > 60 or params[3] & 0x20:
        raise ValueError('录像规则参数不支持')
    decks = []
    for _ in range(2):
        zones = []
        for maximum in (60, 15):
            count = struct.unpack('<I', take(4))[0]
            if count > maximum:
                raise ValueError('录像卡组张数超限')
            cards = struct.unpack('<' + str(count) + 'I', take(count * 4))
            if any(not 0 < c < 0x80000000 for c in cards):
                raise ValueError('录像卡号无效')
            zones.append(cards)
        decks.append(tuple(zones))
    responses = []
    while cursor < len(body):
        length = take(1)[0]
        if not length:
            raise ValueError('录像应答长度为0')
        responses.append(take(length))
        if len(responses) > 20000:
            raise ValueError('录像应答数量超限')
    return ResponseReplay(version, flags, seeds, names, params, tuple(decks), tuple(responses))


DECISIONS = {10,11,12,13,14,15,16,18,19,20,21,22,23,24,25,26,132,140,141,142,143}
_FIXED = {1:0,2:6,3:0,5:2,12:13,13:5,18:6,19:6,24:6,32:1,34:1,35:1,37:0,38:6,
          40:1,41:2,50:16,53:9,54:8,55:16,56:4,60:8,61:0,62:8,63:0,64:8,65:0,
          70:16,71:1,72:1,73:1,74:0,75:1,76:1,91:5,92:5,93:8,94:5,95:4,96:8,97:8,
          100:5,101:7,102:7,110:8,111:26,112:0,113:0,114:0,120:8,132:1,133:1,
          140:6,141:6,160:9,165:6,170:4}


def split_messages(data):
    """Yield messages without scanning for guessed boundaries; unknown means stop."""
    offset = 0
    while offset < len(data):
        kind = data[offset]
        start = offset + 1
        at = start
        def skip(n):
            nonlocal at
            if at+n > len(data): raise ValueError('内核消息被截断')
            at += n
        def byte():
            nonlocal at
            skip(1)
            return data[at-1]
        if kind in _FIXED:
            skip(_FIXED[kind])
        elif kind in (10,11):
            skip(1)
            if kind == 11:
                for _ in range(5): skip(byte()*7)
            skip(byte()*11)
            if kind == 10: skip(byte()*8)
            skip(3 if kind == 11 else 2)
        elif kind in (14,142,143):
            skip(1);skip(byte()*4)
        elif kind in (15,20):
            skip(4);skip(byte()*8)
        elif kind == 26:
            skip(5);skip(byte()*8);skip(byte()*8)
        elif kind == 16:
            skip(1);count=byte();skip(9+count*14)
        elif kind in (21,25,30,42):
            skip(1);skip(byte()*7)
        elif kind == 22:
            skip(5);skip(byte()*9)
        elif kind == 23:
            skip(8);skip(byte()*11);skip(byte()*11)
        elif kind == 31:
            skip(2);skip(byte()*7)
        elif kind in (33,39,80,81,90):
            skip(1);skip(byte()*4)
        elif kind == 83:
            skip(byte()*4)
        elif kind == 36:
            skip(1);skip(byte()*8)
        elif kind in (130,131):
            skip(1);skip(byte())
        elif kind in (163,164):
            if at+2>len(data):raise ValueError('内核消息被截断')
            length=struct.unpack_from('<H',data,at)[0];skip(length+3)
        else:
            raise ValueError(f'内核消息{kind}暂不支持，已停止重放')
        yield kind, data[start:at]
        offset = at
