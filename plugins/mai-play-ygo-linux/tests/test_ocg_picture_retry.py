"""Exercise failure recovery and actual QQ presentation without real sends."""
import concurrent.futures
import io
from pathlib import Path
from urllib.error import HTTPError

import pytest
from PIL import Image

pytest.importorskip('maibot_sdk')
from test_ocg_original import original, visual, child, add_pic


def payload(fmt='JPEG', size=(400, 580)):
    output = io.BytesIO()
    Image.new('RGB', size, '#3476ab').save(output, format=fmt)
    return output.getvalue()


def picture_module(original, monkeypatch):
    instance, _ = original
    module = child(instance, 'pictures')
    monkeypatch.setattr(module.time, 'sleep', lambda _: None)
    return module


def test_transient_retry_then_cache_is_used_without_network(original, monkeypatch, tmp_path):
    m = picture_module(original, monkeypatch);calls = []
    def request(url, **kw):
        calls.append((url, kw))
        if len(calls) == 1:raise TimeoutError('temporary')
        return payload()
    path = m.fetch_picture(89631139, tmp_path, request=request)
    assert path and m.valid_picture(path) and len(calls) == 2
    assert calls[0][0] == calls[1][0] and calls[0][1]['timeout'] <= 4
    assert m.fetch_picture(89631139, tmp_path, request=lambda *a, **k: pytest.fail('cache miss')) == path
    assert not list(tmp_path.glob('*.part'))


@pytest.mark.parametrize('failure', ['404', '403', 'timeout', 'html', 'tiny', 'oversized', 'truncated', 'unsafe'])
def test_primary_failure_switches_to_backup_and_stores_real_jpeg(original, monkeypatch, tmp_path, failure):
    m = picture_module(original, monkeypatch);calls = []
    def request(url, **kw):
        calls.append(url)
        if m.BACKUP_CDN in url:return payload('PNG')
        if failure in {'403','404'}:raise HTTPError(url, int(failure), 'missing', None, None)
        if failure == 'timeout':raise TimeoutError()
        if failure == 'unsafe':raise m.UnsafeUrlError('blocked')
        if failure == 'tiny':return payload(size=(1, 1))
        if failure == 'oversized':return b'x' * (m.MAX_BYTES + 1)
        if failure == 'truncated':return payload()[:200]
        return b'<html>not an image</html>'
    path = m.fetch_picture(10000, tmp_path, request=request)
    assert path and m.valid_picture(path)
    assert path.read_bytes().startswith(b'\xff\xd8\xff')
    assert len(calls) == (2 if failure in {'403','404','unsafe'} else 3)
    assert m.BACKUP_CDN in calls[-1]


def test_both_sources_exhausted_are_bounded_and_do_not_cache_error_page(original, monkeypatch, tmp_path, caplog):
    m = picture_module(original, monkeypatch);calls = []
    def request(url, **kw):calls.append(url);raise TimeoutError('SECRET_DO_NOT_LOG')
    assert m.fetch_picture(10000, tmp_path, request=request) is None
    assert len(calls) == 4 and len(set(calls)) == 2
    assert not [p for p in tmp_path.rglob('*') if p.suffix in {'.jpg','.png','.part'}]
    assert 'unavailable after retries card=10000' in caplog.text
    assert 'SECRET_DO_NOT_LOG' not in caplog.text


def test_corrupt_cache_is_replaced_instead_of_being_sent(original, monkeypatch, tmp_path):
    m = picture_module(original, monkeypatch)
    bad = tmp_path/'10000.jpg';bad.write_bytes(b'bad jpeg')
    path = m.fetch_picture(10000, tmp_path, request=lambda *a, **k: payload())
    assert path == bad and m.valid_picture(path)


def test_prerelease_ids_never_use_unrelated_normal_card_source(original, monkeypatch, tmp_path):
    m = picture_module(original, monkeypatch);calls = []
    def request(url, **kw):calls.append(url);raise TimeoutError()
    assert m.fetch_picture(100444001, tmp_path, request=request) is None
    assert len(calls) == 2 and len(set(calls)) == 1
    assert 'ygopro-super-pre' in calls[0] and m.BACKUP_CDN not in calls[0]


def test_budget_stops_further_attempts(original, monkeypatch, tmp_path):
    m = picture_module(original, monkeypatch);clock = [0.0];calls=[]
    monkeypatch.setattr(m.time, 'monotonic', lambda: clock[0])
    def request(url, **kw):calls.append(url);clock[0]=m.TOTAL_BUDGET+1;raise TimeoutError()
    assert m.fetch_picture(10000, tmp_path, request=request) is None
    assert len(calls) == 1


def test_concurrent_same_card_writes_leave_valid_cache_without_part_collision(original, monkeypatch, tmp_path):
    m = picture_module(original, monkeypatch)
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        paths=list(pool.map(lambda _:m.fetch_picture(10000,tmp_path,request=lambda *a,**k:payload()),range(8)))
    assert all(path == tmp_path/'10000.jpg' for path in paths)
    assert m.valid_picture(paths[0]) and not list(tmp_path.glob('*.part'))


@pytest.mark.parametrize('code', [True, 0, -1, '10000', 2**31])
def test_bad_card_id_never_requests_network(original, monkeypatch, tmp_path, code):
    m=picture_module(original,monkeypatch)
    assert m.fetch_picture(code,tmp_path,request=lambda *a,**k:pytest.fail('unexpected network')) is None


async def test_single_card_missing_notice_and_text_render_are_both_sent(visual, monkeypatch):
    instance,ctx=visual
    async def unavailable(_):return None
    monkeypatch.setattr(instance,'_legacy_pic',unavailable)
    assert await instance._legacy_present(instance._legacy_query().search('1'),3,'s')
    assert len(ctx.send.images)==1
    assert '卡图暂时获取失败' in ctx.send.messages[-1] and '青眼白龙' in ctx.send.messages[-1]
    assert '/卡图 1' in ctx.send.messages[-1]


async def test_selected_card_forward_includes_missing_notice(original,monkeypatch):
    instance,ctx=original
    async def unavailable(_):return None
    monkeypatch.setattr(instance,'_legacy_pic',unavailable)
    assert await instance._legacy_present(instance._legacy_query().search('测试卡'),2,'s',selected=1)
    assert '卡图暂时获取失败' in ctx.send.forwards[-1][0]['segments'][0]['data']


async def test_local_picture_and_web_disabled_do_not_download(original,monkeypatch):
    instance,_=original;m=child(instance,'plugin')
    monkeypatch.setattr(m,'guarded_request',lambda *a,**k:pytest.fail('unexpected network'))
    path=add_pic(instance)
    assert await instance._legacy_pic(1)==path
    assert await instance._legacy_pic(2) is None


async def test_adapter_uses_retry_module_and_returns_backup_picture(original,monkeypatch):
    instance,_=original;m=child(instance,'plugin');calls=[]
    instance.config.ocg.use_web_pic=True
    def request(url,**kw):
        calls.append(url)
        if 'momobako' in url:raise HTTPError(url,404,'missing',None,None)
        return payload()
    monkeypatch.setattr(m,'guarded_request',request)
    path=await instance._legacy_pic(10000)
    assert path and child(instance,'pictures').valid_picture(path)
    assert len(calls)==2 and 'ygoprodeck' in calls[-1]
