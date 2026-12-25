"""
wissensbasis.py -- die Website-Texte (translations.json) thematisch gebuendelt.

Eine Quelle fuer zwei Abnehmer:
  * build_rag_index.py -> rag_chunks.json (RAG-Chatbot, gekuerzt auf MAX_CHARS)
  * omn/llms.py        -> /llms.txt, /llms-full.txt (Textfassung fuer KI-Assistenten)
"""
import html
import json
import re
from pathlib import Path

from omn import adressen

# ---------------------------------------------------------------------------
# Thematische Gruppen: (slug, titel, [key-praefixe/exakte keys])
#
# titel ist entweder ein translations-key (wird pro Sprache aufgeloest, mit
# Fallback auf DE) oder ein {lang: text}-dict fuer Gruppen ohne passenden key.
# Ein key gehoert zur Gruppe, wenn er == praefix ist oder mit ihm beginnt.
# Mehrfachzuordnung ist erlaubt (z.B. "facts" in Vision und in Fakten).
# UI-Chrome (nav_*, btn_*, *_lbl_*, *_error, meta_*, *_page_title ...) wird
# bewusst nicht aufgenommen.
# ---------------------------------------------------------------------------

GROUPS = [
    ("vision", "label_vision", [
        "hero_sub", "vision_p1", "vision_p2", "vision_p3", "vision_p4",
        "vision_quote", "vision_closing", "h2_vision", "meta_desc_index",
        "vision_biocomm_intro",
    ]),
    ("ueber-das-projekt", "label_ueber", [
        "about_", "h2_ueber", "footer_copy", "footer_impressum",
        "q_footer_right",
    ]),
    ("mykorrhiza-grundlagen", "myk_h1", [
        "desc_warum", "myk_s1_", "myk_s2_", "myk_s4_",
        "q_s1_",
    ]),
    ("kritische-einordnung", "myk_s3_h2", [
        "myk_s3_", "q_sk_",
    ]),
    ("elektrische-aktivitaet", "myk2_h1", [
        "myk2_s1_", "myk2_s2_",
        "q_s2_", "q_s3_",
    ]),
    # eigener Abschnitt: der Abschnitt oben ist schon laenger als MAX_CHARS,
    # angehaengte Quellen fielen sonst beim Kuerzen weg (26.09.2026)
    ("reize-und-reaktionen", "q_s6_title", [
        "q_s6_",
    ]),
    ("biocomm-plattform", "biocomm_teaser_h2", [
        "biocomm_teaser_", "bc_s1_", "bc_s2_", "bc_s3_", "bc_s4_", "bc_quote",
        "bc_intro", "bc_h1", "vision_biocomm_",
    ]),
    ("biocomm-hardware", "bch_h1", [
        "bch_", "bc_hw_", "bc_status_2", "bc_status_3", "bc_status_4",
        "myk2_s3_", "a_node_info_hw", "a_node_info_geo",
    ]),
    ("biocomm-software", "bcs_h1", [
        "bcs_", "bc_sw_", "bc_status_1",
    ]),
    ("biocomm-datenlabor", "bdl_h1", [
        "bdl_page_title", "bdl_meta_desc", "bdl_label", "bdl_h1", "bdl_badge",
        "bdl_intro", "bdl_hero_", "bdl_echt_", "bdl_berechnet_", "bdl_weg_",
        "bdl_szen_", "bdl_grundlage_", "bdl_teaser_",
    ]),
    # eigener Abschnitt: die Datenlabor-Seite ist laenger als MAX_CHARS,
    # "Was du tun kannst" + FAQ fielen sonst beim Kuerzen weg (28.09.2026)
    ("biocomm-datenlabor-nutzung", "bdl_tun_h2", [
        "bdl_tun_", "bdl_interp_", "bdl_einladung", "bdl_faq_", "bdl_cta_h2",
        "bdl_cta_p",
    ]),
    ("entwicklungsstand", {
        "de": "Entwicklungsstand von Hardware & Software",
        "en": "Development status of hardware & software",
        "nl": "Ontwikkelingsstatus van hardware & software",
        "fr": "Etat de developpement du materiel et du logiciel",
        "es": "Estado de desarrollo de hardware y software",
    }, [
        "biocomm_teaser_p2", "biocomm_teaser_p3",
        "bc_s4_", "bc_status_1_", "bc_status_2_", "bc_status_3_",
        "bc_status_4_", "bc_status_5_", "bc_status_6_",
        "bch_status_h", "bch_status_p", "bch_s6_h2", "bch_step_",
        "bch_table_1_", "bch_table_2_", "bch_table_3_", "bch_table_4_",
        "bch_table_5_", "bch_table_6_",
        "bcs_status_h2", "bcs_table_1_", "bcs_table_2_", "bcs_table_3_",
        "bcs_table_4_", "bcs_table_5_", "bcs_loop_badge", "bcs_sim_badge",
        "a_node_info_hw",
    ]),
    ("mitmachen-knoten", "label_mitmachen", [
        "desc_mitmachen", "steps", "myk3_s1_",
        "a_node_question", "a_node_info_", "a_node_req_", "a_node_lbl_loan",
        "a_node_geocode_hint",
    ]),
    ("rollen-methodik", "wwa_h1", [
        "wwa_", "a_role_intro", "a_node_question",
        "koop_wege_text",
    ]),
    ("citizen-science", "myk3_h1", [
        "myk3_s2_", "myk3_s3_",
        "q_s5_", "cards",
    ]),
    ("datenschutz", "label_daten", [
        "desc_daten", "desc_daten_note", "a_privacy_notice", "a_privacy_label",
        "flow_nodes", "link_daten_biocomm",
    ]),
    ("spenden", "label_spenden", [
        "donate_p", "donate_note", "donate_claim", "h2_spenden",
        "donate_fee_label",
    ]),
    ("foerderer-kooperation", "f_section_label", [
        "f_intro_", "f_h2_", "f_vorteile", "f_beitrag_note", "f_steps",
        "f_premium_note", "f_form_note", "f_v0_", "f_v1_", "f_v2_", "f_v3_",
        "f_next_", "f_cta_", "f_opts",
        "home_koop_teaser", "koop_wege_text", "desc_kooperationen",
        "a_foerderer_hint", "a_foerderer_note",
        "wwa_role_hyphist_", "wwa_role_sporist_", "wwa_role_mycelist_",
    ]),
    ("registrierung", "a_h2", [
        "a_intro", "a_role_intro", "desc_anmelden", "form_options",
        "a_opt_", "a_newsletter_label", "a_lbl_role",
    ]),
    ("anwendungen", "vision_apps_h", [
        "vision_apps", "vision_apps_intro", "myk_s5_",
    ]),
    ("fakten-zahlen", {
        "de": "Fakten & Zahlen", "en": "Facts & Numbers",
        "nl": "Feiten & Cijfers", "fr": "Faits & Chiffres",
        "es": "Hechos & Cifras",
    }, [
        "facts",
    ]),
    ("medien-musik-buch", "h1_medien", [
        "desc_medien", "musik_p1", "musik_p2", "musik_p3", "musik_ki_hinweis",
        "buch_desc", "buch_note", "buch_teaser_text",
        "br_tagline", "br_note", "br_caption_1", "br_caption_2", "br_caption_3",
    ]),
    ("quellen-erkenntnispfad", {
        "de": "Quellennachweise & Erkenntnispfad",
        "en": "References & path of knowledge",
        "nl": "Bronnen & kennispad",
        "fr": "Sources & parcours de connaissance",
        "es": "Fuentes & recorrido del conocimiento",
    }, [
        "q_subtitle", "q_intro", "q_intro_strong", "q_path_",
        "q_s1_title", "q_s2_title", "q_s3_title", "q_s4_title", "q_s5_title",
        "q_footer_left", "q_footer_right",
    ]),
]

