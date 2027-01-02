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
  if (location.hash === '#pruefen') {
    filters = { status: reviewStatus };
    next = 'Interessenten';
    history.replaceState(null, '', '/admin');
  }
  render(next);
}
function render(next) {
  page = next;
  $('#school').textContent = state.profile.school || 'Organisation';
  $('#nav').innerHTML =
    pages
      .map((t, i) =>
        btn(
          t,
          'page',
          t === (['Sicherheit', 'Kommunikation', 'Spam-Schutz'].includes(page) ? 'Einstellungen' : page)
            ? 'selected'
            : 'link',
          i,
        ),
      )
      .join('') + btn('Abmelden', 'logout');
  $('#foot').innerHTML = '<a href="/">Zur Webseite ↗</a>';
  if (adminMap) {
    adminMap.remove();
    adminMap = null;
    range = null;
  }
  root.innerHTML = `<div class="bar"><h1>${page}</h1>${btn('Aktualisieren', 'refresh', 'soft')}</div>`;
  if (page === 'Einstellungen' && state.protection.proxy)
    root.insertAdjacentHTML('beforeend', `<p class="banner">${esc(state.protection.proxy)}</p>`);
  if (!state.profile.online && page === 'Interessenten')
    root.insertAdjacentHTML(
      'beforeend',
      `<div class="banner">Anmeldung noch geschlossen. ${btn('Schule einrichten', 'page', 'link', 4)}</div>`,
    );
  if (['Karte', 'Interessenten', 'Historie'].includes(page)) directory();
  if (page === 'Buslinien') root.insertAdjacentHTML('beforeend', routes());
  if (['Sicherheit', 'Kommunikation', 'Spam-Schutz', 'Einstellungen'].includes(page)) {
    root.insertAdjacentHTML(
      'beforeend',
      `<div class="actions">${btn('Schule & Webseite', 'page', page === 'Einstellungen' ? 'selected' : 'soft', 4)}${btn('Kommunikation', 'communication', page === 'Kommunikation' ? 'selected' : 'soft')}${btn('Spam-Schutz', 'protection', page === 'Spam-Schutz' ? 'selected' : 'soft')}${btn('Sicherheit & Zugänge', 'security', page === 'Sicherheit' ? 'selected' : 'soft')}</div>`,
    );
    if (page === 'Sicherheit') root.insertAdjacentHTML('beforeend', securityView());
    else if (page === 'Kommunikation') communication();
    else if (page === 'Spam-Schutz') protectionPanel();
    else settings();
  }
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
function editor(id, selection = null) {
  editId = id;
  const l = line(id),
    d = l?.draft || {};

  points = d.points?.slice() || [];
  const undo = [];
  popup(
    id ? 'Linie bearbeiten' : 'Neue Linie',
    `<form id="line"><div class="line-name">${input('Linienname', 'name', d.name, 'text', 'required')}${input('Farbe', 'color', d.color || '#1262d6', 'color')}
 </div>
 <div id="planning">
 ${select('Interessenten', 'scope', [['all', 'Alle'], ...(selection ? [['area', 'Bereichsauswahl']] : []), ['hide', 'Ausblenden']], selection ? 'area' : 'all')}
 ${select('Gruppe', 'filterSymbol', groupFilters())}
 ${select('Status', 'filterStatus', [['', 'Alle'], ...state.states])}
 ${tick('Weitere Linien', 'otherLines')}<small id="visibleCount"></small></div>
 <div id="editor" class="map"></div><div class="actions">${btn('Rückgängig', 'undo')}${btn('Vorschau', 'preview')}</div>
 <small>Tippen setzt einen Wegpunkt. Ziehen verschiebt ihn, Antippen löscht ihn. Über + fügst du Zwischenpunkte ein.</small>
 ${tick('Geplante Linie', 'planned', d.planned)}
 ${area('Öffentliche Beschreibung', 'description', d.description, 2)}
 <div class="actions"><button value="save">Entwurf speichern</button><button class="primary" value="publish">Veröffentlichen</button>${l?.published ? '<button value="hide">Veröffentlichung beenden</button>' : ''}</div></form>`,
    true,
  );
  const map = mapAt('editor', []),
    layer = L.layerGroup().addTo(map);
  const interested = state.children.filter((c) => !c.archived && !needsReview(c) && c.form.point);
  const privateLayer = L.layerGroup().addTo(map);
  const routesLayer = L.layerGroup().addTo(map);
  let preview = false;
  const tools = $('#planning');
  function showPeople() {
    privateLayer.clearLayers();
    routesLayer.clearLayers();
    const mode = tools.querySelector('[name=scope]').value;
    const status = tools.querySelector('[name=filterStatus]').value;
    const symbol = tools.querySelector('[name=filterSymbol]').value;
    const people =
      preview || mode === 'hide'
        ? []
        : (mode === 'area' ? selection : interested).filter(
            (c) => matchesSymbol(c, symbol) && (!status || c.status === status),
          );
    for (const c of people) {
      const label = document.createElement('span');
      label.textContent = [name(c), c.status, distance(c)].filter(Boolean).join(' · ');
      const marker = personMarker(c).bindTooltip(label).addTo(privateLayer);
      marker.on('click', () => {
        fitSchool(map, [c.form.point]);
        marker.openTooltip();
      });
    }
    if (!preview && tools.querySelector('[name=otherLines]').checked) {
      for (const other of state.lines.filter((item) => item.id !== id))
        L.polyline(other.draft.points, {
          color: other.draft.color,
          opacity: 0.5,
          weight: 5,
          interactive: false,
        }).addTo(routesLayer);
    }
    $('#visibleCount').textContent =
      people.length + (people.length === 1 ? ' Startpunkt' : ' Startpunkte') + ' · nur für das Team';
    tools.hidden = preview;
    fitSchool(map, points.concat(people.map((c) => c.form.point)));
  }
  tools.onchange = showPeople;
  showPeople();
  modal.addEventListener('close', () => map.remove(), { once: true });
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
  $('#line').oninput = (event) => {
    if (['color', 'planned'].includes(event.target.name)) draw();
  };
  $('[data-action=undo]').onclick = (e) => {
    e.stopPropagation();
    points = undo.pop() || points;
    draw();
  };
  $('[data-action=preview]').onclick = (e) => {
    e.stopPropagation();
    preview = !preview;
    showPeople();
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
  if (
    directoryPages.includes(page) &&
    !['note', 'retry', 'discard', 'child', 'expand', 'cancelAssign'].includes(op)
  )
    await flushNotes();
  switch (op) {
    case 'page':
      if (!['Karte', 'Interessenten'].includes(pages[id]) || !['Karte', 'Interessenten'].includes(page))
        filters = {};
      if (filters.status === reviewStatus) filters = {};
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
      const wasReview = filters.status === reviewStatus;
      filters.status = state.states[id - 1] || '';
      if (wasReview) render(page);
      else fill(true);
      break;
    case 'reset':
      filters = {};
      range = null;
      render(page);
      break;
    case 'child':
    case 'focus':
    case 'historyMap':
    case 'range':
    case 'clear':
    case 'note':
    case 'retry':
    case 'discard':
    case 'bulk':
    case 'cancelAssign':
    case 'approve':
    case 'assign':
    case 'restore':
    case 'erase':
      return directoryAction(op, id);
    case 'plan':
      editor(0, adminMap && range ? selected : null);
      break;
    case 'edit':
      editor(id);
      break;
    case 'security':
      render('Sicherheit');
      break;
    case 'protection':
      return render('Spam-Schutz');
    case 'test-widget':
      return protect('test');
    case 'mail-test':
      return mailAction('test');
    case 'mail-remove':
      return mailAction('remove');
    case 'review':
      filters = { status: reviewStatus };
      render('Interessenten');
      break;
    case 'communication':
      render('Kommunikation');
      break;
    case 'insert':
    case 'standard': {
      const field = $('#communication textarea');
      if (op === 'standard') field.value = state.defaultWhatsapp;
      else field.setRangeText(button.textContent, field.selectionStart, field.selectionEnd, 'end');
      field.oninput();
      field.focus();
      break;
    }
    case 'export': {
      if (!confirm('Die Datei enthält persönliche Daten. Nur geschützt speichern und vor Weitergabe prüfen.'))
        return;
      const c = child(id);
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
    case 'protection':
      return protect('save', d);
    case 'smtp':
      return mailAction('save', d);
    case 'verify-email':
      return mailAction('verify', d);
    case 'confirm-email':
      return mailAction('confirm', d);
    case 'communication':
      await api('admin/communication', { ...d, version: state.version });
      break;
    case 'line':
      await api('admin/line', {
        name: d.name,
        color: d.color,
        description: d.description,
        planned: d.planned,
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
window.addEventListener(
  'hashchange',
  safe(async () => {
    if (state.admin && location.hash === '#pruefen') {
      await flushNotes();
      await reload();
    }
  }),
);
safe(() => reload())();
