'use strict';
const $ = (s) => document.querySelector(s),
  root = $('#root'),
  modal = $('#modal');
let state = {},
  timer;
function esc(s) {
  return String(s ?? '').replace(
    /[<>"'&]/g,
    (c) => ({ '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;', '&': '&amp;' })[c],
  );
}
const btn = (text, action, style = 'soft', id = '') =>
  `<button type="button" class="${style}" data-action="${action}" data-id="${id}">${esc(text)}</button>`;
const input = (title, name, value = '', type = 'text', extra = '') =>
  `<label>${esc(title)}<input name="${name}" type="${type}" value="${esc(value)}" ${extra}></label>`;
const area = (title, name, value = '', rows = 3) =>
  `<label>${esc(title)}<textarea name="${name}" rows="${rows}">${esc(value)}</textarea></label>`;
const tick = (text, key, checked = false) =>
  `<label class="tick"><input type="checkbox" name="${key}" ${checked ? 'checked' : ''}>${esc(text)}</label>`;
function select(label, name, items, value = '') {
  return `<label>${esc(label)}<select name="${name}">${items
    .map((row) => {
      let [id, text] = Array.isArray(row) ? row : [row, row];
      return `<option value="${esc(id)}" ${String(id) === String(value) ? 'selected' : ''}>${esc(text)}</option>`;
    })
    .join('')}</select></label>`;
}
function values(form) {
  const d = Object.fromEntries(new FormData(form));
  for (const el of form.querySelectorAll('[type=checkbox]')) d[el.name] = el.checked;
  return d;
}
function notify(text) {
  const note = $('#notice');
  (modal.open ? modal : document.body).append(note);
  note.hidden = false;
  note.textContent = text;
  clearTimeout(timer);
  timer = setTimeout(() => (note.hidden = true), 6000);
}
function popup(title, html, wide = false) {
  if ($('#notice')) document.body.append($('#notice'));
  modal.className = wide ? 'wide' : '';
  modal.innerHTML =
    `<div class="bar"><h2>${esc(title)}</h2>${btn('Schließen', 'close', 'link')}</div>` + html;
  if (!modal.open) modal.showModal();
  modal.scrollTop = 0;
}
async function api(url, body) {
  const r = await fetch(
    '/api/' + url,
    body
      ? { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }
      : {},
  );
  const data = await r.json().catch(() => ({ error: 'Dienst nicht erreichbar.' }));
  if (!r.ok) {
    if (r.status === 401 && state.admin) location.reload();
    const error = new Error(data.error || 'Bitte Eingaben prüfen.');
    error.field = data.field;
    throw error;
  }
  return data;
}
function safe(fn) {
  return async (e) => {
    try {
      await fn(e);
    } catch (err) {
      notify(err.message);
    }
  };
}
document.addEventListener(
  'click',
  safe(async (e) => {
    const b = e.target.closest('button[data-action]');
    if (!b) return;
    if (b.dataset.action === 'close') {
      modal.close();
      return;
    }
    b.disabled = true;
    try {
      await action(b.dataset.action, Number(b.dataset.id), b);
    } finally {
      b.disabled = false;
    }
  }),
);
document.addEventListener(
  'submit',
  safe(async (e) => {
    e.preventDefault();
    const f = e.target;
    const b = e.submitter;
    if (b) b.disabled = true;
    try {
      await submit(f, values(f), b);
    } finally {
      if (b) b.disabled = false;
    }
  }),
);
const toPoint = (ll) => [+ll.lat.toFixed(6), +ll.wrap().lng.toFixed(6)];
function pin(label, color = '#1262d6') {
  return L.divIcon({
    className: 'pin',
    iconSize: [32, 32],
    html: `<div style="background:${color}">${esc(label)}</div>`,
  });
}
function mapAt(id, lines = [], school = true) {
  const p = state.profile.point;
  // Beim Linien- oder Schrittwechsel kann die Karte noch während des Zooms verschwinden.
  const map = L.map(id, {
    scrollWheelZoom: true,
    touchZoom: true,
    maxZoom: 19,
    zoomAnimation: !document.body.classList.contains('public'),
  }).setView(p || [51.2, 10.4], p ? 15 : 6);
  L.tileLayer(state.tiles, {
    attribution: '© <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>',
    maxZoom: 19,
  }).addTo(map);
  if (p && school)
    L.marker(p, { title: state.profile.school, icon: pin('⚑', '#15483e'), zIndexOffset: 1000 })
      .addTo(map)
      .bindPopup(
        Object.assign(document.createElement('span'), {
          textContent: state.profile.school + ' · ' + state.profile.address,
        }),
      );
  let bounds = p ? [p] : [];
  for (const l of lines) {
    if (!l.points.length) continue;
    L.polyline(l.points, {
      color: l.color,
      weight: 6,
      opacity: 0.88,
      dashArray: l.planned ? '9 10' : null,
      interactive: false,
    }).addTo(map);
    bounds.push(...l.points);
  }
  if (bounds.length > 1) map.fitBounds(bounds, { padding: [28, 28], maxZoom: 16, animate: false });
  const resize = new ResizeObserver(() => map.invalidateSize({ animate: false }));
  resize.observe(map.getContainer());
  map.on('unload', () => resize.disconnect());
  return map;
}
function startIcon() {
  return L.divIcon({
    className: 'start-pin',
    iconSize: [42, 52],
    iconAnchor: [21, 50],
    html: `<svg viewBox="0 0 42 52" aria-hidden="true">
      <path d="M21 49C17 43 2 31 2 21a19 19 0 1 1 38 0c0 10-15 22-19 28Z" fill="#ffd356" stroke="white" stroke-width="3"/>
      <g fill="#163e39" transform="translate(21 20) scale(.8) rotate(19) translate(-23 -23)">
        <path d="M12 30Q4 14 14 13Q23 13 21 29Z M13 33L21 32Q24 44 15 40Z"/>
        <path d="M27 21Q23 6 33 6Q43 8 35 23Z M27 24L35 26Q33 37 26 31Z"/>
      </g></svg>`,
  });
}
function pointPicker(id, initial, lines = [], school = true, onChange = null) {
  const map = mapAt(id, lines, school);
  let p = initial,
    marker;
  function place(ll) {
    p = ll;
    marker?.remove();
    if (p) {
      marker = L.marker(p, {
        draggable: true,
        icon: school ? startIcon() : pin('⚑', '#15483e'),
        title: school ? 'Startpunkt verschieben' : 'Schule verschieben',
        zIndexOffset: 1200,
      }).addTo(map);
      marker.on('dragend', () => {
        p = toPoint(marker.getLatLng());
        onChange?.(p);
      });
    }
    onChange?.(p);
  }
  if (p) {
    place(p);
    map.setView(p, 16, { animate: false });
  }
  map.on('click', (e) => place(toPoint(e.latlng)));
  if (!onChange) {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'link';
    button.textContent = 'Punkt entfernen';
    button.onclick = () => place(null);
    $('#' + id).after(button);
  }
  return {
    map,
    clear: () => place(null),
    value: () => p,
    placeCenter: () => place(toPoint(map.getCenter())),
  };
}

function familyFields(f = {}, required = false, step = 0) {
  const must = required ? 'required' : '';
  if (step === 0) {
    const grades = [
      ...new Set(['Noch unbekannt', ...(state.profile.grades || []), !required && f.grade].filter(Boolean)),
    ];
    return (
      input('Vorname des Kindes', 'first', f.first, 'text', must) +
      input('Nachname des Kindes', 'last', f.last, 'text', must) +
      select('Schulklasse', 'grade', grades, f.grade)
    );
  }
  if (step === 1) {
    const second =
      input('Zweiter Elternteil', 'second', f.second) +
      input('Zweite Handynummer', 'phone2', f.phone2, 'tel');
    return (
      input('Name eines Elternteils', 'parent', f.parent, 'text', must) +
      input('Handynummer', 'phone', f.phone, 'tel', must) +
      (required
        ? `<details id="second-contact" ${f.second || f.phone2 ? 'open' : ''}>
        <summary>Zweiter Elternteil (optional)</summary><div class="pair">${second}</div></details>`
        : second) +
      select(
        'Könnt ihr begleiten?',
        'help',
        [['', 'Noch offen'], 'Gelegentlich', 'Regelmäßig', 'Aktuell nicht'],
        f.help,
      )
    );
  }
  return (
    input('Adresse mit Ort oder Punkt auf der Karte', 'address', f.address) +
    area('Nachricht', 'message', f.message)
  );
}
