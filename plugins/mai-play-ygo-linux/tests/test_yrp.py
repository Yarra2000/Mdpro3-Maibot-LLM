"""Synthetic YRP inputs only; private uploaded replays stay outside the repository."""
from pathlib import Path
from types import SimpleNamespace
import json,lzma,struct,sys

import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from duel.yrp import decode_yrp,split_messages
from duel.replay_learning import ReplayStore,parse_observations
from duel.yrp_runner import reconstruct_yrp
from test_replay_learning import fixture,Cards


def recording(*, flags=16, responses=(b'\x01\0',), compression=False):
    names=b'one\0'.decode().encode('utf-16-le').ljust(40,b'\0')+b'two\0'.decode().encode('utf-16-le').ljust(40,b'\0')
    body=names+struct.pack('<4I',8000,5,1,5<<16)
    for _ in range(2):body+=struct.pack('<I40II',40,*range(100,140),0)
    body+=b''.join(bytes([len(value)])+value for value in responses)
    original_size=len(body)
    props=b'\x5d'+struct.pack('<I',2*1024*1024)+bytes(3)
    if compression:
        flags|=1
        body=lzma.compress(body,format=lzma.FORMAT_RAW,filters=[{'id':lzma.FILTER_LZMA1,'dict_size':2*1024*1024,'lc':3,'lp':0,'pb':2}])
    header=b'yrp2'+struct.pack('<5I',0x1362,flags,0,original_size,0)+props+struct.pack('<8I4I',*range(1,9),1,0,0,0)
    return header+body


@pytest.mark.parametrize('compressed',[False,True])
def test_uniform_response_replay_decodes_exact_seeds_decks_and_answers(compressed):
    replay=decode_yrp(recording(compression=compressed))
    assert replay.seeds==tuple(range(1,9)) and replay.version==0x1362
    assert replay.names==('one','two') and replay.responses==(b'\x01\0',)
    assert replay.parameters==(8000,5,1,327680) and len(replay.decks[1][0])==40


@pytest.mark.parametrize('flag',[2,8,32,16|2,16|8])
def test_tag_single_or_unknown_options_are_rejected(flag):
    with pytest.raises(ValueError):decode_yrp(recording(flags=flag))


@pytest.mark.parametrize('position,value',[(0,b'bad!'),(4,struct.pack('<I',0x9999)),(16,struct.pack('<I',1024*1024)),(24,b'\xff'),(25,struct.pack('<I',1024*1024*1024)),(64,struct.pack('<I',22))])
def test_bad_headers_and_compression_bombs_are_rejected(position,value):
    data=bytearray(recording(compression=True));data[position:position+len(value)]=value
    with pytest.raises(ValueError):decode_yrp(bytes(data))


@pytest.mark.parametrize('length',[0,20,79,81,150,400])
def test_truncated_recordings_do_not_return_empty_decks(length):
    with pytest.raises(ValueError):decode_yrp(recording()[:length])


def test_response_truncation_and_trailing_garbage_are_rejected():
    data=recording()
    with pytest.raises(ValueError):decode_yrp(data[:-1])
    with pytest.raises(ValueError):decode_yrp(recording(responses=(b'',)))
    with pytest.raises(ValueError):decode_yrp(recording(compression=True)+b'garbage')


def test_frame_splitting_respects_lengths_and_unknown_messages_fail_closed():
    raw=b'\x28\0\x29\x04\0\x32'+bytes(16)+b'\x4a'
    assert [kind for kind,body in split_messages(raw)]==[40,41,50,74]
    with pytest.raises(ValueError):list(split_messages(b'\xfa\0\x28\0'))
    with pytest.raises(ValueError):list(split_messages(b'\x32'+bytes(15)))


def native_result():
    data=fixture()
    report=parse_observations(data,'.yrp3d');case=report['cases'][0]
    return data,{'responses':1,'end_observed':False,'stop':'recorded_prefix_end','synthetic_answers':0,
                 'response_evidence':{str(case['offset']):{'response':1,'selected_card':900}}}