TAG_RE = re.compile(r"<[^>]+>")
WS_RE = re.compile(r"\s+")


def clean(value):
    """Beliebigen translations-Wert (str / list / dict) zu Klartext machen."""
    parts = []

    def walk(v):
        if isinstance(v, str):
            parts.append(v)
        elif isinstance(v, list):
            for item in v:
                walk(item)
        elif isinstance(v, dict):
            for item in v.values():
                walk(item)

    walk(value)
    text = " ".join(parts)
    text = html.unescape(TAG_RE.sub(" ", text))
    return WS_RE.sub(" ", text).strip()


def resolve_title(spec, lang, block, de_block):
    if isinstance(spec, dict):
        return spec.get(lang) or spec["de"]
    raw = block.get(spec) or de_block.get(spec) or spec
    return clean(raw)


# Keys, die nie in den Index dürfen — auch wenn eine Gruppe sie versehentlich
# matcht. `leih_*`: die Leihgeräte-Seite wurde am 24.08.2026 zugunsten von
# /biocomm/hardware eingestellt (301-Redirect), ihre Texte in translations.json
# sind toter, teils veralteter Stand (u.a. `leih_status`).
EXCLUDE_PREFIXES = ("leih_", "nav_leihgeraete",
                    # Kasten "Datengrundlage": Zahlenzeilen nur mit Zaehlung, Live-Texte noch nicht sichtbar
                    "bdl_grundlage_z", "bdl_grundlage_h_live", "bdl_grundlage_hinweis_live")


