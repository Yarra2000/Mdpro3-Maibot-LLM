"""A shared temporary number must never reuse another image source's cache."""
import base64
import io
import importlib
import sys

import pytest
from PIL import Image

from test_ocg_original import original, child


TEMP_ID = 100268003
CORRECT_SOURCE = 'https://cdntx.moecube.com/ygopro-super-pre/data/pics/100268003.jpg'


def jpeg(color):
    out = io.BytesIO()
    Image.new('RGB', (32, 48), color).save(out, format='JPEG')
    return out.getvalue()


def pictures(instance):
    return sys.modules[type(instance).__module__+'.duel.card_images']


async def test_qq_lookup_ignores_wrong_flat_cache_and_reuses_correct_picture(original, monkeypatch):
    instance, _ = original
    instance.config.ocg.use_web_pic = True
    cache = instance.ctx.paths.data_dir/'card_pics'
    cache.mkdir(parents=True)
    wrong = jpeg('green')
    (cache/f'{TEMP_ID}.jpg').write_bytes(wrong)
    correct = jpeg('orange')
    requests = []

    def download(url, **kwargs):
        requests.append(url)
        assert url == CORRECT_SOURCE
        return correct

    monkeypatch.setattr(child(instance, 'plugin'), 'guarded_request', download)
    path = await instance._legacy_pic(TEMP_ID)
    assert path.read_bytes() == correct
    assert path != cache/f'{TEMP_ID}.jpg'
    assert (await instance._legacy_pic(TEMP_ID)) == path
    assert requests == [CORRECT_SOURCE]
    assert (cache/f'{TEMP_ID}.jpg').read_bytes() == wrong
    # The shared duel renderer reads the same corrected image, never the flat cache.
    assert pictures(instance).cached_pic(TEMP_ID, cache) == path


async def test_source_failure_cannot_fall_back_to_wrong_card(original, monkeypatch):
    instance, _ = original
    instance.config.ocg.use_web_pic = True
    cache = instance.ctx.paths.data_dir/'card_pics'
    cache.mkdir(parents=True)
    (cache/f'{TEMP_ID}.jpg').write_bytes(jpeg('green'))

    def fail(*args, **kwargs):
        raise OSError('source offline')

    monkeypatch.setattr(child(instance, 'plugin'), 'guarded_request', fail)
    assert await instance._legacy_pic(TEMP_ID) is None
    instance.config.ocg.use_web_pic = False
    assert await instance._legacy_pic(TEMP_ID) is None
    assert pictures(instance).cached_pic(TEMP_ID, cache) is None


@pytest.mark.parametrize('card_id', [TEMP_ID, 91500017])
def test_duel_picture_download_uses_correct_namespace(original, tmp_path, monkeypatch, card_id):
    instance, _ = original
    module = pictures(instance)
    monkeypatch.setattr(module, '_disabled', False)
    correct = jpeg('orange')
    urls = []

    def download(url, **kwargs):
        urls.append(url)
        return correct

    monkeypatch.setattr(module, 'guarded_request', download)
    path = module.fetch_pic(card_id, tmp_path)
    expected = CORRECT_SOURCE if card_id == TEMP_ID else 'https://cdn.233.momobako.com/ygopro/pics/91500017.jpg'
    assert urls == [expected]
    assert path.read_bytes() == correct and module.cached_pic(card_id, tmp_path) == path
    assert module.fetch_pic(card_id, tmp_path) == path and len(urls) == 1
    if card_id == 91500017:
        assert path == tmp_path/'91500017.jpg'


async def test_nonlegacy_online_tool_uses_same_card_source(original, monkeypatch):
    instance, _ = original
    wiki = sys.modules[type(instance).__module__+'.wiki']
    raw = jpeg('orange')
    urls = []

    def download(url, **kwargs):
        urls.append(url)
        return raw

    monkeypatch.setattr(wiki, 'guarded_request', download)
    assert base64.b64decode(await instance._fetch_card_image_online(TEMP_ID)) == raw
    assert urls == [CORRECT_SOURCE]


async def test_explicit_custom_static_picture_still_wins(original, monkeypatch):
    instance, _ = original
    path = instance._legacy_assets().root/f'pics/{TEMP_ID}.jpg'
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(jpeg('purple'))
    assert await instance._legacy_pic(TEMP_ID) == path


def test_field_renderer_never_displays_old_source_picture(original, tmp_path, monkeypatch):
    instance, _ = original
    field = importlib.import_module(type(instance).__module__+'.duel.field_image')
    queued = []
    monkeypatch.setattr(field, '_request_card_pic', lambda *args: queued.append(args))
    (tmp_path/f'{TEMP_ID}.jpg').write_bytes(jpeg('green'))
    assert field.card_full_uri(TEMP_ID, pic_dir=tmp_path) == ''
    assert queued == [(TEMP_ID, tmp_path)]
    folder = pictures(instance).picture_cache_dir(TEMP_ID, tmp_path)
    folder.mkdir()
    (folder/f'{TEMP_ID}.jpg').write_bytes(jpeg('orange'))
    uri = field.card_full_uri(TEMP_ID, pic_dir=tmp_path)
    displayed = Image.open(io.BytesIO(base64.b64decode(uri.split(',', 1)[1]))).convert('RGB')
    assert displayed.getpixel((0, 0))[0] > 200
    assert len(queued) == 1
