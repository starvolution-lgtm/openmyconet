"""Eigene Pressemitteilungen, Stufe P1 (13.12.2026): Entwurf, Pruefung, Freigabe, Uebersetzung, Rechte."""
import pytest
from conftest import eingeloggt

from omn import presse as P
from omn import uebersetzung
from omn.extensions import db
from omn.models import AdminAudit, Presseeintrag, Pressemitteilung, PressemitteilungFassung

B = '/admin/presse/mitteilungen'
TEXT = {'titel': 'Neue Sonde für Pilznetzwerke', 'untertitel': 'Entwicklungsstand', 'teaser': 'Kurz gesagt.',
        'inhalt': '<p>Am 3. Mai wurden 12 Platinen geprüft.</p><h2>Ziele</h2>'
                  '<p>Mehr unter <a href="https://www.openmyconet.de/">OpenMycoNet</a>.</p>'}
EN = ('[[TITEL]]\nNew probe\n[[UNTERTITEL]]\nStatus\n[[TEASER]]\nIn short.\n[[INHALT]]\n'
      '<p>On 3 May, 12 boards were checked.</p><h2>Goals</h2>'
      '<p>More at <a href="https://www.openmyconet.de/">OpenMycoNet</a>.</p>')


@pytest.fixture()
def admin(client, superadmin):
    eingeloggt(client, 'superadmin_test', 'sehr-geheim-123')
    return client


def _anlegen(client, **mehr):
    r = client.post(f'{B}/neu', data={**TEXT, 'sprache': 'de', **mehr})
    assert r.status_code == 302, r.get_data(as_text=True)
    return db.session.get(PressemitteilungFassung, int(r.location.rsplit('/', 1)[1]))


def _freigeben(client, f, aktion='veroeffentlichen', **mehr):
    r = client.post(f'{B}/fassung/{f.id}/{aktion}', data={'stand': P.stand(f), **mehr}, follow_redirects=True)
    db.session.refresh(f)
    return r.get_data(as_text=True)


def _speichern(client, f, **mehr):
    daten = {**{x: getattr(f, x) for x in P.FELDER}, 'stand': P.stand(f), **mehr}
    r = client.post(f'{B}/fassung/{f.id}', data=daten, follow_redirects=True)
    db.session.refresh(f)
    return r.get_data(as_text=True)


@pytest.fixture()
def ki(monkeypatch):
    aufrufe = []

    def antwort(system, text):
        aufrufe.append((system, text))
        return antwort.text
    antwort.text, antwort.aufrufe = EN, aufrufe
    monkeypatch.setitem(uebersetzung.ANBIETER, 'claude', antwort)
    return antwort


# --- Text ----------------------------------------------------------------------------------

def test_html_bereinigen():
    h = P.html_bereinigen('<h1>A</h1><p onclick="x()">B<script>alert(1)</script></p><img src=x onerror=y>'
                          '<p><a href="javascript:alert(1)">C</a></p><p><br></p>')
    for boese in ('<h1', 'onclick', '<script', '<img', 'javascript', '<br>'):
        assert boese not in h


def test_quill_punktliste_bleibt_punktliste():
    h = P.html_bereinigen('<ol><li data-list="bullet"><span class="ql-ui"></span>a</li>'
                          '<li data-list="ordered">b</li></ol>')
    assert h == '<ul><li>a</li></ul><ol><li>b</li></ol>'
    assert P.html_bereinigen('<ol><li>x</li></ol>') == '<ol><li>x</li></ol>'


# --- Entwurf und Freigabe --------------------------------------------------------------------

def test_anlegen_ergibt_nur_einen_entwurf(admin):
    f = _anlegen(admin)
    assert (f.status, f.slug, f.oeff_titel, f.veroeffentlicht_am) == ('entwurf', None, None, None)
    assert not P.sichtbar(f)
    assert TEXT['titel'] not in admin.get('/presse').get_data(as_text=True)
    assert TEXT['titel'] in admin.get(B).get_data(as_text=True)


def test_zu_lange_ueberschrift_wird_abgelehnt(admin):
    r = admin.post(f'{B}/neu', data={**TEXT, 'sprache': 'de', 'titel': 'x' * 201})
    assert r.status_code == 200 and 'höchstens 200 Zeichen' in r.get_data(as_text=True)
    assert Pressemitteilung.query.count() == 0


def test_veroeffentlichen_vergibt_feste_adresse(admin):
    f = _anlegen(admin)
    _freigeben(admin, f)
    assert f.status == 'veroeffentlicht' and f.veroeffentlicht_am and f.geaendert_am is None
    assert f.oeff_inhalt == f.inhalt
    slug = f.slug
    assert slug
    _speichern(admin, f, titel='Ganz andere Überschrift')
    _freigeben(admin, f, 'uebernehmen')
    assert f.slug == slug and f.oeff_titel == 'Ganz andere Überschrift' and f.geaendert_am
    zweite = _anlegen(admin)
    _freigeben(admin, zweite)
    assert zweite.slug == slug + '-2'