def match(key, prefixes):
    if any(key.startswith(p) for p in EXCLUDE_PREFIXES):
        return False
    return any(key == p or key.startswith(p) for p in prefixes)


def platzhalter_fuellen(text, lang, block):
    """Platzhalter der Datenlabor-Texte ({rate}, {roh_dauer}, {link}) wie auf der Seite
    ersetzen; Werte aus der Generator-Konfiguration (keine DB-Abfrage)."""
    if "{" not in text:
        return text
    from omn.datengrundlage import seitenwerte
    werte = dict(seitenwerte(None, lang), link=clean(block.get("bdl_grundlage_h", "")))
    for name, wert in werte.items():
        text = text.replace("{" + name + "}", wert)
    return text


def abschnitte(tr, lang):
    """[(slug, titel, [absatz, ...])] je Gruppe fuer eine Sprache, leere weggelassen.
    Ein Absatz je translations-Key (Reihenfolge wie in translations.json)."""
    de_block = tr["de"]
    block = tr.get(lang) or {}
    ergebnis = []
    for slug, title_spec, prefixes in GROUPS:
        texts = [platzhalter_fuellen(t, lang, block) for key, value in block.items()
                 if match(key, prefixes) and (t := clean(value))]
        if texts:
            ergebnis.append((slug, resolve_title(title_spec, lang, block, de_block), texts))
    ergebnis += quellen_abschnitte(tr, lang)
    return ergebnis


QUELLEN_TITEL = {
    "leben-im-boden": {"de": "Quellen: Leben im Boden", "en": "Sources: life in the soil", "nl": "Bronnen: leven in de bodem",
                       "fr": "Sources : la vie dans le sol", "es": "Fuentes: vida en el suelo"},
    "netzwerke": {"de": "Quellen: Netzwerke zwischen Pflanzen", "en": "Sources: networks between plants", "nl": "Bronnen: netwerken tussen planten",
                  "fr": "Sources : réseaux entre plantes", "es": "Fuentes: redes entre plantas"},
    "elektrische-aktivitaet": {"de": "Quellen: elektrische Aktivität von Pilzen", "en": "Sources: electrical activity of fungi",
                               "nl": "Bronnen: elektrische activiteit van schimmels", "fr": "Sources : activité électrique des champignons",
                               "es": "Fuentes: actividad eléctrica de los hongos"},
    "wie-wir-forschen": {"de": "Quellen: wie wir forschen", "en": "Sources: how we do research", "nl": "Bronnen: hoe wij onderzoek doen",
                         "fr": "Sources : notre façon de faire de la recherche", "es": "Fuentes: cómo investigamos"},
    "weiterlesen": {"de": "Quellen: zum Weiterlesen", "en": "Sources: further reading", "nl": "Bronnen: verder lezen",
                    "fr": "Sources : pour aller plus loin", "es": "Fuentes: lecturas complementarias"},
}
QUELLEN_TEIL_MAX = 3800  # unter MAX_CHARS, damit kein Abschnitt beim Kürzen Quellen verliert


