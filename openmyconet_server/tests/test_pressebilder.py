"""Pressebilder, Stufe P2 (13.12.2026): Upload, versteckte Angaben, Freigabe, Ruecknahme, Zuordnung."""
import io
import json
import os
from pathlib import Path

import pytest
from conftest import eingeloggt
from PIL import Image

from omn import presse as P
from omn import presse_bilder as PB
from omn import uebersetzung
from omn.extensions import db
from omn.models import Pressebild, PressemitteilungFassung

B = '/admin/presse/bilder'
M = '/admin/presse/mitteilungen'
ANGABEN = {'kategorie': 'hardware', 'art': 'technische_visualisierung', 'entwicklungsstand': 'entwurf',
           'urheber': 'Robert <Jank>', 'bildnachweis': 'OpenMycoNet', 'nutzung': 'frei', 'titel': 'Messknoten',
           'unterschrift': 'So soll der Messknoten aussehen.', 'alternativtext': 'Platine auf hellem Grund',
           'beschreibung': ''}
EN = {'titel': 'Sensor node', 'unterschrift': 'Planned design.', 'alternativtext': 'Circuit board', 'geprueft': '1'}


@pytest.fixture()
def admin(client, superadmin):
    eingeloggt(client, 'superadmin_test', 'sehr-geheim-123')
    return client


def _bilddaten(format_='JPEG', groesse=(1800, 1200), modus='RGB', **mehr):
    puffer = io.BytesIO()
    Image.new(modus, groesse, 120 if modus == 'L' else (40, 120, 80, 255)[:len(modus)]).save(puffer, format_, **mehr)
    return puffer.getvalue()


def _mit_gps():
    exif = Image.Exif()
    exif[0x010F], exif[0x013B], exif[0x8298] = 'GeheimKamera', 'Erika Muster', '(c) Muster'
    exif.get_ifd(0x8825)[1] = 'N'
    exif.get_ifd(0x8825)[2] = (51.0, 30.0, 0.0)
    return _bilddaten(exif=exif, comment=b'GeheimKommentar')


def _hochladen(client, daten=None, name='foto.jpg'):
    vorher = {b.id for b in Pressebild.query.all()}
    r = client.post(f'{B}/hochladen', data={'datei': (io.BytesIO(daten or _bilddaten()), name)},
                    content_type='multipart/form-data', follow_redirects=True)
    neu = [b for b in Pressebild.query.all() if b.id not in vorher]
    return (neu[0] if neu else None), r.get_data(as_text=True)


def _speichern(client, b, **mehr):
    r = client.post(f'{B}/{b.id}', data={**ANGABEN, 'stand': PB.stand(b), **mehr}, follow_redirects=True)
    db.session.refresh(b)
    return r.get_data(as_text=True)


def _freigeben(client, b, **mehr):
    r = client.post(f'{B}/{b.id}/freigeben', data={'stand': PB.stand(b), 'rechte': '1', **mehr}, follow_redirects=True)
    db.session.refresh(b)
    return r.get_data(as_text=True)


def _fertig(client, **mehr):
    b, _ = _hochladen(client)
    _speichern(client, b, **mehr)
    _freigeben(client, b)
    assert b.freigegeben_am
    return b


def _mitteilung(client, bild=None, sprache='de'):
    r = client.post(f'{M}/neu', data={'sprache': sprache, 'titel': 'Titel', 'teaser': 'Kurz', 'inhalt': '<p>Text</p>'})
    f = db.session.get(PressemitteilungFassung, int(r.location.rsplit('/', 1)[1]))
    if bild:
        _bild_waehlen(client, f, bild)
    return f


def _bild_waehlen(client, f, bild):
    client.post(f'{M}/fassung/{f.id}', data={**{x: getattr(f, x) for x in P.FELDER}, 'stand': P.stand(f),
                                             'bild': bild.id if bild else ''})
    db.session.expire_all()


def _online(client, f, aktion='veroeffentlichen'):
    r = client.post(f'{M}/fassung/{f.id}/{aktion}', data={'stand': P.stand(f), 'geprueft': '1'}, follow_redirects=True)
    db.session.expire_all()
    return r.get_data(as_text=True)


# --- Hochladen -------------------------------------------------------------------------------

