/* Landingpage „Entdeckungsreise“ (site/landing.html), 26.12.2026. Vorlage: OpenMycoNet_Landingpage_DE.html (Robby).
 * Zeichenfunktionen wie in der Vorlage, Kapitelsteuerung hier einmal gemeinsam statt je Kapitel.
 * Texte kommen übersetzt aus omn/daten/seiten/landing.json (Schlüssel js_…, Attribut data-texte).
 * CSP: keine style-Attribute im erzeugten HTML, nur element.style.
 */
(function () {
  'use strict';
  const wurzel = document.getElementById('inhalt');
  const T = JSON.parse(wurzel.dataset.texte);
  const kopf = document.querySelector('header');
  const ruhig = matchMedia('(prefers-reduced-motion: reduce)');
  const zahl = v => String(v).replace('.', T.dezimal);

  // Alte Sprungmarken der bisherigen Startseite (/#fragen …) gehören jetzt zu /startseite.
  // /#anmelden, /#spenden usw. übernimmt weiter kombi-rahmen.js.
  const FACH_MARKEN = ['dahinter', 'fragen', 'leitsatz', 'mitwirken', 'natur', 'neues', 'stand', 'unterstuetzer',
    'vorgehen', 'vorschau', 'warum', 'wissen'];
  if (FACH_MARKEN.includes(location.hash.slice(1))) {
    location.replace(wurzel.dataset.fachstart + location.search + location.hash);
    return;
  }

  /* Ein Kapitel: Bild bleibt stehen, die Textabschnitte (Szenen) schalten es beim Scrollen um.
     attr = data-Attribut der Umschaltknöpfe und Sprunglinks, waehlen(i) zeigt Bild/Diagramm der Szene i,
     messen() passt Zeichenflächen an, aus() hält Animationen an. */
  function kapitel(id, attr, { waehlen, messen, aus }) {
    const k = document.getElementById(id);
    const bild = k.querySelector('.chapter-visual');
    const szenen = [...k.querySelectorAll('.scene')];
    const leiste = k.querySelector('.scene-tabs');
    const knoepfe = [...k.querySelectorAll('.scene-tabs button')];
    let gewaehlt = -1, wartet = false;

    function groesse() {
      k.style.setProperty('--header', Math.round(kopf.getBoundingClientRect().height) + 'px');
      // Höhe der Umschaltknöpfe (bei langen Übersetzungen zweizeilig): Diagramme beginnen darunter
      if (!k.hidden && leiste) k.style.setProperty('--leiste', leiste.offsetHeight + 'px');
      if (!k.hidden && messen) messen();
    }
    function waehle(i) {
      if (gewaehlt === i) return;
      gewaehlt = i;
      knoepfe.forEach((b, j) => j === i ? b.setAttribute('aria-current', 'step') : b.removeAttribute('aria-current'));
      waehlen(i);
      groesse();
      requestAnimationFrame(groesse);
    }
    function pruefe() {
      wartet = false;
      if (k.hidden) return;
      const unten = bild.getBoundingClientRect().bottom;
      const linie = innerWidth <= 800 ? unten + (innerHeight - unten) * .38 : innerHeight * .54;
      let i = szenen.findIndex(s => { const b = s.getBoundingClientRect(); return b.top <= linie && b.bottom > linie; });
      if (i < 0) i = szenen[0].getBoundingClientRect().top > linie ? 0 : szenen.length - 1;
      waehle(i);
    }
    function plane() { if (!wartet) { wartet = true; requestAnimationFrame(pruefe); } }

    k.querySelectorAll('[data-' + attr + ']').forEach(a => a.addEventListener('click', e => {
      e.preventDefault();
      const i = Number(a.getAttribute('data-' + attr));
      szenen[i].scrollIntoView({ behavior: ruhig.matches ? 'auto' : 'smooth', block: 'start' });
      waehle(i);
    }));
    window.addEventListener('scroll', plane, { passive: true });
    window.addEventListener('resize', () => { groesse(); plane(); });
    k.querySelectorAll('.chapter-visual img').forEach(b => b.addEventListener('load', groesse));
    new ResizeObserver(groesse).observe(bild);

    return {
      k,
      zeigen() { gewaehlt = -1; waehle(0); requestAnimationFrame(() => { groesse(); pruefe(); }); },
      aus() { if (aus) aus(); },
    };
  }

  /* Einstieg: gezeichneter Wald mit Lichtimpulsen */
  (() => {
    const cv=document.querySelector('.hero canvas'),knopf=document.querySelector('.hero button'),ctx=cv.getContext('2d'),bg=document.createElement('canvas'),c=bg.getContext('2d')
    let seed=29,R=()=>((seed=seed*16807%2147483647)/2147483647),paths=[],paused=matchMedia('(prefers-reduced-motion: reduce)').matches,time=0
    function draw(){
    if(!cv.clientWidth||!cv.clientHeight)return;
    seed=29;paths=[]
    let w=bg.width=cv.width=Math.round(cv.clientWidth*600/cv.clientHeight),x=w*(innerWidth<=800?.52:.74)
    bg.height=cv.height=600
    let sky=c.createRadialGradient(x,130,0,x,165,490)
    ;['#fff6b8','#aec58c','#518578','#1b5148','#092b29'].forEach((a,i)=>sky.addColorStop(i/4,a))
    c.fillStyle=sky;c.fillRect(0,0,w,600)
    function line(a,b,u,v,t,col){c.beginPath();c.moveTo(a,b);c.lineTo(u,v);c.lineWidth=t;c.strokeStyle=col;c.stroke()}
    for(let l=0;l<4;l++){
    for(let a=-40;a<w+80;a+=18+l*19+R()*54){
    let t=4+R()*9+l*l*4;if(Math.abs(a-x)<60+l*26)continue
    let col=['#426a5433','#31624e65','#184940ac','#10362fee'][l],b=a+R()*70-35
    line(a,380,b,-10,t,col)
    for(let i=0;i<8;i++){let y=R()*255;line(b+(a-b)*y/390,y,b+(R()-.5)*220,y-90,t*.18,col)}
    }
    for(let i=0;i<w*2;i++){let a=R()*w,y=300+l*16+35*Math.sin(a/93+l)+R()*42;c.fillStyle=['#7b995c','#50794e','#325e42','#173e31'][l];c.beginPath();c.arc(a,y,R()*19,0,7);c.fill()}
    }
    c.fillStyle='#082925';c.fillRect(0,368,w,240)
    function thread(a,b,ang,len,k){
    let p=new Path2D();p.moveTo(a,b)
    for(let i=0;i<len;i++){ang+=(R()-.5)*.33; a+=Math.cos(ang)*4;b+=Math.sin(ang)*3;if(b<380&&Math.sin(ang)<0)ang=-ang;p.lineTo(a,b)
    if(k&&i%11==7)thread(a,b,ang+(R()>.5?1:-1)*.68,len*.38,k-1)}
    c.lineWidth=.42+k*.49;c.strokeStyle=['#6bad9066','#a8cca688','#c5dcabbf'][k];c.stroke(p);if(k==2)paths.push(p)}
    for(let i=0;i<9;i++)thread(x,372,i*.39,95,2)
    for(let i=0;i<w*4;i++){let a=R()*w,b=364+9*Math.sin(a/55)+R()*17;line(a,b,a+R()*13-6,b-R()*26,1+R()*3,['#446941','#8f9c48','#274b32','#a6b55e'][i%4])}
    function mushroom(a,b,s,r){
    c.save();c.translate(a,b);c.rotate(r);c.scale(s,s)
    function path(d,col){c.fillStyle=col;c.fill(new Path2D(d))}
    let stem=c.createLinearGradient(-18,0,17,0);['#997549','#fff4ba','#c89860'].forEach((v,i)=>stem.addColorStop(i/2,v))
    path('M-16 0 Q4 -68 -8 -125 L10 -125 Q8 -60 22 0Z',stem)
    path('M-104 -115 Q-18 -62 104 -115 Q0 -165 -104 -115','#ffe6ab')
    for(let i=-95;i<96;i+=5)line(i,-115,i*.13,-98,1,'#b67b4988')
    let cap=c.createRadialGradient(-28,-187,0,0,-160,105);['#ffe29b','#e89d45','#924321'].forEach((v,i)=>cap.addColorStop(i/2,v))
    path('M-105 -115 C-62 -212 28 -218 105 -115 Q80 -103 22 -111 Q-42 -125 -105 -115',cap)
    c.restore()}
    mushroom(x,368,1,-.12);mushroom(x+64,367,.59,.22)
    for(let i=0;i<w;i++){let a=R()*w,b=R()*600;c.fillStyle='rgba(255,244,170,'+R()*.65+')';c.beginPath();c.arc(a,b,R()*1.7,0,7);c.fill()}
    paint()}
    function paint(){if(!cv.clientWidth||!cv.clientHeight||!bg.width||!bg.height)return;ctx.drawImage(bg,0,0);ctx.save();ctx.lineCap='round';ctx.shadowColor='#ffd766';ctx.shadowBlur=11
    paths.forEach((p,i)=>{ctx.setLineDash([12,600]);ctx.lineDashOffset=-((time+i*171)%612);ctx.strokeStyle='#ffec9f';ctx.lineWidth=3;ctx.stroke(p)});ctx.restore()}
    let last=0,raf=0;
    // Läuft nur, solange der Einstieg sichtbar und die Bewegung an ist (der ResizeObserver meldet beides: verdeckt = Größe 0)
    function loop(t){raf=0;if(paused||!cv.clientHeight)return;if(t-last>33){time+=Math.min(70,t-last)*.052;last=t;paint()}raf=requestAnimationFrame(loop)}
    function starte(){if(!raf&&!paused&&cv.clientHeight)raf=requestAnimationFrame(loop)}
    function label(){knopf.textContent=paused?T.impulse_start:T.impulse_stopp}
    knopf.onclick=()=>{paused=!paused;label();starte()};label();new ResizeObserver(()=>{draw();starte()}).observe(cv)
  })();

  /* Kapitel 1: Kamerafahrt durch ein Bild */
  const k1 = (() => {
    const chapter = document.getElementById('chapter'), visual = chapter.querySelector('.chapter-visual');
    const img = chapter.querySelector('img');
    let szene = 0;
    return kapitel('chapter', 'scene', {
      waehlen(i) {
        szene = i;
        chapter.querySelector('#visual-title').textContent = T['k1_titel_' + i];
        chapter.querySelector('#visual-detail').textContent = T['k1_detail_' + i];
      },
      messen() {
        if (!img.naturalWidth) return;
        const w=visual.clientWidth,h=visual.clientHeight;
        const ratio=img.naturalWidth/img.naturalHeight;
        const baseW=Math.max(w,h*ratio),baseH=baseW/ratio;
        const mobile=innerWidth<=800;
        const scales=mobile?[2.20,1.35,2.25]:[2.26,1.34,2.35];
        const s=scales[Math.max(0,szene)];
        const hs=baseH*s,ws=baseW*s;
        const targetY=[.18,.59,.63][Math.max(szene,0)],targetX=[.73,.65,.72][Math.max(szene,0)];
        const tx=Math.min(0,Math.max(w-ws,w*.50-ws*targetX)),ty=Math.min(0,Math.max(h-hs,h*.50-hs*targetY));
        img.style.width=baseW+'px';img.style.height=baseH+'px';img.style.minHeight='0';img.style.transformOrigin='0 0';img.style.transform='translate('+tx+'px,'+ty+'px) scale('+s+')';
      },
    });
  })();

  /* Kapitel 2: Stoffaustausch */
  const k2 = (() => {
    const chapter = document.getElementById('chapter2'), visual = chapter.querySelector('.exchange-visual');
    const img = chapter.querySelector('img'), canvas = chapter.querySelector('canvas'), ctx = canvas.getContext('2d');
    const motion = chapter.querySelector('.motion-control');
    let selected = 0, paused = ruhig.matches, last = 0, elapsed = 0, raf = 0;
    const curves={"blue":[[[0.80,0.42],[0.59,0.42],[0.54,0.56],[0.29,0.47]],[[0.80,0.75],[0.62,0.66],[0.49,0.68],[0.26,0.61]]],"gold":[[[0.27,0.13],[0.25,0.23],[0.23,0.30],[0.23,0.46]],[[0.23,0.46],[0.37,0.50],[0.50,0.49],[0.76,0.57]],[[0.23,0.60],[0.44,0.65],[0.55,0.69],[0.76,0.75]]]};
    function mapPoint(p){const w=canvas.width,h=canvas.height,ratio=img.naturalWidth/img.naturalHeight,bw=Math.max(w,h*ratio),bh=bw/ratio;return [p[0]*bw+(w-bw)/2,p[1]*bh+(h-bh)/2]}
    function interp(points,t){const p=points.map(mapPoint),u=1-t;return [u*u*u*p[0][0]+3*u*u*t*p[1][0]+3*u*t*t*p[2][0]+t*t*t*p[3][0],u*u*u*p[0][1]+3*u*u*t*p[1][1]+3*u*t*t*p[2][1]+t*t*t*p[3][1]]}
    function trace(points,color){const p=points.map(mapPoint),d=Math.min(devicePixelRatio||1,2);
    ctx.save();ctx.lineCap='round';ctx.lineJoin='round';ctx.strokeStyle='#11231bd6';ctx.lineWidth=7*d;ctx.beginPath();ctx.moveTo(...p[0]);ctx.bezierCurveTo(...p[1],...p[2],...p[3]);ctx.stroke();
    ctx.strokeStyle=color;ctx.lineWidth=2.7*d;ctx.shadowColor=color;ctx.shadowBlur=6*d;ctx.stroke();ctx.shadowBlur=0;
    let a=interp(points,.96),b=interp(points,1),ang=Math.atan2(b[1]-a[1],b[0]-a[0]),r=10*d;ctx.fillStyle=color;ctx.beginPath();ctx.moveTo(...b);ctx.lineTo(b[0]-r*Math.cos(ang-.5),b[1]-r*Math.sin(ang-.5));ctx.lineTo(b[0]-r*Math.cos(ang+.5),b[1]-r*Math.sin(ang+.5));ctx.closePath();ctx.fill();
    for(let i=0;i<4;i++){let t=(elapsed*.00024+i/4)%1,t2=t*.94+.02,xy=interp(points,t2);ctx.beginPath();ctx.fillStyle=color;ctx.shadowColor=color;ctx.shadowBlur=13*d;ctx.arc(xy[0],xy[1],4*d,0,Math.PI*2);ctx.fill();ctx.shadowBlur=0;ctx.beginPath();ctx.fillStyle='#f9fff3';ctx.arc(xy[0],xy[1],1.6*d,0,6.283);ctx.fill()}ctx.restore()}
    function draw(){if(chapter.hidden||!img.naturalWidth||!canvas.width||!canvas.height)return;ctx.clearRect(0,0,canvas.width,canvas.height);if(selected===1)curves.blue.forEach(p=>trace(p,'#80e2e8'));if(selected===2)curves.gold.forEach(p=>trace(p,'#fbd27c'));}
    function loop(now){raf=0;if(chapter.hidden||paused||selected===0)return;if(last)elapsed+=Math.min(now-last,100);last=now;draw();raf=requestAnimationFrame(loop)}
    function syncMotion(){motion.textContent=paused?T.bewegung_start:T.bewegung_stopp;if(raf)cancelAnimationFrame(raf);raf=0;last=0;if(!paused&&!chapter.hidden&&selected>0)raf=requestAnimationFrame(loop);else draw()}
    motion.addEventListener('click', () => { paused = !paused; syncMotion(); });
    return kapitel('chapter2', 'exchange', {
      waehlen(i) {
        selected = i;
        chapter.querySelector('#exchange-title').textContent = T['k2_titel_' + i];
        chapter.querySelector('#exchange-detail').textContent = T['k2_detail_' + i];
        motion.hidden = i === 0;
        syncMotion();
      },
      messen() {
        const d = Math.min(devicePixelRatio || 1, 2), w = Math.round(visual.clientWidth * d), h = Math.round(visual.clientHeight * d);
        if (!w || !h) return;
        if (canvas.width !== w || canvas.height !== h) { canvas.width = w; canvas.height = h; }
        draw();
      },
      aus() { if (raf) cancelAnimationFrame(raf); raf = 0; },
    });
  })();

  /* Vertiefung zu Kapitel 2: Ektomykorrhiza und arbuskuläre Mykorrhiza */
  (() => {
    const dialog=document.querySelector('#myco-compare'),cv=dialog.querySelector('canvas'),ctx=cv.getContext('2d'),trigger=document.querySelector('#chapter2 .compare-trigger'),tabs=[...dialog.querySelectorAll('[data-form]')];
    const root='#b4c593',soil='#173a31',fungus='#ffe099',membrane='#73d7d1';
    function line(points,color,width){ctx.beginPath();ctx.moveTo(...points[0]);points.slice(1).forEach(p=>ctx.lineTo(...p));ctx.strokeStyle=color;ctx.lineWidth=width;ctx.lineCap='round';ctx.lineJoin='round';ctx.stroke()}
    function cell(x,y,w,h){ctx.beginPath();ctx.roundRect(x,y,w,h,7);ctx.fillStyle='#74885e';ctx.fill();ctx.strokeStyle=root;ctx.lineWidth=2;ctx.stroke();ctx.beginPath();ctx.ellipse(x+w*.76,y+h*.70,5,4,0,0,6.283);ctx.fillStyle='#d2dbb08c';ctx.fill()}
    function textAt(s,x,y,col='#e4efd7',sz=12){ctx.fillStyle=col;ctx.font=sz+'px system-ui';ctx.fillText(s,x,y)}
    function branch(x,y,ang,len,depth){let ex=x+Math.sin(ang)*len,ey=y-Math.cos(ang)*len;line([[x,y],[ex,ey]],membrane,depth?5:3.6);line([[x,y],[ex,ey]],fungus,depth?2.3:1.4);if(depth){branch(ex,ey,ang-.48,len*.65,depth-1);branch(ex,ey,ang+.48,len*.65,depth-1)}}
    function draw(mode){
     ctx.setTransform(2,0,0,2,0,0);ctx.clearRect(0,0,520,340);ctx.fillStyle=soil;ctx.fillRect(0,0,520,340);
     let rnd=7;function r(){rnd=rnd*16807%2147483647;return rnd/2147483647}
     for(let i=0;i<180;i++){ctx.beginPath();ctx.arc(r()*520,r()*340,.3+r()*1.7,0,6.283);ctx.fillStyle='rgba(190,205,158,'+(.03+r()*.11)+')';ctx.fill()}
     textAt(T.v_boden,18,24,'#cfe0c7',13);
     ctx.fillStyle='#344d37';ctx.beginPath();ctx.roundRect(45,105,430,208,14);ctx.fill();ctx.strokeStyle='#a1b47e';ctx.lineWidth=2;ctx.stroke();
     const xs=[49,155,261,367],ys=[109,174,239];ys.forEach((y,j)=>xs.forEach((x,i)=>cell(x,y,101,60)));
     if(mode==='am')textAt(T.v_gewebe,53,332,'#d7e3cf',13);
     if(mode==='ecm'){
      ctx.strokeStyle='#a68141';ctx.lineWidth=13;ctx.beginPath();ctx.roundRect(40,100,440,217,18);ctx.stroke();ctx.strokeStyle=fungus;ctx.lineWidth=7;ctx.stroke();
      for(let i=0;i<4;i++){let x=74+i*114;line([[x-36,41],[x-10,63],[x,83],[x,99]],fungus,2);line([[x-10,63],[x+15,41],[x+29,37]],fungus,1.3)}
      for(let i=1;i<4;i++){let x=151+i*106-106;line([[x,103],[x,171],[x+40,171]],fungus,3);line([[x,144],[x-2,170],[x-36,170]],fungus,2.4)}
      for(let i=0;i<4;i++){let x=67+i*106;line([[x,316],[x-8,322],[x-14,337]],fungus,1.7)}
      ctx.textAlign='right';textAt(T.v_mantel,403,86,fungus,12);ctx.textAlign='left';line([[380,90],[380,100]],fungus,1);

     } else {
      line([[104,37],[128,57],[123,85],[130,104],[128,134],[132,170],[195,172],[195,224]],fungus,3.2);
      line([[123,85],[79,65],[51,72]],fungus,1.4);line([[128,57],[161,43],[172,27]],fungus,1.4);
      line([[132,170],[298,171],[300,224]],fungus,2.4);
      branch(195,225,0,17,3);branch(300,225,0,17,3);
      textAt(T.v_arbuskeln,264,160,fungus,12);line([[306,163],[306,180]],fungus,1);
     }
    }
    function select(mode){
     tabs.forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.form===mode)));
     dialog.querySelector('h3').textContent=T['v_'+mode+'_titel'];
     dialog.querySelector('.form-explanation').textContent=T['v_'+mode+'_text'];
     dialog.querySelector('.form-example').innerHTML='<strong>'+T.v_beispiele+'</strong> '+T['v_'+mode+'_beispiele'];
     dialog.querySelector('.compare-legend').innerHTML='<div><span class="swatch swatch-wurzel"></span>'+T.v_wurzelzellen+'</div><div><span class="swatch swatch-pilz"></span>'+T.v_pilzfaeden+'</div>'+(mode==='ecm'?'':'<div><span class="swatch swatch-membran"></span>'+T.v_membran+'</div>');
     cv.setAttribute('aria-label',T['v_'+mode+'_aria']);draw(mode);
    }
    trigger.addEventListener('click',()=>{select('ecm');dialog.showModal()});
    tabs.forEach(b=>b.addEventListener('click',()=>select(b.dataset.form)));
    dialog.querySelectorAll('.close-compare,.return-compare').forEach(b=>b.addEventListener('click',()=>dialog.close()));
    dialog.addEventListener('close',()=>trigger.focus());
  })();

  /* Kapitel 3: Elektroden und Messkurve */
  const k3 = (() => {
    const chapter = document.getElementById('chapter3'), visual = chapter.querySelector('.measure-visual');
    const photo = chapter.querySelector('.measure-photo'), img = photo.querySelector('img');
    const panel = chapter.querySelector('.plot-panel'), canvas = panel.querySelector('canvas'), ctx = canvas.getContext('2d');
    const control = panel.querySelector('.plot-control');
    let progress = 1, playing = false, raf = 0, last = 0;
    const N=360,values=Array.from({length:N},(_,i)=>{let x=i/(N-1);return .045*Math.sin(x*165)+.025*Math.cos(x*243)+.56*Math.exp(-((x-.30)**2)/.0017)-.16*Math.exp(-((x-.39)**2)/.002)+.8*Math.exp(-((x-.71)**2)/.0012)-.08*Math.sin(x*10)});
    function positionTags(){if(!img.naturalWidth||chapter.hidden)return;let w=photo.clientWidth,h=photo.clientHeight,r=img.naturalWidth/img.naturalHeight,bw=Math.max(w,h*r),bh=bw/r;[[.235,.60,'#electrode-a'],[.754,.61,'#electrode-b']].forEach(([x,y,id])=>{let tag=photo.querySelector(id);let rand=tag.offsetWidth/2+6;tag.style.visibility='visible';tag.style.left=Math.max(rand,Math.min(w-rand,x*bw+(w-bw)/2))+'px';tag.style.top=Math.max(64,Math.min(h-Math.max(50,chapter.querySelector('.visual-caption').offsetHeight+18),y*bh+(h-bh)/2))+'px'})}
    function draw(){if(chapter.hidden||panel.hidden||!canvas.clientWidth||!canvas.clientHeight)return;let d=Math.min(devicePixelRatio||1,2),w=canvas.clientWidth,h=canvas.clientHeight;if(canvas.width!==Math.round(w*d)||canvas.height!==Math.round(h*d)){canvas.width=Math.round(w*d);canvas.height=Math.round(h*d)}ctx.setTransform(d,0,0,d,0,0);ctx.clearRect(0,0,w,h);
    let left=38,right=11,top=11,bottom=20,pw=w-left-right,ph=h-top-bottom;if(pw<=0||ph<=0)return;let xx=i=>left+pw*i/(N-1),yy=v=>top+ph*(1-v)/2;
    ctx.font='11px system-ui';ctx.textAlign='right';ctx.textBaseline='middle';ctx.fillStyle='#bad0b1';ctx.strokeStyle='#7fa78a44';ctx.lineWidth=1;
    for(let v of [-1,0,1]){let y=yy(v);ctx.beginPath();ctx.moveTo(left,y);ctx.lineTo(w-right,y);ctx.stroke();ctx.fillText(String(v),left-5,y)}
    ctx.textAlign='left';ctx.fillText('mV',3,top);ctx.textBaseline='bottom';ctx.fillText('0',left,h);ctx.textAlign='right';ctx.fillText('60 s',w-right,h);ctx.textAlign='center';[15,30,45].forEach((t,i)=>ctx.fillText(String(t),left+pw*(i+1)/4,h));
    for(let f of [.25,.5,.75,1]){let x=left+pw*f;ctx.beginPath();ctx.moveTo(x,top);ctx.lineTo(x,top+ph);ctx.stroke()}
    let end=Math.max(2,Math.min(N,Math.round(progress*N)));ctx.beginPath();for(let i=0;i<end;i++){let x=xx(i),y=yy(values[i]);i?ctx.lineTo(x,y):ctx.moveTo(x,y)}ctx.strokeStyle='#dceca9';ctx.lineWidth=2;ctx.lineJoin='round';ctx.stroke();ctx.beginPath();ctx.arc(xx(end-1),yy(values[end-1]),3,0,6.283);ctx.fillStyle='#dceca9';ctx.fill();
    }
    function syncControl(){control.textContent=playing?T.kurve_stopp:progress>=1?T.kurve_neu:T.kurve_weiter}
    function stop(){if(raf)cancelAnimationFrame(raf);raf=0;playing=false;last=0;syncControl()}
    function loop(now){raf=0;if(!playing||chapter.hidden||panel.hidden)return;if(last)progress=Math.min(1,progress+(now-last)/6000);last=now;draw();if(progress>=1){stop();return}raf=requestAnimationFrame(loop)}
    control.addEventListener('click',()=>{if(playing){stop();return}if(progress>=1)progress=0;playing=true;last=0;syncControl();raf=requestAnimationFrame(loop)});
    new ResizeObserver(() => { positionTags(); draw(); }).observe(photo);
    return kapitel('chapter3', 'measure', {
      waehlen(i) {
        stop();
        progress = 1;
        chapter.querySelector('#measure-title').textContent = T['k3_titel_' + i];
        chapter.querySelector('#measure-detail').textContent = T['k3_detail_' + i];
        panel.hidden = i === 0;
        visual.classList.toggle('show-plot', i > 0);
        photo.querySelectorAll('.electrode-tag').forEach(t => { t.hidden = i === 0; });
        syncControl();
      },
      messen() { positionTags(); draw(); },
      aus: stop,
    });
  })();

  /* Kapitel 4: Kurvenexperiment, Zusatzmessungen, Labor und Feld */
  const k4 = (() => {
    const chapter = document.getElementById('chapter4'), context = chapter.querySelector('.context-panel');
    const flaechen = ['.rain-photo', '.experiment-panel', '.context-panel', '.field-panel'].map(s => chapter.querySelector(s));
    const curves = [...chapter.querySelectorAll('.curve-card')], answers = [...chapter.querySelectorAll('[data-answer]')];
    const question = chapter.querySelector('#quiz-question'), response = chapter.querySelector('.quiz-response');
    const guesses = [null, null, null], enabled = { moisture: true, temp: true };
    let selected = 0, activeCurve = 0;
    const N=220,xs=Array.from({length:N},(_,i)=>i/(N-1)),pulse=(x,center,width)=>Math.exp(-(((x-center)/width)**2)),sig=xs.map(x=>.055*Math.sin(x*63)+.035*Math.cos(x*104)+.65*pulse(x,.53,.105));
    const dataCurves=Array.from({length:3},(_,j)=>xs.map(x=>.65*pulse(x,.52+j*.012,.102+j*.004)+.035*Math.cos(x*106+j)+.046*Math.sin(x*64+j*.7)));
    const moisture=xs.map(x=>25+3.6/(1+Math.exp(-(x-.47)*25))+.18*Math.sin(x*22)),temp=xs.map(x=>14.5-.47/(1+Math.exp(-(x-.57)*12))+.03*Math.sin(x*15));
    function drawGraph(canvas,values,min,max,unit,color,showTime,showData=true){
     if(!canvas.clientWidth||!canvas.clientHeight)return;
     let d=Math.min(devicePixelRatio||1,2),w=canvas.clientWidth,h=canvas.clientHeight;
     let cw=Math.round(w*d),ch=Math.round(h*d);if(canvas.width!==cw||canvas.height!==ch){canvas.width=cw;canvas.height=ch}
     let ctx=canvas.getContext('2d');ctx.setTransform(d,0,0,d,0,0);ctx.clearRect(0,0,w,h);let left=w<500?29:39,right=9,top=9,bottom=showTime?17:6,pw=w-left-right,ph=h-top-bottom;if(pw<=0||ph<=0)return;
     const y=v=>top+ph*(max-v)/(max-min),x=i=>left+pw*i/(N-1);
     ctx.strokeStyle='#8caa8c38';ctx.lineWidth=1;ctx.font=(w<500?'10':'11')+'px system-ui';ctx.textAlign='right';ctx.textBaseline='middle';ctx.fillStyle='#bad0b1';
     [max,(max+min)/2,min].forEach(v=>{let yy=y(v);ctx.beginPath();ctx.moveTo(left,yy);ctx.lineTo(w-right,yy);ctx.stroke();ctx.fillText(zahl(Number(v.toFixed(2))),left-4,yy)});
     for(let f of [.25,.5,.75,1]){let xx=left+pw*f;ctx.beginPath();ctx.moveTo(xx,top);ctx.lineTo(xx,top+ph);ctx.stroke()}
     if(showData){ctx.beginPath();for(let i=0;i<N;i++){i?ctx.lineTo(x(i),y(values[i])):ctx.moveTo(x(i),y(values[i]))}ctx.strokeStyle=color;ctx.lineWidth=w<500?1.5:2;ctx.stroke();}
     if(showTime){ctx.textBaseline='bottom';ctx.textAlign='left';ctx.fillText('0',left,h);ctx.textAlign='center';(pw<220?[15,30]:[15,30,45]).forEach((t,i)=>ctx.fillText(String(t),left+pw*(i+1)/4,h));ctx.textAlign='right';ctx.fillText('60 min',w-right,h)}
    }
    function draw(){if(chapter.hidden)return;
     if(selected===1)curves.forEach((card,i)=>drawGraph(card.querySelector('canvas'),dataCurves[i],-.2,.8,'mV','#dceca9',i===2));
     if(selected===2){let specs={voltage:[sig,-.2,.8,'mV','#dceca9'],moisture:[moisture,24,30,T.vol_prozent,'#78dadd'],temp:[temp,13.5,15,'°C','#fbd27c']};Object.entries(specs).forEach(([key,s])=>drawGraph(context.querySelector('[data-channel="'+key+'"] canvas'),...s,key==='temp',key==='voltage'||enabled[key]))}
    }
    function updateAnswer() {
      const chosen = guesses[activeCurve];
      answers.forEach(b => b.setAttribute('aria-pressed', String(b.dataset.answer === chosen)));
      if (!chosen) { response.textContent = T.quiz_start; return; }
      response.innerHTML = '<strong>' + (chosen === 'unknown' ? T.quiz_richtig : T.quiz_plausibel) + '</strong>' +
        T['quiz_' + chosen] + ' ' + T.quiz_schluss;
    }
    function setCurve(i) {
      activeCurve = i;
      curves.forEach((b, j) => b.setAttribute('aria-pressed', String(i === j)));
      question.textContent = T.quiz_frage.replace('{kurve}', 'ABC'[i]);
      updateAnswer();
    }
    answers.forEach(b => b.addEventListener('click', () => { guesses[activeCurve] = b.dataset.answer; updateAnswer(); }));
    curves.forEach((b, i) => b.addEventListener('click', () => setCurve(i)));
    context.querySelectorAll('[data-track]').forEach(b => b.addEventListener('click', () => {
      const t = b.dataset.track;
      enabled[t] = !enabled[t];
      b.setAttribute('aria-pressed', String(enabled[t]));
      context.querySelector('[data-channel="' + t + '"]').classList.toggle('off', !enabled[t]);
      draw();
    }));
    return kapitel('chapter4', 'rain', {
      waehlen(i) { selected = i; flaechen.forEach((f, j) => { f.hidden = i !== j; }); },
      messen: draw,
    });
  })();

  /* Kapitel 5: Jahreszeiten und Datenlücke */
  const k5 = (() => {
    const chapter = document.getElementById('chapter5'), year = chapter.querySelector('.year-stage');
    const quality = chapter.querySelector('.quality-stage'), canvas = quality.querySelector('canvas');
    const seasons = [...chapter.querySelectorAll('.season-card')], qualityButtons = [...chapter.querySelectorAll('[data-quality]')];
    let gap = false;
    seasons.forEach((b, i) => b.addEventListener('click', () => {
      seasons.forEach((x, j) => x.setAttribute('aria-pressed', String(i === j)));
      chapter.querySelector('.season-text').textContent = T['jahreszeit_' + i];
    }));
    const N=300,values=Array.from({length:N},(_,i)=>{let x=i/(N-1);return .14*Math.sin(x*13)+.03*Math.sin(x*123)+.46*Math.exp(-((x-.68)**2)/.003)});
    function draw(){if(chapter.hidden||quality.hidden||!canvas.clientWidth||!canvas.clientHeight)return;let d=Math.min(devicePixelRatio||1,2),w=canvas.clientWidth,h=canvas.clientHeight,cw=Math.round(w*d),ch=Math.round(h*d);if(canvas.width!==cw||canvas.height!==ch){canvas.width=cw;canvas.height=ch}let ctx=canvas.getContext('2d');ctx.setTransform(d,0,0,d,0,0);ctx.clearRect(0,0,w,h);let left=29,right=9,top=10,bottom=19,pw=w-left-right,ph=h-top-bottom;if(pw<=0||ph<=0)return;const x=i=>left+pw*i/(N-1),y=v=>top+ph*(.8-v)/1.2;
    ctx.strokeStyle='#8caa8c38';ctx.lineWidth=1;ctx.font='11px system-ui';ctx.textAlign='right';ctx.textBaseline='middle';ctx.fillStyle='#bad0b1';
    [-.4,.2,.8].forEach(v=>{ctx.beginPath();ctx.moveTo(left,y(v));ctx.lineTo(w-right,y(v));ctx.stroke();ctx.fillText(zahl(v),left-4,y(v))});
    [0,.25,.5,.75,1].forEach(f=>{let xx=left+f*pw;ctx.beginPath();ctx.moveTo(xx,top);ctx.lineTo(xx,top+ph);ctx.stroke();ctx.textBaseline='bottom';ctx.textAlign=f===0?'left':f===1?'right':'center';ctx.fillText(String(f*24)+(f===1?' h':''),xx,h)});
    if(gap){let a=x(125),b=x(180);ctx.fillStyle='#fbd27c22';ctx.fillRect(a,top,b-a,ph);ctx.strokeStyle='#fbd27ca0';ctx.setLineDash([4,3]);[a,b].forEach(xx=>{ctx.beginPath();ctx.moveTo(xx,top);ctx.lineTo(xx,top+ph);ctx.stroke()});ctx.setLineDash([]);ctx.fillStyle='#fbd27c';ctx.textAlign='center';ctx.textBaseline='top';ctx.font=(w<420?'10':'12')+'px system-ui';ctx.fillText(T.keine_werte,(a+b)/2,top+8)}
    ctx.beginPath();let started=false;for(let i=0;i<N;i++){if(gap&&i>=125&&i<=180){started=false;continue}started?ctx.lineTo(x(i),y(values[i])):ctx.moveTo(x(i),y(values[i]));started=true}ctx.strokeStyle='#dceca9';ctx.lineWidth=2;ctx.stroke()
    }
    qualityButtons.forEach(b => b.addEventListener('click', () => {
      gap = b.dataset.quality === 'gap';
      const art = gap ? 'luecke' : 'voll';
      qualityButtons.forEach(a => a.setAttribute('aria-pressed', String(a === b)));
      quality.querySelector('.quality-note').innerHTML = '<strong>' + T[art + '_titel'] + '</strong> ' + T[art + '_text'];
      canvas.setAttribute('aria-label', T[art + '_aria']);
      draw();
    }));
    return kapitel('chapter5', 'year', {
      waehlen(i) { year.hidden = i !== 0; quality.hidden = i !== 1; },
      messen: draw,
    });
  })();

  /* Kapitel 6: drei Visionen */
  const k6 = (() => {
    const photos = [...document.querySelectorAll('#chapter6 .vision-photo')];
    return kapitel('chapter6', 'vision', { waehlen(i) { photos.forEach((p, j) => { p.hidden = i !== j; }); } });
  })();

  /* Kapitel 7: Mitmachen (ohne stehendes Bild) */
  const k7 = { k: document.getElementById('chapter7'), zeigen() {}, aus() {} };
  k7.k.querySelector('[data-finish-scroll]').addEventListener('click', e => {
    e.preventDefault();
    document.getElementById('beteiligung').scrollIntoView({ behavior: ruhig.matches ? 'auto' : 'smooth', block: 'start' });
  });

  /* Adressen: #reise1 … #reise7, #projekt, #wege, #themen, sonst der Einstieg */
  const alle = [k1, k2, k3, k4, k5, k6, k7];
  const einstieg = document.getElementById('hero-start'), projekt = document.getElementById('hero-projekt');
  const sprachen = [...document.querySelectorAll('.sprachwahl a[data-lang]')];

  // Zurück aus einer Fachseite: der Browser stellt die Leseposition wieder her, dann nicht nach oben springen
  let zurueck = (performance.getEntriesByType('navigation')[0] || {}).type === 'back_forward';

  function zeige() {
    const h = location.hash, treffer = /^#reise([1-7])$/.exec(h), aktiv = treffer ? alle[treffer[1] - 1] : null;
    alle.forEach(x => { x.k.hidden = x !== aktiv; if (x !== aktiv) x.aus(); });
    document.body.classList.toggle('is-chapter', !!aktiv);
    projekt.hidden = h !== '#projekt';
    einstieg.hidden = !projekt.hidden;
    const marke = aktiv ? '#reise1' : h;
    document.querySelectorAll('header nav a').forEach(a => {
      if (a.hash && a.hash === marke) a.setAttribute('aria-current', 'page'); else a.removeAttribute('aria-current');
    });
    // Sprachwechsel lädt neu: Kapitel mitnehmen
    sprachen.forEach(a => { a.hash = h; });
    if (h === '#themen' || h === '#wege') {
      requestAnimationFrame(() => document.querySelector(h).scrollIntoView({ block: 'start' }));
      return;
    }
    if (!zurueck) window.scrollTo(0, 0);
    zurueck = false;
    if (aktiv) { aktiv.zeigen(); aktiv.k.querySelector('h1').focus({ preventScroll: true }); }
    else if (h) (projekt.hidden ? einstieg : projekt).focus({ preventScroll: true });
  }
  window.addEventListener('hashchange', zeige);
  zeige();
})();
