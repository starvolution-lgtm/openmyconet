"""Zentrale Ablagen Forschungsfragen (F1–F7) und Projektstand: Vollständigkeit + Ausgabe."""
from flask import render_template_string

from omn import forschungsfragen as ff
from omn import projektstand as ps


def test_forschungsfragen_vollstaendig_in_allen_sprachen():
    daten = ff.laden()
    kennungen = [q["kennung"] for q in daten["fragen"]]
    assert kennungen == [f"F{i}" for i in range(1, 8)]
    # jede Frage genau einem Bereich zugeordnet
    zugeordnet = [k for b in daten["bereiche"] for k in b["fragen"]]
    assert sorted(zugeordnet) == sorted(kennungen)
    for q in daten["fragen"]:
        for feld in ("frage", "unterfrage", "kurz"):
            for sprache in ff.SPRACHEN:
                assert q[feld].get(sprache, "").strip(), (q["kennung"], feld, sprache)
        if q.get("hinweis"):
            assert all(q["hinweis"].get(s, "").strip() for s in ff.SPRACHEN), q["kennung"]
    for b in daten["bereiche"]:
        assert all(b["titel"].get(s, "").strip() for s in ff.SPRACHEN), b["id"]


def test_forschungsfragen_ausgabe():
    en = ff.forschungsfragen("en")
    assert [b["id"] for b in en["bereiche"]] == [b["id"] for b in ff.laden()["bereiche"]]
    f1 = en["nach_kennung"]["F1"]
    assert f1["frage"] == ff.laden()["fragen"][0]["frage"]["en"]
    assert f1["link"] == f"/was-wir-herausfinden#{f1['anker']}"
    assert en["nach_kennung"]["F7"]["weiterfuehrend"] is True
    assert en["nach_kennung"]["F1"]["hinweis"] == ""


def test_forschungsfragen_unbekannte_sprache_faellt_auf_deutsch():
    assert ff.forschungsfragen("xx")["nach_kennung"]["F2"]["frage"] == ff.forschungsfragen("de")["nach_kennung"]["F2"]["frage"]


def test_projektstand_vollstaendig_in_allen_sprachen():
    daten = ps.laden()
    assert all(daten["stand"].get(s, "").strip() for s in ps.SPRACHEN)
    ids = [b["id"] for b in daten["bereiche"]]
    assert len(ids) == 6 and len(set(ids)) == 6
    for b in daten["bereiche"]:
        assert b["zustand"] in ps.ZUSTAENDE, b["id"]
        for feld in ("titel", "status", "kurz", "steckbrief"):
            assert all(b[feld].get(s, "").strip() for s in ps.SPRACHEN), (b["id"], feld)


def test_projektstand_ausgabe():
    fr = ps.projektstand("fr")
    assert fr["seite"] == "/wo-wir-stehen"
    assert fr["stand"] == ps.laden()["stand"]["fr"]
    nach_id = {b["id"]: b for b in fr["bereiche"]}
    assert nach_id["konzepte"]["link"] == "/wo-wir-stehen#konzepte"
    assert nach_id["erkenntnisse"]["link"] == ""  # ohne Anker kein Link
    # Schlusszeile bleibt ehrlich: eigene Erkenntnisse stehen noch aus
    assert nach_id["erkenntnisse"]["zustand"] == "geplant"


def test_ablagen_in_vorlagen_verfuegbar(app):
    with app.test_request_context("/"):
        text = render_template_string(
            "{{ forschungsfragen('de').nach_kennung.F3.kennung }}|{{ projektstand('de').seite }}")
    assert text == "F3|/wo-wir-stehen"
