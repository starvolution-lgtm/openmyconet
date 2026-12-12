"""Stufe B4c (12.12.2026): Unterstuetzungsbalken aus der letzten Veroeffentlichung, nur im Admin.
P10: /api/v1/spenden ist stumm, gleich welche Quelle. P11: es zaehlen die Kategorie-Versionen der Buchungen des Stands."""
import json
import re
from datetime import date, timedelta
from pathlib import Path

import pytest
from conftest import eingeloggt
from test_buchhaltung_b3a import _fest
from test_veroeffentlichung_b4a import JETZT, _fin, _freigeben, _jahr, _zuwendung
from test_veroeffentlichung_b4a import rt as _rt_fixture

from omn import balken as BK
from omn import buchhaltung as B
from omn import einstellungen as E
from omn import verfahrensdoku
from omn import veroeffentlichung as V
from omn import veroeffentlichung_fin as VF
from omn.extensions import db
from omn.models import AdminAudit, Einstellung, FinKategorie, FinKategorieVersion, Spende

rt = _rt_fixture
SEITE = '/admin/spenden'
API = '/api/v1/spenden'
WIE_IMMER = {'ziel_betrag': '1000', 'aktueller_betrag': '12', 'quelle': 'veroeffentlichung', 'jahr': '2026'}


def _stand(rt, jetzt=JETZT, **optionen):
    return _freigeben(rt, _fin(rt, jetzt=jetzt, **{'eigene_frei': True, **optionen}), jetzt=jetzt)


def _quelle(quelle, jahr=2026):
    E.setzen(BK.S_QUELLE, quelle, 'test')
    E.setzen(BK.S_JAHR, jahr, 'test')
    db.session.commit()


def _neue_version(schluessel, **felder):
    """Wie die Kategorieseite: haengt eine Version an, aendert nie eine bestehende."""
    kat = FinKategorie.query.filter_by(schluessel=schluessel).one()
    alt = B.aktuelle_version(kat)
    kat.version += 1
    db.session.add(FinKategorieVersion(kategorie_id=kat.id, version=kat.version, namen=alt.namen, **{
        'finanzierungsart': alt.finanzierungsart, 'umsatz': alt.umsatz, 'balken': alt.balken, **felder}))
    db.session.commit()


def _drei_weitere(rt, kat='zuwendung'):
    for i in range(3):
        _zuwendung(rt, 20000 + 700 * i, date(2026, 6, 1) + timedelta(days=i), f'Weitere {i}', kat=kat)


# --------------------------------------------------------------------------------------------------------------
# Wert aus dem Stand
# --------------------------------------------------------------------------------------------------------------

def test_wert_ist_genau_die_freigegebene_zahl(rt):
    _jahr(rt)
    s = _stand(rt)
    w = BK.aus_veroeffentlichung(2026)
    assert w.euro == json.loads(s.oeffentlich)['zeilen']['einnahmen:zuwendung'] == 330
    assert w.stand.id == s.id and not w.grund


def test_nie_live_aus_der_buchhaltung(rt):
    """Neue Buchungen aendern den Wert nicht, erst ein neuer freigegebener Stand."""
    _jahr(rt)
    _stand(rt)
    _drei_weitere(rt)
    assert BK.aus_veroeffentlichung(2026).euro == 330
    spaeter = JETZT + timedelta(days=40)
    e = VF.vorschau(rt, 2026, {'eigene_frei': True}, jetzt=spaeter)
    assert BK.aus_veroeffentlichung(2026).euro == 330              # auch eine Vorschau aendert nichts
    neu = _freigeben(rt, e, jetzt=spaeter)
    w = BK.aus_veroeffentlichung(2026)
    assert w.stand.id == neu.id and w.euro == json.loads(neu.oeffentlich)['zeilen']['einnahmen:zuwendung'] == 951


def test_ohne_stand_kein_wert(rt):
    _jahr(rt)
    w = BK.aus_veroeffentlichung(2026)
    assert w.euro is None and 'keinen Veröffentlichungsstand' in w.grund


def test_nur_das_eingestellte_jahr(rt):
    _jahr(rt)
    _stand(rt)
    assert BK.aus_veroeffentlichung(2025).euro is None


def test_ohne_rechtstraeger_kein_fehler(app):
    assert BK.aus_veroeffentlichung(2026).euro is None


