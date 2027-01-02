'use strict';

const reviewStatus = 'Prüfen';
const needsReview = (c) => c.status === reviewStatus;
const drafts = new Map();
const directoryPages = ['Interessenten', 'Karte', 'Historie'];
const rowFor = (id) => $('#row-' + id);
const symbolOptions = () => Object.entries(state.symbols);
const groupFilters = () => [['', 'Alle'], ['none', 'Ohne Gruppe'], ...symbolOptions()];
const matchesSymbol = (c, symbol) => !symbol || (c.symbol || 'none') === symbol;
const stamp = (t) =>
  t ? new Date(t * 1000).toLocaleString('de-DE', { dateStyle: 'medium', timeStyle: 'short' }) : 'Unbekannt';
const glyph = (c) => state.symbols[c.symbol]?.split(' ')[0];

function greeting(template, person, first) {
  const values = {
    Elternname: person,
    Kind: first,
    Schule: state.profile.school,
    Initiative: state.profile.initiative,
  };
  return template.replace(/\{(Elternname|Kind|Schule|Initiative)\}/g, (_, key) => values[key] || '');
}
function contact(c, second = false) {
  const f = c.form;
  const person = second ? f.second : f.parent;
  const phone = second ? f.phone2 : f.phone;
  if (!phone) return esc(person || '–');
  const message = greeting(state.whatsapp, person, f.first);
  const url = 'https://wa.me/' + phone.replace(/\D/g, '') + '?text=' + encodeURIComponent(message);
  return `<span class="contactName">${esc(person)}</span><span class="numbers"><a href="tel:${esc(phone)}">${esc(phone)}</a><a href="${esc(url)}" target="_blank" rel="noopener noreferrer" aria-label="WhatsApp mit ${esc(person)}">WhatsApp ↗</a></span>`;
}
function communication() {
  root.insertAdjacentHTML(
    'beforeend',
    `<section class="panel"><h2>WhatsApp-Begrüßung</h2>
  <p>Der Link öffnet einen Entwurf für den gewählten Elternteil. Ihr prüft und sendet ihn selbst. Der Status bleibt unverändert.</p>
  <div class="grid"><form id="communication">
  ${area('Nachricht für das gesamte Team', 'whatsapp', state.whatsapp, 9)}
  <small>Platzhalter zum Einfügen</small>
  <div class="actions">${['Elternname', 'Kind', 'Schule', 'Initiative'].map((k) => btn('{' + k + '}', 'insert')).join('')}</div>
  <div class="actions"><button class="primary">Vorlage speichern</button>${btn('Standardtext einsetzen', 'standard', 'link')}</div></form>
  <div><h3>Vorschau mit Beispieldaten</h3><div class="pre banner" id="sample"></div>
  <small>Der Text im Link wird beim Öffnen an WhatsApp übermittelt. Verwendet persönliche Angaben nur, wenn sie nötig sind.</small></div></div></section>`,
  );
  root.insertAdjacentHTML('beforeend', mailPanel());
  const el = $('#communication textarea');
  el.maxLength = 2000;
  el.oninput = () =>
    ($('#sample').textContent = greeting(el.value.trim() || state.defaultWhatsapp, 'Anna Fischer', 'Emma'));
  el.oninput();
}

