'use strict';
const pages = ['Übersicht', 'Karte', 'Interessenten', 'Buslinien', 'Historie', 'Einstellungen', 'Sicherheit'];
let page = pages[0],
  filters = {},
  pick,
  editId,
  points,
  adminMap,
  group,
  selected = [],
  range = null;
const child = (id) => state.children.find((c) => c.id === id);
const line = (id) => state.lines.find((l) => l.id === id);
const assignment = (c) => (c.bus ? state.lines.find((l) => l.bus === c.bus) : line(c.line));
const busName = (id) => state.sync.buses.find((b) => b.id === id)?.name || (id ? 'Bus ' + id : '');
const lineName = (c) => assignment(c)?.draft.name || busName(c.bus) || '–';
const name = (c) => [c.form.first, c.form.last].filter(Boolean).join(' ') || c.display;
const date = (ts) => (ts ? new Date(ts * 1000).toLocaleString('de-DE') : '–');
const active = () => state.children.filter((c) => !c.archived);
const canonical = (s) =>
  (s || '')
    .trim()
    .normalize('NFKC')
    .toLowerCase()
    .split(/[.\s]+/)[0];
const source = (c) => c.participant && !Object.values(c.form).some(Boolean) && !c.notes;
function matches(c) {
  const first = canonical(c.form.first || c.display);
  return state.children
    .filter(
      (o) =>
        c.id !== o.id &&
        !c.dismissed.includes(o.id) &&
        !o.dismissed.includes(c.id) &&
        ((first && first === canonical(o.form.first || o.display)) ||
          (c.form.phone && o.form.phone === c.form.phone && c.form.first === o.form.first)),
    )
    .sort(
      (a, b) =>
        Number(b.bus === c.bus) - Number(a.bus === c.bus) ||
        Number(b.stop === c.stop) - Number(a.stop === c.stop),
    );
}
const tests = {
  Neu: (c) => c.status === 'Neu',
  'Noch offen': (c) => !c.line && !c.bus && !c.needs_route,
  'Neue Linie nötig': (c) => c.needs_route,
  Zugeordnet: (c) => c.line || c.bus,
  'Bereit zur Freigabe': (c) => c.status === 'Zugesagt' && c.line && !c.participant && !c.pending,
  'Übernahme läuft': (c) => c.pending,
  'In Haupt-App': (c) => c.participant,
  'Ohne Station': (c) => c.participant && !c.stop,
  'Ohne Kartenpunkt': (c) => !c.form.point,
  Prüfen: (c) => c.review || matches(c).length,
};
function badge(c) {
  return c.archived
    ? 'Archiviert'
    : c.review
      ? 'Prüfen'
      : c.pending
        ? 'Übernahme läuft'
        : c.participant
          ? c.stop
            ? 'Aktiv'
            : 'Ohne Station'
          : c.needs_route
            ? 'Neue Linie nötig'
            : c.status;
}
async function reload(next = page) {
  try {
    state = await api('admin/state');
  } catch (e) {
    if (e.message === 'Bitte erneut anmelden.') {
      login();
      return;
    }
    throw e;
  }
  render(next);
}
function render(next) {
  page = next;
  $('#school').textContent = state.profile.school || 'Organisation';
  $('#nav').innerHTML =
    pages.map((t, i) => btn(t, 'page', t === page ? 'selected' : 'link', i)).join('') +
    btn('Abmelden', 'logout');
  $('#foot').innerHTML = '<a href="/">Zur Webseite ↗</a>';
  if (adminMap) {
    adminMap.remove();
    adminMap = null;
  }
  root.innerHTML = `<div class="bar"><h1>${page}</h1>${btn('Aktualisieren', 'refresh', 'soft')}</div>`;
  if (page === 'Übersicht') root.insertAdjacentHTML('beforeend', dashboard());
  if (['Karte', 'Interessenten', 'Historie'].includes(page)) directory();
  if (page === 'Buslinien') root.insertAdjacentHTML('beforeend', routes());
  if (page === 'Sicherheit') root.insertAdjacentHTML('beforeend', securityView());
  if (page === 'Einstellungen') settings();
}
function dashboard() {
  const sync = state.sync;
  return `${!state.profile.online ? `<section class="banner"><h2>Willkommen im Organisationsteam!</h2><p>Die Anmeldung ist noch geschlossen. Hinterlege zuerst eure Schule und die Kontaktinformationen. Zeichne anschließend die Linien und schalte eure Seite frei.</p>${btn('Schule einrichten', 'page', 'primary', 5)}</section>` : ''}
 <section class="stats">${['Neu', 'Neue Linie nötig', 'In Haupt-App', 'Bereit zur Freigabe', 'Ohne Station', 'Prüfen'].map((label) => `<button data-action="filter" data-filter="${label}"><strong>${active().filter(tests[label]).length}</strong>${label}</button>`).join('')}</section>
 <div class="bar"><h2>Zuletzt eingegangen</h2>${btn('Zur Karte →', 'page', 'primary', 1)}</div>${list(active().slice(0, 6))}
 <p>${sync.error ? 'Abgleich fehlgeschlagen. Verbindung und Dienste prüfen. ' : ''}Letzter Abgleich · ${date(sync.success)}</p>`;
}
function list(rows) {
  return (
    rows
      .map(
        (
          c,
        ) => `<article class="row" id="row-${c.id}"><button data-action="child" data-id="${c.id}" class="link"><strong>${esc(name(c))}</strong><small>${esc(c.form.grade || 'Klasse offen')} · ${esc(lineName(c))}</small></button>
 <div>${esc(c.form.parent)}<small><a href="tel:${esc(c.form.phone || '')}">${esc(c.form.phone)}</a></small></div>
 <span class="badge">${esc(badge(c))}</span>${page === 'Karte' && c.form.point ? btn('Zeigen', 'focus', 'link', c.id) : ''}${c.archived ? date(c.archived) : ''}</article>`,
      )
      .join('') || '<p>Keine passenden Einträge.</p>'
  );
}
function directory() {
  const map = page === 'Karte';
  root.insertAdjacentHTML(
    'beforeend',
    `<form id="filters" class="filters">
 ${input('Suche', 'q', filters.q, 'search')}${select('Bearbeitung', 'status', [['', 'Alle'], ...new Set([...Object.keys(tests), ...state.states])], filters.status)}
 ${select('Linie', 'line', [['', 'Alle'], ...state.lines.map((l) => [l.id, l.draft.name]), ...state.sync.buses.filter((b) => !state.lines.some((l) => l.bus === b.id)).map((b) => ['b' + b.id, b.name])], filters.line)}
 ${select('Klasse', 'grade', [['', 'Alle'], ...new Set(state.children.map((c) => c.form.grade).filter(Boolean))], filters.grade)}${btn('Zurücksetzen', 'reset')}</form>
 <div class="${map ? 'split' : ''}">${map ? `<div><div id="map" class="map tall"></div><div class="actions">${btn('Bereich auswählen', 'range')}${btn('Auswahl löschen', 'clear')}${btn('Linie planen', 'plan', 'primary')}</div><small id="rangeInfo"></small></div>` : ''}
 <div><p id="count"></p><div id="list"></div></div></div>`,
  );
  if (map) {
    adminMap = mapAt(
      'map',
      state.lines.map((l) => l.draft),
    );
    group = L.markerClusterGroup({ maxClusterRadius: 32 }).addTo(adminMap);
  }
  $('#filters').oninput = () => fill(false);
  fill(true);
}
function fill(fit) {
  filters = values($('#filters'));
  const rows = state.children.filter(
    (c) =>
      !!c.archived === (page === 'Historie') &&
      (!filters.status || (tests[filters.status] ? tests[filters.status](c) : filters.status === c.status)) &&
      (!filters.line || filters.line === String(assignment(c)?.id) || filters.line === 'b' + c.bus) &&
      (!filters.grade || c.form.grade === filters.grade) &&
      [name(c), c.display, c.form.parent, c.form.phone, c.form.address, c.stop]
        .join(' ')
        .toLowerCase()
        .includes(filters.q.toLowerCase()),
  );
  $('#list').innerHTML = list(rows);
  $('#count').textContent =
    rows.length +
    (rows.length === 1 ? ' Kind · ' : ' Kinder · ') +
    rows.filter((c) => !c.form.point).length +
    ' ohne Kartenpunkt';
  if (!adminMap) return;
  group.clearLayers();
  for (const c of rows.filter((c) => c.form.point)) {
    const l = assignment(c)?.draft;
    const marker = L.marker(c.form.point, {
      title: name(c),
      icon: pin(
        c.participant ? '✓' : c.needs_route ? '!' : l ? '●' : c.status === 'Neu' ? '+' : '?',
        l?.color || (c.needs_route ? '#ca550a' : c.status === 'Neu' ? '#1262d6' : '#966a00'),
      ),
    });
    marker.on('click', () => {
      highlight(c.id);
      details(c);
    });
    group.addLayer(marker);
  }
  if (fit && group.getLayers().length)
    adminMap.fitBounds(group.getBounds(), { maxZoom: 16, padding: [32, 32] });
  selected = range ? rows.filter((c) => c.form.point && range.getBounds().contains(c.form.point)) : [];
  $('#rangeInfo').textContent = range
    ? selected.length +
      ' Kinder aus ca. ' +
      new Set(selected.map((c) => c.form.phone || c.id)).size +
      ' Familien im Bereich'
    : '';
}
function highlight(id) {
  document.querySelectorAll('.row').forEach((el) => el.classList.remove('selected'));
  const row = $('#row-' + id);
  if (row) {
    row.classList.add('selected');
    row.scrollIntoView({ block: 'nearest' });
  }
}
function selectRange() {
  if (range) range.remove();
  range = null;
  fill(false);
  $('#rangeInfo').textContent = 'Zwei gegenüberliegende Ecken auf der Karte antippen.';
  adminMap.once('click', (e) => {
    const start = e.latlng;
    $('#rangeInfo').textContent = 'Jetzt die gegenüberliegende Ecke antippen.';
    adminMap.once('click', (end) => {
      range = L.rectangle([start, end.latlng], { weight: 2, fillOpacity: 0.08 }).addTo(adminMap);
      fill(false);
    });
  });
}
function details(c) {
  editId = c.id;
  const f = c.form,
    arch = c.archived,
    locked = arch || c.pending;
  const similar = matches(c);
  const contact = (person, phone) =>
    phone
      ? `<div class="actions">${esc(person)} <a href="tel:${esc(phone)}">${esc(phone)}</a><a href="https://wa.me/${phone.slice(1)}" target="_blank" rel="noopener noreferrer">WhatsApp ↗</a></div>`
      : '';
  const candidate = (o) =>
    `${esc(name(o))} · ${esc(lineName(o))} · ${esc(o.stop || 'ohne Station')} · ${o.archived ? 'Archiv ' + date(o.archived) : date(o.created)}`;
  const choices = state.children.filter(
    (o) =>
      o.id !== c.id &&
      !c.dismissed.includes(o.id) &&
      (source(c) ? !o.participant && !o.pending : !c.participant && !c.pending && source(o)),
  );
  popup(
    name(c),
    `<p>${candidate(c)} · ${badge(c)} · ${esc(c.display)}</p>
 ${contact(f.parent, f.phone)}${contact(f.second, f.phone2)}
 ${similar.length ? `<div class="banner"><h3>Mögliche Übereinstimmung</h3>${similar.map((o) => `<p>${candidate(o)}</p>${choices.includes(o) ? btn('Wieder verknüpfen', 'link', 'primary', o.id) : ''}${btn('Unterschiedliche Kinder', 'dismiss', 'link', o.id)}`).join('')}</div>` : ''}
 ${
   choices.length
     ? `<details><summary>Mit vorhandenem Kind verknüpfen</summary>${select(
         'Gegenstück',
         'other',
         choices.map((o) => [
           o.id,
           [name(o), lineName(o), o.stop, date(o.archived || o.created)].join(' · '),
         ]),
       )}${btn('Verknüpfen', 'link')}</details>`
     : ''
 }
 <form id="child"><fieldset ${locked ? 'disabled' : ''}>
 <div class="grid">${familyFields(f, false, 0)}${familyFields(f, false, 1)}</div>
 ${familyFields(f, false, 2)}<p>Wunschlinie · ${esc(f.wish || 'offen')}</p>
 <div id="location" class="map small"></div>
 ${!c.participant ? select('Bearbeitungsstand', 'status', state.states, c.status) + select('Zuordnung', 'line', [['', 'Noch offen'], ...state.lines.map((l) => [l.id, l.draft.name])], c.line) + tick('Neue Linie nötig', 'needs_route', c.needs_route) : ''}
 ${area('Interne Notizen', 'notes', c.notes)}${c.review ? tick('Änderung geprüft', 'reviewed') : ''}
 ${locked ? '' : '<button class="primary">Speichern</button>'}</fieldset></form>
 ${!arch && tests['Bereit zur Freigabe'](c) ? btn('In Haupt-App übernehmen', 'transfer', 'primary') : ''}
 <details><summary>Verlauf</summary>${c.history
   .slice()
   .reverse()
   .map((e) => `<p>${date(e.at)} · ${esc(e.actor)} · ${esc(e.action)}</p>`)
   .join('')}</details>
 ${btn('Auskunft herunterladen', 'export', 'link')}
 ${c.participant && Object.keys(c.form).length ? btn('Private Angaben löschen', 'redact', 'danger') : ''}
 ${!c.participant && !c.pending ? btn('Dauerhaft löschen', 'erase', 'danger') : ''}`,
    true,
  );
  pick = pointPicker(
    'location',
    f.point,
    state.lines.map((l) => l.draft),
  );
}
async function change(op, data = {}) {
  const c = child(editId);
  await api('admin/child', { ...data, op, id: c.id, version: c.version });
  await reload();
  modal.close();
  if (op === 'save' && child(c.id) && !child(c.id).archived) details(child(c.id));
  notify('Änderung gespeichert.');
}
function routes() {
  return `<div class="actions">${btn('+ Neue Linie', 'plan', 'primary')}</div><div class="grid">${state.lines
    .map(
      (l) => `<article class="panel"><h2><i style="background:${l.draft.color}"></i>${esc(l.draft.name)}</h2>
 <p>${l.published ? 'Veröffentlicht' : 'Entwurf'} · ${esc(busName(l.bus) || 'Kein Bus verknüpft')}</p>${btn('Linie bearbeiten', 'edit', 'soft', l.id)}
 ${list(active().filter((c) => assignment(c) === l))}</article>`,
    )
    .join('')}
 ${state.sync.buses
   .filter((b) => !state.lines.some((l) => l.bus === b.id))
   .map(
     (b) =>
       `<article class="panel"><h2>${esc(b.name)}</h2>${btn('Auf Karte einzeichnen', 'fromBus', 'soft', b.id)}${list(active().filter((c) => c.bus === b.id))}</article>`,
   )
   .join('')}</div>`;
}
function editor(id, bus, selection = []) {
  editId = id;
  const l = line(id),
    d = l?.draft || {};
  bus = l?.bus || bus;
  points = d.points?.slice() || [];
  const undo = [];
  popup(
    'Linie bearbeiten',
    `<form id="line"><div class="grid">${input('Linienname', 'name', d.name || busName(bus), 'text', 'required')}${input('Farbe', 'color', d.color || '#1262d6', 'color')}
 ${select('Bus aus der Haupt-App', 'bus', [['', 'Keine Verknüpfung'], ...state.sync.buses.map((b) => [b.id, b.name])], bus)}${tick('Geplante Linie', 'planned', d.planned)}</div>
 ${area('Öffentliche Beschreibung', 'description', d.description, 2)}
 <p>Tippen setzt einen Wegpunkt. Ziehen verschiebt ihn, Antippen löscht ihn. Über + fügst du Zwischenpunkte ein. Orange Punkte bleiben privat.</p>
 <div id="editor" class="map"></div><div class="actions">${btn('Rückgängig', 'undo')}${btn('Vorschau', 'preview')}</div>
 <div class="actions"><button value="save">Entwurf speichern</button><button class="primary" value="publish">Veröffentlichen</button>${l?.published ? '<button value="hide">Veröffentlichung beenden</button>' : ''}</div></form>`,
    true,
  );
  const map = mapAt('editor', []),
    layer = L.layerGroup().addTo(map);
  for (const c of selection) L.marker(c.form.point, { icon: pin('●', '#ca550a'), title: name(c) }).addTo(map);
  const bounds = points.concat(selection.map((c) => c.form.point));
  if (state.profile.point) bounds.push(state.profile.point);
  if (bounds.length) map.fitBounds(bounds, { padding: [22, 22], maxZoom: 16 });
  let preview = false;
  function mutate(fn) {
    undo.push(points.slice());
    fn();
    draw();
  }
  function draw() {
    layer.clearLayers();
    const data = values($('#line'));
    L.polyline(points, {
      color: data.color,
      weight: 6,
      dashArray: data.planned ? '9 10' : null,
      interactive: false,
    }).addTo(layer);
    if (preview) return;
    points.forEach((p, i) => {
      const m = L.marker(p, { draggable: true, icon: pin(i + 1, data.color), zIndexOffset: 1400 }).addTo(
        layer,
      );
      m.on('click', () => mutate(() => points.splice(i, 1)));
      m.on('dragend', () => mutate(() => (points[i] = toPoint(m.getLatLng()))));
      if (i) {
        const mid = p.map((v, k) => (v + points[i - 1][k]) / 2);
        L.marker(mid, { icon: pin('+', '#526773'), opacity: 0.72 })
          .on('click', () => mutate(() => points.splice(i, 0, mid)))
          .addTo(layer);
      }
    });
  }
  map.on('click', (e) => {
    if (!preview) mutate(() => points.push(toPoint(e.latlng)));
  });
  $('#line').oninput = draw;
  $('[data-action=undo]').onclick = (e) => {
    e.stopPropagation();
    points = undo.pop() || points;
    draw();
  };
  $('[data-action=preview]').onclick = (e) => {
    e.stopPropagation();
    preview = !preview;
    e.target.textContent = preview ? 'Weiter bearbeiten' : 'Vorschau';
    draw();
  };
  draw();
}
function settings() {
  const p = state.profile;
  root.insertAdjacentHTML(
    'beforeend',
    `<form id="settings" class="panel"><h2>1 · Schule und Klassen</h2><div class="grid">${input('Name der Schule', 'school', p.school)}${input('Schuladresse', 'address', p.address)}</div>
 ${input('Klassen mit Kommas trennen', 'grades', (p.grades || []).join(', '))}
 <p>Zoome zur Schule und tippe auf den Eingang.</p><div id="schoolmap" class="map"></div>
 <h2>2 · Elterninitiative</h2>${input('Name der Initiative', 'initiative', p.initiative)}${area('Begrüßung (optional)', 'intro', p.intro)}${area('Kontakt', 'contact', p.contact)}${area('Eigene FAQ · je Zeile Frage | Antwort, leer für Standardfragen', 'faq', p.faq, 5)}
 <h2>3 · Veröffentlichung</h2>${area('Impressum', 'legal', p.legal, 5)}${area('Datenschutzinformationen', 'privacy', p.privacy, 6)}
 ${tick('Webseite und Anmeldung freischalten', 'online', p.online)}<button class="primary">Einstellungen speichern</button></form>`,
  );
  pick = pointPicker('schoolmap', p.point, [], false);
}
async function action(op, id, button) {
  switch (op) {
    case 'page':
      if (!['Karte', 'Interessenten'].includes(pages[id]) || !['Karte', 'Interessenten'].includes(page))
        filters = {};
      range = null;
      render(pages[id]);
      break;
    case 'refresh':
      range = null;
      await reload();
      break;
    case 'filter':
      filters = { status: button.dataset.filter };
      render('Interessenten');
      break;
    case 'reset':
      filters = {};
      range = null;
      render(page);
      break;
    case 'child':
      if (adminMap) {
        highlight(id);
        if (child(id).form.point) adminMap.setView(child(id).form.point, 18);
      }
      details(child(id));
      break;
    case 'focus':
      adminMap.setView(child(id).form.point, 19);
      highlight(id);
      break;
    case 'range':
      selectRange();
      break;
    case 'clear':
      if (range) range.remove();
      range = null;
      fill(false);
      break;
    case 'plan':
      editor(0, null, adminMap && range ? selected : []);
      break;
    case 'fromBus':
      editor(0, id);
      break;
    case 'edit':
      editor(id);
      break;
    case 'link':
    case 'dismiss': {
      const other = child(id || +modal.querySelector('[name=other]').value);
      if (
        op === 'link' &&
        !confirm(
          'Dasselbe Kind? Die privaten Angaben bleiben erhalten und werden mit diesem Haupt-App-Eintrag verbunden.',
        )
      )
        return;
      const original = child(editId);
      if (op === 'link' && original.participant) {
        editId = other.id;
        await change(op, { other: original.id, otherVersion: original.version });
      } else await change(op, { other: other.id, otherVersion: other.version });
      break;
    }
    case 'transfer': {
      const c = child(editId);
      let display = c.form.first || name(c);
      if (active().some((o) => o.id !== c.id && canonical(o.display) === canonical(display)))
        display += ' ' + (c.form.last || '').slice(0, 1) + '.';
      const reply = prompt(
        'Übernahme in ' + lineName(c) + ' ohne Station. Welcher Name soll für alle im Bus sichtbar sein?',
        display,
      );
      if (reply) await change(op, { display: reply });
      break;
    }
    case 'export': {
      if (!confirm('Die Datei enthält persönliche Daten. Nur geschützt speichern und vor Weitergabe prüfen.'))
        return;
      const c = child(editId);
      const file = new Blob(
        [
          JSON.stringify(
            {
              Anmeldung: c.form,
              Status: c.status,
              Linie: lineName(c),
              Station: c.stop,
              Anzeigename: c.display,
            },
            null,
            2,
          ),
        ],
        { type: 'application/json' },
      );
      const link = document.createElement('a');
      link.href = URL.createObjectURL(file);
      link.download = 'Auskunft.json';
      link.click();
      setTimeout(() => URL.revokeObjectURL(link.href), 1000);
      break;
    }
    case 'redact':
      if (
        confirm(
          'Alle privaten Angaben, Kontakte und Notizen dauerhaft löschen? Der Eintrag der Haupt-App bleibt bestehen.',
        )
      )
        await change(op);
      break;
    case 'erase':
      if (confirm('Diesen Datensatz unwiderruflich löschen?')) await change(op);
      break;
    default:
      await authAction(op, id);
  }
}
async function submit(f, d, b) {
  switch (f.id) {
    case 'filters':
      fill(false);
      return;
    case 'login':
      factors(await api('login', d));
      return;
    case 'code':
      await verified(d);
      return;
    case 'invite':
    case 'password':
      return authAction(f.id, 0, d);
    case 'settings':
      await api('admin/profile', { ...d, version: state.version, point: pick() });
      break;
    case 'child':
      return change('save', { ...d, point: pick(), line: +d.line || null });
    case 'line':
      await api('admin/line', {
        ...d,
        op: b?.value,
        id: editId,
        version: line(editId)?.version,
        points,
        bus: +d.bus || null,
      });
      break;
  }
  await reload();
  modal.close();
  notify('Gespeichert.');
}
safe(() => reload())();