def test_versteckte_angaben_weg_urheber_bleibt(admin):
    b, _ = _hochladen(admin, _mit_gps())
    assert (b.urheber, b.bildnachweis) == ('Erika Muster', '(c) Muster')      # als Vorschlag uebernommen
    for name in ('quelle', 'vorschau'):
        roh = Path(PB.datei(b, name)[0]).read_bytes()
        assert b'Geheim' not in roh
        with Image.open(PB.datei(b, name)[0]) as bild:
            assert not bild.getexif().get_ifd(0x8825) and not dict(bild.getexif())


def test_hochformat_wird_gedreht(admin):
    exif = Image.Exif()
    exif[0x0112] = 6
    b, _ = _hochladen(admin, _bilddaten(exif=exif))
    assert (b.breite, b.hoehe) == (1200, 1800)


@pytest.mark.parametrize('daten, name', [
    (b'<html><script>alert(1)</script></html>', 'foto.jpg'),
    (b'kein Bild', 'foto.png'),
    (_bilddaten('GIF', (10, 10)), 'foto.jpg'),
    (_bilddaten()[:300], 'foto.jpg'),
    (b'<svg xmlns="http://www.w3.org/2000/svg"><path d="M0 0"/></svg>', 'ohne_groesse.svg'),
])
def test_untaugliche_dateien_werden_abgelehnt(app, admin, daten, name):
    b, seite = _hochladen(admin, daten, name)
    assert b is None and 'class="err"' in seite
    ablage = os.path.join(app.instance_path, 'uploads', 'presse')
    assert not os.path.isdir(ablage) or os.listdir(ablage) == []


def test_svg_nur_als_bereinigtes_logo(admin):
    svg = (b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 400 100" onload="x()"><script>alert(1)</script>'
           b'<rect width="10" height="10"/></svg>')
    b, _ = _hochladen(admin, svg, 'logo.svg')
    assert (b.format, b.breite, b.hoehe, b.art) == ('svg', 400, 100, 'logo')
    r = admin.get(f'{B}/{b.id}/datei/vorschau')
    assert b'script' not in r.data and b'onload' not in r.data and 'sandbox' in r.headers['Content-Security-Policy']
    _speichern(admin, b, kategorie='logo', art='foto', entwicklungsstand='keiner')
    assert 'SVG geht nur für Logos' in _freigeben(admin, b) and not b.freigegeben_am
    _speichern(admin, b, kategorie='logo', art='logo', entwicklungsstand='keiner')
    _freigeben(admin, b)
    assert b.freigegeben_am and PB.oeffentliche_datei(b, 'download') and PB.oeffentliche_datei(b, 'og') is None


@pytest.mark.parametrize('format_, modus', [('PNG', 'RGBA'), ('PNG', 'L'), ('WEBP', 'RGBA'), ('JPEG', 'CMYK')])
def test_formate_durchlaufen_bis_zur_freigabe(admin, format_, modus):
    b, _ = _hochladen(admin, _bilddaten(format_, (900, 600), modus), 'bild')
    _speichern(admin, b)
    _freigeben(admin, b)
    for name in PB.OEFFENTLICHE_DATEIEN:
        pfad, _ = PB.oeffentliche_datei(b, name)
        with Image.open(pfad) as bild:
            bild.load()
            assert bild.size == ((1200, 630) if name == 'og' else (480, 320) if name == 'web-480' else (900, 600))
            assert bild.getexif()[0x013B] == 'Robert <Jank>'


# --- Freigabe und Ruecknahme --------------------------------------------------------------------

def test_freigabe_verlangt_vollstaendige_angaben_und_rechtepruefung(admin):
    b, _ = _hochladen(admin)
    seite = _freigeben(admin, b)
    for wort in ('Bildart', 'Entwicklungsstand', 'Urheber', 'Nutzungsbedingung', 'Alternativtext'):
        assert wort in seite
    _speichern(admin, b, art='ki_illustration')
    assert 'KI-Werkzeug' in _freigeben(admin, b)
    _speichern(admin, b)
    assert 'Rechte geprüft' in _freigeben(admin, b, rechte='')
    assert 'inzwischen geändert' in _freigeben(admin, b, stand='alt')
    assert not b.freigegeben_am and PB.datei(b, 'download') is None
    _freigeben(admin, b)
    assert b.freigegeben_am and b.freigegeben_von == 'superadmin_test'