function distance(c) {
  if (!c.form.point || !state.profile.point) return '';
  const meters = L.latLng(c.form.point).distanceTo(state.profile.point);
  return (
    (meters < 1000
      ? Math.round(meters) + ' m'
      : (meters / 1000).toLocaleString('de-DE', { maximumFractionDigits: 1 }) + ' km') + ' Luftlinie'
  );
}
function fitSchool(map, points) {
  const bounds = L.latLngBounds(points);
  if (state.profile.point) bounds.extend(state.profile.point);
  if (bounds.isValid())
    map.fitBounds(bounds, {
      maxZoom: 17,
      paddingTopLeft: [56, 58],
      paddingBottomRight: [40, 40],
      animate: false,
    });
}
function personMarker(c) {
  const label = glyph(c) || { Neu: '+', Kontaktiert: '✓', Warteliste: '!' }[c.status];
  return L.marker(c.form.point, {
    title: name(c),
    icon: pin(label, palette[c.status]),
    bubblingMouseEvents: false,
  });
}
function selector(c, key, label, items, current) {
  return `<select name="${key}" aria-label="${label} für ${esc(name(c))}">${items.map(([id, text]) => `<option aria-label="${esc(text)}" value="${esc(id)}" ${id === current ? 'selected' : ''}>${esc(key === 'symbol' ? text.split(' ')[0] : text)}</option>`).join('')}</select>`;
}
function details(c) {
  const f = c.form;
  return `<div class="facts">
    <span>Angemeldet</span><strong>${stamp(c.created)}${c.created ? ' Uhr' : ''}</strong>
    ${f.second || f.phone2 ? `<span>2. Kontakt</span><div>${contact(c, true)}</div>` : ''}
    <span>Begleitung</span><strong>${esc(f.help || '–')}</strong>
    ${f.message ? `<span>Nachricht</span><div class="pre">${esc(f.message)}</div>` : ''}
    ${
      archived()
        ? `<span>Wunschlinie</span><div>${esc(f.wish || 'Noch offen')}</div>
      <span>Notiz</span><div class="pre">${esc(c.notes || '–')}</div>
      <span>Startpunkt</span><div>${c.form.point ? btn(distance(c) || 'Karte anzeigen', 'historyMap', 'link', c.id) : 'Ohne Kartenpunkt'}</div>`
        : ''
    }
  </div>
  <details><summary>Verlauf</summary>${c.history
    .slice()
    .reverse()
    .map((e) => `<p>${stamp(e.at)} · ${esc(e.actor)} · ${esc(e.action)}</p>`)
    .join('')}</details>
  <div class="actions">${archived() ? btn('Wieder öffnen', 'restore', 'primary', c.id) : ''}${btn('Auskunft herunterladen', 'export', 'link', c.id)}${btn('Dauerhaft löschen', 'erase', 'danger', c.id)}</div>`;
}
function list(rows) {
  if (!rows.length) return '<p>Keine passenden Einträge.</p>';
  const head = [
    'Gruppe',
    'Kind · Klasse',
    'Eltern & Kontakt',
    ...(archived() ? ['Linie', 'Abschluss', 'Löschung'] : ['Wunschlinie · Start', 'Status', 'Zuordnung']),
  ];
  return (
    `<div class="row heading">${head.map((h) => `<span>${h}</span>`).join('')}</div>` +
    rows
      .map((c) => {
        const f = c.form;
        const draft = drafts.get(c.id);
        return `<article class="row" data-child="${c.id}" id="row-${c.id}">
      <div class="symbol">${archived() ? glyph(c) || '–' : selector(c, 'symbol', 'Gruppe', [['', '○ Ohne Gruppe'], ...symbolOptions()], c.symbol || '')}</div>
      <div class="kid"><button type="button" class="link" data-action="child" data-id="${c.id}" aria-expanded="false"><strong>${esc(name(c))}</strong> <span>⌄</span></button>
      <small title="Angemeldet am ${stamp(c.created)}">${esc(f.grade === 'Noch unbekannt' ? 'Offen' : f.grade || '–')} · ${c.created ? 'seit ' + date(c.created) : 'Datum unbekannt'}</small></div>
      <div class="parent">${contact(c)}</div>
      ${
        archived()
          ? `<span class="wish">${esc(c.closed_line || c.status)}</span><span class="status">Abschluss<br>${date(c.archived)}</span><span class="assignment">Löschung<br>${date(c.expires)}</span>`
          : `<div class="wish">${esc(f.wish || 'Noch offen')}${f.point ? btn(distance(c) || 'Auf Karte', 'focus', 'link', c.id) : '<small>Ohne Kartenpunkt</small>'}</div>
      <div class="status"><div style="--status:${palette[c.status]}">${selector(
        c,
        'status',
        'Status',
        state.states.map((s) => [s, s]),
        c.status,
      )}</div>
        ${btn(c.notes || draft ? '● Notiz' : '＋ Notiz', 'note', 'link', c.id)}</div>
      <div class="assignment">${selector(c, 'line', 'Linie', [['', 'Linie wählen'], ...state.lines.map((l) => [l.id, l.draft.name])], '')}</div>
      <div class="confirmation" hidden><span></span>${btn('Zuordnen & abschließen', 'assign', 'primary', c.id)}${btn('Abbrechen', 'cancelAssign', 'link', c.id)}</div>
      <div class="note-box" ${draft ? '' : 'hidden'}></div>`
      }
      <div class="row-details" hidden></div></article>`;
      })
      .join('')
  );
}
function reviewList(rows) {
  return (
    rows
      .map(
        (c) => `<article class="review-item" id="row-${c.id}">
    <div class="bar"><strong>${esc(name(c))} · ${esc(c.form.grade)}</strong><small>${stamp(c.created)} · Löschung am ${date(c.expires)}</small></div>
    <p>${esc(c.history.at(-1)?.action)}</p>
    <div>${esc(c.form.parent)} · ${esc(c.form.phone)} ${esc(c.form.second)} ${esc(c.form.phone2)}</div>
    <div class="pre">${esc(c.form.message)}</div><small>${esc(c.form.wish || 'Wunschlinie offen')} · ${distance(c)}</small>
    <div class="actions">${btn('Freigeben', 'approve', 'primary', c.id)} ${btn('Spam löschen', 'erase', 'danger', c.id)}</div>
  </article>`,
      )
      .join('') || '<p>Keine offenen Prüfungen.</p>'
  );
}

