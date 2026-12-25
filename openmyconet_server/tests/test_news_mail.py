"""News-Veroeffentlichung mit optionaler E-Mail-Benachrichtigung (Checkbox
`mail_senden`) + tokengesicherter Abmelde-Link (/abmelden/<token>)."""
from conftest import eingeloggt
from omn.extensions import db, mail
from omn.models import News, Nutzer


def _nutzer(app, email, *, sprache='de', bestaetigt=True, keine_mails=False, token=None):
    with app.app_context():
        n = Nutzer(name=email.split('@')[0], email=email, sprache=sprache,
                   bestaetigt=bestaetigt, keine_mails=keine_mails,
                   token=token or f'tok-{email}')
        db.session.add(n)
        db.session.commit()


def _news_posten(client, mail_senden=False, sprache='de', mail_sprachen=None):
    daten = {'titel': 'Grosse Neuigkeit', 'untertitel': 'Untertitel',
             'inhalt': 'Wir haben einen neuen Knoten im Wald.', 'sprache': sprache, 'tags': ''}
    if mail_senden:
        daten['mail_senden'] = '1'
        daten['mail_sprachen'] = mail_sprachen if mail_sprachen is not None else ['de']
    return client.post('/admin/news', data=daten, follow_redirects=True)


def test_ohne_checkbox_keine_mail(client, app, superadmin):
    _nutzer(app, 'de1@example.com')
    eingeloggt(client, 'superadmin_test', 'sehr-geheim-123')
    with mail.record_messages() as ausgehend:
        r = _news_posten(client, mail_senden=False)
    assert r.status_code == 200
    assert ausgehend == []


def test_mail_nur_an_gewaehlte_sprachen_und_bestaetigt(client, app, superadmin):
    _nutzer(app, 'de-ok@example.com', sprache='de')
    _nutzer(app, 'en-skip@example.com', sprache='en')
    _nutzer(app, 'de-unbestaetigt@example.com', sprache='de', bestaetigt=False)
    _nutzer(app, 'de-abgemeldet@example.com', sprache='de', keine_mails=True)
    eingeloggt(client, 'superadmin_test', 'sehr-geheim-123')

    with mail.record_messages() as ausgehend:
        r = _news_posten(client, mail_senden=True, sprache='de', mail_sprachen=['de'])
    assert r.status_code == 200

    empfaenger = {adr for m in ausgehend for adr in m.recipients}
    assert empfaenger == {'de-ok@example.com'}

    m = ausgehend[0]
    with app.app_context():
        news = News.query.filter_by(titel='Grosse Neuigkeit').first()
    assert f'/news/{news.slug}' in m.body
    assert '/abmelden/tok-de-ok@example.com' in m.body
    assert '/abmelden/tok-de-ok@example.com' in m.html
    assert 'Beitrag lesen' in m.html
    # RFC 8058 One-Click-Unsubscribe
    lu = dict(m.extra_headers)
    assert lu['List-Unsubscribe'] == '<https://www.openmyconet.de/abmelden/tok-de-ok@example.com>'
    assert lu['List-Unsubscribe-Post'] == 'List-Unsubscribe=One-Click'


def test_englische_news_an_mehrere_sprachgruppen(client, app, superadmin):
    _nutzer(app, 'de-u@example.com', sprache='de')
    _nutzer(app, 'en-u@example.com', sprache='en')
    _nutzer(app, 'fr-skip@example.com', sprache='fr')
    eingeloggt(client, 'superadmin_test', 'sehr-geheim-123')

    with mail.record_messages() as ausgehend:
        r = _news_posten(client, mail_senden=True, sprache='en', mail_sprachen=['de', 'en'])
    assert r.status_code == 200
    empfaenger = {adr for m in ausgehend for adr in m.recipients}
    assert empfaenger == {'de-u@example.com', 'en-u@example.com'}


def test_checkbox_an_aber_keine_sprache_kein_versand(client, app, superadmin):
    _nutzer(app, 'de-u@example.com', sprache='de')
    eingeloggt(client, 'superadmin_test', 'sehr-geheim-123')
    with mail.record_messages() as ausgehend:
        r = _news_posten(client, mail_senden=True, mail_sprachen=[])
    assert r.status_code == 200
    assert ausgehend == []
    assert 'keine Sprache' in r.get_data(as_text=True)


def _news_bearbeiten(client, news_id, mail_senden=False, mail_sprachen=None):
    daten = {'titel': 'Grosse Neuigkeit', 'untertitel': 'Untertitel',
             'inhalt': 'Wir haben einen neuen Knoten im Wald.', 'sprache': 'de', 'tags': ''}
    if mail_senden:
        daten['mail_senden'] = '1'
        daten['mail_sprachen'] = mail_sprachen if mail_sprachen is not None else []
    return client.post(f'/admin/news/edit/{news_id}', data=daten, follow_redirects=True)