def test_bildart_und_entwicklungsstand_sind_unabhaengig(admin):
    b = _fertig(admin, entwicklungsstand='gefertigt')
    assert PB.kennzeichnung(b) == 'Technische Visualisierung · Gefertigtes Gerät'


def test_download_traegt_urheber_und_ki_kennzeichnung(admin):
    b = _fertig(admin, art='ki_illustration', ki_werkzeug='Bildgenerator X')
    for name in PB.OEFFENTLICHE_DATEIEN:
        with Image.open(PB.oeffentliche_datei(b, name)[0]) as bild:
            assert bild.getexif()[0x013B] == 'Robert <Jank>' and bild.getexif()[0x8298] == 'OpenMycoNet'
            xmp = bild.info['xmp'].decode('utf-8')
            assert 'trainedAlgorithmicMedia' in xmp and 'Robert &lt;Jank&gt;' in xmp and 'Honorarfrei' in xmp


def test_ruecknahme_sperrt_alle_wege(admin):
    b = _fertig(admin)
    f = _mitteilung(admin, b)
    _online(admin, f)
    assert P.oeffentliches_bild(f) is b
    assert all(PB.oeffentliche_datei(b, n) for n in PB.OEFFENTLICHE_DATEIEN)
    admin.post(f'{B}/{b.id}/zuruecknehmen')
    db.session.expire_all()
    assert P.oeffentliches_bild(f) is None and f.status == 'veroeffentlicht'
    assert all(PB.oeffentliche_datei(b, n) is None for n in PB.OEFFENTLICHE_DATEIEN)
    assert sorted(os.listdir(PB.ordner(b))) == ['quelle', 'vorschau']      # nichts Oeffentliches bleibt liegen
    assert 'erscheint ohne Bild' in admin.get(f'{M}/fassung/{f.id}').get_data(as_text=True)


def test_nur_oeffentliche_namen_und_kein_download_auf_anfrage(admin):
    b = _fertig(admin, nutzung='anfrage')
    assert PB.oeffentliche_datei(b, 'web-960') and PB.oeffentliche_datei(b, 'download') is None
    for name in ('quelle', 'vorschau', '../quelle', 'x'):
        assert PB.oeffentliche_datei(b, name) is None


def test_freigegebenes_bild_ist_gesperrt(admin):
    b = _fertig(admin)
    assert 'zuerst die Freigabe zurücknehmen' in _speichern(admin, b, art='foto')
    assert b.art == 'technische_visualisierung'
    admin.post(f'{B}/{b.id}/loeschen')
    assert db.session.get(Pressebild, b.id) is not None


def test_loeschen_entfernt_dateien_und_zuordnung(admin):
    b = _fertig(admin)
    f = _mitteilung(admin, b)
    _online(admin, f)
    pfad = PB.ordner(b)
    admin.post(f'{B}/{b.id}/zuruecknehmen')
    admin.post(f'{B}/{b.id}/loeschen')
    db.session.expire_all()
    assert Pressebild.query.count() == 0 and not os.path.exists(pfad)
    assert f.bild_id is None and f.oeff_bild_id is None and not P.offene_aenderungen(f)


# --- Texte in weiteren Sprachen -------------------------------------------------------------------

def test_vorschlag_speichert_nichts(admin, monkeypatch):
    b, _ = _hochladen(admin)
    _speichern(admin, b)
    monkeypatch.setitem(uebersetzung.ANBIETER, 'claude', lambda s, t: (
        '[[TITEL]]\nSensor node\n[[UNTERSCHRIFT]]\nPlanned design.\n[[ALTERNATIVTEXT]]\nCircuit board\n[[BESCHREIBUNG]]\n'))
    seite = admin.post(f'{B}/{b.id}/text/en', data={'aktion': 'vorschlag'}).get_data(as_text=True)
    assert 'Planned design.' in seite and 'noch nicht gespeichert' in seite
    db.session.expire_all()
    assert PB.text(b, 'en') is None
    admin.post(f'{B}/{b.id}/text/en', data={**EN, 'geprueft': ''})
    db.session.expire_all()
    assert PB.text(b, 'en') is None
    admin.post(f'{B}/{b.id}/text/en', data=EN)
    db.session.expire_all()
    assert PB.text(b, 'en').titel == 'Sensor node' and not PB.deutsch_geaendert(b, PB.text(b, 'en'))
    _speichern(admin, b, titel='Neuer Titel')
    db.session.expire_all()
    assert PB.deutsch_geaendert(b, PB.text(b, 'en'))