def quellen_abschnitte(tr, lang):
    """Wissensabschnitte aus dem gemeinsamen Quellenverzeichnis (omn/daten/quellen.json): je Thema,
    bei Bedarf in Teile geteilt. Slugs: quellen-<thema>[-<n>]. Interne Prüfdaten gibt es dort nicht."""
    from omn import quellen
    block, de_block = tr.get(lang) or {}, tr["de"]

    def bezeichnung(key):
        return clean(block.get(key) or de_block.get(key) or "")

    ergebnis = []
    for thema, absaetze in quellen.chatbot_abschnitte(lang, bezeichnung).items():
        teile, aktuell, laenge = [], [], 0
        for a in absaetze:
            if aktuell and laenge + len(a) + 1 > QUELLEN_TEIL_MAX:
                teile.append(aktuell)
                aktuell, laenge = [], 0
            aktuell.append(a)
            laenge += len(a) + 1
        if aktuell:
            teile.append(aktuell)
        titel = QUELLEN_TITEL[thema].get(lang) or QUELLEN_TITEL[thema]["de"]
        for i, teil in enumerate(teile, 1):
            slug = f"quellen-{thema}" + (f"-{i}" if len(teile) > 1 else "")
            ergebnis.append((slug, titel + (f" ({i}/{len(teile)})" if len(teile) > 1 else ""), teil))
    return ergebnis


SPRACHEN = ["de", "en", "nl", "fr", "es"]
MAX_CHARS = 4000  # pro Chunk -- haelt den zusammengesetzten Kontext handhabbar


# ---------------------------------------------------------------------------
# Neue Seiten der Website-Neuordnung (Texte freigegeben 25.–28.11.2026)
#
# Die Texte stehen je Seite in omn/daten/seiten/<datei>.json ({"texte": {key: {lang: text}}},
# Reihenfolge = Reihenfolge auf der Seite). Sie ersetzen für den Chatbot die alten Themen in
# ERSETZT_DURCH_SEITEN (überholte Aussagen, z. B. laufender Messbetrieb). /llms.txt nutzt bis zum
# Einbau der Seiten (Etappe 2) weiter die alten Gruppen.
# ---------------------------------------------------------------------------

SEITEN_ORDNER = Path(__file__).resolve().parent / "daten" / "seiten"

# (slug, datei, Seitentitel: Key oder fester Name, nur Keys mit diesen Präfixen | None, diese Präfixe auslassen)
SEITEN = [
    ("leben-im-boden", "leben_im_boden", "titel", None, ()),
    ("was-wir-wissen", "was_wir_wissen", "titel", None, ()),
    ("was-wir-herausfinden", "was_wir_herausfinden", "titel", None, ()),
    ("wie-wir-forschen", "wie_wir_forschen", "titel", None, ()),
    ("wo-wir-stehen", "wo_wir_stehen", "titel", None, ()),
    ("biocomm", "biocomm", "BioComm", ("bcu_",), ()),
    ("biocomm-hardware", "biocomm", "bch_titel", ("bch_",), ()),
    ("biocomm-software", "biocomm", "BioComm Software", ("bcs_",), ()),
    ("biocomm-datenlabor", "biocomm", "bdl2_h1", ("bdl2_",), ()),
    ("mitmachen", "mitmachen", "mm_titel", None, ("sw_", "form_")),
    ("sporist-werden", "mitmachen", "sw_titel", ("sw_",), ()),
    ("ueber-openmyconet", "ueber_openmyconet", "uo_titel", None, ()),
    ("unsere-sporists", "unterstuetzer", "sp_titel", ("sp_",), ()),
    ("unsere-hyphists", "unterstuetzer", "hy_titel", ("hy_",), ()),
    ("presse", "presse", "pr_titel", ("pr_lead", "ueber_"), ()),   # 13.12.2026
]

# Seitenbausteine ohne Inhalt (Navigation, Knöpfe, Datumszeile)
_SEITEN_UI = ("auf_dieser_seite", "zum_seitenanfang", "stand_zeile")
_SEITEN_UI_ENDUNG = ("_knopf", "_zurueck", "_link", "_leer")

