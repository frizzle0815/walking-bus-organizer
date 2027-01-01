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
const sections = ['Kind', 'Kontakt', 'Schulweg'];
const fields = [
  ['first', 'last', 'grade'],
  ['parent', 'phone', 'second', 'phone2', 'help'],
  ['address', 'message', 'wish'],
];
let editing = false;

function reviewSection(index, rows) {
  const title = sections[index];
  return `<section class="review">
    <div class="bar"><h3>${title}</h3>
      <button type="button" class="link" data-action="edit" data-id="${index}" aria-label="${title} ändern">Ändern</button>
    </div>
    <dl>${rows
      .filter(([, value]) => value)
      .map(([label, value]) => `<dt>${label}</dt><dd>${esc(value)}</dd>`)
      .join('')}</dl>
  </section>`;
}
function review() {
  const f = entry;
  return (
    reviewSection(0, [
      ['Name', f.first + ' ' + f.last],
      ['Klasse', f.grade],
    ]) +
    reviewSection(1, [
      ['Elternteil', f.parent],
      ['Handy', f.phone],
      ['2. Elternteil', f.second],
      ['2. Handy', f.phone2],
      ['Begleitung', f.help],
    ]) +
    reviewSection(2, [
      ['Adresse', f.address],
      ['Startpunkt', f.point && 'Auf der Karte markiert'],
      ['Wunschlinie', f.wish || 'Noch offen'],
      ['Nachricht', f.message],
    ]) +
    `<p>Die Anmeldung ist unverbindlich. Wir Eltern melden uns bei euch, meist per WhatsApp.</p>
    <details><summary>Datenschutz lesen</summary><p class="pre">${esc(state.profile.privacy)}</p></details>
    ${tick('Ich habe die Datenschutzinformationen gelesen und bin mit der Verarbeitung und Kontaktaufnahme einverstanden.', 'consent', f.consent)}`
  );
}

function showError(control, message) {
  const id = 'error-' + control.name;
  $('#' + id)?.remove();
  control.removeAttribute('aria-invalid');
  control.removeAttribute('aria-describedby');
  if (!message) return;
  const hint = document.createElement('small');
  hint.id = id;
  hint.className = 'field-error';
  hint.textContent = message;
  hint.setAttribute('role', 'alert');
  control.after(hint);
  control.setAttribute('aria-invalid', 'true');
  control.setAttribute('aria-describedby', id);
}
function phoneError(number) {
  if (number && !libphonenumber.isValidPhoneNumber(number, 'DE'))
    return 'Bitte prüft die Nummer, z. B. 0171 1234567. Für andere Länder die Landesvorwahl angeben.';
}
function validate(form, data) {
  const errors = {};
  if (step === 0) {
    if (!data.first) errors.first = 'Bitte gebt den Vornamen an.';
    if (!data.last) errors.last = 'Bitte gebt den Nachnamen an.';
  } else if (step === 1) {
    if (!data.parent) errors.parent = 'Bitte gebt einen Namen an.';
    errors.phone = data.phone ? phoneError(data.phone) : 'Bitte gebt eure Handynummer an.';
    if (data.phone2 && !data.second) errors.second = 'Zu wem gehört die zweite Nummer?';
    errors.phone2 =
      data.second && !data.phone2
        ? 'Bitte ergänzt die zweite Nummer oder entfernt den Namen.'
        : phoneError(data.phone2);
  } else if (step === 2 && !data.address && !data.point) {
    errors.address = 'Bitte gebt eine Adresse an oder setzt einen Punkt auf der Karte.';
  } else if (step === 3 && !data.consent) {
    errors.consent = 'Bitte bestätigt die Datenschutzinformationen.';
  }
  for (const key of fields[step] || ['consent']) showError(form.elements[key], errors[key]);
  const invalid = form.querySelector('[aria-invalid]');
  invalid?.focus();
  return !invalid;
}

function wizard(next, edit = false) {
  step = next;
  editing = edit;
  const titles = ['Euer Kind', 'Wie erreichen wir euch?', 'Wo startet ihr?', 'Alles richtig?'];
  let html = step === 3 ? review() : familyFields(entry, true, step);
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
  const back = editing ? btn('Abbrechen', 'cancel') : step ? btn('Zurück', 'back') : '';
  const forward = editing ? 'Änderungen übernehmen' : step === 3 ? 'Interesse anmelden' : 'Weiter →';
  popup(
    titles[step],
    `<div class="progress"><div style="width:${25 * (step + 1)}%"></div></div><small>${editing ? sections[step] + ' ändern' : 'Schritt ' + (step + 1) + ' von 4'}</small>
     <form id="signup" novalidate><input hidden name="website" autocomplete="off">${html}
     <div class="actions">${back}<button class="primary">${forward}</button></div></form>`,
  );
  modal.scrollTop = 0;
  const form = $('#signup');
  for (const el of form.querySelectorAll('input[type="text"], input[type="tel"], textarea')) {
    el.maxLength = el.type === 'tel' ? 35 : el.name === 'message' ? 1500 : 200;
  }
  form.oninput = ({ target }) => {
    if (target.hasAttribute('aria-invalid')) showError(target);
    if (target.name === 'phone2' && !target.value.trim()) showError(form.elements.second);
    if (target.name === 'second' && !target.value.trim() && !form.elements.phone2.value.trim())
      showError(form.elements.phone2);
  };
  for (const el of form.querySelectorAll('input[type="tel"]')) {
    el.onblur = (event) => {
      if (!event.relatedTarget?.matches('button')) showError(el, phoneError(el.value.trim()));
    };
  }
  if (step === 2) {
    picker = pointPicker('location', entry.point, state.lines);
    $('#location').addEventListener('click', () => {
      if (picker()) showError(form.elements.address);
    });
  }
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
    wizard(0);
  }
  if (op === 'edit') {
    entry.consent = $('#signup').elements.consent.checked;
    wizard(id, true);
  }
  if (op === 'cancel') wizard(3);
  if (op === 'back') {
    Object.assign(entry, values($('#signup')));
    if (step === 2) entry.point = picker();
    wizard(step - 1);
  }
  if (['privacy', 'legal'].includes(op))
    popup(op === 'privacy' ? 'Datenschutz' : 'Impressum', `<p class="pre">${esc(state.profile[op])}</p>`);
}
async function submit(form, data) {
  for (const key of fields[step] || []) data[key] = data[key].trim();
  if (step === 2) data.point = picker();
  if (!validate(form, data)) return;
  Object.assign(entry, data);
  if (step < 3) return wizard(editing ? 3 : step + 1);
  try {
    await api('apply', entry);
    if (!form.isConnected || !modal.open) return;
  } catch (error) {
    const index = fields.findIndex((group) => group.includes(error.field));
    if (index < 0) throw error;
    if (!form.isConnected || !modal.open) return;
    if (['grade', 'wish'].includes(error.field)) {
      const current = await api('public');
      if (!form.isConnected || !modal.open) return;
      if (!current.online) throw Error('Die Anmeldung ist inzwischen geschlossen.');
      if (state.profile.privacy !== current.profile.privacy) entry.consent = false;
      state = current;
    }
    wizard(index, true);
    const control = $('#signup').elements[error.field];
    showError(control, error.message);
    control.focus();
    return;
  }
  popup(
    'Schön, dass ihr mitlaufen möchtet!',
    `<p>Wir haben eure Anmeldung erhalten. Ein Elternteil aus unserem Team meldet sich bei euch.</p>${btn('Weiteres Kind anmelden', 'sibling', 'primary')}`,
  );
}
safe(async () => {
  state = await api('public');
  landing();
})();
