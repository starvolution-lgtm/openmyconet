"""Roman auf /medien.html: deutsche und englische Ausgabe waehlbar, alte Adresse leitet um (14.12.2026)."""
import pytest


@pytest.mark.parametrize('lang, titel, zuerst', [
    ('de', 'Das letzte Korn', 'Das_letzte_Korn_DE.pdf'),
    ('en', 'The Last Grain', 'The_Last_Grain_EN.pdf'),
    ('nl', 'Das letzte Korn', 'The_Last_Grain_EN.pdf'),
    ('fr', 'Das letzte Korn', 'The_Last_Grain_EN.pdf'),
    ('es', 'Das letzte Korn', 'The_Last_Grain_EN.pdf'),
])
def test_beide_ausgaben_waehlbar(client, lang, titel, zuerst):
    html = client.get(f'/medien.html?lang={lang}').get_data(as_text=True)
    buch = html.split('id="buch"')[1].split('</section>')[0]
    assert titel in buch.split('<h2>')[1].split('</h2>')[0]
    dateien = ['Das_letzte_Korn_DE.pdf', 'The_Last_Grain_EN.pdf']
    assert all(buch.count(d) == 1 for d in dateien)
    assert min(dateien, key=buch.index) == zuerst
    assert 'Komplett_down' not in html


def test_alte_adresse_leitet_um(client):
    antwort = client.get('/Das%20letzte%20Korn_Komplett_down.pdf')
    assert antwort.status_code == 301
    assert antwort.headers['Location'].endswith('/Das_letzte_Korn_DE.pdf')