def test_bearbeiten_ohne_checkbox_keine_mail(client, app, superadmin):
    _nutzer(app, 'de1@example.com')
    eingeloggt(client, 'superadmin_test', 'sehr-geheim-123')
    _news_posten(client, mail_senden=False)
    with app.app_context():
        news_id = News.query.filter_by(titel='Grosse Neuigkeit').first().id
    with mail.record_messages() as ausgehend:
        r = _news_bearbeiten(client, news_id, mail_senden=False)
    assert r.status_code == 200
    assert ausgehend == []


def test_bearbeiten_kann_vergessene_sprache_nachtragen(client, app, superadmin):
    """Deckt genau den realen Fall ab: beim urspruenglichen Veroeffentlichen wurde
    eine Sprache vergessen -- die Bearbeiten-Seite muss das nachholen koennen,
    ohne die News erneut anzulegen."""
    _nutzer(app, 'de-ok@example.com', sprache='de')
    _nutzer(app, 'fr-nachtrag@example.com', sprache='fr')
    eingeloggt(client, 'superadmin_test', 'sehr-geheim-123')

    with mail.record_messages() as erste_runde:
        _news_posten(client, mail_senden=True, sprache='en', mail_sprachen=['de'])
    assert {adr for m in erste_runde for adr in m.recipients} == {'de-ok@example.com'}

    with app.app_context():
        news_id = News.query.filter_by(titel='Grosse Neuigkeit').first().id

    with mail.record_messages() as nachtrag:
        r = _news_bearbeiten(client, news_id, mail_senden=True, mail_sprachen=['fr'])
    assert r.status_code == 200
    assert {adr for m in nachtrag for adr in m.recipients} == {'fr-nachtrag@example.com'}
    assert 'in die Mail-Queue gestellt' in r.get_data(as_text=True)

    with app.app_context():
        assert News.query.count() == 1  # Nachtrag darf keine zweite News anlegen


def test_bearbeiten_checkbox_an_aber_keine_sprache_kein_versand(client, app, superadmin):
    _nutzer(app, 'de-u@example.com', sprache='de')
    eingeloggt(client, 'superadmin_test', 'sehr-geheim-123')
    _news_posten(client, mail_senden=False)
    with app.app_context():
        news_id = News.query.filter_by(titel='Grosse Neuigkeit').first().id
    with mail.record_messages() as ausgehend:
        r = _news_bearbeiten(client, news_id, mail_senden=True, mail_sprachen=[])
    assert r.status_code == 200
    assert ausgehend == []
    assert 'keine Sprache' in r.get_data(as_text=True)


def test_abmelden_get_dann_post(client, app):
    _nutzer(app, 'weg@example.com', token='geheim-abc')

    r = client.get('/abmelden/geheim-abc')
    assert r.status_code == 200
    assert 'weg@example.com' in r.get_data(as_text=True)

    with app.app_context():
        assert Nutzer.query.filter_by(email='weg@example.com').first().keine_mails is False

    r2 = client.post('/abmelden/geheim-abc')
    assert r2.status_code == 200
    assert 'keine' in r2.get_data(as_text=True).lower()
    with app.app_context():
        assert Nutzer.query.filter_by(email='weg@example.com').first().keine_mails is True


def test_abmelden_ungueltiger_token(client):
    r = client.get('/abmelden/gibtsnicht')
    assert r.status_code == 404
    assert 'ungültig' in r.get_data(as_text=True)


def test_newsletter_respektiert_abmeldung(client, app, superadmin):
    _nutzer(app, 'nl-ok@example.com')
    _nutzer(app, 'nl-weg@example.com', keine_mails=True)
    eingeloggt(client, 'superadmin_test', 'sehr-geheim-123')
    with mail.record_messages() as ausgehend:
        client.post('/admin/newsletter', data={
            'betreff': 'Test', 'inhalt': 'Hallo {name}', 'bestaetigt_senden': '1',
        }, follow_redirects=True)
    empfaenger = {adr for m in ausgehend for adr in m.recipients}
    assert empfaenger == {'nl-ok@example.com'}
    assert '/abmelden/tok-nl-ok@example.com' in ausgehend[0].body