def test_native_cases_require_exact_original_response_identity():
    data,proof=native_result()
    good=parse_observations(recording(),'.yrp',yrp_runner=lambda _: (data,proof))
    assert len(good['cases'])==1 and good['cases'][0]['response_ordinal']==1
    assert good['native_replay']['end_observed'] is False and '不能推断胜负' in good['note']
    proof['response_evidence']={}
    assert parse_observations(recording(),'.yrp',yrp_runner=lambda _: (data,proof))['cases']==[]


def test_pending_recording_reprocesses_same_number_without_quota_charge(tmp_path):
    store=ReplayStore(tmp_path);raw=recording();blob,proof=native_result()
    first=store.ingest(raw,'a.yrp','group',Cards(),max_files=1)
    assert first['report']['status']=='needs_engine'
    learned=store.ingest(raw,'a.yrp','group',Cards(),max_files=1,yrp_runner=lambda _: (blob,proof))
    assert learned['id']==first['id'] and learned['reprocessed'] and len(learned['report']['cases'])==1
    assert store.ingest(raw,'a.yrp','group',Cards(),max_files=1,yrp_runner=lambda _: (_ for _ in ()).throw(AssertionError()))['duplicate']
    assert len(store.list('group'))==1


def test_failed_native_replay_preserves_pending_record_and_never_enables(tmp_path):
    store=ReplayStore(tmp_path);raw=recording();first=store.ingest(raw,'a.yrp','group',Cards())
    def bad(_):raise ValueError('RETRY')
    with pytest.raises(ValueError):store.ingest(raw,'a.yrp','group',Cards(),yrp_runner=bad)
    row=store.list('group')[0]
    assert row['id']==first['id'] and row['report']['status']=='needs_engine' and not row['enabled']


def runner_files(tmp_path):
    import hashlib
    database=tmp_path/'cards.cdb';database.write_bytes(b'fixture')
    manifest={'cards':{'sha256':hashlib.sha256(database.read_bytes()).hexdigest()}}
    (tmp_path/'manifest.json').write_text(json.dumps(manifest))
    return database


def test_runner_rejects_changed_card_data_before_starting_native(tmp_path):
    database=runner_files(tmp_path);database.write_bytes(b'changed')
    with pytest.raises(ValueError,match='卡库不同'):reconstruct_yrp(recording(),tmp_path,database)


@pytest.mark.parametrize('failure',['timeout','crash','synthetic','incomplete'])
def test_native_process_failures_cannot_produce_learning(tmp_path,monkeypatch,failure):
    import duel.yrp_runner as module
    database=runner_files(tmp_path)
    def run(*args,**kwargs):
        if failure=='timeout':raise module.subprocess.TimeoutExpired(args,16)
        if failure=='crash':return SimpleNamespace(returncode=-11,stdout=b'')
        result={'status':'ok','synthetic_answers':1 if failure=='synthetic' else 0,'responses':0 if failure=='incomplete' else 1}
        return SimpleNamespace(returncode=0,stdout=json.dumps(result).encode())
    monkeypatch.setattr(module.subprocess,'run',run)
    with pytest.raises(ValueError):reconstruct_yrp(recording(),tmp_path,database)


def test_native_manifest_must_match_abi_and_files_before_loading(tmp_path):
    from duel.yrp_native import replay
    (tmp_path/'manifest.json').write_text(json.dumps({'abi':'unexpected'}))
    with pytest.raises(ValueError,match='ABI'):replay(recording(),tmp_path,tmp_path/'out')


@pytest.mark.asyncio
async def test_qq_yrp_upload_uses_runner_and_does_not_claim_forced_choices_as_learning(tmp_path,monkeypatch):
    import base64
    from test_plugin_lifecycle import make_plugin
    plugin,ctx=make_plugin(tmp_path)
    plugin._card_db=Cards()
    data,proof=native_result()
    monkeypatch.setattr(plugin,'_yrp_runner',lambda:lambda _: (data,proof))
    message={'session_id':'a','raw_message':[{'type':'file','data':{'name':'手机录像.yrp','base64':base64.b64encode(recording()).decode()}}]}
    assert await plugin.on_deck_file_hook(message=message)=={'action':'abort'}
    assert 'YRP原始应答已验证1条' in ctx.send.messages[-1] and '结局未知' in ctx.send.messages[-1]
    assert len(plugin._replay_store().list('a')[0]['report']['cases'])==1
