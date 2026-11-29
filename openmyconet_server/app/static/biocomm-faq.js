/**
 * biocomm-faq.js — OpenMycoNet FAQ Overlay
 * Schwebendes FAQ-Widget, einbindbar auf allen Seiten via <script src="/biocomm-faq.js"></script>
 * Eigenstaendige Spracherkennung (unabhaengig vom Host-Seiten-Code) ueber denselben
 * localStorage-Key "omn_lang". Inhalt wird bei jedem OEffnen neu anhand der aktuellen
 * Sprache gerendert, damit ein Sprachwechsel waehrend des Seitenbesuchs erfasst wird.
 *
 * Inhaltsstand: FAQ_Textentwurf_1 / faq_texte.json im Kontrollzentrum (freigegeben 28.11.2026),
 * nur Aussagen der freigegebenen Seiten. Aenderungen dort vornehmen und hier neu erzeugen.
 */
(function() {
'use strict';

var LANGS = ['de','en','nl','fr','es'];

function getFaqLang() {
  var p = new URLSearchParams(window.location.search).get('lang');
  if (p && LANGS.indexOf(p) !== -1) return p;
  var stored = localStorage.getItem('omn_lang');
  if (stored && LANGS.indexOf(stored) !== -1) return stored;
  var bl = (navigator.language || 'de').split('-')[0].toLowerCase();
  return LANGS.indexOf(bl) !== -1 ? bl : 'de';
}

// ── FAQ-Daten (5 Sprachen) ─────────────────────────────────────────────────
// Inhalt: Kontrollzentrum 03_Website_Backend/Unterseiten/faq_texte.json (freigegeben 28.11.2026), daraus erzeugt.
var FAQ_BY_LANG = {
 "de": [
  {
   "cat": "Über OpenMycoNet",
   "items": [
    {
     "q": "Was ist OpenMycoNet?",
     "a": "OpenMycoNet ist ein unabhängiges, bürgerwissenschaftliches Forschungsprojekt zur Untersuchung der elektrischen Aktivität von Pilzgeflechten im Boden. Wir wollen dazu beitragen, diese Vorgänge und ihre Zusammenhänge mit der Umwelt besser zu verstehen – auch über längere Zeiträume, an unterschiedlichen Standorten und unter natürlichen Bedingungen.",
     "link": "/ueber-openmyconet",
     "linkText": "Über OpenMycoNet"
    },
    {
     "q": "Wer steht hinter dem Projekt?",
     "a": "OpenMycoNet wurde von Robert Jank aus Maintal bei Frankfurt initiiert. Er trägt gegenwärtig die Verantwortung für das Projekt. Es lebt von Menschen, die ihr Wissen, ihre Erfahrungen und ihre Zeit einbringen. Eine eigenständige Gesellschaft wurde bisher nicht gegründet.",
     "link": "/ueber-openmyconet",
     "linkText": "Über OpenMycoNet"
    },
    {
     "q": "Wie finanziert sich OpenMycoNet?",
     "a": "OpenMycoNet erhält bislang keine institutionelle Forschungsförderung. Die Arbeit wird aus eigenen Mitteln, freiwilliger finanzieller Unterstützung und den Jahresbeiträgen fördernder Unternehmen finanziert. Eine steuerlich abzugsfähige Spendenbescheinigung können wir derzeit nicht ausstellen.",
     "link": "/ueber-openmyconet",
     "linkText": "Über OpenMycoNet"
    },
    {
     "q": "Sind Teile der Technik geschützt?",
     "a": "Für zwei technische Entwicklungen sind beim Deutschen Patent- und Markenamt Gebrauchsmuster eingetragen. Die Eintragung ist weder ein Nachweis der technischen Funktionsfähigkeit noch eine wissenschaftliche Bestätigung der Forschungsansätze. Die daraus entstehenden Interessen legen wir offen.",
     "link": "/ueber-openmyconet",
     "linkText": "Über OpenMycoNet"
    },
    {
     "q": "Wie arbeitet ihr mit KI?",
     "a": "Künstliche Intelligenz ist ein selbstverständlicher Bestandteil unserer Projektarbeit – von der Entwicklung der Messtechnik und Software über Recherche und Datenanalyse bis zu den Texten dieser Webseite. Auch dieser Chat nutzt ein KI-Modell des Anbieters Anthropic. Die Verantwortung für unsere Entscheidungen und Inhalte bleibt beim Menschen.",
     "link": "/ueber-openmyconet",
     "linkText": "Über OpenMycoNet"
    }
   ]
  },
  {
   "cat": "Forschung",
   "items": [
    {
     "q": "Was wollt ihr herausfinden?",
     "a": "Wir haben sieben Forschungsfragen in zwei Gruppen: Beobachten und verstehen – Woher kommen die elektrischen Signale? Wie beeinflusst die Umwelt die elektrische Aktivität? Gibt es wiederkehrende Muster? Gibt es Zusammenhänge zwischen Signalen an verschiedenen Messstellen? Reize und Reaktionen untersuchen – Wie reagieren Pilznetzwerke auf gezielte Reize? Spielt die Vorgeschichte eine Rolle? Und als weiterführende Frage: Was geschieht bei einer wechselseitigen Interaktion?",
     "link": "/was-wir-herausfinden",
     "linkText": "Was wir herausfinden möchten"
    },
    {
     "q": "Was soll gemessen werden?",
     "a": "Die Differenzspannung zwischen zwei Messelektroden im Boden, vorgesehen sind 250 Messwerte pro Sekunde. Daneben soll der Messknoten sechs Umweltgrößen erfassen: elektrische Leitfähigkeit des Bodens, Bodentemperatur, Bodenfeuchte, CO₂-Gehalt, Temperatur und Feuchte der Luft. So können wir Veränderungen der Spannung mit den Bedingungen am Standort vergleichen.",
     "link": "/biocomm/hardware",
     "linkText": "BioComm Hardware"
    },
    {
     "q": "Womit wird gemessen?",
     "a": "Mit BioComm, unserem selbst entwickelten Messsystem: Messknoten mit Bodensonde und Messelektronik senden ihre Daten per Funk (LoRa) an eine Funkzentrale in der Nähe, von dort gehen sie über das Internet zur Datenplattform. Alle technischen Angaben beschreiben den aktuellen Entwurf – noch keine Eigenschaft ist an gefertigter Hardware gemessen worden.",
     "link": "/biocomm/hardware",
     "linkText": "BioComm Hardware"
    },
    {
     "q": "Kann BioComm auch Reize setzen?",
     "a": "Das ist vorgesehen. Wir wollen Pilzgeflechte gezielt elektrischen oder optischen Reizen aussetzen und untersuchen, welche Veränderungen sich anschließend messen lassen. Kontrollmessungen und Wiederholungen sollen helfen, mögliche biologische Reaktionen von anderen Einflüssen zu unterscheiden. Ob und wie das Pilzgeflecht reagiert, ist eine offene Frage.",
     "link": "/biocomm",
     "linkText": "BioComm"
    },
    {
     "q": "Gibt es schon Ergebnisse?",
     "a": "Eigene biologische Erkenntnisse aus Feldmessungen stehen noch aus. Wir prüfen Auswerteverfahren an simulierten Daten und an veröffentlichten Messdaten einer anderen Forschungsgruppe. Auch Ergebnisse, die unseren Erwartungen widersprechen, veröffentlichen wir.",
     "link": "/wo-wir-stehen",
     "linkText": "Wo wir stehen"
    }
   ]
  },
  {
   "cat": "Projektstand",
   "items": [
    {
     "q": "Wie weit ist das Projekt?",
     "a": "Konzepte: ausgearbeitet. Datenplattform: in Betrieb, bisher mit simulierten Daten. Auswertung: laufend, an simulierten und veröffentlichten Daten. Messtechnik: in Vorbereitung – die Platinen sind entworfen, aber noch nicht zur Fertigung freigegeben, die Herstellung der Bodensonden ist noch zu klären. Untersuchungen: geplant. Eigene biologische Erkenntnisse: noch keine.",
     "link": "/wo-wir-stehen",
     "linkText": "Wo wir stehen"
    },
    {
     "q": "Was ist das Datenlabor?",
     "a": "Im Datenlabor kannst du nachvollziehen, wie wir Messdaten verarbeiten, aufbereiten und darstellen. Die Messreihen dort beruhen bisher auf simulierten Daten und sind entsprechend gekennzeichnet. Zugang haben registrierte Mitglieder.",
     "link": "/biocomm/datenlabor",
     "linkText": "Das BioComm-Datenlabor"
    }
   ]
  },
  {
   "cat": "Mitmachen",
   "items": [
    {
     "q": "Wie kann ich mitmachen?",
     "a": "Mitmachen beginnt nicht mit einer Anmeldung: Lesen, Fragen stellen und weitererzählen gehört dazu. Wer mehr beitragen möchte, kann das in einer von drei Rollen tun – als Mycelist, Hyphist oder Sporist. Unabhängig davon kannst du dich um eine eigene Messstation bewerben oder OpenMycoNet mit einer Spende unterstützen, auch ohne Registrierung.",
     "link": "/mitmachen",
     "linkText": "Mitmachen"
    },
    {
     "q": "Was unterscheidet Mycelist, Hyphist und Sporist?",
     "a": "Die Rollen unterscheiden sich durch die Art des Beitrags, nicht durch dessen Wert, und keine setzt eine andere voraus. Als Mycelist bist du kostenlos dabei: Datenlabor, wissenschaftliche Themenräume und auf Wunsch Neuigkeiten per E-Mail. Als Hyphist bringst du Kenntnisse, Erfahrungen oder Möglichkeiten in eine Zusammenarbeit ein. Als Sporist unterstützt dein Unternehmen OpenMycoNet mit einem Jahresbeitrag. Keine Rolle gibt Einfluss auf Forschungsergebnisse.",
     "link": "/mitmachen",
     "linkText": "Mitmachen"
    },
    {
     "q": "Wie melde ich mich an, und was kostet es?",
     "a": "Die Anmeldung als Mycelist ist kostenlos und braucht nur deine E-Mail-Adresse, der Name ist freiwillig. Du bestätigst sie über einen Link per E-Mail. Ein Passwort brauchst du nicht: Für spätere Anmeldungen bekommst du auf Anfrage einen Anmeldelink.",
     "link": "/mitmachen",
     "linkText": "Mitmachen"
    },
    {
     "q": "Kann ich eine eigene Messstation betreiben?",
     "a": "Du kannst dich bereits heute bewerben, auch wenn du außerhalb Deutschlands lebst. Einsatzbereite Messgeräte gibt es aber noch nicht; eine Bewerbung ist deshalb noch keine Zusage für ein Gerät oder einen Zeitpunkt. Mitbringen solltest du einen Standort, den du kennst und länger nutzen darfst, die Bereitschaft, die Station mindestens drei Monate zu betreuen, und die Bedingungen nach gemeinsamen Regeln zu dokumentieren. Löten, Programmieren oder eine wissenschaftliche Ausbildung brauchst du nicht.",
     "link": "/mitmachen",
     "linkText": "Mitmachen"
    },
    {
     "q": "Unter welchen Bedingungen bekomme ich ein Messgerät?",
     "a": "Welche technischen Voraussetzungen erfüllt sein müssen und unter welchen Bedingungen wir die Messgeräte zur Verfügung stellen können, teilen wir rechtzeitig vor Beginn der Messungen mit. Verbindliche Vereinbarungen treffen wir erst, wenn Messungen tatsächlich durchgeführt werden können.",
     "link": "/mitmachen",
     "linkText": "Mitmachen"
    },
    {
     "q": "Wie kann mein Unternehmen OpenMycoNet unterstützen?",
     "a": "Als Sporist mit einem Jahresbeitrag, dessen Höhe frei wählbar ist. Nach Prüfung eurer Anfrage und Eingang des Beitrags stellen wir euer Unternehmen zwölf Monate lang mit Namen, Logo, kurzer Beschreibung und Link auf unserer Webseite vor. Eine automatische Verlängerung gibt es nicht. Ein höherer Beitrag führt weder zu einer bevorzugten Darstellung noch zu Einfluss auf unsere Forschung. Wer statt Geld Wissen oder Möglichkeiten einbringen möchte, kann als Hyphist eine Zusammenarbeit anbieten.",
     "link": "/sporist-werden",
     "linkText": "Sporist werden"
    }
   ]
  },
  {
   "cat": "Daten und Datenschutz",
   "items": [
    {
     "q": "Was passiert mit den Messdaten?",
     "a": "Die Rohdaten sollen vollständig auf dem Messknoten gespeichert werden, auch wenn vorübergehend keine Funkverbindung besteht; per Funk werden zusammengefasste Werte übertragen. Die im Rahmen unserer Untersuchungen erhobenen Forschungsdaten sollen offen zugänglich sein, angestrebt ist die Lizenz CC BY 4.0. Die genauen Bedingungen legen wir vor Beginn der Messungen fest.",
     "link": "/biocomm",
     "linkText": "BioComm"
    },
    {
     "q": "Wird mein Standort veröffentlicht?",
     "a": "Nein. Wir veröffentlichen keine genauen Standortkoordinaten; die öffentliche geografische Zuordnung erfolgt über ein Rasterfeld von zehn mal zehn Kilometern. Die Angabe einer genauen Adresse bei der Bewerbung ist freiwillig.",
     "link": "/mitmachen",
     "linkText": "Mitmachen"
    },
    {
     "q": "Welche persönlichen Daten speichert ihr bei der Anmeldung?",
     "a": "Deine E-Mail-Adresse, auf Wunsch deinen Namen, außerdem Zeitpunkt und IP-Adresse der Anmeldung; die IP-Adresse wird nach sechs Monaten gelöscht. Neuigkeiten per E-Mail erhältst du nur, wenn du das möchtest, und kannst sie jederzeit abbestellen.",
     "link": "/datenschutz.html",
     "linkText": "Datenschutzerklärung"
    }
   ]
  },
  {
   "cat": "Warum",
   "items": [
    {
     "q": "Warum macht ihr das überhaupt?",
     "a": "Wir verändern die Natur jeden Tag. Wir sollten sie besser verstehen. Pilzliche Netzwerke sind ein wesentlicher Bestandteil von Ökosystemen; über ihre Rolle im Stoff- und Nährstoffaustausch wissen wir einiges, viele Fragen zu ihrer elektrischen Aktivität sind jedoch offen. Hier setzt unsere Neugier an.",
     "link": "/leben-im-boden",
     "linkText": "Leben im Boden"
    }
   ]
  }
 ],
 "en": [
  {
   "cat": "About OpenMycoNet",
   "items": [
    {
     "q": "What is OpenMycoNet?",
     "a": "OpenMycoNet is an independent citizen science research project studying the electrical activity of fungal mycelia in the soil. We want to help understand these processes and their connections with the environment better – including over longer periods, at different sites and under natural conditions.",
     "link": "/ueber-openmyconet",
     "linkText": "About OpenMycoNet"
    },
    {
     "q": "Who is behind the project?",
     "a": "OpenMycoNet was initiated by Robert Jank from Maintal near Frankfurt. He is currently responsible for the project. It thrives on people who contribute their knowledge, experience and time. No separate legal entity has been founded so far.",
     "link": "/ueber-openmyconet",
     "linkText": "About OpenMycoNet"
    },
    {
     "q": "How is OpenMycoNet funded?",
     "a": "OpenMycoNet has not received any institutional research funding so far. The work is funded from our own resources, voluntary financial support and the annual contributions of supporting companies. We currently cannot issue tax-deductible donation receipts.",
     "link": "/ueber-openmyconet",
     "linkText": "About OpenMycoNet"
    },
    {
     "q": "Are parts of the technology protected?",
     "a": "Utility models are registered with the German Patent and Trade Mark Office for two technical developments. The registration is neither proof that the technology works nor a scientific confirmation of the research approaches. We disclose the interests that arise from this.",
     "link": "/ueber-openmyconet",
     "linkText": "About OpenMycoNet"
    },
    {
     "q": "How do you work with AI?",
     "a": "Artificial intelligence is a natural part of our project work – from developing the measurement technology and software to research, data analysis and the texts on this website. This chat also uses an AI model from the provider Anthropic. Responsibility for our decisions and content remains with people.",
     "link": "/ueber-openmyconet",
     "linkText": "About OpenMycoNet"
    }
   ]
  },
  {
   "cat": "Research",
   "items": [
    {
     "q": "What do you want to find out?",
     "a": "We have seven research questions in two groups. Observing and understanding: Where do the electrical signals come from? How does the environment influence electrical activity? Are there recurring patterns? Are signals at different measuring points related? Studying stimuli and responses: How do fungal networks respond to targeted stimuli? Does previous history play a role? And as a further question: What happens during a reciprocal interaction?",
     "link": "/was-wir-herausfinden",
     "linkText": "What we want to find out"
    },
    {
     "q": "What is to be measured?",
     "a": "The differential voltage between two measuring electrodes in the soil; 250 readings per second are planned. In addition, the measuring node is to record six environmental variables: electrical conductivity of the soil, soil temperature, soil moisture, CO₂ content, and air temperature and humidity. This allows us to compare changes in voltage with the conditions at the site.",
     "link": "/biocomm/hardware",
     "linkText": "BioComm Hardware"
    },
    {
     "q": "What is used for measuring?",
     "a": "BioComm, our self-developed measurement system: measuring nodes with a soil probe and measurement electronics send their data by radio (LoRa) to a nearby radio hub, and from there via the internet to the data platform. All technical details describe the current design – no property has yet been measured on manufactured hardware.",
     "link": "/biocomm/hardware",
     "linkText": "BioComm Hardware"
    },
    {
     "q": "Can BioComm also apply stimuli?",
     "a": "That is planned. We want to expose fungal mycelia to targeted electrical or optical stimuli and study which changes can be measured afterwards. Control measurements and repetitions are intended to help distinguish possible biological responses from other influences. Whether and how the mycelium responds is an open question.",
     "link": "/biocomm",
     "linkText": "BioComm"
    },
    {
     "q": "Are there any results yet?",
     "a": "Our own biological findings from field measurements are still pending. We are testing analysis methods on simulated data and on published measurement data from another research group. We also publish results that contradict our expectations.",
     "link": "/wo-wir-stehen",
     "linkText": "Where we stand"
    }
   ]
  },
  {
   "cat": "Project status",
   "items": [
    {
     "q": "How far along is the project?",
     "a": "Concepts: worked out. Data platform: in operation, so far with simulated data. Analysis: ongoing, on simulated and published data. Measurement technology: in preparation – the circuit boards are designed but not yet released for production, and the manufacture of the soil probes still needs to be clarified. Studies: planned. Own biological findings: none yet.",
     "link": "/wo-wir-stehen",
     "linkText": "Where we stand"
    },
    {
     "q": "What is the data lab?",
     "a": "In the data lab you can follow how we process, prepare and display measurement data. The measurement series there are so far based on simulated data and are labelled as such. Registered members have access.",
     "link": "/biocomm/datenlabor",
     "linkText": "The BioComm data lab"
    }
   ]
  },
  {
   "cat": "Get involved",
   "items": [
    {
     "q": "How can I get involved?",
     "a": "Getting involved does not start with signing up: reading, asking questions and telling others are part of it. If you want to contribute more, you can do so in one of three roles – as a Mycelist, Hyphist or Sporist. Independently of this, you can apply for your own measuring station or support OpenMycoNet with a donation, even without registering.",
     "link": "/mitmachen",
     "linkText": "Get involved"
    },
    {
     "q": "What is the difference between Mycelist, Hyphist and Sporist?",
     "a": "The roles differ in the kind of contribution, not in its value, and none requires another. As a Mycelist you take part free of charge: the data lab, the scientific topic rooms and, if you wish, news by email. As a Hyphist you bring knowledge, experience or resources into a collaboration. As a Sporist your company supports OpenMycoNet with an annual contribution. No role gives any influence on research results.",
     "link": "/mitmachen",
     "linkText": "Get involved"
    },
    {
     "q": "How do I sign up, and what does it cost?",
     "a": "Signing up as a Mycelist is free and only requires your email address; your name is optional. You confirm it via a link sent by email. You don’t need a password: for later logins you receive a login link on request.",
     "link": "/mitmachen",
     "linkText": "Get involved"
    },
    {
     "q": "Can I run my own measuring station?",
     "a": "You can apply today, even if you live outside Germany. However, ready-to-use measuring devices are not yet available, so an application is not yet a commitment to a device or a date. You should bring a site that you know and may use for a longer time, the willingness to look after the station for at least three months, and to document the conditions according to shared rules. You don’t need to solder, program or have a scientific background.",
     "link": "/mitmachen",
     "linkText": "Get involved"
    },
    {
     "q": "Under what conditions will I get a measuring device?",
     "a": "We will announce in good time before measurements begin which technical requirements must be met and under what conditions we can provide the measuring devices. We will only make binding agreements once measurements can actually be carried out.",
     "link": "/mitmachen",
     "linkText": "Get involved"
    },
    {
     "q": "How can my company support OpenMycoNet?",
     "a": "As a Sporist, with an annual contribution of an amount you choose freely. After reviewing your request and receiving the contribution, we present your company for twelve months on our website with its name, logo, a short description and a link. There is no automatic renewal. A higher contribution leads neither to a more prominent presentation nor to any influence on our research. If you would rather contribute knowledge or resources instead of money, you can offer a collaboration as a Hyphist.",
     "link": "/sporist-werden",
     "linkText": "Become a Sporist"
    }
   ]
  },
  {
   "cat": "Data and privacy",
   "items": [
    {
     "q": "What happens to the measurement data?",
     "a": "The raw data are to be stored in full on the measuring node, even if there is temporarily no radio connection; summarised values are transmitted by radio. The research data collected in our studies are to be openly accessible; we are aiming for the CC BY 4.0 licence. We will set the exact conditions before measurements begin.",
     "link": "/biocomm",
     "linkText": "BioComm"
    },
    {
     "q": "Will my location be published?",
     "a": "No. We do not publish exact site coordinates; the public geographical assignment uses a grid square of ten by ten kilometres. Giving an exact address in your application is optional.",
     "link": "/mitmachen",
     "linkText": "Get involved"
    },
    {
     "q": "What personal data do you store when I sign up?",
     "a": "Your email address, your name if you wish, and the time and IP address of your sign-up; the IP address is deleted after six months. You only receive news by email if you want to, and you can unsubscribe at any time.",
     "link": "/datenschutz.html",
     "linkText": "Privacy policy"
    }
   ]
  },
  {
   "cat": "Why",
   "items": [
    {
     "q": "Why are you doing this at all?",
     "a": "We change nature every day. We should understand it better. Fungal networks are an essential part of ecosystems; we know quite a lot about their role in the exchange of substances and nutrients, but many questions about their electrical activity remain open. That is where our curiosity comes in.",
     "link": "/leben-im-boden",
     "linkText": "Life in the soil"
    }
   ]
  }
 ],
 "nl": [
  {
   "cat": "Over OpenMycoNet",
   "items": [
    {
     "q": "Wat is OpenMycoNet?",
     "a": "OpenMycoNet is een onafhankelijk burgerwetenschappelijk onderzoeksproject naar de elektrische activiteit van schimmelnetwerken in de bodem. We willen eraan bijdragen deze processen en hun samenhang met de omgeving beter te begrijpen – ook over langere perioden, op verschillende locaties en onder natuurlijke omstandigheden.",
     "link": "/ueber-openmyconet",
     "linkText": "Over OpenMycoNet"
    },
    {
     "q": "Wie zit er achter het project?",
     "a": "OpenMycoNet is opgezet door Robert Jank uit Maintal bij Frankfurt. Hij is momenteel verantwoordelijk voor het project. Het leeft van mensen die hun kennis, ervaring en tijd inbrengen. Een zelfstandige rechtspersoon is tot nu toe niet opgericht.",
     "link": "/ueber-openmyconet",
     "linkText": "Over OpenMycoNet"
    },
    {
     "q": "Hoe wordt OpenMycoNet gefinancierd?",
     "a": "OpenMycoNet ontvangt tot nu toe geen institutionele onderzoeksfinanciering. Het werk wordt gefinancierd uit eigen middelen, vrijwillige financiële steun en de jaarbijdragen van ondersteunende bedrijven. Een fiscaal aftrekbaar giftbewijs kunnen we op dit moment niet afgeven.",
     "link": "/ueber-openmyconet",
     "linkText": "Over OpenMycoNet"
    },
    {
     "q": "Is een deel van de techniek beschermd?",
     "a": "Voor twee technische ontwikkelingen zijn bij het Duitse octrooi- en merkenbureau gebruiksmodellen ingeschreven. De inschrijving is geen bewijs dat de techniek werkt en ook geen wetenschappelijke bevestiging van de onderzoeksbenaderingen. De belangen die daaruit voortvloeien maken we openbaar.",
     "link": "/ueber-openmyconet",
     "linkText": "Over OpenMycoNet"
    },
    {
     "q": "Hoe werken jullie met AI?",
     "a": "Kunstmatige intelligentie is een vanzelfsprekend onderdeel van ons projectwerk – van de ontwikkeling van meettechniek en software via literatuuronderzoek en data-analyse tot de teksten van deze website. Ook deze chat gebruikt een AI-model van de aanbieder Anthropic. De verantwoordelijkheid voor onze beslissingen en inhoud blijft bij de mens.",
     "link": "/ueber-openmyconet",
     "linkText": "Over OpenMycoNet"
    }
   ]
  },
  {
   "cat": "Onderzoek",
   "items": [
    {
     "q": "Wat willen jullie ontdekken?",
     "a": "We hebben zeven onderzoeksvragen in twee groepen. Waarnemen en begrijpen: Waar komen de elektrische signalen vandaan? Hoe beïnvloedt de omgeving de elektrische activiteit? Zijn er terugkerende patronen? Is er een verband tussen signalen op verschillende meetpunten? Prikkels en reacties onderzoeken: Hoe reageren schimmelnetwerken op gerichte prikkels? Speelt de voorgeschiedenis een rol? En als verdergaande vraag: Wat gebeurt er bij een wederzijdse interactie?",
     "link": "/was-wir-herausfinden",
     "linkText": "Wat we willen ontdekken"
    },
    {
     "q": "Wat moet er gemeten worden?",
     "a": "Het spanningsverschil tussen twee meetelektroden in de bodem; gepland zijn 250 meetwaarden per seconde. Daarnaast moet het meetknooppunt zes omgevingsgrootheden vastleggen: elektrische geleidbaarheid van de bodem, bodemtemperatuur, bodemvocht, CO₂-gehalte, en temperatuur en vochtigheid van de lucht. Zo kunnen we veranderingen in de spanning vergelijken met de omstandigheden ter plaatse.",
     "link": "/biocomm/hardware",
     "linkText": "BioComm Hardware"
    },
    {
     "q": "Waarmee wordt er gemeten?",
     "a": "Met BioComm, ons zelf ontwikkelde meetsysteem: meetknooppunten met bodemsonde en meetelektronica sturen hun gegevens draadloos (LoRa) naar een radiocentrale in de buurt, en van daaruit via het internet naar het dataplatform. Alle technische gegevens beschrijven het huidige ontwerp – nog geen enkele eigenschap is aan gefabriceerde hardware gemeten.",
     "link": "/biocomm/hardware",
     "linkText": "BioComm Hardware"
    },
    {
     "q": "Kan BioComm ook prikkels geven?",
     "a": "Dat is de bedoeling. We willen schimmelnetwerken gericht blootstellen aan elektrische of optische prikkels en onderzoeken welke veranderingen daarna meetbaar zijn. Controlemetingen en herhalingen moeten helpen mogelijke biologische reacties te onderscheiden van andere invloeden. Of en hoe het schimmelnetwerk reageert, is een open vraag.",
     "link": "/biocomm",
     "linkText": "BioComm"
    },
    {
     "q": "Zijn er al resultaten?",
     "a": "Eigen biologische inzichten uit veldmetingen hebben we nog niet. We testen analysemethoden op gesimuleerde gegevens en op gepubliceerde meetgegevens van een andere onderzoeksgroep. Ook resultaten die ingaan tegen onze verwachtingen publiceren we.",
     "link": "/wo-wir-stehen",
     "linkText": "Waar we staan"
    }
   ]
  },
  {
   "cat": "Projectstand",
   "items": [
    {
     "q": "Hoe ver is het project?",
     "a": "Concepten: uitgewerkt. Dataplatform: in gebruik, tot nu toe met gesimuleerde gegevens. Analyse: lopend, op gesimuleerde en gepubliceerde gegevens. Meettechniek: in voorbereiding – de printplaten zijn ontworpen, maar nog niet vrijgegeven voor productie, en de productie van de bodemsondes moet nog worden geregeld. Onderzoeken: gepland. Eigen biologische inzichten: nog geen.",
     "link": "/wo-wir-stehen",
     "linkText": "Waar we staan"
    },
    {
     "q": "Wat is het datalab?",
     "a": "In het datalab kun je volgen hoe we meetgegevens verwerken, voorbereiden en weergeven. De meetreeksen daar zijn tot nu toe gebaseerd op gesimuleerde gegevens en zijn als zodanig gemarkeerd. Geregistreerde leden hebben toegang.",
     "link": "/biocomm/datenlabor",
     "linkText": "Het BioComm-datalab"
    }
   ]
  },
  {
   "cat": "Meedoen",
   "items": [
    {
     "q": "Hoe kan ik meedoen?",
     "a": "Meedoen begint niet met aanmelden: lezen, vragen stellen en het verder vertellen horen er ook bij. Wie meer wil bijdragen, kan dat doen in een van drie rollen – als Mycelist, Hyphist of Sporist. Daarnaast kun je solliciteren naar een eigen meetstation of OpenMycoNet steunen met een donatie, ook zonder registratie.",
     "link": "/mitmachen",
     "linkText": "Doe mee"
    },
    {
     "q": "Wat is het verschil tussen Mycelist, Hyphist en Sporist?",
     "a": "De rollen verschillen in het soort bijdrage, niet in de waarde ervan, en geen enkele rol veronderstelt een andere. Als Mycelist doe je gratis mee: het datalab, de wetenschappelijke themaruimtes en desgewenst nieuws per e-mail. Als Hyphist breng je kennis, ervaring of mogelijkheden in een samenwerking in. Als Sporist steunt je bedrijf OpenMycoNet met een jaarbijdrage. Geen enkele rol geeft invloed op onderzoeksresultaten.",
     "link": "/mitmachen",
     "linkText": "Doe mee"
    },
    {
     "q": "Hoe meld ik me aan, en wat kost het?",
     "a": "Aanmelden als Mycelist is gratis en vraagt alleen je e-mailadres; je naam is vrijwillig. Je bevestigt de aanmelding via een link per e-mail. Een wachtwoord heb je niet nodig: voor latere aanmeldingen krijg je op verzoek een inloglink.",
     "link": "/mitmachen",
     "linkText": "Doe mee"
    },
    {
     "q": "Kan ik een eigen meetstation beheren?",
     "a": "Je kunt nu al solliciteren, ook als je buiten Duitsland woont. Gebruiksklare meetapparaten zijn er echter nog niet; een sollicitatie is daarom nog geen toezegging voor een apparaat of een tijdstip. Je zou een locatie moeten meebrengen die je kent en langere tijd mag gebruiken, de bereidheid om het station minstens drie maanden te verzorgen, en de omstandigheden volgens gemeenschappelijke regels vast te leggen. Solderen, programmeren of een wetenschappelijke opleiding heb je niet nodig.",
     "link": "/mitmachen",
     "linkText": "Doe mee"
    },
    {
     "q": "Onder welke voorwaarden krijg ik een meetapparaat?",
     "a": "Welke technische voorwaarden vervuld moeten zijn en onder welke voorwaarden we de meetapparaten ter beschikking kunnen stellen, laten we tijdig vóór het begin van de metingen weten. Bindende afspraken maken we pas wanneer er daadwerkelijk gemeten kan worden.",
     "link": "/mitmachen",
     "linkText": "Doe mee"
    },
    {
     "q": "Hoe kan mijn bedrijf OpenMycoNet steunen?",
     "a": "Als Sporist, met een jaarbijdrage waarvan de hoogte vrij te kiezen is. Na beoordeling van jullie aanvraag en ontvangst van de bijdrage stellen we jullie bedrijf twaalf maanden lang voor op onze website met naam, logo, een korte beschrijving en een link. Er is geen automatische verlenging. Een hogere bijdrage leidt niet tot een voorkeurspositie en ook niet tot invloed op ons onderzoek. Wie in plaats van geld kennis of mogelijkheden wil inbrengen, kan als Hyphist een samenwerking aanbieden.",
     "link": "/sporist-werden",
     "linkText": "Sporist worden"
    }
   ]
  },
  {
   "cat": "Gegevens en privacy",
   "items": [
    {
     "q": "Wat gebeurt er met de meetgegevens?",
     "a": "De ruwe gegevens moeten volledig op het meetknooppunt worden opgeslagen, ook als er tijdelijk geen radioverbinding is; via de radio worden samengevatte waarden verzonden. De onderzoeksgegevens die we in ons onderzoek verzamelen, moeten openlijk toegankelijk zijn; we streven naar de licentie CC BY 4.0. De precieze voorwaarden leggen we vast vóór het begin van de metingen.",
     "link": "/biocomm",
     "linkText": "BioComm"
    },
    {
     "q": "Wordt mijn locatie gepubliceerd?",
     "a": "Nee. We publiceren geen exacte locatiecoördinaten; de openbare geografische toewijzing gebeurt via een rastervak van tien bij tien kilometer. Het opgeven van een exact adres bij de sollicitatie is vrijwillig.",
     "link": "/mitmachen",
     "linkText": "Doe mee"
    },
    {
     "q": "Welke persoonsgegevens slaan jullie op bij de aanmelding?",
     "a": "Je e-mailadres, desgewenst je naam, en daarnaast het tijdstip en het IP-adres van de aanmelding; het IP-adres wordt na zes maanden verwijderd. Nieuws per e-mail ontvang je alleen als je dat wilt, en je kunt het op elk moment opzeggen.",
     "link": "/datenschutz.html",
     "linkText": "Privacyverklaring"
    }
   ]
  },
  {
   "cat": "Waarom",
   "items": [
    {
     "q": "Waarom doen jullie dit eigenlijk?",
     "a": "We veranderen de natuur elke dag. We zouden haar beter moeten begrijpen. Schimmelnetwerken zijn een wezenlijk onderdeel van ecosystemen; over hun rol in de uitwisseling van stoffen en voedingsstoffen weten we al het een en ander, maar veel vragen over hun elektrische activiteit zijn nog open. Daar begint onze nieuwsgierigheid.",
     "link": "/leben-im-boden",
     "linkText": "Leven in de bodem"
    }
   ]
  }
 ],
 "fr": [
  {
   "cat": "À propos d’OpenMycoNet",
   "items": [
    {
     "q": "Qu’est-ce qu’OpenMycoNet ?",
     "a": "OpenMycoNet est un projet de recherche participative indépendant consacré à l’étude de l’activité électrique des mycéliums dans le sol. Nous voulons contribuer à mieux comprendre ces processus et leurs liens avec l’environnement – y compris sur de longues périodes, sur différents sites et dans des conditions naturelles.",
     "link": "/ueber-openmyconet",
     "linkText": "À propos d’OpenMycoNet"
    },
    {
     "q": "Qui est derrière le projet ?",
     "a": "OpenMycoNet a été lancé par Robert Jank, de Maintal près de Francfort. Il assume actuellement la responsabilité du projet. Celui-ci vit grâce aux personnes qui y apportent leurs connaissances, leur expérience et leur temps. Aucune structure juridique propre n’a été créée à ce jour.",
     "link": "/ueber-openmyconet",
     "linkText": "À propos d’OpenMycoNet"
    },
    {
     "q": "Comment OpenMycoNet est-il financé ?",
     "a": "OpenMycoNet ne reçoit à ce jour aucun financement institutionnel de la recherche. Le travail est financé par des fonds propres, des soutiens financiers volontaires et les contributions annuelles d’entreprises qui nous soutiennent. Nous ne pouvons pas délivrer actuellement de reçu fiscal pour les dons.",
     "link": "/ueber-openmyconet",
     "linkText": "À propos d’OpenMycoNet"
    },
    {
     "q": "Une partie de la technique est-elle protégée ?",
     "a": "Deux développements techniques font l’objet de modèles d’utilité enregistrés auprès de l’Office allemand des brevets et des marques. L’enregistrement ne prouve ni que la technique fonctionne, ni ne confirme scientifiquement les approches de recherche. Nous rendons publics les intérêts qui en découlent.",
     "link": "/ueber-openmyconet",
     "linkText": "À propos d’OpenMycoNet"
    },
    {
     "q": "Comment travaillez-vous avec l’IA ?",
     "a": "L’intelligence artificielle fait naturellement partie de notre travail – du développement de la technique de mesure et des logiciels à la recherche documentaire, à l’analyse des données et aux textes de ce site. Ce chat utilise lui aussi un modèle d’IA du fournisseur Anthropic. La responsabilité de nos décisions et de nos contenus reste humaine.",
     "link": "/ueber-openmyconet",
     "linkText": "À propos d’OpenMycoNet"
    }
   ]
  },
  {
   "cat": "Recherche",
   "items": [
    {
     "q": "Que voulez-vous découvrir ?",
     "a": "Nous avons sept questions de recherche réparties en deux groupes. Observer et comprendre : D’où viennent les signaux électriques ? Comment l’environnement influence-t-il l’activité électrique ? Existe-t-il des motifs récurrents ? Existe-t-il des liens entre les signaux mesurés en différents points ? Étudier les stimuli et les réactions : Comment les réseaux fongiques réagissent-ils à des stimuli ciblés ? Les antécédents jouent-ils un rôle ? Et, comme question prolongée : Que se passe-t-il lors d’une interaction réciproque ?",
     "link": "/was-wir-herausfinden",
     "linkText": "Ce que nous voulons découvrir"
    },
    {
     "q": "Que doit-on mesurer ?",
     "a": "La tension différentielle entre deux électrodes de mesure dans le sol ; 250 mesures par seconde sont prévues. Le nœud de mesure doit en outre relever six grandeurs environnementales : la conductivité électrique du sol, la température du sol, l’humidité du sol, la teneur en CO₂, ainsi que la température et l’humidité de l’air. Nous pourrons ainsi comparer les variations de tension avec les conditions sur le site.",
     "link": "/biocomm/hardware",
     "linkText": "BioComm Matériel"
    },
    {
     "q": "Avec quoi mesure-t-on ?",
     "a": "Avec BioComm, notre système de mesure développé par nos soins : des nœuds de mesure équipés d’une sonde de sol et d’une électronique de mesure transmettent leurs données par radio (LoRa) à une centrale radio proche, puis par Internet à la plateforme de données. Toutes les indications techniques décrivent la conception actuelle – aucune caractéristique n’a encore été mesurée sur du matériel fabriqué.",
     "link": "/biocomm/hardware",
     "linkText": "BioComm Matériel"
    },
    {
     "q": "BioComm peut-il aussi appliquer des stimuli ?",
     "a": "C’est prévu. Nous voulons soumettre des mycéliums à des stimuli électriques ou optiques ciblés et étudier quels changements peuvent ensuite être mesurés. Des mesures de contrôle et des répétitions doivent aider à distinguer d’éventuelles réactions biologiques d’autres influences. Savoir si et comment le mycélium réagit reste une question ouverte.",
     "link": "/biocomm",
     "linkText": "BioComm"
    },
    {
     "q": "Y a-t-il déjà des résultats ?",
     "a": "Nous n’avons pas encore de résultats biologiques propres issus de mesures sur le terrain. Nous testons des méthodes d’analyse sur des données simulées et sur des données de mesure publiées par un autre groupe de recherche. Nous publions aussi les résultats qui contredisent nos attentes.",
     "link": "/wo-wir-stehen",
     "linkText": "Où nous en sommes"
    }
   ]
  },
  {
   "cat": "État du projet",
   "items": [
    {
     "q": "Où en est le projet ?",
     "a": "Concepts : élaborés. Plateforme de données : en service, jusqu’ici avec des données simulées. Analyse : en cours, sur des données simulées et publiées. Technique de mesure : en préparation – les circuits imprimés sont conçus mais pas encore validés pour la fabrication, et la fabrication des sondes de sol reste à organiser. Études : prévues. Résultats biologiques propres : aucun pour l’instant.",
     "link": "/wo-wir-stehen",
     "linkText": "Où nous en sommes"
    },
    {
     "q": "Qu’est-ce que le laboratoire de données ?",
     "a": "Dans le laboratoire de données, tu peux suivre la façon dont nous traitons, préparons et présentons les données de mesure. Les séries de mesures qu’on y trouve reposent jusqu’ici sur des données simulées et sont signalées comme telles. Les membres inscrits y ont accès.",
     "link": "/biocomm/datenlabor",
     "linkText": "Le laboratoire de données BioComm"
    }
   ]
  },
  {
   "cat": "Participer",
   "items": [
    {
     "q": "Comment puis-je participer ?",
     "a": "Participer ne commence pas par une inscription : lire, poser des questions et en parler autour de toi en font partie. Si tu veux contribuer davantage, tu peux le faire dans l’un des trois rôles – Mycelist, Hyphist ou Sporist. Indépendamment de cela, tu peux poser ta candidature pour une station de mesure ou soutenir OpenMycoNet par un don, même sans t’inscrire.",
     "link": "/mitmachen",
     "linkText": "Participer"
    },
    {
     "q": "Quelle différence entre Mycelist, Hyphist et Sporist ?",
     "a": "Les rôles se distinguent par la nature de la contribution, non par sa valeur, et aucun n’en suppose un autre. En tant que Mycelist, tu participes gratuitement : laboratoire de données, espaces thématiques scientifiques et, si tu le souhaites, actualités par e-mail. En tant que Hyphist, tu apportes des connaissances, de l’expérience ou des moyens dans le cadre d’une collaboration. En tant que Sporist, ton entreprise soutient OpenMycoNet par une contribution annuelle. Aucun rôle ne donne d’influence sur les résultats de recherche.",
     "link": "/mitmachen",
     "linkText": "Participer"
    },
    {
     "q": "Comment m’inscrire, et combien cela coûte-t-il ?",
     "a": "L’inscription en tant que Mycelist est gratuite et ne demande que ton adresse e-mail ; le nom est facultatif. Tu la confirmes via un lien reçu par e-mail. Tu n’as pas besoin de mot de passe : pour te connecter plus tard, tu reçois un lien de connexion sur demande.",
     "link": "/mitmachen",
     "linkText": "Participer"
    },
    {
     "q": "Puis-je gérer ma propre station de mesure ?",
     "a": "Tu peux poser ta candidature dès aujourd’hui, même si tu vis hors d’Allemagne. Mais il n’existe pas encore d’appareils de mesure prêts à l’emploi ; une candidature n’est donc pas encore un engagement pour un appareil ou une date. Il te faut un site que tu connais et que tu peux utiliser durablement, la disposition à t’occuper de la station pendant au moins trois mois et à documenter les conditions selon des règles communes. Tu n’as pas besoin de savoir souder, programmer ni d’avoir une formation scientifique.",
     "link": "/mitmachen",
     "linkText": "Participer"
    },
    {
     "q": "À quelles conditions puis-je obtenir un appareil de mesure ?",
     "a": "Nous communiquerons en temps utile, avant le début des mesures, les conditions techniques à remplir et les conditions auxquelles nous pourrons mettre les appareils de mesure à disposition. Nous ne prendrons d’engagements fermes que lorsque des mesures pourront réellement être effectuées.",
     "link": "/mitmachen",
     "linkText": "Participer"
    },
    {
     "q": "Comment mon entreprise peut-elle soutenir OpenMycoNet ?",
     "a": "En tant que Sporist, avec une contribution annuelle dont le montant est libre. Après examen de votre demande et réception de la contribution, nous présentons votre entreprise pendant douze mois sur notre site avec son nom, son logo, une courte description et un lien. Il n’y a pas de renouvellement automatique. Une contribution plus élevée n’entraîne ni une présentation privilégiée ni une influence sur notre recherche. Si tu préfères apporter des connaissances ou des moyens plutôt que de l’argent, tu peux proposer une collaboration en tant que Hyphist.",
     "link": "/sporist-werden",
     "linkText": "Devenir Sporist"
    }
   ]
  },
  {
   "cat": "Données et protection des données",
   "items": [
    {
     "q": "Que deviennent les données de mesure ?",
     "a": "Les données brutes doivent être enregistrées intégralement sur le nœud de mesure, même en l’absence temporaire de liaison radio ; des valeurs résumées sont transmises par radio. Les données de recherche collectées dans le cadre de nos études doivent être librement accessibles ; nous visons la licence CC BY 4.0. Nous fixerons les conditions exactes avant le début des mesures.",
     "link": "/biocomm",
     "linkText": "BioComm"
    },
    {
     "q": "Mon emplacement sera-t-il publié ?",
     "a": "Non. Nous ne publions pas de coordonnées précises ; la localisation géographique publique se fait par une maille de dix kilomètres sur dix. Indiquer une adresse précise dans ta candidature est facultatif.",
     "link": "/mitmachen",
     "linkText": "Participer"
    },
    {
     "q": "Quelles données personnelles conservez-vous lors de l’inscription ?",
     "a": "Ton adresse e-mail, ton nom si tu le souhaites, ainsi que la date et l’adresse IP de l’inscription ; l’adresse IP est supprimée au bout de six mois. Tu ne reçois les actualités par e-mail que si tu le souhaites, et tu peux te désabonner à tout moment.",
     "link": "/datenschutz.html",
     "linkText": "Politique de confidentialité"
    }
   ]
  },
  {
   "cat": "Pourquoi",
   "items": [
    {
     "q": "Pourquoi faites-vous tout cela ?",
     "a": "Nous transformons la nature chaque jour. Nous devrions mieux la comprendre. Les réseaux fongiques sont une composante essentielle des écosystèmes ; nous savons déjà certaines choses sur leur rôle dans les échanges de matières et de nutriments, mais beaucoup de questions sur leur activité électrique restent ouvertes. C’est là qu’intervient notre curiosité.",
     "link": "/leben-im-boden",
     "linkText": "La vie dans le sol"
    }
   ]
  }
 ],
 "es": [
  {
   "cat": "Sobre OpenMycoNet",
   "items": [
    {
     "q": "¿Qué es OpenMycoNet?",
     "a": "OpenMycoNet es un proyecto independiente de ciencia ciudadana que estudia la actividad eléctrica de los micelios de hongos en el suelo. Queremos contribuir a comprender mejor estos procesos y su relación con el entorno, también a lo largo de periodos prolongados, en distintos lugares y en condiciones naturales.",
     "link": "/ueber-openmyconet",
     "linkText": "Sobre OpenMycoNet"
    },
    {
     "q": "¿Quién está detrás del proyecto?",
     "a": "OpenMycoNet fue iniciado por Robert Jank, de Maintal, cerca de Fráncfort. Actualmente es el responsable del proyecto. El proyecto vive de las personas que aportan sus conocimientos, su experiencia y su tiempo. Hasta ahora no se ha constituido ninguna entidad jurídica propia.",
     "link": "/ueber-openmyconet",
     "linkText": "Sobre OpenMycoNet"
    },
    {
     "q": "¿Cómo se financia OpenMycoNet?",
     "a": "Hasta ahora, OpenMycoNet no recibe financiación institucional para la investigación. El trabajo se financia con recursos propios, apoyo económico voluntario y las cuotas anuales de empresas que nos apoyan. Actualmente no podemos emitir certificados de donación deducibles de impuestos.",
     "link": "/ueber-openmyconet",
     "linkText": "Sobre OpenMycoNet"
    },
    {
     "q": "¿Está protegida parte de la tecnología?",
     "a": "Para dos desarrollos técnicos hay modelos de utilidad registrados en la Oficina Alemana de Patentes y Marcas. El registro no prueba que la tecnología funcione ni es una confirmación científica de los enfoques de investigación. Hacemos públicos los intereses que se derivan de ello.",
     "link": "/ueber-openmyconet",
     "linkText": "Sobre OpenMycoNet"
    },
    {
     "q": "¿Cómo trabajáis con la IA?",
     "a": "La inteligencia artificial es una parte natural de nuestro trabajo: desde el desarrollo de la técnica de medición y del software hasta la búsqueda bibliográfica, el análisis de datos y los textos de este sitio web. Este chat también utiliza un modelo de IA del proveedor Anthropic. La responsabilidad de nuestras decisiones y contenidos sigue siendo de las personas.",
     "link": "/ueber-openmyconet",
     "linkText": "Sobre OpenMycoNet"
    }
   ]
  },
  {
   "cat": "Investigación",
   "items": [
    {
     "q": "¿Qué queréis averiguar?",
     "a": "Tenemos siete preguntas de investigación en dos grupos. Observar y comprender: ¿De dónde proceden las señales eléctricas? ¿Cómo influye el entorno en la actividad eléctrica? ¿Existen patrones recurrentes? ¿Existen relaciones entre las señales de distintos puntos de medición? Investigar estímulos y reacciones: ¿Cómo reaccionan las redes fúngicas a estímulos específicos? ¿Influyen los antecedentes? Y como pregunta adicional: ¿Qué ocurre en una interacción recíproca?",
     "link": "/was-wir-herausfinden",
     "linkText": "Lo que queremos averiguar"
    },
    {
     "q": "¿Qué se va a medir?",
     "a": "La tensión diferencial entre dos electrodos de medición en el suelo; están previstas 250 mediciones por segundo. Además, el nodo de medición registrará seis magnitudes ambientales: conductividad eléctrica del suelo, temperatura del suelo, humedad del suelo, contenido de CO₂, y temperatura y humedad del aire. Así podremos comparar los cambios de tensión con las condiciones del lugar.",
     "link": "/biocomm/hardware",
     "linkText": "BioComm Hardware"
    },
    {
     "q": "¿Con qué se mide?",
     "a": "Con BioComm, nuestro sistema de medición de desarrollo propio: los nodos de medición, con sonda de suelo y electrónica de medición, envían sus datos por radio (LoRa) a una central de radio cercana y, desde allí, por internet a la plataforma de datos. Todos los datos técnicos describen el diseño actual: todavía no se ha medido ninguna característica en hardware fabricado.",
     "link": "/biocomm/hardware",
     "linkText": "BioComm Hardware"
    },
    {
     "q": "¿Puede BioComm aplicar también estímulos?",
     "a": "Está previsto. Queremos exponer micelios de hongos a estímulos eléctricos u ópticos específicos y estudiar qué cambios pueden medirse después. Las mediciones de control y las repeticiones deben ayudar a distinguir posibles reacciones biológicas de otras influencias. Si el micelio reacciona y cómo lo hace es una pregunta abierta.",
     "link": "/biocomm",
     "linkText": "BioComm"
    },
    {
     "q": "¿Hay ya resultados?",
     "a": "Todavía no tenemos resultados biológicos propios procedentes de mediciones de campo. Estamos probando métodos de análisis con datos simulados y con datos de medición publicados por otro grupo de investigación. También publicamos los resultados que contradicen nuestras expectativas.",
     "link": "/wo-wir-stehen",
     "linkText": "Dónde estamos"
    }
   ]
  },
  {
   "cat": "Estado del proyecto",
   "items": [
    {
     "q": "¿En qué punto está el proyecto?",
     "a": "Conceptos: elaborados. Plataforma de datos: en funcionamiento, hasta ahora con datos simulados. Análisis: en curso, con datos simulados y publicados. Técnica de medición: en preparación; las placas de circuito están diseñadas, pero aún no liberadas para su fabricación, y falta aclarar la fabricación de las sondas de suelo. Estudios: previstos. Resultados biológicos propios: todavía ninguno.",
     "link": "/wo-wir-stehen",
     "linkText": "Dónde estamos"
    },
    {
     "q": "¿Qué es el laboratorio de datos?",
     "a": "En el laboratorio de datos puedes seguir cómo procesamos, preparamos y representamos los datos de medición. Las series de medición que contiene se basan hasta ahora en datos simulados y están señaladas como tales. Los miembros registrados tienen acceso.",
     "link": "/biocomm/datenlabor",
     "linkText": "El laboratorio de datos de BioComm"
    }
   ]
  },
  {
   "cat": "Participar",
   "items": [
    {
     "q": "¿Cómo puedo participar?",
     "a": "Participar no empieza con un registro: leer, hacer preguntas y contarlo a otros también forma parte. Si quieres aportar más, puedes hacerlo en uno de tres roles: como Mycelist, Hyphist o Sporist. Con independencia de ello, puedes solicitar tu propia estación de medición o apoyar a OpenMycoNet con una donación, incluso sin registrarte.",
     "link": "/mitmachen",
     "linkText": "Participa"
    },
    {
     "q": "¿Qué diferencia hay entre Mycelist, Hyphist y Sporist?",
     "a": "Los roles se diferencian por el tipo de aportación, no por su valor, y ninguno presupone otro. Como Mycelist participas gratis: laboratorio de datos, salas temáticas científicas y, si quieres, novedades por correo electrónico. Como Hyphist aportas conocimientos, experiencia o recursos en una colaboración. Como Sporist, tu empresa apoya a OpenMycoNet con una cuota anual. Ningún rol da influencia sobre los resultados de la investigación.",
     "link": "/mitmachen",
     "linkText": "Participa"
    },
    {
     "q": "¿Cómo me registro y cuánto cuesta?",
     "a": "El registro como Mycelist es gratuito y solo requiere tu dirección de correo electrónico; el nombre es opcional. Lo confirmas mediante un enlace que recibes por correo. No necesitas contraseña: para iniciar sesión más adelante recibes un enlace de acceso cuando lo solicites.",
     "link": "/mitmachen",
     "linkText": "Participa"
    },
    {
     "q": "¿Puedo gestionar mi propia estación de medición?",
     "a": "Puedes presentar tu solicitud ya hoy, aunque vivas fuera de Alemania. Sin embargo, todavía no hay equipos de medición listos para usar; por eso una solicitud aún no es un compromiso de equipo ni de fecha. Deberías aportar un lugar que conozcas y que puedas usar durante bastante tiempo, la disposición a atender la estación durante al menos tres meses y a documentar las condiciones según reglas comunes. No necesitas saber soldar, programar ni tener formación científica.",
     "link": "/mitmachen",
     "linkText": "Participa"
    },
    {
     "q": "¿En qué condiciones recibiré un equipo de medición?",
     "a": "Comunicaremos con suficiente antelación al inicio de las mediciones qué requisitos técnicos deben cumplirse y en qué condiciones podemos facilitar los equipos de medición. Solo cerraremos acuerdos vinculantes cuando las mediciones puedan realizarse de verdad.",
     "link": "/mitmachen",
     "linkText": "Participa"
    },
    {
     "q": "¿Cómo puede apoyar mi empresa a OpenMycoNet?",
     "a": "Como Sporist, con una cuota anual de importe libre. Tras revisar vuestra solicitud y recibir la cuota, presentamos vuestra empresa durante doce meses en nuestro sitio web con nombre, logotipo, una breve descripción y un enlace. No hay renovación automática. Una cuota más alta no conlleva una presentación preferente ni influencia alguna en nuestra investigación. Si en lugar de dinero quieres aportar conocimientos o recursos, puedes ofrecer una colaboración como Hyphist.",
     "link": "/sporist-werden",
     "linkText": "Hazte Sporist"
    }
   ]
  },
  {
   "cat": "Datos y privacidad",
   "items": [
    {
     "q": "¿Qué pasa con los datos de medición?",
     "a": "Los datos brutos se almacenarán íntegramente en el nodo de medición, aunque temporalmente no haya conexión por radio; por radio se transmiten valores resumidos. Los datos de investigación obtenidos en nuestros estudios deben ser de libre acceso; aspiramos a la licencia CC BY 4.0. Fijaremos las condiciones exactas antes de que comiencen las mediciones.",
     "link": "/biocomm",
     "linkText": "BioComm"
    },
    {
     "q": "¿Se publicará mi ubicación?",
     "a": "No. No publicamos coordenadas exactas; la asignación geográfica pública se hace mediante una cuadrícula de diez por diez kilómetros. Indicar una dirección exacta en la solicitud es voluntario.",
     "link": "/mitmachen",
     "linkText": "Participa"
    },
    {
     "q": "¿Qué datos personales guardáis al registrarme?",
     "a": "Tu dirección de correo electrónico, tu nombre si lo deseas, y además la fecha y la dirección IP del registro; la dirección IP se borra a los seis meses. Solo recibes novedades por correo si así lo quieres, y puedes darte de baja en cualquier momento.",
     "link": "/datenschutz.html",
     "linkText": "Política de privacidad"
    }
   ]
  },
  {
   "cat": "Por qué",
   "items": [
    {
     "q": "¿Por qué hacéis todo esto?",
     "a": "Cambiamos la naturaleza cada día. Deberíamos comprenderla mejor. Las redes fúngicas son una parte esencial de los ecosistemas; sabemos bastante sobre su papel en el intercambio de sustancias y nutrientes, pero muchas preguntas sobre su actividad eléctrica siguen abiertas. Ahí es donde entra nuestra curiosidad.",
     "link": "/leben-im-boden",
     "linkText": "Vida en el suelo"
    }
   ]
  }
 ]
};

var UI_BY_LANG = {
 "de": {
  "title": "Häufige <em>Fragen</em>",
  "subtitle": "Kurze Antworten auf das, was uns oft gefragt wird. Ausführlich steht es auf den jeweiligen Seiten.",
  "placeholder": "Frage suchen …",
  "close": "Schließen",
  "footerText": "Weitere Fragen? ",
  "footerLink": "Frag den Chatbot",
  "mehr": "Mehr dazu"
 },
 "en": {
  "title": "Frequently asked <em>questions</em>",
  "subtitle": "Short answers to what we are often asked. You will find the details on the respective pages.",
  "placeholder": "Search questions …",
  "close": "Close",
  "footerText": "More questions? ",
  "footerLink": "Ask the chatbot",
  "mehr": "Read more"
 },
 "nl": {
  "title": "Veelgestelde <em>vragen</em>",
  "subtitle": "Korte antwoorden op wat ons vaak gevraagd wordt. Uitgebreid staat het op de betreffende pagina’s.",
  "placeholder": "Vraag zoeken …",
  "close": "Sluiten",
  "footerText": "Nog meer vragen? ",
  "footerLink": "Vraag het de chatbot",
  "mehr": "Meer hierover"
 },
 "fr": {
  "title": "Questions <em>fréquentes</em>",
  "subtitle": "Des réponses courtes aux questions qu’on nous pose souvent. Tu trouveras les détails sur les pages correspondantes.",
  "placeholder": "Rechercher une question …",
  "close": "Fermer",
  "footerText": "D’autres questions ? ",
  "footerLink": "Demande au chatbot",
  "mehr": "En savoir plus"
 },
 "es": {
  "title": "Preguntas <em>frecuentes</em>",
  "subtitle": "Respuestas breves a lo que nos preguntan a menudo. Encontrarás los detalles en las páginas correspondientes.",
  "placeholder": "Buscar una pregunta …",
  "close": "Cerrar",
  "footerText": "¿Más preguntas? ",
  "footerLink": "Pregunta al chatbot",
  "mehr": "Más información"
 }
};

// ── Styles ───────────────────────────────────────────────────────────────
var faqCssLink = document.createElement('link');
faqCssLink.rel = 'stylesheet';
faqCssLink.href = '/biocomm-faq.css';
document.head.appendChild(faqCssLink);

// ── FAB Button ───────────────────────────────────────────────────────────
var fab = document.createElement('div');
fab.id = 'omn-faq-fab';
fab.title = 'FAQ';
fab.innerHTML = '<svg viewBox="0 0 24 24" fill="none" stroke="#d4a030" stroke-width="1.8" xmlns="http://www.w3.org/2000/svg">' +
  '<circle cx="12" cy="12" r="10"/>' +
  '<path d="M9 9c0-1.66 1.34-3 3-3s3 1.34 3 3c0 1.3-.84 2.4-2 2.82V13"/>' +
  '<circle cx="12" cy="16.5" r="0.8" fill="#d4a030" stroke="none"/>' +
  '</svg>';
document.body.appendChild(fab);

// ── Overlay (persistentes Skelett; Panel-Inhalt wird bei jedem OEffnen neu gerendert) ──
var overlay = document.createElement('div');
overlay.id = 'omn-faq-overlay';
overlay.innerHTML = '<button id="omn-faq-close" aria-label="Close">✕</button><div id="omn-faq-panel"></div>';
document.body.appendChild(overlay);

var panelEl = document.getElementById('omn-faq-panel');
var closeBtnEl = document.getElementById('omn-faq-close');

function renderFaqPanel(lang) {
  var ui = UI_BY_LANG[lang] || UI_BY_LANG.de;
  var faq = FAQ_BY_LANG[lang] || FAQ_BY_LANG.de;
  closeBtnEl.setAttribute('aria-label', ui.close);

  var headerHtml = '<div class="faq-header">' +
    '<h2>' + ui.title + '</h2>' +
    '<p>' + ui.subtitle + '</p>' +
    '</div>' +
    '<input type="text" class="faq-search" id="omn-faq-search" placeholder="' + ui.placeholder + '">';

  var contentHtml = '';
  var num = 1;
  faq.forEach(function(cat) {
    contentHtml += '<div class="faq-cat" data-cat="' + cat.cat + '">' + cat.cat + '</div>';
    cat.items.forEach(function(item) {
      contentHtml += '<div class="faq-item" data-q="' + item.q.toLowerCase() + '" data-a="' + item.a.toLowerCase() + '">' +
        '<div class="faq-q"><span class="faq-num">' + num + '.</span> ' + item.q + '<span class="faq-chevron">▾</span></div>' +
        '<div class="faq-a">' + item.a + (item.link ? '<p class="faq-mehr"><a href="' + item.link + '">' + ui.mehr + ': ' + item.linkText + '</a></p>' : '') + '</div>' +
        '</div>';
      num++;
    });
  });

  var footerHtml = '<div class="faq-footer">' + ui.footerText +
    '<a href="#" class="faq-to-chat">' + ui.footerLink + '</a>' +
    '</div>';

  panelEl.innerHTML = headerHtml + contentHtml + footerHtml;
}

renderFaqPanel(getFaqLang());

// ── FAQPage strukturierte Daten (SEO) ────────────────────────────────────
// Das FAQ-Panel existiert (nur per CSS versteckt) bereits im DOM jeder Seite --
// die Fragen/Antworten sind also tatsaechlicher, aufklappbarer Seiteninhalt,
// wie von Google fuer FAQPage-Markup verlangt. Wird pro Sprache aus denselben
// FAQ_BY_LANG-Daten erzeugt statt dupliziert gepflegt.
function injectFaqSchema(lang) {
  var faq = FAQ_BY_LANG[lang] || FAQ_BY_LANG.de;
  var mainEntity = [];
  faq.forEach(function(cat) {
    cat.items.forEach(function(item) {
      mainEntity.push({
        '@type': 'Question',
        name: item.q,
        acceptedAnswer: { '@type': 'Answer', text: item.a }
      });
    });
  });
  var existing = document.getElementById('omn-faq-schema');
  if (existing) existing.remove();
  var script = document.createElement('script');
  script.type = 'application/ld+json';
  script.id = 'omn-faq-schema';
  script.textContent = JSON.stringify({ '@context': 'https://schema.org', '@type': 'FAQPage', mainEntity: mainEntity });
  document.head.appendChild(script);
}
injectFaqSchema(getFaqLang());

// ── Events ───────────────────────────────────────────────────────────────
// Schliessen an einer Stelle: Fenster zu, Seite wieder scrollbar, runder Knopf wieder „?“ (29.11.2026)
function faqZu() {
  overlay.classList.remove('open');
  document.body.classList.remove('u-no-scroll');
  fab.classList.remove('offen');
  fab.setAttribute('aria-expanded', 'false');
}

fab.addEventListener('click', function() {
  // Ist das FAQ schon offen, schliesst derselbe Knopf es wieder (Robby 29.11.2026, v. a. fuers Handy)
  if (overlay.classList.contains('open')) { faqZu(); return; }
  // Chat-Widget schliessen, falls offen -- beide teilen sich Bildschirmbereich
  // und z-index; nie beide gleichzeitig offen.
  var chatWidget = document.getElementById('omn-widget');
  if (chatWidget && chatWidget.classList.contains('omn-open')) {
    var chatFab = document.getElementById('omn-fab');
    if (chatFab) chatFab.click();   // sauberer Toggle-Weg (setzt isOpen zurueck)
  }
  renderFaqPanel(getFaqLang());
  overlay.classList.add('open');
  document.body.classList.add('u-no-scroll');
  fab.classList.add('offen');
  fab.setAttribute('aria-expanded', 'true');
  setTimeout(function() {
    var s = document.getElementById('omn-faq-search');
    if (s) s.focus();
  }, 200);
});

closeBtnEl.addEventListener('click', function() {
  faqZu();
});

overlay.addEventListener('click', function(e) {
  if (e.target === overlay) {
    faqZu();
  }
});

// Footer-Link "Frag den Wissensvermittler" -> FAQ zu, Chat auf. Delegiert, da
// der Link bei jedem Panel-Rebuild neu erzeugt wird (statt inline onclick --
// CSP script-src ohne 'unsafe-inline').
overlay.addEventListener('click', function(e) {
  if (!e.target.closest('.faq-to-chat')) return;
  e.preventDefault();
  faqZu();
  var chatFab = document.getElementById('omn-fab');
  if (chatFab) chatFab.click();
});

// Akkordeon (delegiert auf overlay, funktioniert unabhaengig vom Panel-Rebuild)
overlay.addEventListener('click', function(e) {
  var q = e.target.closest('.faq-q');
  if (!q) return;
  var item = q.parentElement;
  var wasOpen = item.classList.contains('open');
  overlay.querySelectorAll('.faq-item').forEach(function(i) { i.classList.remove('open'); });
  if (!wasOpen) item.classList.add('open');
});

// Suche (delegiert, da #omn-faq-search bei jedem OEffnen neu erzeugt wird)
overlay.addEventListener('input', function(e) {
  if (e.target.id !== 'omn-faq-search') return;
  var term = e.target.value.toLowerCase().trim();
  var items = overlay.querySelectorAll('.faq-item');
  var cats = overlay.querySelectorAll('.faq-cat');

  if (!term) {
    items.forEach(function(i) { i.classList.remove('hidden'); });
    cats.forEach(function(c) { c.classList.remove('faq-cat-hidden'); });
    return;
  }

  var visibleCats = {};
  items.forEach(function(i) {
    var qText = i.getAttribute('data-q') || '';
    var aText = i.getAttribute('data-a') || '';
    if (qText.indexOf(term) !== -1 || aText.indexOf(term) !== -1) {
      i.classList.remove('hidden');
      var prev = i.previousElementSibling;
      while (prev && !prev.classList.contains('faq-cat')) prev = prev.previousElementSibling;
      if (prev) visibleCats[prev.getAttribute('data-cat')] = true;
    } else {
      i.classList.add('hidden');
      i.classList.remove('open');
    }
  });

  cats.forEach(function(c) {
    c.classList.toggle('faq-cat-hidden', !visibleCats[c.getAttribute('data-cat')]);
  });
});

// ESC to close
document.addEventListener('keydown', function(e) {
  if (e.key === 'Escape' && overlay.classList.contains('open')) {
    faqZu();
  }
});

})();