function updateTabs() {
  if (archived()) return;
  const all = state.children.filter((c) => !c.archived && !needsReview(c));
  const count = state.children.filter(needsReview).length;
  $('.tabs').innerHTML = ['', ...state.states]
    .map((s, i) =>
      btn(
        (s || 'Alle') + ' · ' + all.filter((c) => !s || c.status === s).length,
        'filter',
        (filters.status || '') === s ? 'selected' : 'soft',
        i,
      ),
    )
    .join('');
  if (count || filters.status === reviewStatus)
    $('.tabs').insertAdjacentHTML(
      'beforeend',
      btn('Prüfen · ' + count, 'review', filters.status === reviewStatus ? 'selected' : 'soft'),
    );
}
function directory() {
  const map = page === 'Karte';
  const all = state.children.filter(
    (c) => !!c.archived === archived() && needsReview(c) === (filters.status === reviewStatus),
  );
  const expanded = filters.route || filters.grade || filters.symbol || filters.missing;
  root.insertAdjacentHTML(
    'beforeend',
    `
    ${archived() ? '' : '<div class="actions tabs"></div>'}
    <form id="filters" class="filters ${expanded ? 'expanded' : ''}">
    ${input('Suche', 'q', filters.q, 'search', 'placeholder="Kind, Eltern, Telefon …"')}${btn('Filter', 'expand', 'more')}
    ${select(archived() ? 'Linie' : 'Wunschlinie', 'route', [['', 'Alle'], ...new Set(all.map((c) => (archived() ? c.closed_line || c.status : c.form.wish)).filter(Boolean))], filters.route)}
    ${select('Klasse', 'grade', [['', 'Alle'], ...new Set(all.map((c) => c.form.grade).filter(Boolean))], filters.grade)}
    ${select('Gruppe', 'symbol', groupFilters(), filters.symbol)}
    ${!archived() && all.some((c) => !c.form.point) ? tick('Ohne Kartenpunkt', 'missing', filters.missing) : ''}
    ${btn('Zurücksetzen', 'reset', 'link')}</form>
    <div class="${map ? 'split' : ''}">${
      map
        ? `<div><div id="map" class="map tall"></div>
      <div class="actions">${btn('Bereich auswählen', 'range')}${btn('Auswahl löschen', 'clear')}${btn('Linie planen', 'plan', 'primary')}</div>
      <small id="rangeInfo"></small><div id="bulk" hidden>${select('Gruppe für Auswahl', 'bulkSymbol', [['', 'Ohne Gruppe'], ...symbolOptions()])}${btn('Gruppe zuweisen', 'bulk')}</div></div>`
        : ''
    }
    <div><small id="count"></small><div class="${archived() ? 'history' : ''}" id="list"></div></div></div>`,
  );
  if (map) {
    adminMap = mapAt(
      'map',
      state.lines.map((l) => l.draft),
    );
    group = L.markerClusterGroup({ maxClusterRadius: 32, zoomToBoundsOnClick: false }).addTo(adminMap);
    group.on('clusterclick', (e) => {
      const ids = e.layer.getAllChildMarkers().map((m) => m.options.childId);
      fitSchool(
        adminMap,
        ids.map((id) => child(id).form.point),
      );
      document
        .querySelectorAll('#list article')
        .forEach((el) => el.classList.toggle('selected', ids.includes(+el.dataset.child)));
      rowFor(ids[0])?.scrollIntoView({ block: 'nearest' });
      notify(ids.length + ' Startpunkte in der Liste markiert.');
    });
  }
  $('#filters').oninput = () => fill(true);
  fill(true);
}
let focusPin;
function fill(fit, keep = false) {
  if (!$('#filters')) return;
  filters = { status: filters.status, ...values($('#filters')) };
  const rows = state.children.filter(
    (c) =>
      needsReview(c) === (filters.status === reviewStatus) &&
      !!c.archived === archived() &&
      (!filters.status || filters.status === c.status) &&
      (!filters.route || filters.route === (archived() ? c.closed_line || c.status : c.form.wish)) &&
      (!filters.grade || filters.grade === c.form.grade) &&
      matchesSymbol(c, filters.symbol) &&
      (!filters.missing || !c.form.point) &&
      [name(c), c.form.parent, c.form.phone, c.form.second, c.form.phone2, c.closed_line]
        .join(' ')
        .toLowerCase()
        .includes(filters.q.toLowerCase()),
  );
  if (archived()) rows.sort((a, b) => b.archived - a.archived);
  updateTabs();
  if (filters.status === reviewStatus) {
    $('#list').innerHTML = reviewList(rows);
    $('#count').textContent = 'Ungeprüfte Anmeldungen · Freigeben verschickt keine weitere E-Mail';
    return;
  }
  const ids = new Set(rows.map((c) => c.id));
  const container = $('#list');
  if (keep && rows.length && rows.every((c) => rowFor(c.id))) {
    for (const row of container.querySelectorAll('article')) {
      const id = +row.dataset.child;
      if (!ids.has(id)) {
        row.remove();
        continue;
      }
      if (archived()) continue;
      const c = child(id);
      row.querySelector('[name=symbol]').value = c.symbol || '';
      const status = row.querySelector('[name=status]');
      status.value = c.status;
      status.parentNode.style.setProperty('--status', palette[c.status]);
      const info = row.querySelector('.row-details');
      if (!info.hidden) info.innerHTML = details(c);
    }
  } else {
    container.innerHTML = list(rows);
    for (const c of rows) if (drafts.has(c.id) && !archived()) openNote(c);
  }
  $('#count').textContent =
    rows.length + (rows.length === 1 ? ' Eintrag' : ' Einträge') + ' · Neueste zuerst';
  if (!adminMap) return;
  focusPin?.remove();
  focusPin = null;
  group.clearLayers();
  for (const c of rows.filter((c) => c.form.point)) {
    const marker = personMarker(c);
    marker.options.childId = c.id;
    marker.on('click', () => focusChild(c, true));
    group.addLayer(marker);
  }
  if (fit) fitSchool(adminMap, rows.map((c) => c.form.point).filter(Boolean));
  selected = range ? rows.filter((c) => c.form.point && range.getBounds().contains(c.form.point)) : [];
  $('#bulk').hidden = !selected.length;
  $('#rangeInfo').textContent = range
    ? selected.length +
      ' Kinder aus ca. ' +
      new Set(selected.map((c) => c.form.phone || c.id)).size +
      ' Familien im Bereich'
    : '';
}
function expandChild(c, open) {
  const row = rowFor(c.id),
    info = row.querySelector('.row-details');
  info.hidden = !open;
  row.querySelector('[data-action=child]').setAttribute('aria-expanded', String(open));
  info.map?.remove();
  info.map = null;
  info.innerHTML = open ? details(c) : '';
}
function focusChild(c, expand = false) {
  if (!adminMap) render('Karte');
  const row = rowFor(c.id);
  if (!row) return;
  fitSchool(adminMap, [c.form.point]);
  focusPin?.remove();
  focusPin = personMarker(c).setZIndexOffset(1200).addTo(adminMap);
  focusPin.on('click', () => focusChild(c, true));
  document.querySelectorAll('.row.selected').forEach((el) => el.classList.remove('selected'));
  row.classList.add('selected');
  if (expand) expandChild(c, true);
  row.scrollIntoView({ block: 'nearest' });
  if (!expand) $('#map').scrollIntoView({ block: 'nearest' });
}
let corner;
function clearRange() {
  if (corner) adminMap.off('click', corner);
  corner = null;
  range?.remove();
  range = null;
  fill(false, true);
}
function selectRange() {
  clearRange();
  $('#rangeInfo').textContent = 'Zwei gegenüberliegende Ecken auf der Karte antippen.';
  adminMap.once(
    'click',
    (corner = ({ latlng }) => {
      $('#rangeInfo').textContent = 'Jetzt die gegenüberliegende Ecke antippen.';
      adminMap.once(
        'click',
        (corner = (end) => {
          range = L.rectangle([latlng, end.latlng], { weight: 2, fillOpacity: 0.08 }).addTo(adminMap);
          fill(false, true);
        }),
      );
    }),
  );
}

