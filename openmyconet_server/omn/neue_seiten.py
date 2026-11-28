"""Daten für die neuen Inhaltsseiten der Website-Neuordnung (Etappe 2, eingebaut 28.11.2026).

Übernommen aus der lokalen Vorschau (Kontrollzentrum ``Startseite_Vorschau/vorschau_server.py``), dort von Robby
freigegeben; hier sprachabhängig. Die Routen stehen in ``omn/site_live.py``, die Texte in ``omn/daten/seiten/``.

Quellenlisten: Kennungen aus dem zentralen Verzeichnis ``omn/daten/quellen.json``, Reihenfolge = Reihenfolge der
ersten Nennung im Text der jeweiligen Seite (die Vorlagen nummerieren danach).
"""
import re

from omn import quellen as Q
from omn.i18n import TRANSLATIONS

QUELLEN_LIB = ["luginbuehl-2017", "jiang-2017", "remy-1994", "brundrett-tedersoo-2018", "pena-tibbett-2024",
               "jayne-quigley-2014", "rillig-mummey-2006", "hawkins-2023", "lutz-2023", "treseder-2004", "qiu-2026",
               "bowles-2017", "fukasawa-2024", "fukasawa-2023", "fukasawa-2026"]
QUELLEN_WWW = ["simard-1997", "nature-plants-2024", "beiler-2010", "song-2010", "babikova-2013", "gorzelak-2015",
               "lee-2026", "karst-2023", "henriksson-2023", "simard-2025", "merckx-2024", "lehmann-rillig-2025",
               "buffi-2025b", "slayman-1976", "olsson-hansson-1995", "buffi-2025a", "fukasawa-2024", "fukasawa-2023",
               "fukasawa-2026", "adamatzky-2026", "przyczyna-2022", "adamatzky-2022b", "adamatzky-2022a", "blatt-2024",
               "mayne-2023", "browner-2023", "mishra-2024", "zeng-2026", "thomas-cooper-2022", "blatt-2023"]
QUELLEN_WWH = ["buffi-2025b", "buffi-2025a", "blatt-2023", "blatt-2024", "fukasawa-2023", "fukasawa-2026",
               "adamatzky-2022a", "mayne-2023", "lutz-2023", "olsson-hansson-1995", "adamatzky-2026", "browner-2023",
               "przyczyna-2022", "fukasawa-2024", "schwerdtfeger-linden-2001", "mishra-2024", "jayne-quigley-2014",
               "hawkins-2023"]
QUELLEN_WWF = ["lehmann-rillig-2025", "lutz-2023", "fukasawa-2023", "buffi-2025a", "blatt-2023",
               "schwerdtfeger-linden-2001", "browner-2023", "kosmala-2016", "fundive", "prylutskyi-kapets-2024"]
QUELLEN_WOS = ["buffi-2025a", "buffi-2025-daten"]

# Einordnungs-Kennzeichen, die in den Quellenlisten der Seiten erscheinen
Q_ART_ZEIGEN = {"datensatz", "kommentar", "meinungsbeitrag", "perspective", "editorial", "preprint", "metaanalyse",
                "systematische-uebersicht", "review"}

# Bildstreifen „Wie wir forschen“ (Robbys Wahl 26.11.2026, Lizenz im Kontrollzentrum Unterseiten/bilder/commons/)
BILD_WWF = {
    "datei": "seiten/bilder/bodenprobe_wald_brenner-1800.webp", "breite": 1800, "hoehe": 383,
    "nachweis": 'Feldforschung · Bodenprobe im Wald (Radrick Forest, University of Michigan) · Foto: Dave Brenner, '
                '<a href="https://www.flickr.com/photos/snre/51188895592/">University of Michigan SEAS</a>, '
                '<a href="https://creativecommons.org/licenses/by/2.0/deed.de">CC BY 2.0</a>, '
                '<a href="https://commons.wikimedia.org/wiki/File:SEAS_Radrick_Forest_soil_sampling_research_(51188895592).jpg">'
                'Wikimedia Commons</a>, Ausschnitt',
}


