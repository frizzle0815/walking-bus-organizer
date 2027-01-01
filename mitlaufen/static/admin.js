'use strict';
const pages = ['Interessenten', 'Karte', 'Buslinien', 'Historie', 'Einstellungen'];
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
const name = (c) => [c.form.first, c.form.last].filter(Boolean).join(' ') || 'Ohne Namen';
const date = (t) => new Date(t * 1000).toLocaleDateString('de-DE', { dateStyle: 'medium' });
const archived = () => page === 'Historie';
const palette = { Neu: '#1262d6', Kontaktiert: '#187854', Warteliste: '#bb5206' };
function contact(person, phone) {
  if (!phone) return esc(person || '–');
  return `<span class="contactName">${esc(person)}</span><span class="numbers"><a href="tel:${esc(phone)}">${esc(phone)}</a><a href="https://wa.me/${esc(phone.slice(1))}" target="_blank" rel="noopener noreferrer" aria-label="WhatsApp mit ${esc(person)}">WhatsApp ↗</a></span>`;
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
    pages
      .map((t, i) =>
        btn(t, 'page', t === (page === 'Sicherheit' ? 'Einstellungen' : page) ? 'selected' : 'link', i),
      )
      .join('') + btn('Abmelden', 'logout');
  $('#foot').innerHTML = '<a href="/">Zur Webseite ↗</a>';
  if (adminMap) {
    adminMap.remove();
    adminMap = null;
    range = null;
  }
  root.innerHTML = `<div class="bar"><h1>${page}</h1>${btn('Aktualisieren', 'refresh', 'soft')}</div>`;
  if (!state.profile.online && page === 'Interessenten')
    root.insertAdjacentHTML(
      'beforeend',
      `<div class="banner">Anmeldung noch geschlossen. ${btn('Schule einrichten', 'page', 'link', 4)}</div>`,
    );
  if (['Karte', 'Interessenten', 'Historie'].includes(page)) directory();
  if (page === 'Buslinien') root.insertAdjacentHTML('beforeend', routes());
  if (page === 'Sicherheit' || page === 'Einstellungen') {
    root.insertAdjacentHTML(
      'beforeend',
      `<div class="actions">${btn('Schule & Webseite', 'page', page === 'Einstellungen' ? 'selected' : 'soft', 4)}${btn('Sicherheit & Zugänge', 'security', page === 'Sicherheit' ? 'selected' : 'soft')}</div>`,
    );
    if (page === 'Sicherheit') root.insertAdjacentHTML('beforeend', securityView());
    else settings();
  }
}
function list(rows) {
  if (!rows.length) return '<p>Keine passenden Einträge.</p>';
  const head = [
    'Kind',
    'Klasse',
    'Eltern & Kontakt',
    ...(archived() ? ['Linie', 'Abschluss', 'Löschung'] : ['Adresse', 'Wunschlinie', 'Status']),
  ];
  return (
    `<div class="row heading">${head.map((h) => `<span>${h}</span>`).join('')}</div>` +
    rows
      .map((c) => {
        const f = c.form;
        return `<article class="row" id="row-${c.id}">
 <button data-action="child" data-id="${c.id}" class="link"><strong>${esc(name(c))}</strong></button>
 <span class="grade">${esc(f.grade === 'Noch unbekannt' ? 'Offen' : f.grade || '–')}</span>
 <div class="parent">${contact(f.parent, f.phone)}</div>
 ${
   archived()
     ? `<span>${esc(c.closed_line || c.status)}</span><span><small>Abschluss </small>${date(c.archived)}</span><span><small>Löschung </small>${date(c.expires)}</span>`
     : `<span class="address">${esc(f.address || (f.point ? 'Kartenpunkt' : '–'))}${adminMap && f.point ? btn('Zeigen', 'focus', 'link', c.id) : ''}</span>
 <span class="wish">${esc(f.wish || '–')}</span><span class="badge"><i style="background:${palette[c.status]}"></i>${esc(c.status)}</span>`
 }
 </article>`;
      })
      .join('')
  );
}
function directory() {
  const map = page === 'Karte';
  const all = state.children.filter((c) => !!c.archived === archived());
  root.insertAdjacentHTML(
    'beforeend',
    `
 ${archived() ? '' : `<div class="actions tabs">${['', ...state.states].map((s, i) => btn((s || 'Alle') + ' · ' + all.filter((c) => !s || c.status === s).length, 'filter', (filters.status || '') === s ? 'selected' : 'soft', i)).join('')}</div>`}
 <form id="filters" class="filters ${filters.route || filters.grade || filters.missing ? 'expanded' : ''}">
 ${input('Suche', 'q', filters.q, 'search', 'placeholder="Kind, Eltern, Telefon, Adresse …"')}
 ${btn('Filter', 'expand', 'more')}
 ${select(archived() ? 'Linie' : 'Wunschlinie', 'route', [['', 'Alle'], ...new Set(all.map((c) => (archived() ? c.closed_line || c.status : c.form.wish)).filter(Boolean))], filters.route)}
 ${select('Klasse', 'grade', [['', 'Alle'], ...new Set(all.map((c) => c.form.grade).filter(Boolean))], filters.grade)}
 ${archived() ? '' : tick('Ohne Kartenpunkt', 'missing', filters.missing)}${btn('Zurücksetzen', 'reset', 'link')}</form>
 <div class="${map ? 'split' : ''}">${map ? `<div><div id="map" class="map tall"></div><div class="actions">${btn('Bereich auswählen', 'range')}${btn('Auswahl löschen', 'clear')}${btn('Linie planen', 'plan', 'primary')}</div><small id="rangeInfo"></small></div>` : ''}
 <div><small id="count"></small><div class="${archived() ? 'history' : ''}" id="list"></div></div></div>`,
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
  filters = { status: filters.status, ...values($('#filters')) };
  const rows = state.children.filter(
    (c) =>
      !!c.archived === archived() &&
      (!filters.status || filters.status === c.status) &&
      (!filters.route || filters.route === (archived() ? c.closed_line || c.status : c.form.wish)) &&
      (!filters.grade || c.form.grade === filters.grade) &&
      (!filters.missing || !c.form.point) &&
      [name(c), c.form.parent, c.form.phone, c.form.second, c.form.phone2, c.form.address, c.closed_line]
        .join(' ')
        .toLowerCase()
        .includes(filters.q.toLowerCase()),
  );
  if (archived()) rows.sort((a, b) => b.archived - a.archived);
  $('#list').innerHTML = list(rows);
  $('#count').textContent =
    rows.length +
    (rows.length === 1 ? ' Eintrag' : ' Einträge') +
    (adminMap ? ' · ' + rows.filter((c) => !c.form.point).length + ' ohne Kartenpunkt' : '');
  if (!adminMap) return;
  group.clearLayers();
  for (const c of rows.filter((c) => c.form.point)) {
    const marker = L.marker(c.form.point, {
      title: name(c),
      icon: pin(c.status === 'Neu' ? '+' : c.status === 'Warteliste' ? '!' : '✓', palette[c.status]),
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
  const f = c.form;
  const actions =
    btn('Auskunft herunterladen', 'export', 'link') + btn('Dauerhaft löschen', 'erase', 'danger');
  const summary = `<div class="facts">
 <span>Klasse</span><strong>${esc(f.grade || '–')}</strong>
 <span>Eltern</span><div>${contact(f.parent, f.phone)}${f.phone2 ? contact(f.second, f.phone2) : ''}</div>
 <span>Start</span><div>${esc(f.address || (f.point ? 'Kartenpunkt' : '–'))}${f.point ? btn('Auf Karte', 'locateChild', 'link') : ''}</div>
 <span>Begleitung</span><strong>${esc(f.help || '–')}</strong>
 <span>Wunschlinie</span><strong>${esc(f.wish || 'Noch offen')}</strong>
 ${f.message ? `<span>Nachricht</span><div class="pre">${esc(f.message)}</div>` : ''}</div>`;
  const log = `<details><summary>Verlauf</summary>${c.history
    .slice()
    .reverse()
    .map((e) => `<p>${date(e.at)} · ${esc(e.actor)} · ${esc(e.action)}</p>`)
    .join('')}</details>`;
  if (c.archived) {
    popup(
      name(c),
      `<p><b>${esc(c.closed_line || c.status)}</b> · Abschluss ${date(c.archived)} · Löschung ${date(c.expires)}</p>
 ${summary}<p class="pre">${esc(c.notes)}</p>${btn('Wieder öffnen', 'restore', 'primary')}${log}<div class="actions">${actions}</div>`,
    );
    return;
  }
  popup(
    name(c),
    `${summary}
 <form id="child">
 <div class="grid">${select('Status', 'status', state.states, c.status)}${select('Buslinie', 'line', [['', 'Noch offen'], ...state.lines.map((l) => [l.id, l.draft.name])])}</div>
 ${area('Interne Notizen', 'notes', c.notes, 2)}
 <details id="corrections"><summary>Angaben & Standort bearbeiten</summary>
 <div class="grid">${familyFields(f, false, 0)}${familyFields(f, false, 1)}</div>${familyFields(f, false, 2)}
 <div id="location" class="map small"></div></details>
 <button class="primary">Speichern</button></form>
 ${log}<div class="actions">${actions}</div>`,
    true,
  );
  const form = $('#child');
  form.elements.line.onchange = () =>
    (form.querySelector('button.primary').textContent = form.elements.line.value
      ? 'Zuordnen & abschließen'
      : 'Speichern');
  let marker;
  pick = () => (marker ? marker.value() : f.point);
  $('#corrections').ontoggle = () => {
    if (!$('#corrections')?.open || marker) return;
    marker = pointPicker(
      'location',
      f.point,
      state.lines.map((l) => l.draft),
    );
  };
}
async function change(op, data = {}) {
  const c = child(editId);
  await api('admin/child', { ...data, op, id: c.id, version: c.version });
  await reload();
  modal.close();
  notify(
    op === 'restore'
      ? 'Zurück in der Interessentenliste.'
      : data.line
        ? 'Zugeordnet und in der Historie gespeichert.'
        : 'Gespeichert.',
  );
}
function routes() {
  return `<div class="actions">${btn('+ Neue Linie', 'plan', 'primary')}</div><div class="routesList">${
    state.lines
      .map(
        (
          l,
        ) => `<div class="bar panel"><strong><i style="background:${l.draft.color}"></i>${esc(l.draft.name)}</strong>
 <span>${l.published ? 'Veröffentlicht' : 'Entwurf'} · ${l.draft.points.length} Wegpunkte</span>${btn('Bearbeiten', 'edit', 'soft', l.id)}</div>`,
      )
      .join('') || '<p>Zeichne eure erste Linie auf der Karte.</p>'
  }</div>`;
}
function editor(id, selection = []) {
  editId = id;
  const l = line(id),
    d = l?.draft || {};

  points = d.points?.slice() || [];
  const undo = [];
  popup(
    'Linie bearbeiten',
    `<form id="line"><div class="grid">${input('Linienname', 'name', d.name, 'text', 'required')}${input('Farbe', 'color', d.color || '#1262d6', 'color')}
 ${tick('Geplante Linie', 'planned', d.planned)}</div>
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
  pick = pointPicker('schoolmap', p.point, [], false).value;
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
    case 'expand':
      button.setAttribute('aria-expanded', String($('#filters').classList.toggle('expanded')));
      break;
    case 'filter':
      filters.status = state.states[id - 1] || '';
      render(page);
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
      editor(0, adminMap && range ? selected : []);
      break;
    case 'edit':
      editor(id);
      break;
    case 'security':
      render('Sicherheit');
      break;
    case 'restore':
      await change(op);
      break;
    case 'locateChild': {
      if ($('#child')) {
        $('#corrections').open = true;
        $('#location').scrollIntoView({ block: 'center' });
        break;
      }
      const c = child(editId);
      popup(name(c), '<div id="position" class="map"></div>' + btn('Zurück', 'child', 'soft', editId), true);
      const detailMap = mapAt(
        'position',
        state.lines.map((l) => l.draft),
      );
      L.marker(c.form.point, { icon: startIcon() }).addTo(detailMap);
      detailMap.setView(c.form.point, 16);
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
              Linie: c.closed_line,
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
    case 'login': {
      const result = await api('login', d);
      if (result.stage === 'full') return reload('Interessenten');
      factors(result);
      return;
    }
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
      if (
        d.line &&
        !confirm(
          'Mit der Zuordnung zu „' +
            line(+d.line).draft.name +
            '“ wird die Anmeldung für ein Jahr archiviert. Abschließen?',
        )
      )
        return;
      return change('save', {
        ...d,
        point: pick(),
        line: +d.line || null,
        lineVersion: line(+d.line)?.version,
      });
    case 'line':
      await api('admin/line', {
        ...d,
        op: b?.value,
        id: editId,
        version: line(editId)?.version,
        points,
      });
      break;
  }
  await reload();
  modal.close();
  notify('Gespeichert.');
}
safe(() => reload())();