def test_rueckzug_wirkt_sofort_und_kein_aelterer_stand_rueckt_nach(rt):
    _jahr(rt)
    _stand(rt)
    _drei_weitere(rt)
    spaeter = JETZT + timedelta(days=40)
    neu = _stand(rt, jetzt=spaeter)
    assert neu.nr == 2 and BK.aus_veroeffentlichung(2026).euro == 951
    V.rueckziehen('fin', neu, 'fehler', 'Grund im Test', 'test', spaeter)
    db.session.commit()
    w = BK.aus_veroeffentlichung(2026)
    assert w.euro is None and 'rückt nicht nach' in w.grund


def test_zeile_unter_weitere_oder_ausgeblendet_kein_wert(rt):
    """Es wird nichts aus anderen Zeilen errechnet, auch wenn die Summe der Einnahmen sichtbar ist."""
    _jahr(rt)
    s = _stand(rt, weitere_e=['zuwendung'])
    assert 'einnahmen' in json.loads(s.oeffentlich)['zeilen']
    w = BK.aus_veroeffentlichung(2026)
    assert w.euro is None and 'nicht als eigene Zeile' in w.grund


# --------------------------------------------------------------------------------------------------------------
# P11: Kategorie-Versionen des Stands
# --------------------------------------------------------------------------------------------------------------

def test_p11_spaetere_kategorieaenderung_wirkt_nicht_auf_den_stand(rt):
    _jahr(rt)
    _stand(rt)
    _neue_version('zuwendung', balken=False)
    _neue_version('foerdermittel', balken=True)
    _neue_version('sonstige_einnahmen', finanzierungsart='zuwendung', balken=False)
    assert BK.aus_veroeffentlichung(2026).euro == 330


def test_p11_merkmal_nachtraeglich_gesetzt_macht_alten_stand_nicht_tauglich(rt):
    _neue_version('zuwendung', balken=False)
    _jahr(rt)
    _stand(rt)
    assert BK.aus_veroeffentlichung(2026).euro is None
    _neue_version('zuwendung', balken=True)
    w = BK.aus_veroeffentlichung(2026)
    assert w.euro is None and 'ungeprüfte Zahl' in w.grund


def test_p11_buchungen_nach_dem_stand_zaehlen_nicht_mit(rt):
    """Buchungen mit anderer Version, aber erst nach kette_bis festgeschrieben."""
    _jahr(rt)
    _stand(rt)
    _neue_version('zuwendung', balken=False)
    _drei_weitere(rt)
    assert BK.aus_veroeffentlichung(2026).euro == 330


def test_gemischte_versionen_im_stand_kein_teilbetrag(rt):
    _jahr(rt)
    _neue_version('zuwendung', balken=False)
    _drei_weitere(rt)
    s = _stand(rt)
    assert json.loads(s.oeffentlich)['zeilen']['einnahmen:zuwendung'] == 951
    w = BK.aus_veroeffentlichung(2026)
    assert w.euro is None and 'Teilsumme' in w.grund


def test_zweite_zuwendungskategorie_ohne_merkmal_kein_wert(rt):
    _neue_version('sonstige_einnahmen', finanzierungsart='zuwendung', balken=False)
    _jahr(rt)
    _drei_weitere(rt, kat='sonstige_einnahmen')
    _stand(rt)
    assert BK.aus_veroeffentlichung(2026).euro is None


def test_andere_einnahmen_zaehlen_nie_mit(rt):
    """Nur freiwillige Zuwendungen (Antwort 2): Fördermittel im selben Stand erhöhen den Wert nicht."""
    _jahr(rt)
    _drei_weitere(rt, kat='foerdermittel')
    _stand(rt)
    assert BK.aus_veroeffentlichung(2026).euro == 330


def test_fremdes_merkmal_im_stand_kein_wert(rt):
    _neue_version('foerdermittel', balken=True)
    _jahr(rt)
    _drei_weitere(rt, kat='foerdermittel')
    _stand(rt)
    assert BK.aus_veroeffentlichung(2026).euro is None


# --------------------------------------------------------------------------------------------------------------
# P10: oeffentlich stumm
# --------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize('quelle', ['hand', 'veroeffentlichung'])
def test_p10_schnittstelle_stumm_bei_jeder_quelle(rt, client, quelle):
    _jahr(rt)
    _stand(rt)
    db.session.add(Spende(ziel_betrag=1000, aktueller_betrag=777, sichtbar=True))       # alter Haken noch gesetzt
    _quelle(quelle)
    E.setzen('transparenz_sichtbar', True, 'test')
    db.session.commit()
    r = client.get(API)
    assert r.status_code == 200 and r.get_json() == {'sichtbar': False}


