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
 <div id="info"></div>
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
// Die Ortung dient nur der Orientierung. Ein Startpunkt wird immer von Hand gesetzt.
function addLocationControl(map) {
  let dot;
  const control = L.control({ position: 'topright' });
  control.onAdd = () => {
    const button = L.DomUtil.create('button', 'locate-control');
    button.type = 'button';
    button.title = 'Meinen Standort anzeigen';
    button.setAttribute('aria-label', button.title);
    button.innerHTML = `<svg width="21" height="21" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true">
      <circle cx="12" cy="12" r="8"/><circle cx="12" cy="12" r="3" fill="currentColor"/>
      <path d="M12 0v5m0 14v5M0 12h5m14 0h5"/></svg>Mein Standort`;
    L.DomEvent.disableClickPropagation(button);
    button.onclick = () => {
      if (!navigator.geolocation) return notify('Standortfunktion nicht verfügbar.');
      button.disabled = true;
      navigator.geolocation.getCurrentPosition(
        ({ coords }) => {
          if (!button.isConnected) return;
          button.disabled = false;
          const here = [coords.latitude, coords.longitude];
          dot?.remove();
          dot = L.marker(here, {
            icon: L.divIcon({ className: 'current-location', iconSize: [20, 20] }),
            title: 'Euer Standort',
            keyboard: false,
            interactive: false,
          }).addTo(map);
          map.fitBounds([here, state.profile.point], {
            paddingTopLeft: [40, 76],
            paddingBottomRight: [40, 38],
            maxZoom: 18,
            animate: false,
          });
        },
        () => {
          if (!button.isConnected) return;
          button.disabled = false;
          notify('Standort nicht verfügbar. Ihr könnt die Karte von Hand verschieben.');
        },
        { timeout: 10000 },
      );
    };
    return button;
  };
  control.addTo(map);
}
function showLines(line) {
  if (overview) overview.remove();
  wish = line?.name || '';
  overview = mapAt('overview', line ? [line] : state.lines);
  addLocationControl(overview);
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
  ['point', 'wish'],
  ['message', 'consent'],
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
      ['Startpunkt', f.point && 'Auf der Karte markiert'],
      ['Wunschlinie', f.wish || 'Noch offen'],
    ]) +
    area('Nachricht an das Organisationsteam (optional)', 'message', f.message, 2) +
    `<p>Die Anmeldung ist unverbindlich. Wir Eltern melden uns bei euch, meist per WhatsApp.</p>
    ${state.turnstile ? '<small>Zum Schutz vor Spam kann beim Absenden Cloudflare Turnstile zum Einsatz kommen. Cloudflare verarbeitet dabei IP-Adresse und Browserinformationen. <a href="https://www.cloudflare.com/turnstile-privacy-policy/" target="_blank" rel="noopener noreferrer">Mehr erfahren</a></small>' : ''}
    <details><summary>Datenschutz lesen</summary><p class="pre">${esc(state.profile.privacy)}</p></details>
    ${tick('Ich habe die Datenschutzinformationen gelesen und bin mit der Verarbeitung und Kontaktaufnahme einverstanden.', 'consent', f.consent)}<div id="signup-widget"></div>`
  );
}

function showError(control, message) {
  const id = 'error-' + (control.name || 'point');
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
  if (!number) return;
  const parsed = libphonenumber.parsePhoneNumberFromString(number, { defaultCountry: 'DE', extract: false });
  if (!/^(?:0|\+)[0-9 ()/.-]+$/.test(number) || parsed?.getType() !== 'MOBILE' || !parsed.isValid())
    return 'Bitte gebt eine gültige Handynummer ein, z. B. 0171 1234567. Für andere Länder mit Landesvorwahl.';
}
function fieldError(form, key, message) {
  if (message && ['second', 'phone2'].includes(key)) $('#second-contact').open = true;
  const control = key === 'point' ? $('#location') : form.elements[key];
  showError(control, message);
  return control;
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
  } else if (step === 2 && !data.point) {
    errors.point = 'Bitte setzt euren Startpunkt auf der Karte.';
  } else if (step === 3 && !data.consent) {
    errors.consent = 'Bitte bestätigt die Datenschutzinformationen.';
  }
  for (const key of fields[step]) fieldError(form, key, errors[key]);
  const invalid = form.querySelector('[aria-invalid]');
  invalid?.focus();
  return !invalid;
}