// Änderungen in der Reihenfolge der Eingaben mit der zuletzt bestätigten Version senden.
let pending = Promise.resolve();
function enqueue(operation) {
  const job = pending.then(operation);
  pending = job.catch((error) => notify(error.message));
  return job;
}
async function writeChild(c, op, data = {}) {
  const result = await api('admin/child', { id: c.id, version: c.version, op, ...data });
  if (result.child) Object.assign(c, result.child);
  else state.children = state.children.filter((item) => item.id !== c.id);
}
function openNote(c) {
  const box = rowFor(c.id).querySelector('.note-box');
  box.hidden = false;
  const draft = drafts.get(c.id);
  box.innerHTML = `<label>Gemeinsame Notiz<textarea rows="2" maxlength="4000">${esc(draft?.text ?? c.notes)}</textarea></label>
    <small role="status"></small><div class="retry" hidden><div class="pre"></div>
    ${btn('Erneut speichern', 'retry', 'soft', c.id)} ${btn('Entwurf verwerfen', 'discard', 'link', c.id)}</div>`;
  const input = box.querySelector('textarea');
  input.oninput = () => {
    const draft = drafts.get(c.id) || {};
    draft.text = input.value;
    drafts.set(c.id, draft);
    clearTimeout(draft.timer);
    if (!draft.error) draft.timer = setTimeout(() => saveNote(c), 700);
    noteState(c);
  };
  input.onblur = () => saveNote(c);
  noteState(c);
}
function noteState(c) {
  const row = rowFor(c.id),
    box = row?.querySelector('.note-box');
  if (!box?.firstChild) return;
  const d = drafts.get(c.id);
  row.querySelector('[data-action=note]').textContent = c.notes || d ? '● Notiz' : '＋ Notiz';
  box.querySelector('small').textContent = d?.error || (d ? 'Wird gespeichert …' : 'Automatisch gespeichert');
  box.querySelector('.retry').hidden = !d?.error;
  box.querySelector('.retry .pre').textContent = d?.remote
    ? 'Gespeicherte Notiz im Team · ' + (d.remote.notes || 'leer')
    : '';
  box.querySelector('[data-action=retry]').textContent = d?.remote
    ? 'Meinen Text übernehmen'
    : 'Erneut speichern';
}
function saveNote(c) {
  const draft = drafts.get(c.id);
  if (!draft || draft.error || draft.queued) return;
  clearTimeout(draft.timer);
  draft.queued = true;
  enqueue(async () => {
    const notes = draft.text;
    try {
      await writeChild(c, 'update', { notes });
      if (notes === draft.text) drafts.delete(c.id);
    } catch (error) {
      draft.error = 'Nicht gespeichert. ' + error.message;
      if (error.status === 409) {
        const latest = await api('admin/state');
        draft.remote = latest.children.find((x) => x.id === c.id && !x.archived);
      }
    } finally {
      draft.queued = false;
      noteState(c);
      if (!draft.error && drafts.has(c.id)) saveNote(c);
      if (draft.error) notify(draft.error);
    }
  });
}
async function flushNotes() {
  for (const id of drafts.keys()) saveNote(child(id));
  while (true) {
    const current = pending;
    await current;
    if (current === pending) break;
  }
  if (drafts.size) {
    const id = drafts.keys().next().value;
    if (!rowFor(id)) {
      filters = {};
      render('Interessenten');
    }
    const box = rowFor(id).querySelector('.note-box');
    box.hidden = false;
    box.scrollIntoView({ block: 'nearest' });
    throw Error('Bitte die ungespeicherte Notiz prüfen.');
  }
}
window.addEventListener('beforeunload', (event) => {
  if (drafts.size) {
    event.preventDefault();
    event.returnValue = true;
  }
});