def _tr(lang):
    return TRANSLATIONS.get(lang) or TRANSLATIONS["de"]


def seitenquellen(kennungen, lang="de"):
    """Quellenliste einer Seite: Kurzform für Randnotizen/Ziffern, ausführliche Angaben für die Liste am Ende."""
    tr, de = _tr(lang), TRANSLATIONS["de"]
    liste = []
    for k in kennungen:
        q = Q.nach_kennung(k)
        if q is None:
            raise KeyError(f"Quelle '{k}' fehlt in omn/daten/quellen.json")
        n = [a.get("nachname") or a.get("organisation") for a in q.get("autoren", [])]
        wer = (n[0] if len(n) == 1 else f"{n[0]} & {n[1]}" if len(n) == 2 else f"{n[0]} et al.") if n \
            else q.get("erschienen_in", {}).get("zeitschrift", "")
        quelle = Q.erschienen_anzeige(q) or ("arXiv" if q.get("arxiv") else "")
        jahr = q.get("jahr")  # Projektseiten (z. B. FunDive) haben kein Erscheinungsjahr
        kurz = f"{wer} {jahr}, {q.get('erschienen_in', {}).get('zeitschrift') or quelle}".rstrip(", ") if wer and jahr \
            else q["titel"]
        art_key = "q_art_" + q["art"]
        liste.append({
            "kennung": k, "vorschlag": False, "kurz": kurz,
            "autoren": Q.autoren_anzeige(q) or wer, "jahr": jahr, "titel": q["titel"].rstrip(". "), "quelle": quelle,
            "art": (tr.get(art_key) or de.get(art_key)) if q["art"] in Q_ART_ZEIGEN else None,
            "doi": q.get("doi"), "url": q.get("url") or Q.link(q) if not q.get("doi") else None,
        })
    return liste


# ---------------------------------------------------------------- Seite „Quellen“
Q_THEMEN = ["leben-im-boden", "netzwerke", "elektrische-aktivitaet", "wie-wir-forschen", "weiterlesen"]
Q_SEITEN = {"leben-im-boden": ("leben_im_boden", "/leben-im-boden"),
            "was-wir-wissen": ("was_wir_wissen", "/was-wir-wissen"),
            "was-wir-herausfinden": ("was_wir_herausfinden", "/was-wir-herausfinden"),
            "wie-wir-forschen": ("wie_wir_forschen", "/wie-wir-forschen"),
            "wo-wir-stehen": ("wo_wir_stehen", "/wo-wir-stehen")}
Q_FREI = {"verlag_frei", "autorenfassung_frei", "frei_abrufbar"}


def _q_autoren_lang(q):
    """Literaturverzeichnis-Form: „Thomas, M. A. & Cooper, R. L.“; mehr als sechs: die ersten drei + „et al.“."""
    def name(a):
        if a.get("organisation"):
            return a["organisation"]
        ini = " ".join(t[0] + "." for t in re.split(r"[\s]+", a.get("vorname", "")) if t)
        ini = re.sub(r"(\w)\.-(\w)", r"\1.-\2", ini)
        return f"{a['nachname']}, {ini}".rstrip(", ")
    namen = [name(a) for a in q.get("autoren", [])]
    if not namen:
        return None  # Vorlage zeigt dann „Redaktion <Zeitschrift>“ in der Seitensprache
    if len(namen) > 6:
        return ", ".join(namen[:3]) + " et al."
    return namen[0] if len(namen) == 1 else ", ".join(namen[:-1]) + " & " + namen[-1]