function familyFields(f, step) {
  if (step === 0) {
    const grades = [...new Set(['Noch unbekannt', ...(state.profile.grades || [])].filter(Boolean))];
    return (
      input('Vorname des Kindes', 'first', f.first, 'text', 'required') +
      input('Nachname des Kindes', 'last', f.last, 'text', 'required') +
      select('Schulklasse', 'grade', grades, f.grade)
    );
  }
  if (step === 1) {
    const second =
      input('Zweiter Elternteil', 'second', f.second) +
      input('Zweite Handynummer', 'phone2', f.phone2, 'tel');
    return (
      input('Name eines Elternteils', 'parent', f.parent, 'text', 'required') +
      input('Handynummer', 'phone', f.phone, 'tel', 'required') +
      `<details id="second-contact" ${f.second || f.phone2 ? 'open' : ''}>
        <summary>Zweiter Elternteil (optional)</summary><div class="pair">${second}</div></details>` +
      select(
        'Könnt ihr begleiten?',
        'help',
        [['', 'Noch offen'], 'Gelegentlich', 'Regelmäßig', 'Aktuell nicht'],
        f.help,
      )
    );
  }
}

function startFields() {
  return (
    `<p>Tippt auf die Karte, um euren ungefähren Wohnort oder einen frei gewählten Startpunkt zu markieren. Ihr könnt den Marker verschieben.</p>
    <div id="location" class="map" aria-label="Startpunkt wählen"></div>
    <div class="marker-tools">${btn('Kartenmitte wählen', 'center', 'link')}
    ${btn('Punkt entfernen', 'removePoint', 'link')}</div>` +
    select(
      'Wunschlinie',
      'wish',
      [['', 'Noch offen'], ...state.lines.map((l) => l.name), 'Keine passende Linie'],
      entry.wish,
    ) +
    '<small>Nur das Organisationsteam sieht euren Startpunkt.</small>'
  );
}
function removePicker() {
  picker?.map.remove();
  picker = null;
}
modal.addEventListener('close', removePicker);

function wizard(next, edit = false) {
  removePicker();
  step = next;
  editing = edit;
  const titles = ['Euer Kind', 'Wie erreichen wir euch?', 'Wo startet ihr?', 'Alles richtig?'];
  const html =
    step === 3
      ? review()
      : step === 2
        ? startFields()
        : `<div class="pair">${familyFields(entry, step)}</div>`;
  const back = editing ? btn('Abbrechen', 'cancel') : step ? btn('Zurück', 'back') : '';
  const forward = editing ? 'Änderungen übernehmen' : step === 3 ? 'Interesse anmelden' : 'Weiter →';
  popup(
    titles[step],
    `<div class="progress"><div style="width:${25 * (step + 1)}%"></div></div><small>${editing ? sections[step] + ' ändern' : 'Schritt ' + (step + 1) + ' von 4'}</small>
     <form id="signup" novalidate><label class="signup-check" aria-hidden="true">Webseite<input name="website" tabindex="-1" autocomplete="off" value="${esc(entry.website)}"></label>
     <div class="signup-body">${html}</div>
     <div class="actions">${back}<button class="primary">${forward}</button></div></form>`,
  );
  const form = $('#signup');
  setupInputs(form);
  if (step === 2) {
    const changed = (point) => {
      if (point) fieldError(form, 'point');
      form.querySelector('[data-action="removePoint"]').hidden = !point;
    };
    picker = pointPicker('location', entry.point, state.lines, true, changed);
    if (!entry.point) changed(null);
    addLocationControl(picker.map);
  }
  fitSignup();
}

function setupInputs(form) {
  const inputs = [...form.querySelectorAll('input[type="text"], input[type="tel"], textarea')];
  for (const el of inputs) {
    el.maxLength = el.type === 'tel' ? 35 : el.name === 'message' ? 1500 : 200;
    if (el.name === 'message') continue;
    el.autocomplete = { parent: 'name', phone: 'tel' }[el.name] || 'off';
    if (el.type === 'text') el.autocapitalize = 'words';
    const next = { first: 'last', parent: 'phone', second: 'phone2' }[el.name];
    el.enterKeyHint = next ? 'next' : 'done';
    el.onkeydown = (event) => {
      if (event.key !== 'Enter' || event.isComposing) return;
      event.preventDefault();
      if (next) form.elements[next].focus();
      else el.blur();
    };
    if (el.type === 'tel')
      el.onblur = (event) => {
        if (!event.relatedTarget?.matches('button')) showError(el, phoneError(el.value.trim()));
      };
  }
  form.oninput = ({ target }) => {
    if (target.hasAttribute('aria-invalid')) showError(target);
    if (target.name === 'phone2' && !target.value.trim()) showError(form.elements.second);
    if (target.name === 'second' && !target.value.trim() && !form.elements.phone2.value.trim())
      showError(form.elements.phone2);
  };
  form.addEventListener('focusin', fitSignup);
}