def test_newsletter_vorschau_schickt_platzhalter_zurueck_nicht_ersten_namen(client, app, superadmin):
    """Bis 21.11.2026 trug das Senden-Formular den Text mit dem Namen des ersten Empfaengers --
    alle haetten diesen Namen bekommen. Jetzt bleibt {name} stehen und wird je Empfaenger ersetzt."""
    _nutzer(app, 'anna@example.com')
    _nutzer(app, 'bert@example.com')
    eingeloggt(client, 'superadmin_test', 'sehr-geheim-123')
    seite = client.post('/admin/newsletter', data={'betreff': 'Test', 'inhalt': 'Hallo {name}\nZeile 2'}).get_data(as_text=True)
    assert '>Hallo {name}' in seite and 'nl-vorschau-de' in seite
    with mail.record_messages() as ausgehend:
        client.post('/admin/newsletter', data={
            'betreff': 'Test', 'inhalt': 'Hallo {name}\nZeile 2', 'bestaetigt_senden': '1'}, follow_redirects=True)
    anreden = {m.recipients[0]: m.html for m in ausgehend}
    assert 'Hallo anna<br>' in anreden['anna@example.com'] and 'Hallo bert<br>' in anreden['bert@example.com']


def test_newsletter_vorschau_mit_eigener_csp(client, app, superadmin):
    _nutzer(app, 'anna@example.com')
    eingeloggt(client, 'superadmin_test', 'sehr-geheim-123')
    r = client.post('/admin/newsletter/vorschau/de', data={'inhalt': 'Hallo {name}\n\nAbsatz', 'betreff': 'B'})
    html = r.get_data(as_text=True)
    assert r.status_code == 200 and 'Hallo anna<br>' in html and 'background:#ece4d1' in html
    csp = r.headers['Content-Security-Policy']
    assert "style-src 'unsafe-inline'" in csp and 'script-src' not in csp and "default-src 'none'" in csp
    assert client.post('/admin/newsletter/vorschau/xx', data={}).status_code == 404


def test_newsletter_in_der_sprache_jedes_empfaengers(client, app, superadmin, monkeypatch):
    """Robby 21.11.2026: voller Text in der Mail, je Empfaengersprache eine (KI-)Fassung."""
    from omn.admin import news as news_modul
    _nutzer(app, 'de@example.com')
    _nutzer(app, 'en@example.com', sprache='en')
    _nutzer(app, 'es@example.com', sprache='es')
    aufrufe = []

    def fake_anfordern(n, ziel):
        aufrufe.append(ziel)
        return f'TITEL: Betreff {ziel}\nUNTERTITEL: LEER\nINHALT:\nHello {{name}} ({ziel})'
    monkeypatch.setattr(news_modul, '_uebersetzung_anfordern', fake_anfordern)
    eingeloggt(client, 'superadmin_test', 'sehr-geheim-123')
    seite = client.post('/admin/newsletter', data={'betreff': 'Betreff', 'inhalt': 'Hallo {name}'}).get_data(as_text=True)
    assert sorted(aufrufe) == ['en', 'es']                     # nur Sprachen, die Empfaenger haben
    assert 'name="inhalt_en"' in seite and 'name="inhalt_es"' in seite and 'name="inhalt_nl"' not in seite
    assert 'Hello {name} (en)' in seite
    with mail.record_messages() as ausgehend:
        client.post('/admin/newsletter', data={
            'betreff': 'Betreff', 'inhalt': 'Hallo {name}', 'betreff_en': 'Subject', 'inhalt_en': 'Hello {name}',
            'betreff_es': '', 'inhalt_es': '', 'bestaetigt_senden': '1'}, follow_redirects=True)
    post = {m.recipients[0]: m for m in ausgehend}
    assert post['de@example.com'].subject == 'Betreff' and 'Hallo de' in post['de@example.com'].html
    assert post['en@example.com'].subject == 'Subject' and 'Hello en' in post['en@example.com'].html
    assert 'Unsubscribe from emails' in post['en@example.com'].html and 'lang="en"' in post['en@example.com'].html
    # leere Fassung -> deutsche gilt
    assert post['es@example.com'].subject == 'Betreff' and 'Hallo es' in post['es@example.com'].html


def test_newsletter_meldet_fehlenden_platzhalter(client, app, superadmin, monkeypatch):
    from omn.admin import news as news_modul
    _nutzer(app, 'en@example.com', sprache='en')
    monkeypatch.setattr(news_modul, '_uebersetzung_anfordern',
                        lambda n, ziel: 'TITEL: S\nUNTERTITEL: LEER\nINHALT:\nHello there')
    eingeloggt(client, 'superadmin_test', 'sehr-geheim-123')
    seite = client.post('/admin/newsletter', data={'betreff': 'B', 'inhalt': 'Hallo {name}'}).get_data(as_text=True)
    assert 'Der Platzhalter {name} fehlt' in seite