def test_unvollstaendig_geht_nicht_online(admin):
    f = _anlegen(admin, teaser='')
    assert 'Kurzbeschreibung fehlt' in _freigeben(admin, f)
    assert f.status == 'entwurf'


def test_aenderung_an_veroeffentlichter_bleibt_bis_zur_uebernahme_unsichtbar(admin):
    f = _anlegen(admin)
    _freigeben(admin, f)
    _speichern(admin, f, inhalt='<p>Am 3. Mai wurden 13 Platinen geprüft.</p>')
    assert '12 Platinen' in f.oeff_inhalt and P.offene_aenderungen(f)
    seite = admin.get(f'{B}/fassung/{f.id}/pruefen').get_data(as_text=True)
    assert '12 Platinen' in seite and '13 Platinen' in seite
    admin.post(f'{B}/fassung/{f.id}/verwerfen')
    db.session.refresh(f)
    assert '12 Platinen' in f.inhalt and not P.offene_aenderungen(f) and f.geaendert_am is None


def test_freigabe_gilt_nur_fuer_den_gesehenen_stand(admin):
    f = _anlegen(admin)
    alt = P.stand(f)
    _speichern(admin, f, titel='Inzwischen geändert')
    r = admin.post(f'{B}/fassung/{f.id}/veroeffentlichen', data={'stand': alt}, follow_redirects=True)
    db.session.refresh(f)
    assert 'inzwischen geändert' in r.get_data(as_text=True) and f.status == 'entwurf'
    r = admin.post(f'{B}/fassung/{f.id}', data={**TEXT, 'titel': 'Zweites Fenster', 'stand': alt})
    db.session.refresh(f)
    assert 'Zweites Fenster' in r.get_data(as_text=True) and f.titel == 'Inzwischen geändert'


def test_vergleich_verschweigt_nichts(admin):
    f = _anlegen(admin)
    _freigeben(admin, f)
    f.inhalt = f.inhalt.replace('https://www.openmyconet.de/', 'https://example.org/') + 'loser Text'
    (_, _, zeilen), = P.vergleich(f)
    neu = ''.join(z[1] for z in zeilen if z[2])
    assert 'https://example.org/' in neu and 'loser Text' in neu


def test_archiv_ruecknahme_und_loeschen(admin):
    f = _anlegen(admin)
    _freigeben(admin, f)
    admin.post(f'{B}/fassung/{f.id}/archivieren')
    db.session.refresh(f)
    assert f.status == 'archiviert' and P.sichtbar(f)
    admin.post(f'{B}/fassung/{f.id}/reaktivieren')
    admin.post(f'{B}/fassung/{f.id}/zuruecknehmen')
    db.session.refresh(f)
    assert f.status == 'entwurf' and f.slug and not P.sichtbar(f)
    admin.post(f'{B}/fassung/{f.id}/loeschen')
    assert db.session.get(PressemitteilungFassung, f.id) is not None    # war schon oeffentlich
    erst = f.veroeffentlicht_am
    _freigeben(admin, f)
    assert f.status == 'veroeffentlicht' and f.veroeffentlicht_am == erst and f.geaendert_am is None

    neu = _anlegen(admin)
    mid = neu.mitteilung_id
    admin.post(f'{B}/fassung/{neu.id}/loeschen')
    assert db.session.get(Pressemitteilung, mid) is None


def test_vorschau(admin):
    f = _anlegen(admin, sprache='en')
    r = admin.get(f'{B}/fassung/{f.id}/vorschau')
    t = r.get_data(as_text=True)
    assert r.status_code == 200 and 'noindex' in r.headers['X-Robots-Tag'] and 'noindex' in t
    assert 'Press release' in t and TEXT['titel'] in t


# --- Uebersetzung ----------------------------------------------------------------------------

def _uebersetzen(client, f, art='ki', sprache='en'):
    r = client.post(f'{B}/{f.mitteilung_id}/uebersetzen/{sprache}', data={'art': art}, follow_redirects=True)
    db.session.expire_all()
    return PressemitteilungFassung.query.filter_by(mitteilung_id=f.mitteilung_id, sprache=sprache).first(), \
        r.get_data(as_text=True)


def test_uebersetzung_ist_entwurf_und_braucht_pruefung(admin, ki):
    f = _anlegen(admin)
    en, _ = _uebersetzen(admin, f)
    assert (en.status, en.herkunft, en.titel, en.geprueft_am) == ('entwurf', 'ki', 'New probe', None)
    assert P.pruefhinweise(en) == []
    assert 'geprüft hast' in _freigeben(admin, en)
    assert en.status == 'entwurf'
    _freigeben(admin, en, geprueft='1')
    assert en.status == 'veroeffentlicht' and en.geprueft_am and en.geprueft_von == 'superadmin_test'
    assert f.status == 'entwurf'        # jede Sprache hat ihren eigenen Status


def test_uebersetzt_wird_nur_freigegebener_text(admin, ki):
    f = _anlegen(admin)
    _freigeben(admin, f)
    _speichern(admin, f, inhalt='<p>Noch geheim.</p>')
    _uebersetzen(admin, f)
    assert 'Noch geheim' not in ki.aufrufe[0][1] and '12 Platinen' in ki.aufrufe[0][1]