# --- Bild in der Mitteilung ---------------------------------------------------------------------------

def test_bild_wechsel_geht_erst_nach_uebernahme_online(admin):
    a, b = _fertig(admin), _fertig(admin)
    f = _mitteilung(admin, a)
    _online(admin, f)
    _bild_waehlen(admin, f, b)
    assert P.oeffentliches_bild(f) is a and P.offene_aenderungen(f)
    assert f'Nr. {b.id}: Messknoten' in admin.get(f'{M}/fassung/{f.id}/pruefen').get_data(as_text=True)
    admin.post(f'{M}/fassung/{f.id}/verwerfen')
    db.session.expire_all()
    assert f.bild is a
    _bild_waehlen(admin, f, b)
    _online(admin, f, 'uebernehmen')
    assert P.oeffentliches_bild(f) is b and f.geaendert_am


def test_mitteilung_braucht_freigegebenes_bild_mit_texten(admin):
    b = _fertig(admin)
    f = _mitteilung(admin, b, sprache='en')
    assert 'fehlen die Texte auf English' in _online(admin, f)
    admin.post(f'{B}/{b.id}/text/en', data=EN)
    admin.post(f'{B}/{b.id}/zuruecknehmen')
    db.session.expire_all()
    assert 'nicht freigegeben' in _online(admin, f) and f.status == 'entwurf'
    _freigeben(admin, b)
    _online(admin, f)
    assert f.status == 'veroeffentlicht'


def test_bildwahl_am_original_gilt_fuer_andere_entwuerfe(admin):
    b = _fertig(admin)
    f = _mitteilung(admin)
    admin.post(f'{M}/{f.mitteilung_id}/uebersetzen/en', data={'art': 'hand'})
    _bild_waehlen(admin, f, b)
    en = PressemitteilungFassung.query.filter_by(mitteilung_id=f.mitteilung_id, sprache='en').one()
    assert en.bild is b and en.oeff_bild is None
    _bild_waehlen(admin, en, None)
    assert f.bild is b


def test_vorschau_zeigt_kennzeichnung(admin):
    b = _fertig(admin)
    admin.post(f'{B}/{b.id}/text/en', data=EN)
    f = _mitteilung(admin, b, sprache='en')
    seite = admin.get(f'{M}/fassung/{f.id}/vorschau').get_data(as_text=True)
    assert 'Technical visualisation, not a photograph' in seite and 'Design, not yet built' in seite
    assert 'Planned design.' in seite and 'alt="Circuit board"' in seite


# --- Rechte ---------------------------------------------------------------------------------------------

def test_editor_darf_pflegen_aber_nicht_freigeben(client, editor):
    eingeloggt(client, 'editor_test', 'auch-geheim-123')
    b, _ = _hochladen(client)
    _speichern(client, b)
    assert b.art
    _freigeben(client, b)
    client.post(f'{B}/{b.id}/loeschen')
    assert db.session.get(Pressebild, b.id) is not None and not b.freigegeben_am


def test_ohne_anmeldung_keine_datei(app, superadmin):
    drin = app.test_client()
    eingeloggt(drin, 'superadmin_test', 'sehr-geheim-123')
    b = _fertig(drin)
    assert drin.get(f'{B}/{b.id}/datei/vorschau').status_code == 200
    fremd = app.test_client()
    for pfad in (B, f'{B}/{b.id}', f'{B}/{b.id}/datei/vorschau', f'{B}/{b.id}/datei/download'):
        r = fremd.get(pfad)
        assert r.status_code in (302, 401, 403) and not r.mimetype.startswith('image/'), pfad


def test_alle_kennzeichnungen_in_allen_sprachen():
    texte = json.loads(Path('omn/daten/seiten/presse.json').read_text(encoding='utf-8'))['texte']
    schluessel = [f'pb_art_{a}' for a in PB.ARTEN] + [f'pb_stand_{s}' for s in PB.STAENDE if s != 'keiner']
    for k in schluessel:
        assert all(texte[k].get(sprache) for sprache in ('de', 'en', 'nl', 'fr', 'es')), k
