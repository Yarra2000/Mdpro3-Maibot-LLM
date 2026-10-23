"""Legacy80 OCG replay worker. Run only in a separate, time-limited process."""
from pathlib import Path
import ctypes as c
import hashlib
import json
import sqlite3
import struct
import zipfile

from .yrp import DECISIONS, decode_yrp, split_messages


class CardData(c.Structure):
    _fields_ = [('code', c.c_uint32), ('alias', c.c_uint32), ('sets', c.c_uint16 * 16),
                *[(n, c.c_uint32) for n in ('type','level','attribute','race')],
                ('attack', c.c_int32), ('defense', c.c_int32),
                *[(n, c.c_uint32) for n in ('lscale','rscale','link_marker','rule_code')]]


def fingerprint(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as f:
        for block in iter(lambda: f.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def replay(data, engine_dir, output):
    root = Path(engine_dir).resolve()
    manifest = json.loads((root / 'manifest.json').read_text())
    if manifest.get('abi') != 'legacy80-v2' or c.sizeof(CardData) != 80:
        raise ValueError('录像内核ABI不匹配')
    paths = {}
    for name in ('library','cards','scripts'):
        entry = manifest[name]
        path = (root / entry['file']).resolve()
        if path.parent != root or fingerprint(path) != entry['sha256']:
            raise ValueError('录像内核运行包校验失败：' + name)
        paths[name] = path
    recording = decode_yrp(data)
    if recording.version != 0x1362 or len(recording.seeds) != 8:
        raise ValueError('此重放内核仅验证过0x1362的YRP2录像')
    native = c.CDLL(str(paths['library']))
    connection = sqlite3.connect(paths['cards'].as_uri() + '?mode=ro', uri=True)
    rows = {row[0]: row for row in connection.execute('SELECT id,alias,setcode,type,atk,def,level,race,attribute FROM datas')}
    connection.close()
    archive = zipfile.ZipFile(paths['scripts'])
    buffers, errors, missing = {}, [], set()
    @c.CFUNCTYPE(c.c_uint32, c.c_uint32, c.POINTER(CardData))
    def card_reader(code, pointer):
        c.memset(pointer, 0, c.sizeof(CardData))
        row = rows.get(code)
        if row is None:
            missing.add('card:' + str(code)); return 0
        v = pointer.contents
        v.code, v.alias = code, row[1]
        bits = row[2] & ((1 << 64) - 1)
        for i in range(4): v.sets[i] = (bits >> (i * 16)) & 65535
        if code in (8512558,55088578):
            for i, value in enumerate((0x8f,0x54,0x59,0x82,0x13a)): v.sets[i] = value
        v.type, v.attack, v.defense = row[3:6]
        v.level, v.lscale, v.rscale = row[6] & 255, (row[6] >> 24) & 255, (row[6] >> 16) & 255
        v.race, v.attribute = row[7:9]
        if v.type & 0x4000000: v.link_marker, v.defense = v.defense, 0
        if v.alias and (code == 5405695 or not v.type & 0x4000 and abs(v.alias - code) >= 20):
            v.rule_code, v.alias = v.alias, 0
        return 0
    @c.CFUNCTYPE(c.c_void_p, c.c_char_p, c.POINTER(c.c_int))
    def script_reader(raw, length):
        try:
            name = raw.decode('ascii')
            name = name[2:] if name.startswith('./') else name
            name = name[7:] if name.startswith('script/') else name
            if '/' in name or '\\' in name or not name.endswith('.lua') or '..' in name:
                raise ValueError('脚本路径不支持')
            if name not in buffers:
                info = archive.getinfo(name)
                if info.file_size > 1024 * 1024: raise ValueError('脚本过大')
                blob = archive.read(info)
                buffers[name] = (c.create_string_buffer(blob), len(blob))
            buffer, size = buffers[name]
            length[0] = size
            return c.addressof(buffer)
        except Exception:
            missing.add('script'); length[0] = 0; return None
    @c.CFUNCTYPE(c.c_uint32, c.c_void_p, c.c_uint32)
    def message_handler(duel, kind):
        # Retain only error counts, not arbitrary native script output.
        errors.append(kind)
        return 0
    ptr, I, U, B = c.c_void_p, c.c_int32, c.c_uint32, c.c_uint8
    def signature(name, result, args):
        fn = getattr(native, name); fn.restype = result; fn.argtypes = args; return fn
    signature('set_card_reader', None, [type(card_reader)])(card_reader)
    signature('set_script_reader', None, [type(script_reader)])(script_reader)
    signature('set_message_handler', None, [type(message_handler)])(message_handler)
    signature('create_duel_v2', ptr, [c.POINTER(U)])
    signature('set_player_info', None, [ptr,I,I,I,I])
    signature('new_card', None, [ptr,U,B,B,B,B,B])
    signature('start_duel', None, [ptr,U]); signature('process', U, [ptr])
    signature('get_message', I, [ptr,ptr]); signature('set_responseb', None, [ptr,ptr])
    signature('end_duel', None, [ptr])
    duel = native.create_duel_v2((U * 8)(*recording.seeds))
    if not duel: raise ValueError('创建录像重放失败')
    def frame(kind, body): return struct.pack('<BI', kind, len(body)) + body
    stream = bytearray(frame(4, struct.pack('<BBIIHHHH', 0, 5, recording.parameters[0], recording.parameters[0],
        len(recording.decks[0][0]),len(recording.decks[0][1]),len(recording.decks[1][0]),len(recording.decks[1][1]))))
    names = b''.join(name.encode('utf-16-le')[:98].ljust(100,b'\0') + bytes(200) for name in recording.names)
    stream.extend(frame(235, names + struct.pack('<I', recording.parameters[3] >> 16)))
    used, packets, ended = 0, 0, False
    evidence = {}
    buffer = c.create_string_buffer(1024 * 1024)
    try:
        for player in (0,1):
            native.set_player_info(duel, player, *recording.parameters[:3])
            for location, deck in zip((1,64), recording.decks[player]):
                for code in deck: native.new_card(duel,code,player,player,location,0,8)
        native.start_duel(duel, recording.parameters[3])
        for _ in range(100000):
            result = native.process(duel)
            length = result & 0x0fffffff
            if errors or missing: raise ValueError('录像重放发生脚本错误或缺少卡片/脚本')
            if length:
                if length >= len(buffer): raise ValueError('内核消息过大')
                actual = native.get_message(duel, buffer)
                if actual != length: raise ValueError('内核消息长度不符')
                for kind, body in split_messages(buffer.raw[:actual]):
                    if kind == 1: raise ValueError('录像应答无效，内核或数据可能不兼容')
                    if kind in DECISIONS and used == len(recording.responses):
                        # A surrender/disconnect is not stored as an engine answer.
                        # Stop before the unanswered prompt, never invent a continuation.
                        raise StopIteration
                    at = len(stream)
                    stream.extend(frame(kind, body)); packets += 1
                    if kind in DECISIONS:
                        raw = recording.responses[used]
                        used += 1
                        if kind == 15 and len(body) >= 5 and len(raw) == 2 and raw[0] == 1 and raw[1] < body[4]:
                            chosen = struct.unpack_from('<I', body, 5 + raw[1] * 8)[0] & 0x7fffffff
                            evidence[str(at)] = {'response': used, 'selected_card': chosen}
                        native.set_responseb(duel, c.create_string_buffer(raw.ljust(256,b'\0')))
                    if kind == 5: ended = True
                if len(stream) > 20 * 1024 * 1024 or packets > 150000:
                    raise ValueError('重放事件数量或体积超限')
            if result & 0x20000000: ended = True; break
        else: raise ValueError('重放计算步数超限')
    except StopIteration:
        pass
    finally:
        native.end_duel(duel); archive.close()
    if used != len(recording.responses) or errors or missing:
        raise ValueError('录像应答没有完整验证，已放弃本次学习')
    Path(output).write_bytes(stream)
    return {'responses': used, 'end_observed': ended, 'stop': 'engine_end' if ended else 'recorded_prefix_end',
            'response_evidence': evidence, 'protocol': recording.version,
            'library_sha256':manifest['library']['sha256'], 'cards_sha256':manifest['cards']['sha256'],
            'scripts_sha256':manifest['scripts']['sha256'], 'synthetic_answers':0}