def test_original_geaendert_wird_gemeldet(admin, ki):
    f = _anlegen(admin)
    en, _ = _uebersetzen(admin, f)
    _speichern(admin, f, titel='Neuer Titel')
    db.session.expire_all()
    assert P.original_geaendert(en)
    assert 'Original geändert' in admin.get(B).get_data(as_text=True)
    admin.post(f'{B}/fassung/{en.id}/passt-weiterhin')
    db.session.expire_all()
    assert not P.original_geaendert(en)


def test_neu_uebersetzen_laesst_oeffentlichen_text_stehen(admin, ki):
    f = _anlegen(admin)
    en, _ = _uebersetzen(admin, f)
    _freigeben(admin, en, geprueft='1')
    ki.text = EN.replace('New probe', 'Second attempt')
    en, _ = _uebersetzen(admin, f)
    assert en.titel == 'Second attempt' and en.oeff_titel == 'New probe' and P.offene_aenderungen(en)


def test_abweichungen_werden_angezeigt(admin, ki):
    ki.text = EN.replace('12 boards', '21 boards').replace('www.openmyconet.de', 'example.org').replace('h2>', 'p>')
    en, _ = _uebersetzen(admin, _anlegen(admin))
    hinweise = ' '.join(P.pruefhinweise(en))
    assert 'Zahlen' in hinweise and 'verlinkten Adressen' in hinweise and 'Aufbau' in hinweise
    assert 'Bitte genau ansehen' in admin.get(f'{B}/fassung/{en.id}/pruefen').get_data(as_text=True)


def test_fehler_und_unvollstaendige_antwort_speichern_nichts(admin, ki):
    f = _anlegen(admin)
    ki.text = 'Das kann ich nicht.'
    en, seite = _uebersetzen(admin, f)
    assert en is None and 'unvollständig' in seite


def test_von_hand_angelegte_fassung_geht_unuebersetzt_nicht_online(admin, ki):
    f = _anlegen(admin)
    en, _ = _uebersetzen(admin, f, art='hand')
    assert en.herkunft == 'hand' and ki.aufrufe == []
    assert 'noch nicht übersetzt' in _freigeben(admin, en, geprueft='1')
    assert en.status == 'entwurf'


# --- Portal-Links, Rechte, Trennung --------------------------------------------------------------

def test_portal_links(admin):
    f = _anlegen(admin)
    admin.post(f'{B}/fassung/{f.id}/link', data={'portal': 'Böse', 'url': 'javascript:alert(1)'})
    db.session.refresh(f)
    assert f.links == []
    admin.post(f'{B}/fassung/{f.id}/link',
               data={'portal': 'openPR', 'url': 'https://www.openpr.de/news/1.html', 'datum': '2026-12-20'})
    db.session.refresh(f)
    assert [x.portal for x in f.links] == ['openPR'] and Presseeintrag.query.count() == 0
    assert 'openPR' in admin.get(f'{B}/fassung/{f.id}/vorschau').get_data(as_text=True)
    admin.post(f'{B}/link/{f.links[0].id}/loeschen')
    db.session.refresh(f)
    assert f.links == []


def test_editor_darf_entwerfen_aber_nichts_veroeffentlichen(client, editor):
    eingeloggt(client, 'editor_test', 'auch-geheim-123')
    f = _anlegen(client)
    assert 'nur der Superadmin' in client.get(f'{B}/fassung/{f.id}/pruefen').get_data(as_text=True)
    for aktion in ('veroeffentlichen', 'uebernehmen', 'archivieren', 'reaktivieren', 'zuruecknehmen', 'link',
                   'passt-weiterhin'):
        client.post(f'{B}/fassung/{f.id}/{aktion}',
                    data={'stand': P.stand(f), 'portal': 'x', 'url': 'https://example.org/a'})
        db.session.refresh(f)
        assert f.status == 'entwurf' and f.links == [], aktion


def test_ohne_anmeldung_nichts_sichtbar(app, superadmin):
    angemeldet = app.test_client()
    eingeloggt(angemeldet, 'superadmin_test', 'sehr-geheim-123')
    f = _anlegen(angemeldet)
    fremd = app.test_client()
    for pfad in (B, f'{B}/neu', f'{B}/fassung/{f.id}', f'{B}/fassung/{f.id}/vorschau', f'{B}/fassung/{f.id}/pruefen'):
        r = fremd.get(pfad)
        assert r.status_code in (302, 401, 403) and TEXT['titel'] not in r.get_data(as_text=True), pfad


def test_aktionen_stehen_im_protokoll(admin):
    f = _anlegen(admin)
    _freigeben(admin, f)
    admin.post(f'{B}/fassung/{f.id}/zuruecknehmen')
    aktionen = {a.aktion for a in AdminAudit.query.all()}
    assert {'pressemitteilung_angelegt', 'pressemitteilung_veroeffentlichen',
            'pressemitteilung_zuruecknehmen'} <= aktionen