// Auf iOS verkleinert die Tastatur nur den sichtbaren Teil der Seite.
function fitSignup() {
  const form = $('#signup');
  if (!form || !modal.open) return;
  const viewport = window.visualViewport;
  modal.style.setProperty('--visible-top', (viewport?.offsetTop || 0) + 'px');
  modal.style.setProperty('--visible-height', (viewport?.height || innerHeight) + 'px');
  requestAnimationFrame(() => {
    const active = document.activeElement;
    if (!form.contains(active) || !active.matches('input, textarea, select')) return;
    const body = form.querySelector('.signup-body');
    const box = active.getBoundingClientRect();
    const frame = body.getBoundingClientRect();
    if (box.top < frame.top + 28 || box.bottom > frame.bottom - 12)
      body.scrollTop += box.top + box.height / 2 - frame.top - frame.height / 2;
  });
}
window.visualViewport?.addEventListener('resize', fitSignup);
window.visualViewport?.addEventListener('scroll', fitSignup);
let signupTicket;
function startSignup() {
  // Bereits beim Öffnen starten. Bei kurzzeitigem Netzausfall vor dem Absenden erneut versuchen.
  signupTicket = api('signup/start', {})
    .then((result) => result.ticket)
    .catch(() => null);
}
async function sendSignup(data) {
  let ticket = await signupTicket;
  for (let attempt = 0; attempt < 2; attempt++) {
    if (!ticket) ticket = (await api('signup/start', {})).ticket;
    try {
      const answer = await api('apply', { ...data, ticket });
      if (answer.ok) return;
      if (!answer.challenge) throw Error('Bitte die Anmeldung erneut abschicken.');
      const encode = (value) => new TextEncoder().encode(value);
      const key = await crypto.subtle.importKey('raw', encode(ticket), 'PBKDF2', false, ['deriveBits']);
      const bits = await crypto.subtle.deriveBits(
        {
          name: 'PBKDF2',
          hash: 'SHA-256',
          salt: encode(answer.challenge),
          iterations: answer.iterations,
        },
        key,
        256,
      );
      const proof = Array.from(new Uint8Array(bits), (byte) => byte.toString(16).padStart(2, '0')).join('');
      if (!modal.open || !$('#signup-widget')) throw new DOMException('Abgebrochen', 'AbortError');
      if (answer.turnstile && !state.turnstile) {
        state.turnstile = true;
        entry.consent = false;
        wizard(3);
        throw Error('Der Spam-Schutz wurde geändert. Bitte prüft den Datenschutzhinweis erneut.');
      }
      const extra = answer.turnstile ? await checkWidget($('#signup-widget')) : {};
      if (!modal.open || !$('#signup-widget')) return;
      const result = await api('apply', { ...data, ticket, proof, ...extra });
      if (result.ok) return;
      throw Error('Bitte die Anmeldung erneut abschicken.');
    } catch (error) {
      if (error.status !== 410 || attempt) throw error;
      ticket = null;
    }
  }
}

function action(op, id) {
  if (op === 'center') picker.placeCenter();
  if (op === 'removePoint') picker.clear();
  if (op === 'route') showLines(state.lines.find((l) => l.id === id));
  if (op === 'join' || op === 'sibling') {
    startSignup();
    entry = op === 'join' ? { wish } : { ...entry, first: '', grade: '', message: '', consent: false };
    wizard(0);
  }
  if (op === 'edit') {
    Object.assign(entry, values($('#signup')));
    wizard(id, true);
  }
  if (op === 'cancel') wizard(3);
  if (op === 'back') {
    Object.assign(entry, values($('#signup')));
    if (step === 2) entry.point = picker.value();
    wizard(step - 1);
  }
  if (['privacy', 'legal'].includes(op))
    popup(op === 'privacy' ? 'Datenschutz' : 'Impressum', `<p class="pre">${esc(state.profile[op])}</p>`);
}
async function submit(form, data) {
  for (const key of fields[step]) if (typeof data[key] === 'string') data[key] = data[key].trim();
  if (step === 2) data.point = picker.value();
  if (!validate(form, data)) return;
  Object.assign(entry, data);
  if (step < 3) return wizard(editing ? 3 : step + 1);
  try {
    const controls = [...form.querySelectorAll('button:not(:disabled), textarea, input')];
    controls.forEach((el) => (el.disabled = true));
    try {
      await sendSignup({ ...entry });
    } finally {
      controls.forEach((el) => (el.disabled = false));
    }
    if (!form.isConnected || !modal.open) return;
  } catch (error) {
    if (error.name === 'AbortError') return;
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
    wizard(index, index !== 3);
    fieldError($('#signup'), error.field, error.message).focus();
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
