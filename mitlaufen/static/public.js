'use strict';
let wish = '',
  step = 0,
  entry = {},
  picker,
  overview;
const faq = `Was ist ein Walking Bus? | Wie bei einer Buslinie gibt es feste Wege und Treffpunkte. Unsere Kinder gehen zu Fuß und werden von Eltern begleitet.
Wer organisiert die Gruppe? | Wir Eltern sprechen uns ab und teilen die Begleitung untereinander auf. Die Schule ist unser Ziel und an der Organisation nicht beteiligt.
Muss mein Kind jeden Tag mitlaufen? | Die Lauftage vereinbart ihr mit eurer Gruppe. Für einzelne Tage könnt ihr zu- oder absagen.
Muss ich regelmäßig begleiten? | Jede helfende Hand zählt. Sprecht uns an, gemeinsam finden wir heraus, was für euch passt.
Keine Linie in der Nähe? | Meldet euch trotzdem an. Wenn mehrere Kinder aus derselben Gegend kommen, können wir gemeinsam eine neue Linie planen.
Wie geht es nach der Anmeldung weiter? | Wir melden uns persönlich bei euch, meistens über WhatsApp. Die Anmeldung ist unverbindlich.`;
function landing() {
  const p = state.profile || {};
  $('#school').textContent = p.school || 'Von Eltern für Eltern';
  $('#nav').innerHTML = state.online
    ? `<a href="#wege">Unsere Linien</a><a href="#fragen">Fragen</a>${btn('Mitlaufen →', 'join', 'primary')}`
    : '';
  root.innerHTML = `<section class="hero"><div><div class="eyebrow">Von Eltern für Eltern</div>
 <h1>Gemeinsam <em>zur Schule.</em></h1>
 <p>${esc(p.intro || (state.online ? 'Mit Freundinnen und Freunden zu Fuß zur ' + p.school + ' – begleitet von uns Eltern. So fängt der Tag mit Bewegung und guter Laune an.' : 'Wir bereiten gerade unsere Walking-Bus-Seite vor. Bald könnt ihr hier eure Linie entdecken.'))}</p>
 ${state.online ? `<div class="actions">${btn('Wir möchten mitlaufen →', 'join', 'primary big')}<a href="#wege">Linien entdecken ↓</a></div>` : ''}</div>
 </section>`;
  $('.hero').append($('#walking-scene'));
  document.documentElement.dataset.bsTheme = matchMedia('(prefers-color-scheme: dark)').matches
    ? 'dark'
    : 'light';
  walkingScene.render(new Date().toISOString().slice(0, 10), { icon: '01d', temp: 22 });
  if (!state.online) return;
  root.insertAdjacentHTML(
    'beforeend',
    `<section class="steps">${[
      ['Euren Weg finden', 'Schaut auf der Karte, wo wir morgens entlanglaufen.'],
      ['Interesse anmelden', 'Sagt uns, wo ihr starten möchtet. Auch ohne passende Linie!'],
      ['Gemeinsam loslaufen', 'Wir Eltern melden uns und verabreden den ersten Treffpunkt.'],
    ]
      .map(([title, t], i) => `<article><b>${i + 1}</b><div><h3>${title}</h3>${t}</div></article>`)
      .join('')}</section>
 <section id="wege"><div class="eyebrow">Unsere Wege</div><h2>Welche Linie passt zu euch?</h2>
 <div class="routes"><div id="overview" class="map"></div><aside>
 <h3>${esc(p.school)}</h3><p>${esc(p.address)}</p>
 ${state.lines.map((l) => `<button data-action="route" data-id="${l.id}" class="route"><i style="background:${l.color}"></i>${esc(l.name)}${l.planned ? ' · geplant' : ''}</button>`).join('')}
 <div id="info"></div>${btn('Meinen Standort zeigen', 'locate', 'link')}
 <p>Kein Weg in eurer Nähe? Mit eurer Anmeldung helft ihr, neue Linien ins Leben zu rufen.</p>${btn('Interesse anmelden', 'join', 'primary')}</aside></div></section>
 <section id="fragen"><div class="eyebrow">Gut zu wissen</div><h2>Häufige Fragen</h2>
 ${(p.faq || faq)
   .split('\n')
   .filter(Boolean)
   .map((x) => {
     const [q, ...a] = x.split('|');
     return `<details><summary>${esc(q)}</summary><p>${esc(a.join('|'))}</p></details>`;
   })
   .join('')}</section>
 <section class="contact"><div><h2>${esc(p.initiative)}</h2><p class="pre">${esc(p.contact)}</p></div>${btn('Jetzt mitlaufen →', 'join', 'primary')}</section>`,
  );
  $('#foot').innerHTML =
    btn('Datenschutz', 'privacy', 'link') +
    btn('Impressum', 'legal', 'link') +
    '<a href="/admin">Organisation</a>';
  showLines();
}
function showLines(line) {
  if (overview) overview.remove();
  wish = line?.name || '';
  overview = mapAt('overview', line ? [line] : state.lines);
  $('#info').innerHTML = line
    ? `<p>${esc(line.description)}</p>${btn('Alle Linien anzeigen', 'route', 'link')}`
    : '';
  document
    .querySelectorAll('.route')
    .forEach((el) => el.classList.toggle('selected', +el.dataset.id === line?.id));
}
function wizard() {
  const titles = ['Euer Kind', 'Wie erreichen wir euch?', 'Wo startet ihr?', 'Alles richtig?'];
  let html = familyFields(entry, true, step) || '';
  if (step < 2) html = `<div class="pair">${html}</div>`;
  if (step === 2)
    html +=
      `<p>Ein Treffpunkt in der Nähe genügt. Tippt auf die Karte oder gebt eine Adresse ein. Nur das Organisationsteam sieht eure Angaben.</p><div id="location" class="map small"></div>` +
      select(
        'Wunschlinie',
        'wish',
        [['', 'Noch offen'], ...state.lines.map((l) => l.name), 'Keine passende Linie'],
        entry.wish,
      );
  if (step === 3)
    html = `<div class="summary pre">${[entry.first + ' ' + entry.last, entry.grade, entry.parent + ' · ' + entry.phone, entry.second && entry.second + ' · ' + entry.phone2, entry.address, entry.point ? 'Kartenpunkt gewählt' : '', entry.wish, entry.help, entry.message].filter(Boolean).map(esc).join('\n')}</div>
 <p>Wir Eltern melden uns persönlich, meist per WhatsApp. Mit der Anmeldung bekundet ihr unverbindlich Interesse.</p><details><summary>Datenschutz lesen</summary><p class="pre">${esc(state.profile.privacy)}</p></details>${tick('Ich habe die Datenschutzinformationen gelesen und bin mit der Verarbeitung und Kontaktaufnahme einverstanden.', 'consent')}`;
  popup(
    titles[step],
    `<div class="progress"><div style="width:${25 * (step + 1)}%"></div></div><small>Schritt ${step + 1} von 4</small><form id="signup"><input hidden name="website" autocomplete="off">${html}<div class="actions">${step ? btn('Zurück', 'back') : ''}<button class="primary">${step === 3 ? 'Interesse anmelden' : 'Weiter →'}</button></div></form>`,
  );
  if (step === 2) picker = pointPicker('location', entry.point, state.lines);
}
function action(op, id) {
  if (op === 'locate') {
    if (!navigator.geolocation) throw Error('Standortfunktion nicht verfügbar.');
    navigator.geolocation.getCurrentPosition(
      ({ coords }) => {
        const here = [coords.latitude, coords.longitude];
        L.circleMarker(here, { radius: 9, color: '#1262d6', fillOpacity: 0.65 }).addTo(overview);
        overview.setView(here, 16);
      },
      () => notify('Standort nicht verfügbar. Du kannst die Karte auch von Hand verschieben.'),
    );
  }
  if (op === 'route') showLines(state.lines.find((l) => l.id === id));
  if (op === 'join' || op === 'sibling') {
    entry = op === 'join' ? { wish } : { ...entry, first: '', grade: '', message: '', consent: false };
    step = 0;
    wizard();
  }
  if (op === 'back') {
    Object.assign(entry, values($('#signup')));
    if (step === 2) entry.point = picker();
    step--;
    wizard();
  }
  if (['privacy', 'legal'].includes(op))
    popup(op === 'privacy' ? 'Datenschutz' : 'Impressum', `<p class="pre">${esc(state.profile[op])}</p>`);
}
async function submit(form, data) {
  Object.assign(entry, data);
  if (step === 2) {
    entry.point = picker();
    if (!entry.address.trim() && !entry.point)
      throw Error('Bitte gebt eine Adresse an oder setzt einen Punkt.');
  }
  if (step < 3) {
    step++;
    wizard();
    return;
  }
  if (!entry.consent) throw Error('Bitte bestätigt die Datenschutzinformationen.');
  await api('apply', entry);
  popup(
    'Schön, dass ihr mitlaufen möchtet!',
    `<p>Wir haben eure Anmeldung erhalten. Ein Elternteil aus unserem Team meldet sich bei euch.</p>${btn('Weiteres Kind anmelden', 'sibling', 'primary')}`,
  );
}
safe(async () => {
  state = await api('public');
  landing();
})();