def test_p10_schnittstelle_stumm_ohne_eintrag(client):
    assert client.get(API).get_json() == {'sichtbar': False}


def test_kein_balken_auf_oeffentlichen_seiten(rt, client):
    _jahr(rt)
    _stand(rt)
    db.session.add(Spende(ziel_betrag=98765, aktueller_betrag=777, sichtbar=True))
    _quelle('veroeffentlichung')
    E.setzen('transparenz_sichtbar', True, 'test')
    db.session.commit()
    for pfad in ('/', '/mitmachen', '/ueber-openmyconet', '/finanzen-und-transparenz', '/llms-full.txt'):
        html = client.get(pfad).get_data(as_text=True)
        assert 'spende-progress' not in html and '98765' not in html and '98.765' not in html, pfad
        assert 'v1/spenden' not in html, pfad


# --------------------------------------------------------------------------------------------------------------
# Admin
# --------------------------------------------------------------------------------------------------------------

def test_admin_zeigt_wert_und_herkunft(rt, client, superadmin):
    _jahr(rt)
    s = _stand(rt)
    eingeloggt(client, 'superadmin_test', 'sehr-geheim-123')
    r = client.post(SEITE, data=WIE_IMMER, follow_redirects=True)
    html = r.get_data(as_text=True)
    assert '330 € von 1.000 €' in html and f'Finanzen 2026, Stand {s.nr}, Stichtag 20.12.2026' in html
    assert 'noch ausgeschaltet' in html and 'name="sichtbar"' not in html
    z = AdminAudit.query.filter_by(aktion='balken_geaendert').one().ziel
    assert 'Quelle: hand → veroeffentlichung' in z and 'Ziel: 0.00 → 1000.00' in z


def test_admin_kein_wert_nennt_grund_und_keine_null(rt, client, superadmin):
    eingeloggt(client, 'superadmin_test', 'sehr-geheim-123')
    html = client.post(SEITE, data=WIE_IMMER, follow_redirects=True).get_data(as_text=True)
    assert 'Kein Wert.' in html and '<progress' not in html and '0 € von' not in html


def test_admin_von_hand_ist_voreinstellung(client, superadmin):
    eingeloggt(client, 'superadmin_test', 'sehr-geheim-123')
    assert BK.quelle() == 'hand'
    html = client.post(SEITE, data={**WIE_IMMER, 'quelle': 'hand', 'aktueller_betrag': '12,50'},
                       follow_redirects=True).get_data(as_text=True)
    assert '12,50 € von 1.000 €' in html


def test_admin_get_aendert_nichts(client, superadmin):
    eingeloggt(client, 'superadmin_test', 'sehr-geheim-123')
    assert client.get(SEITE).status_code == 200
    assert Spende.query.count() == 0 and Einstellung.query.filter(Einstellung.schluessel.like('\\_balken%', escape='\\')).count() == 0


def test_ohne_aenderung_kein_audit(client, superadmin):
    eingeloggt(client, 'superadmin_test', 'sehr-geheim-123')
    client.post(SEITE, data=WIE_IMMER)
    client.post(SEITE, data=WIE_IMMER)
    assert AdminAudit.query.filter_by(aktion='balken_geaendert').count() == 1


@pytest.mark.parametrize('feld,wert', [('ziel_betrag', 'abc'), ('ziel_betrag', '-1'), ('aktueller_betrag', 'nan'),
                                       ('aktueller_betrag', 'inf'), ('quelle', 'live'), ('jahr', '2027'),
                                       ('jahr', '1999'), ('jahr', 'x'), ('jahr', '²')])
def test_ungueltige_eingabe_400_und_nichts_gespeichert(rt, client, superadmin, feld, wert):
    eingeloggt(client, 'superadmin_test', 'sehr-geheim-123')
    assert client.post(SEITE, data={**WIE_IMMER, feld: wert}).status_code == 400
    assert Spende.query.count() == 0 and BK.quelle() == 'hand'
    assert AdminAudit.query.filter_by(aktion='balken_geaendert').count() == 0