def quellen_seite(lang="de"):
    """Daten der Seite „Quellen“ aus dem echten Verzeichnis, Beschreibungen in der Seitensprache."""
    from omn.seitentexte import Seitentexte
    S = Seitentexte("quellen_seite", lang)
    rahmen = Seitentexte("rahmen", lang)
    tr, de = _tr(lang), TRANSLATIONS["de"]
    d = Q.laden()
    nach_id = {q["id"]: q for q in Q.quellen()}
    zitiert = {}
    for seite, ids in d.get("seiten", {}).items():
        key, url = Q_SEITEN[seite]
        for i in ids:
            zitiert.setdefault(i, []).append((rahmen(key), url))

    def kurz(q):
        n = [a.get("nachname") or a.get("organisation") for a in q.get("autoren", [])]
        wer = (n[0] if len(n) == 1 else f"{n[0]} & {n[1]}" if len(n) == 2 else f"{n[0]} et al.") if n \
            else q.get("erschienen_in", {}).get("zeitschrift", "")
        return f"{wer} ({q['jahr']})"

    rueck = {}
    for q in Q.quellen():
        for b in q.get("beziehungen") or []:
            rueck.setdefault(b["ziel"], []).append((b["typ"], q))
    gruppen = {t: [] for t in Q_THEMEN}
    for q in Q.quellen():
        thema = "weiterlesen" if "weiterlesen" in q["themen"] else q["themen"][0]
        link = Q.link(q)
        frei = q.get("zugang_link") if q.get("zugang") in Q_FREI and q.get("zugang_link") and q.get("zugang_link") != link else None
        bez = [(S("bez_" + b["typ"]), nach_id[b["ziel"]]) for b in q.get("beziehungen") or []]
        bez += [(S("bez_" + typ + "_rueck") if typ != "thematisch_verwandt" else S("bez_" + typ), quelle)
                for typ, quelle in rueck.get(q["id"], [])]
        bez_text = {}
        for label, ziel in bez:
            bez_text.setdefault(label, []).append({"kennung": ziel["kennung"], "kurz": kurz(ziel)})
        autoren = _q_autoren_lang(q) or f"{S('eintrag_redaktion')} {q.get('erschienen_in', {}).get('zeitschrift', '')}".strip()
        e = {
            "kennung": q["kennung"], "autoren": autoren, "jahr": q.get("jahr"), "titel": q["titel"],
            "erschienen": Q.erschienen_anzeige(q), "version": q.get("version"),
            "doi": q.get("doi"), "arxiv": q.get("arxiv"), "isbn": q.get("isbn"), "link": link, "frei_link": frei,
            "art": tr.get("q_art_" + q["art"]) or de.get("q_art_" + q["art"], q["art"]), "art_schluessel": q["art"],
            "zugang": (tr.get("q_zugang_" + q["zugang"]) or de.get("q_zugang_" + q["zugang"])) if q["zugang"] != "ungeprueft" else None,
            "zugang_frei": q["zugang"] in Q_FREI,
            "korrekturen": q.get("korrekturen") or [],
            "zeigt": Q.text(q, "zeigt", lang), "heranziehen": Q.text(q, "heranziehen", lang),
            "beziehungen": list(bez_text.items()), "zitiert": zitiert.get(q["id"], []),
            "sortierung": ((Q.autoren_anzeige(q) or q.get("erschienen_in", {}).get("zeitschrift", "")).lower(), q.get("jahr") or 0),
        }
        e["suche"] = " ".join(str(x) for x in (e["autoren"], e["jahr"], e["titel"], e["erschienen"], e["art"],
                                                 e["zeigt"], e["heranziehen"], q.get("doi") or "")).lower()
        e["suche"] = " " + " ".join(re.findall(r"[\w./-]+", e["suche"]))
        gruppen[thema].append(e)
    themen = [{"schluessel": t, "titel": S("thema_" + t), "satz": S("thema_" + t + "_satz"),
               "eintraege": sorted(gruppen[t], key=lambda e: e["sortierung"])} for t in Q_THEMEN]
    return {"themen": themen, "anzahl": len(Q.quellen()), "stand": d.get("stand"), "alte_anker": d.get("alte_anker", {})}
