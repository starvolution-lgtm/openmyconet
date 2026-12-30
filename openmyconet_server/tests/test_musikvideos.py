"""Musikvideos auf /medien.html (30.12.2026): erscheinen nur, wenn die serververwaltete MP4 vorhanden ist."""
from pathlib import Path

import pytest

from omn import site_live

STATIC = Path(__file__).resolve().parent.parent / 'app' / 'static'


def test_ohne_datei_kein_videobereich(client, monkeypatch):
    monkeypatch.setattr(site_live, '_musikvideos', lambda: [])
    html = client.get('/medien.html').get_data(as_text=True)
    assert 'id="videos"' not in html and 'href="#videos"' not in html


@pytest.mark.parametrize('lang,label', [('de', 'Musikvideos'), ('en', 'Music videos'), ('fr', 'Clips musicaux')])
def test_videobereich(client, monkeypatch, lang, label):
    monkeypatch.setattr(site_live, '_musikvideos', lambda: site_live.MUSIKVIDEOS)
    html = client.get(f'/medien.html?lang={lang}').get_data(as_text=True)
    assert html.count('<video ') == 2 and html.count('preload="none"') >= 2
    assert label in html
    assert 'Nobody funds the ground' in html and '--&gt;' not in html


@pytest.mark.parametrize('video', site_live.MUSIKVIDEOS, ids=lambda v: v['name'])
def test_standbild_und_untertitel_im_repo(video):
    assert (STATIC / f"video-{video['name']}.webp").exists()
    assert (STATIC / 'lyrics' / f"{video['name']}.vtt").read_text(encoding='utf-8').startswith('WEBVTT')


def test_deploy_loescht_videos_nicht():
    wurzel = STATIC.parent.parent
    assert '/app/static/*.mp4' in (wurzel / 'deploy/deploy-exclude.txt').read_text(encoding='utf-8').split()