def test_andere_rolle_sieht_keinen_stand_und_stellt_nichts_um(rt, client, superadmin):
    _jahr(rt)
    _stand(rt)
    _quelle('veroeffentlichung')
    superadmin.role = 'editor'
    db.session.commit()
    eingeloggt(client, 'superadmin_test', 'sehr-geheim-123')
    html = client.get(SEITE).get_data(as_text=True)
    assert '330' not in html and 'Stichtag' not in html and 'name="quelle"' not in html
    assert client.post(SEITE, data={**WIE_IMMER, 'quelle': 'hand'}).status_code == 403
    assert client.post(SEITE, data={'ziel_betrag': '50', 'aktueller_betrag': '5'}).status_code == 302
    assert BK.quelle() == 'veroeffentlichung' and Spende.query.one().ziel_betrag == 50


def test_balken_merker_nicht_auf_der_einstellungsseite():
    assert BK.S_QUELLE not in E.EINSTELLUNGEN and BK.S_JAHR not in E.EINSTELLUNGEN


# --------------------------------------------------------------------------------------------------------------
# Begriffe (Robby 12.12.2026): Geld heisst „private Geldleistung“, „Eigenleistung“ nur menschliche Arbeitsleistung
# --------------------------------------------------------------------------------------------------------------

# Finanzvorlagen, in denen „Eigenleistung“ die Arbeitsleistung meint (Abgrenzung/Verweis), mit Anzahl
ARBEITSLEISTUNG = {'buchhaltung_jahr.html': 2, 'veroeffentlichung_fin.html': 1}


def _sichtbarer_text(vorlage):
    t = re.sub(r'{#.*?#}', ' ', vorlage, flags=re.S)
    t = re.sub(r"{[{%](.*?)[%}]}", lambda m: ' '.join(re.findall(r"'([^']*)'", m.group(1))), t, flags=re.S)
    return re.sub(r'<[^>]*>', ' ', t)


def test_finanzvorlagen_nennen_geld_nie_eigenleistung(app):
    ordner = Path(app.root_path).parent / 'app' / 'templates'
    dateien = [*ordner.glob('buchhaltung*.html'), *ordner.glob('_buchhaltung*.html'), ordner / 'veroeffentlichung_fin.html']
    assert len(dateien) > 10
    for d in dateien:
        text = _sichtbarer_text(d.read_text(encoding='utf-8'))
        assert len(re.findall(r'\bEigenleistung', text)) == ARBEITSLEISTUNG.get(d.name, 0), d.name
        assert 'Eigenfinanzierung' not in text, d.name


def test_masken_ansicht_und_export_nennen_private_geldleistung(rt, client, superadmin):
    from omn import finanz_export as FE
    b = _fest(rt, 'privat', 3000, date(2026, 5, 2), gegenpartei='Laden', erstattung='keine')
    db.session.commit()
    eingeloggt(client, 'superadmin_test', 'sehr-geheim-123')
    detail = client.get(f'/admin/buchhaltung/{b.id}').get_data(as_text=True)
    assert 'keine (private Geldleistung)' in detail
    formular = client.get('/admin/buchhaltung/neu?vorgang=privat').get_data(as_text=True)
    assert 'Nein – private Geldleistung' in formular
    assert 'Private Geldleistung' in client.get('/admin/buchhaltung').get_data(as_text=True)
    csv = FE.uebersicht_csv(FE.stand(rt, 2026))
    csv = csv.decode('utf-8-sig') if isinstance(csv, bytes) else csv
    assert 'Privat bezahlt ohne Erstattung (private Geldleistung)' in csv and 'Eigenleistung' not in csv and '30,00' in csv


# --------------------------------------------------------------------------------------------------------------
# Verfahrensdokumentation 1.3
# --------------------------------------------------------------------------------------------------------------

def test_verfahrensdoku_beschreibt_veroeffentlichung_und_grenzen():
    md = verfahrensdoku.text()
    flach = ' '.join(md.split())
    for text in ('## 11. Veröffentlichung', '## 12. Bekannte Grenzen', 'kein absolutes Anonymitätsversprechen',
                 'keine uneingeschränkte Zusicherung dauerhafter Speicherung oder Abrufbarkeit',
                 'keine externen Personen erfasst', 'nie nach dem Freigabedatum', 'Wiederfreigabe',
                 'Unterstützungsbalken', 'zahlungen_freigegeben'):
        assert text in flach, text
    assert 'Erstattung offen oder private Geldleistung' in flach                 # Robby 12.12.2026
    assert 'geplante' not in flach.lower() and 'Version 1.3' in md