document.addEventListener('change', (event) => {
  const el = event.target;
  const row = el.closest('[data-child]');
  if (!row || el.tagName !== 'SELECT') return;
  const c = child(+row.dataset.child);
  const value = el.value;
  if (el.name === 'line') {
    const confirm = row.querySelector('.confirmation');
    confirm.hidden = !value;
    if (value)
      confirm.querySelector('span').textContent =
        'Mit ' + line(+value).draft.name + ' abschließen und ein Jahr archivieren?';
    return;
  }
  el.disabled = true;
  enqueue(async () => {
    try {
      await writeChild(c, 'update', { [el.name]: value });
      fill(false, true);
    } catch (error) {
      el.value = c[el.name] || '';
      throw error;
    } finally {
      el.disabled = false;
    }
  });
});

async function directoryAction(op, id) {
  const c = child(id),
    row = rowFor(id);
  switch (op) {
    case 'child':
      expandChild(c, row.querySelector('.row-details').hidden);
      if (adminMap && c.form.point) focusChild(c);
      break;
    case 'focus':
      focusChild(c);
      break;
    case 'historyMap': {
      const info = row.querySelector('.row-details');
      const existing = info.querySelector('.map');
      if (existing) {
        info.map?.remove();
        info.map = null;
        existing.remove();
        return;
      }
      info.insertAdjacentHTML('beforeend', `<div class="map small" id="history-${id}"></div>`);
      const map = mapAt(
        'history-' + id,
        state.lines.map((l) => l.draft),
      );
      info.map = map;
      L.marker(c.form.point, { icon: startIcon() }).addTo(map);
      fitSchool(map, [c.form.point]);
      info.lastChild.scrollIntoView({ block: 'nearest' });
      break;
    }
    case 'note': {
      const box = row.querySelector('.note-box');
      if (!box.hidden) {
        box.hidden = true;
        return;
      }
      openNote(c);
      box.querySelector('textarea').focus();
      break;
    }
    case 'retry':
    case 'discard': {
      const d = drafts.get(id);
      if (d.remote) {
        Object.assign(c, d.remote);
        fill(false, true);
      }
      if (op === 'discard') drafts.delete(id);
      else {
        d.remote = d.error = null;
        saveNote(c);
      }
      if (rowFor(id)) openNote(c);
      break;
    }
    case 'range':
      selectRange();
      break;
    case 'clear':
      clearRange();
      break;
    case 'bulk': {
      const children = selected.map(({ id, version }) => ({ id, version }));
      const result = await api('admin/group', { children, symbol: $('#bulk select').value });
      for (const item of result.children) Object.assign(child(item.id), item);
      fill(false, true);
      notify('Gruppe für ' + children.length + ' Einträge gespeichert.');
      break;
    }
    case 'cancelAssign':
      row.querySelector('[name=line]').value = '';
      row.querySelector('.confirmation').hidden = true;
      break;
    case 'approve':
      await writeChild(c, 'approve');
      fill(false);
      notify('Anmeldung freigegeben.');
      break;
    case 'assign':
    case 'restore':
    case 'erase': {
      if (op === 'erase' && !confirm('Diesen Datensatz unwiderruflich löschen?')) return;
      const l = op === 'assign' ? line(+row.querySelector('[name=line]').value) : null;
      await writeChild(c, op, l ? { line: l.id, lineVersion: l.version } : {});
      fill(false, true);
      notify(
        op === 'restore'
          ? 'Zurück in der Interessentenliste.'
          : op === 'erase'
            ? 'Gelöscht.'
            : 'Zugeordnet und in der Historie gespeichert.',
      );
      break;
    }
  }
}