ERSETZT_DURCH_SEITEN = frozenset({
    "vision", "ueber-das-projekt", "mykorrhiza-grundlagen", "kritische-einordnung", "elektrische-aktivitaet",
    "reize-und-reaktionen", "biocomm-plattform", "biocomm-hardware", "biocomm-software", "biocomm-datenlabor",
    "biocomm-datenlabor-nutzung", "entwicklungsstand", "mitmachen-knoten", "rollen-methodik", "citizen-science",
    "spenden", "foerderer-kooperation", "registrierung", "anwendungen", "fakten-zahlen",
})

SEITEN_TEIL_MAX = 2500   # Zeichen je Abschnitt; kleinere Abschnitte treffen die Stichwortsuche genauer
SEITEN_TEIL_MIN = 1200   # ab hier beginnt bei der nächsten Überschrift ein neuer Abschnitt

_PLATZHALTER = re.compile(r"\{\w+\}")


def _seiten_datei(datei):
    with open(SEITEN_ORDNER / f"{datei}.json", encoding="utf-8") as f:
        return adressen.anpassen_alle(json.load(f)["texte"])


def _seiten_werte(lang):
    """Werte für Platzhalter in Seitentexten: Forschungsfragen-Kurzform ({F1}…) und Datenlabor ({rate} …)."""
    from omn.datengrundlage import seitenwerte
    from omn.forschungsfragen import forschungsfragen
    werte = {k: q["kurz"] for k, q in forschungsfragen(lang)["nach_kennung"].items()}
    try:
        werte.update(seitenwerte(None, lang))
    except Exception:  # pragma: no cover - Generator-Konfiguration fehlt
        pass
    return werte


def _seiten_text(eintrag, lang, werte):
    """Klartext eines Seiten-Keys; Platzhalter füllen, Absätze mit offenen Platzhaltern weglassen."""
    # {q} = Stelle einer Quellenziffer (Vorlage setzt sie ein) – für den Chatbot einfach weglassen
    text = clean(eintrag.get(lang) or eintrag.get("de") or "").replace("{q}", "")
    for name, wert in werte.items():
        text = text.replace("{" + name + "}", str(wert))
    return "" if _PLATZHALTER.search(text) else text


def seiten_abschnitte(lang):
    """[(slug, titel, [absatz, ...])] aus den neuen Seiten, je Seite in Abschnitte ≤ SEITEN_TEIL_MAX
    geteilt (bevorzugt an Überschriften). Dazu Forschungsfragen F1–F7 und Projektstand aus den
    zentralen Ablagen."""
    werte = _seiten_werte(lang)
    ergebnis = []
    for slug, datei, titel_angabe, nur, ohne in SEITEN:
        texte = _seiten_datei(datei)
        keys = [k for k in texte
                if (nur is None or k.startswith(nur)) and not k.startswith(ohne)
                and k not in _SEITEN_UI and not k.endswith(_SEITEN_UI_ENDUNG)]
        titel_key = titel_angabe if titel_angabe in texte else None
        seitentitel = _seiten_text(texte[titel_key], lang, werte) if titel_key else titel_angabe
        teile, aktuell, laenge, ueberschrift = [], [], 0, ""
        gesehen = set()
        for k in keys:
            if k == titel_key:
                continue
            text = _seiten_text(texte[k], lang, werte)
            # Beim Einbau entstandene Bausteine (v_NN: Absatz mit Auszeichnung, Bildtexte, Navigation) doppeln oft
            # einen vorhandenen Absatz; kurze davon sind Beschriftungen ohne Inhalt für den Chatbot.
            if not text or text in gesehen or (k.startswith("v_") and len(text) < 60):
                continue
            gesehen.add(text)
            ist_ueberschrift = k.endswith(("_titel", "_marke"))
            if aktuell and (laenge + len(text) > SEITEN_TEIL_MAX or (ist_ueberschrift and laenge >= SEITEN_TEIL_MIN)):
                teile.append((ueberschrift, aktuell))
                aktuell, laenge, ueberschrift = [], 0, ""
            if ist_ueberschrift and k.endswith("_titel") and not ueberschrift:
                ueberschrift = text
            aktuell.append(text)
            laenge += len(text) + 1
        if aktuell:
            teile.append((ueberschrift, aktuell))
        for i, (ueb, absaetze) in enumerate(teile, 1):
            titel = seitentitel + (f" – {ueb}" if ueb and ueb != seitentitel else "")
            ergebnis.append((f"{slug}-{i}" if len(teile) > 1 else slug, titel, absaetze))

    from omn.forschungsfragen import forschungsfragen
    from omn.projektstand import projektstand
    ff = forschungsfragen(lang)
    absaetze = []
    for b in ff["bereiche"]:
        absaetze.append(b["titel"] + ":")
        absaetze += [" ".join(filter(None, [f"{q['kennung']}: {q['frage']}", q["unterfrage"], q["hinweis"]]))
                     for q in b["fragen"]]
    ergebnis.append(("forschungsfragen", next(t for s, t, _ in ergebnis if s.startswith("was-wir-herausfinden"))
                     .split(" – ")[0] + " (F1–F7)", absaetze))
    ps = projektstand(lang)
    ergebnis.append(("projektstand", next(t for s, t, _ in ergebnis if s.startswith("wo-wir-stehen")).split(" – ")[0]
                     + f" ({ps['stand']})",
                     [f"{b['titel']} – {b['status']}: {b['kurz']}" for b in ps["bereiche"]]))
    return ergebnis


