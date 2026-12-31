/* Messknotenübersicht, Schritt 1: Testknoten Hoherodskopf (dashboard_testknoten.html, omn/testknoten.py).
   Rechnung und Darstellung nach dem Prototyp von Nody (31.12.2026).
   wetter:   je Tag luft/rf/boden = [tiefster, höchster, Mittel, letzter Wert, Zahl der Stunden], bf = Bodenfeuchte im
             Modell, st = Regenmesser in mm (null = Lücke), r = 100 Radarzellen in 1/10 mm (0 = überall trocken)
   satellit: tage = Überflugtage, bilder = [Tag, Vegetationsindex oder null bei Schnee]; Bild n ab Zeile 75·n
   Tag 0 ist der 1. Januar 2026. CSP: keine style-Attribute im HTML, Größen und Farben setzt das Skript direkt. */
(function () {
  'use strict';
  const $ = id => document.getElementById(id);
  const wurzel = $('testknoten');
  const LETZTER = 363, EIGENE_ZELLE = 44;
  const LAENGEN = [[7, '7 Tage'], [30, '30 Tage'], [90, '90 Tage'], [365, 'Jahr']];
  const GROESSEN = [
    ['boden', 'Bodentemperatur', 'in 20 cm Tiefe', -15, 35, '°C', 1, 'echt'],
    ['luft', 'Lufttemperatur', 'in 2 m Höhe', -15, 35, '°C', 1, 'echt'],
    ['bf', 'Bodenfeuchte', '% der nutzbaren Feldkapazität, 10 bis 20 cm, unter Gras', 0, 130, '%', 0, 'Modell'],
    ['rf', 'Luftfeuchte', 'relativ, in 2 m Höhe', 0, 100, '%', 0, 'echt']
  ];
  let wetter = [], satellit = null, bilder = null, laenge = 30, ende = LETZTER;

  const grenze = (x, a, b) => Math.max(a, Math.min(b, x));
  const zahl = (x, n = 0) => x.toLocaleString('de-DE', { minimumFractionDigits: n, maximumFractionDigits: n });
  const tagtext = (d, monat) => new Date(2026, 0, 1 + d, 12).toLocaleDateString('de-DE', { day: 'numeric', month: monat });
  const datum = d => tagtext(d, 'long'), kurz = d => tagtext(d, 'short');
  const mehrzahl = (n, eins, viele) => `${n} ${n === 1 ? eins : viele}`;
  const regen = d => wetter[d].r ? wetter[d].r[EIGENE_ZELLE] / 10 : 0;
  const werte = (d, k) => k !== 'bf' ? wetter[d][k] : wetter[d].bf === null ? null : [wetter[d].bf, wetter[d].bf, 0, wetter[d].bf];

  /* ---------- Tiefste und höchste Werte ---------- */
  function zeigeWerte(tage) {
    const balken = [];
    $('werte').innerHTML = GROESSEN.map(([k, name, ort, von, bis, einheit, stellen, art]) => {
      const kopf = `<h3>${name}<span class="ku-m ${art === 'echt' ? 'echt' : 'modell'}">${art}</span><small>${ort}</small></h3>`;
      const gueltig = tage.filter(d => werte(d, k));
      if (!gueltig.length) return `<div class="ku-wert">${kopf}<div>keine Daten</div></div>`;
      let tief = gueltig[0], hoch = gueltig[0];
      for (const d of gueltig) {
        if (werte(d, k)[0] < werte(tief, k)[0]) tief = d;
        if (werte(d, k)[1] > werte(hoch, k)[1]) hoch = d;
      }
      const v = werte(tief, k)[0], w = werte(hoch, k)[1], zuletzt = werte(gueltig[gueltig.length - 1], k)[3];
      const prozent = x => 100 * grenze((x - von) / (bis - von), 0, 1);
      balken.push([prozent(v), prozent(w), prozent(zuletzt)]);
      return `<div class="ku-wert">${kopf}<div><div class="ku-zahlen">
        <div class="t"><b>${zahl(v, stellen)} ${einheit}</b><span class="klein">tiefster Wert, ${kurz(tief)}</span></div>
        <div class="h"><b>${zahl(w, stellen)} ${einheit}</b><span class="klein">höchster Wert, ${kurz(hoch)}</span></div></div>
        <div class="ku-spur"><i></i><u></u></div>
        <div class="ku-skala"><span>${von} ${einheit}</span><span>zuletzt ${zahl(zuletzt, stellen)} ${einheit}</span><span>${bis} ${einheit}</span></div></div></div>`;
    }).join('');
    $('werte').querySelectorAll('.ku-spur').forEach((spur, i) => {
      const [a, b, z] = balken[i];
      spur.children[0].style.left = a + '%';
      spur.children[0].style.width = (b - a) + '%';
      spur.children[1].style.left = z + '%';
    });
    const voll = tage.filter(d => wetter[d].luft && wetter[d].luft[4] === 24).length;
    $('luecke').textContent = voll < tage.length
      ? `Vollständige Stationsdaten liegen für ${voll} von ${tage.length} Tagen vor.` : 'Stationsdaten vollständig.';
  }

  /* ---------- Niederschlag ---------- */
  function zeigeRegen(tage) {
    const zellen = Array(100).fill(0);
    for (const d of tage) if (wetter[d].r) wetter[d].r.forEach((v, i) => { zellen[i] += v / 10; });
    const min = Math.min(...zellen), max = Math.max(...zellen, 0.1);
    $('raster').replaceChildren(...zellen.map((v, i) => {
      const t = max - min < 0.05 ? 0 : (v - min) / (max - min), feld = document.createElement('i');
      if (i === EIGENE_ZELLE) feld.className = 'ich';
      feld.title = zahl(v) + ' mm';
      feld.style.background = `rgb(${[[238, 28], [241, 78], [234, 120]].map(([a, b]) => Math.round(a + (b - a) * t))})`;
      return feld;
    }));
    $('rmin').textContent = zahl(min) + ' mm';
    $('rmax').textContent = zahl(max) + ' mm';

    let summe = 0, staerkster = tage[0], trocken = 0, folge = 0, laengste = 0, messer = 0, messerTage = 0;
    for (const d of tage) {
      const v = regen(d);
      summe += v;
      if (wetter[d].st !== null) { messer += wetter[d].st; messerTage++; }
      if (v > regen(staerkster)) staerkster = d;
      if (v < 1) { trocken++; laengste = Math.max(laengste, ++folge); } else folge = 0;
    }
    $('rsum').textContent = zahl(summe) + ' mm';
    $('rdl').innerHTML = `<dt>Stärkster Tag</dt><dd>${regen(staerkster) ? `${zahl(regen(staerkster), 1)} mm am ${kurz(staerkster)}` : 'kein Regen'}</dd>
      <dt>Tage unter 1 mm</dt><dd>${trocken} von ${tage.length}</dd>
      <dt>Längste Trockenphase</dt><dd>${mehrzahl(laengste, 'Tag', 'Tage')}</dd>
      <dt>Regenmesser</dt><dd>${messerTage ? zahl(messer) + ' mm' : 'keine Daten'}${messerTage < tage.length ? ` (${messerTage} von ${tage.length} Tagen)` : ''}</dd>`;

    const W = $('tage').clientWidth || 300, hoechster = Math.max(5, ...tage.map(regen)), b = W / tage.length;
    $('tage').innerHTML = `<path d="M0 104H${W}" stroke="var(--linie)"/>` + tage.map((d, i) => {
      const h = 96 * regen(d) / hoechster;
      return h ? `<rect x="${i * b}" y="${104 - h}" width="${Math.max(1, b * 0.78)}" height="${h}" fill="var(--tief)"/>` : '';
    }).join('') + `<text y="124">${kurz(tage[0])}</text><text x="${W}" y="124" text-anchor="end">${kurz(ende)}</text>`;
  }

  /* ---------- Satellit ---------- */
  function zeigeSatellit(anfang) {
    if (!satellit) return;
    const S = satellit, stift = $('sat').getContext('2d');
    let n = -1;
    S.bilder.forEach((b, i) => { if (b[0] <= ende) n = i; });
    stift.clearRect(0, 0, 960, 600);
    if (n < 0) {
      $('satdatum').textContent = 'Bis zu diesem Tag gibt es noch keine klare Aufnahme.';
      $('satdl').innerHTML = '';
    } else {
      const [d, index] = S.bilder[n], alter = ende - d;
      const seitdem = S.tage.filter(t => t > d && t <= ende).length;
      const fluege = S.tage.filter(t => t >= anfang && t <= ende).length;
      const klar = S.bilder.filter(b => b[0] >= anfang && b[0] <= ende).length;
      stift.imageSmoothingEnabled = false;
      stift.drawImage(bilder, 0, 75 * n, 120, 75, 0, 0, 960, 600);
      for (const [breite, farbe] of [[9, '#111'], [4, '#fff']]) {
        stift.lineWidth = breite;
        stift.strokeStyle = farbe;
        stift.strokeRect(59 * 8, 36 * 8, 24, 24);
      }
      $('satdatum').textContent = `Letztes klares Bild: ${datum(d)}` + (d < anfang ? ' (vor dem Zeitraum)' : '');
      $('satdl').innerHTML = `<dt>Vegetationsindex</dt><dd>${index === null ? 'keiner, Schnee' : zahl(index, 2)}</dd>
        <dt>Alter des Bildes</dt><dd>${mehrzahl(alter, 'Tag', 'Tage')}${seitdem ? `, seitdem ${mehrzahl(seitdem, 'Überflugtag', 'Überflugtage')} ohne klare Sicht` : ''}</dd>
        <dt>Im Zeitraum</dt><dd>${klar} von ${fluege} Überflugtagen klar</dd>`;
    }
    const W = $('ndvi').clientWidth || 300, x = d => 34 + (W - 42) * d / 364, y = v => 160 - 150 * v;
    const punkte = S.bilder.filter(b => b[1] !== null);
    $('ndvi').innerHTML = `<rect x="${x(anfang)}" y="6" width="${Math.max(3, x(ende) - x(anfang))}" height="154" fill="#e6dfcd"/>`
      + [0, 0.5, 1].map(v => `<path d="M34 ${y(v)}H${W - 8}" stroke="var(--linie)"/><text x="0" y="${y(v) + 5}">${zahl(v, 1)}</text>`).join('')
      + `<path d="M${punkte.map(b => x(b[0]) + ' ' + y(b[1])).join('L')}" fill="none" stroke="var(--akzent)" stroke-width="1.5" opacity=".5"/>`
      + punkte.map(b => `<circle cx="${x(b[0])}" cy="${y(b[1])}" r="3.5" fill="var(--akzent)"><title>${kurz(b[0])}: ${zahl(b[1], 2)}</title></circle>`).join('')
      + [[0, 'Jan.'], [90, 'April'], [181, 'Juli'], [273, 'Okt.']].map(([d, t]) => `<text x="${x(d)}" y="182">${t}</text>`).join('');
  }

  /* ---------- Pflanzen: erfundenes Beispiel, Zeichnungen aus dem Prototyp ---------- */
  const gemaeht = d => [165, 247].some(m => d >= m && d < m + 14);
  const PFLANZEN = [   // stand(Tag) = [Zustand, Trefferwert]; ab 0,8 wird die Art genannt
    { name: 'Rotbuche', art: 'Fagus sylvatica', grob: 'Laubbaum, Art unklar', partner: 'Ektomykorrhiza',
      stand: d => d < 112 || d > 318 ? ['kahl', 0.38] : d < 130 ? ['Blattaustrieb', 0.83] : d < 283 ? ['voll belaubt', 0.94] : ['Herbstfärbung', 0.88] },
    { name: 'Wiesen-Knäuelgras', art: 'Dactylis glomerata', grob: 'Süßgras, Art unklar', partner: 'arbuskuläre Mykorrhiza',
      stand: d => gemaeht(d) ? ['frisch gemäht', 0.22] : d > 138 && d < 166 ? ['blüht', 0.86] : ['nur Blätter', 0.44] },
    { name: 'Rotklee', art: 'Trifolium pratense', grob: 'Klee, Art unklar', partner: 'arbuskuläre Mykorrhiza',
      stand: d => gemaeht(d) ? ['frisch gemäht', 0.35] : (d > 146 && d < 166) || (d > 192 && d < 248) ? ['blüht', 0.96]
        : d < 75 || d > 320 ? ['Winterblätter', 0.58] : ['nur Blätter', 0.74] }
  ];
  const ERDE = '<path d="M0 184Q150 176 300 184V210H0Z" fill="#6b4b33"/>';

  function zeichneBuche(zustand) {
    const farbe = zustand === 'Herbstfärbung' ? '#c8742c' : zustand === 'Blattaustrieb' ? '#a5cc62' : '#3f8038';
    return '<path d="M20 190Q120 120 270 44M96 137Q110 90 150 60M150 105Q200 110 236 134" stroke="#6b5a4a" stroke-width="6" fill="none"/>'
      + [[92, 140, -60], [128, 82, -30], [150, 60, 10], [168, 98, -70], [200, 117, 60], [236, 134, 40], [225, 70, -20], [268, 46, 20]].map(([x, y, a]) =>
        zustand === 'kahl' ? `<path d="M${x} ${y}q10-10 20-12q-8 10-16 16z" fill="#8a5a34"/>`
          : `<g transform="translate(${x} ${y}) rotate(${a})"><path d="M0 0Q-24-28 0-64Q24-28 0 0Z" fill="${farbe}"/><path d="M0 0V-58M0-14l12-10M0-14l-12-10M0-30l11-9M0-30l-11-9" stroke="#ffffff66" stroke-width="1.6" fill="none"/></g>`).join('');
  }
  function zeichneGras(zustand) {
    return [...Array(15)].map((_, k) => `<path d="M${132 + k * 3} 186Q${100 + k * 8} 110 ${50 + k * 15} ${74 + Math.abs(7 - k) * 7}" stroke="${k % 2 ? '#4f8a3c' : '#6aa14c'}" stroke-width="4" fill="none"/>`).join('')
      + (zustand === 'blüht' ? '<path d="M152 186Q156 90 160 30" stroke="#7d9a4c" stroke-width="3.5" fill="none"/>'
        + [[160, 34], [168, 50], [150, 62], [176, 76], [150, 86]].map(([x, y]) => `<ellipse cx="${x}" cy="${y}" rx="12" ry="8" fill="#a68fb0"/>`).join('') : '') + ERDE;
  }
  function zeichneKlee(zustand) {
    const blatt = zustand === 'Winterblätter' ? '#73875a' : '#4d9142';
    return [[80, 110], [150, 70], [222, 104]].map(([x, y]) =>
      `<path d="M150 186Q${(x + 150) / 2} ${y + 50} ${x} ${y}" stroke="#4f8a3c" stroke-width="4" fill="none"/>`
      + [-52, 0, 52].map(a => `<g transform="translate(${x} ${y + 26}) rotate(${a})"><ellipse cy="-26" rx="13" ry="22" fill="${blatt}"/><path d="M-9-28l9-8l9 8" stroke="#dcebc8" stroke-width="3" fill="none"/></g>`).join('')
      + (zustand === 'blüht' ? `<circle cx="${x}" cy="${y - 28}" r="19" fill="#c8508c"/><circle cx="${x - 5}" cy="${y - 34}" r="9" fill="#e07fb0"/>` : '')).join('') + ERDE;
  }
  function zeichne(i, zustand) {
    if (i === 0) return zeichneBuche(zustand);
    if (zustand === 'frisch gemäht') return [...Array(26)].map((_, k) => `<path d="M${14 + k * 11} 186l${k % 3 - 1}-${12 + k % 4 * 4}" stroke="#a8a25a" stroke-width="4"/>`).join('') + ERDE;
    return i === 1 ? zeichneGras(zustand) : zeichneKlee(zustand);
  }
  function zeigePflanzen() {
    const runde = Math.floor(ende / 28) * 28;
    $('runde').textContent = `Letzte Fotorunde: ${datum(runde)}`;
    $('pf').innerHTML = PFLANZEN.map((p, i) => {
      const [zustand, treffer] = p.stand(runde), sicher = treffer >= 0.8;
      return `<article><svg viewBox="0 0 300 210" preserveAspectRatio="xMidYMid slice" role="img" aria-label="${sicher ? p.name : p.grob}, ${zustand}">${zeichne(i, zustand)}</svg>
        <h3>${sicher ? p.name : p.grob}</h3><p>${sicher ? `<i lang="la">${p.art}</i>` : 'Vorschlag zu unsicher'}</p>
        <p class="klein">${sicher ? 'vermutet' : 'unbestimmt'} · ${zustand}</p><p class="ku-partner">${sicher ? p.partner : 'Pilzpartner offen'}</p></article>`;
    }).join('');
  }

  /* ---------- Bedienung ---------- */
  function zeige() {
    if (!wetter.length) return;
    const anfang = Math.max(0, ende - laenge + 1), tage = Array.from({ length: ende - anfang + 1 }, (_, i) => anfang + i);
    $('spanne').textContent = `${datum(anfang)} bis ${datum(ende)}`;
    $('vor').disabled = anfang === 0;
    $('nach').disabled = ende === LETZTER;
    $('zeit').querySelectorAll('button').forEach(b => b.setAttribute('aria-pressed', String(+b.dataset.l === laenge)));
    zeigeWerte(tage);
    zeigeRegen(tage);
    zeigeSatellit(anfang);
    zeigePflanzen();
  }
  $('zeit').innerHTML = LAENGEN.map(([l, n]) => `<button type="button" data-l="${l}">${n}</button>`).join('');
  $('zeit').addEventListener('click', e => {
    const knopf = e.target.closest('button');
    if (!knopf) return;
    laenge = +knopf.dataset.l;
    ende = Math.min(LETZTER, Math.max(ende, laenge - 1));
    zeige();
  });
  $('vor').addEventListener('click', () => { ende = Math.max(Math.min(laenge - 1, LETZTER), ende - laenge); zeige(); });
  $('nach').addEventListener('click', () => { ende = Math.min(LETZTER, ende + laenge); zeige(); });

  const holeJson = adresse => fetch(adresse, { credentials: 'same-origin' }).then(r => { if (!r.ok) throw new Error(r.status); return r.json(); });
  const holeBild = adresse => new Promise((ok, fehler) => { const b = new Image(); b.onload = () => ok(b); b.onerror = fehler; b.src = adresse; });
  holeJson(wurzel.dataset.wetter).then(j => { wetter = j; zeige(); })
    .catch(() => { $('werte').textContent = 'Die Wetterdaten konnten nicht geladen werden. Bitte die Seite neu laden.'; });
  Promise.all([holeJson(wurzel.dataset.satellit), holeBild(wurzel.dataset.bilder)]).then(([j, b]) => { satellit = j; bilder = b; zeige(); })
    .catch(() => { $('satdatum').textContent = 'Die Satellitenbilder konnten nicht geladen werden. Bitte die Seite neu laden.'; });

  let breite = 0;
  new ResizeObserver(e => { const w = e[0].contentRect.width; if (w !== breite) { breite = w; zeige(); } }).observe($('tage'));
})();