# Seiten-Slug -> Pfad (für Links in /llms-full.txt); Abschnitte „<slug>-<n>“ gehören zur Seite <slug>
SEITEN_PFAD = {"leben-im-boden": "/leben-im-boden", "was-wir-wissen": "/was-wir-wissen",
               "was-wir-herausfinden": "/was-wir-herausfinden", "wie-wir-forschen": "/wie-wir-forschen",
               "wo-wir-stehen": "/wo-wir-stehen", "biocomm": "/biocomm", "biocomm-hardware": "/biocomm/hardware",
               "biocomm-software": "/biocomm/software", "biocomm-datenlabor": "/biocomm/datenlabor",
               "mitmachen": "/mitmachen", "sporist-werden": "/sporist-werden", "ueber-openmyconet": "/ueber-openmyconet",
               "unsere-sporists": "/unsere-sporists", "unsere-hyphists": "/unsere-hyphists", "presse": "/presse",
               "forschungsfragen": "/was-wir-herausfinden", "projektstand": "/wo-wir-stehen"}


def seiten_pfad(slug):
    """Pfad der neuen Seite zu einem Abschnitt, sonst None."""
    basis = re.sub(r"-\d+$", "", slug)
    return SEITEN_PFAD.get(basis)


def aktuelle_abschnitte(tr, lang):
    """Was Chatbot und /llms-full.txt bekommen: neue Seiten + die noch gültigen alten Themen + Quellen."""
    return seiten_abschnitte(lang) + [a for a in abschnitte(tr, lang) if a[0] not in ERSETZT_DURCH_SEITEN]


def chunks(tr):
    """RAG-Chunks: die neuen Seiten (omn/daten/seiten/) + die noch gültigen Themen aus translations.json
    + Quellen, je Sprache. Gemeinsam genutzt von build_rag_index.py und dem Notfall-Weg in rag_chatbot.py."""
    ergebnis = []
    for lang in SPRACHEN:
        for slug, titel, texts in aktuelle_abschnitte(tr, lang):
            body = " ".join(texts)
            if len(body) > MAX_CHARS:
                body = body[:MAX_CHARS].rsplit(" ", 1)[0] + " …"
            ergebnis.append({
                "id": len(ergebnis) + 1,
                "lang": lang,
                "slug": slug,
                "title": titel,
                "text": body,
            })
        # Urheberrecht + Lizenz der Forschungsdaten aus dem Impressum (29.11.2026): ohne diesen Abschnitt
        # antwortete der Chatbot auf „Wie ist das mit dem Urheberrecht?“, dazu wisse er nichts.
        from omn.rechtstexte import abschnitt, seite
        ui = seite("impressum", lang)[0]
        urh = next(a for a in ui["abschnitte"] if a["id"] == "urheberrecht")
        ergebnis.append({
            "id": len(ergebnis) + 1,
            "lang": lang,
            "slug": "impressum-urheberrecht",
            "title": f"{clean(ui.get('h1', 'Impressum'))} – {clean(urh['h'])}",
            "text": clean(abschnitt("impressum", "urheberrecht", lang)),
        })
    return ergebnis
