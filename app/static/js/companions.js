(() => {
    'use strict';
    const root = document.getElementById('companions');
    const $ = (selector) => root.querySelector(selector);
    const iconNames = {
        calendar: 'calendar3',
        check: 'check2',
        group: 'people',
        edit: 'pencil',
        note: 'sticky',
        reset: 'arrow-counterclockwise',
        needs: 'person-plus',
        swap: 'arrow-left-right',
        plus: 'plus-lg',
        trash: 'trash3',
        x: 'x-lg',
        right: 'chevron-right',
    };
    const icon = (key, extra = '') => `<i aria-hidden="true" class="bi bi-${iconNames[key]} ${extra}"></i>`;
    const weekdays = ['Montag', 'Dienstag', 'Mittwoch', 'Donnerstag', 'Freitag', 'Samstag', 'Sonntag'];
    const keys = ['monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday', 'sunday'];
    const modes = { weekly: 'Wöchentlich', custom: 'Individuell', spring: 'Springer' };
    const collator = new Intl.Collator('de', { sensitivity: 'base', numeric: true });
    const byName = (a, b) => collator.compare(a.name, b.name) || a.id - b.id;
    const weekday = (d) => (new Date(d).getUTCDay() + 6) % 7;
    const longDate = (d) => weekdays[weekday(d)] + ', ' + fmt(d, { day: 'numeric', month: 'long' });
    const fmt = (d, opts = { day: 'numeric', month: 'short' }) =>
        new Date(d).toLocaleDateString('de-DE', { ...opts, timeZone: 'UTC' });
    const esc = (s) =>
        String(s)
            .replaceAll('&', '&amp;')
            .replaceAll('<', '&lt;')
            .replaceAll('>', '&gt;')
            .replaceAll('"', '&quot;');
    const numbers = (n) => Array.from({ length: n }, (_, i) => i);
    const dialog = $('dialog'),
        form = $('form');
    const tool = (a, img, label) =>
        `<button class="tool" type="button" data-action="${a}" aria-label="${label}" title="${label}">${icon(img)}</button>`;

    let today, nextStart, minimum, toastId;
    let stations = [],
        people = [],
        rosterDays = [],
        activeDays = [];
    let peopleFilter = 'all',
        tab = 'plan',
        onlyOpen = false,
        busy = false;
    const spinner = '<span class="spinner-border spinner-border-sm" aria-hidden="true"></span>';

    async function api(url, method = 'GET', body) {
        const controller = new AbortController();
        const timer = setTimeout(() => controller.abort(), 20000);
        try {
            const response = await fetchWithAuth(url, {
                signal: controller.signal,
                method,
                cache: 'no-store',
                headers: body ? { 'Content-Type': 'application/json' } : {},
                body: JSON.stringify(body),
            });
            if (!response?.ok) {
                const detail = await response?.json().catch(() => null);
                const error = new Error(detail?.error || 'Anfrage fehlgeschlagen. Bitte erneut versuchen.');
                error.status = response?.status;
                throw error;
            }
            return await response.json();
        } catch (error) {
            if (error.name === 'AbortError')
                throw new Error('Zeitüberschreitung. Bitte den Dienstplan neu laden.');
            throw error;
        } finally {
            clearTimeout(timer);
        }
    }

    function personFromApi(raw) {
        const days = keys.flatMap((key, i) => (raw[key] && !raw.is_substitute ? [i] : []));
        const rules = raw.customSchedules.map((r) => ({
            id: r.id,
            day: r.weekday,
            route: r.route || {},
            every: r.pattern_type === 'weekly' ? 1 : r.interval_weeks,
            start: r.start_date,
            end: r.end_date || '',
        }));
        const mode = rules.length ? 'custom' : raw.is_substitute ? 'spring' : 'weekly';
        return { id: raw.id, name: raw.name, mode, days, rules, raw };
    }

    function report(error) {
        const box = $('#rosterError');
        box.querySelector('span').textContent =
            error instanceof TypeError ? 'Verbindung fehlgeschlagen. Bitte erneut laden.' : error.message;
        box.hidden = false;
        box.scrollIntoView({ block: 'center' });
    }

    function pending(value) {
        busy = value;
        $('#panel').inert = value;
        $('.tabs').inert = value;
        $('#rosterError button').disabled = value;
        root.setAttribute('aria-busy', String(value));
    }

    // Beim Nachladen nur eine Woche abrufen. Nach Änderungen den sichtbaren Zeitraum beibehalten.
    async function load(append = false) {
        if (busy) return;
        pending(true);
        $('#rosterError').hidden = true;
        const more = $('[data-action="more"]');
        if (append && more) more.innerHTML = spinner + ' Lade Woche …';
        try {
            let remaining = append ? 1 : rosterDays.length / 7 || 4;
            let start = append ? nextStart : null;
            let first;
            const rows = [];
            while (remaining > 0) {
                const weeks = Math.min(remaining, 12);
                const params = new URLSearchParams({ weeks });
                if (start) params.set('start', start);
                const page = await api('/api/companions/roster?' + params);
                first ??= page;
                rows.push(...page.days);
                start = page.nextStart;
                remaining -= weeks;
            }
            if (!append) {
                stations = first.stations || [];
                people = first.companions.map(personFromApi).sort(byName);
                activeDays = first.activeWeekdays;
                minimum = first.minCompanions;
            }
            today = first.today;
            nextStart = start;
            rosterDays = append ? rosterDays.concat(rows) : rows;
            draw();
        } catch (error) {
            if (append) draw();
            else {
                rosterDays = [];
                $('#panel').replaceChildren();
            }
            report(error);
        } finally {
            pending(false);
        }
    }

    // Während des Speicherns keine zweite Änderung oder ein Schließen des Dialogs zulassen.
    async function save(url, method, body, message) {
        if (busy) return;
        pending(true);
        const duty = dayModal.classList.contains('show');
        const activeForm = duty ? dayModal : form;
        const submit = duty ? $('#saveDuty') : $('.bottom [type=submit]');
        let conflict;
        const text = submit?.textContent;
        if (submit) submit.innerHTML = spinner + ' Speichern …';
        activeForm.inert = true;
        try {
            await api(url, method, body);
        } catch (error) {
            if ([404, 409].includes(error.status)) {
                conflict = error.message;
            } else if (dialog.open || duty) {
                const errorBox = duty ? $('#dutyError') : $('.error');
                errorBox.textContent =
                    error instanceof TypeError
                        ? 'Verbindung fehlgeschlagen. Bitte erneut versuchen.'
                        : error.message;
                errorBox.scrollIntoView({ block: 'nearest' });
                return;
            } else {
                draw();
                report(error);
                return;
            }
        } finally {
            activeForm.inert = false;
            if (submit) submit.textContent = text;
            pending(false);
        }
        if (duty) bootstrap.Modal.getInstance(dayModal).hide();
        else dialog.close();
        await load();
        notify(conflict || message);
    }

    function notify(text) {
        const t = $('.notice');
        t.hidden = false;
        t.textContent = text;
        clearTimeout(toastId);
        toastId = setTimeout(() => {
            t.hidden = true;
        }, 2300);
    }

    function heading(title, tag, img = 'calendar') {
        return `<h2 class="bar flex">${icon(img)}<span class="flex1">${title}</span>${tag ? '<strong>' + tag + '</strong>' : ''}</h2>`;
    }

    const routeLabel = (route) => route ? companionRouteLabel(route, stations, true) : '';
    const sameRoute = (a, b) => a?.from === b?.from && a?.to === b?.to;

    function routeEditor(holder, label, route, onChange) {
        if (stations.length < 2) return;
        const editor = document.createElement('details');
        editor.className = 'routeEditor';
        editor.innerHTML = `<summary><span>${label}</span><strong></strong></summary>`;
        const summary = editor.querySelector('strong');
        summary.textContent = routeLabel(route) || 'Gesamte Strecke';
        routeFields(editor, route, value => {
            summary.textContent = routeLabel(value) || 'Gesamte Strecke';
            onChange(value);
        });
        holder.append(editor);
    }

    function routeFields(editor, route, onChange) {
        editor.insertAdjacentHTML('beforeend', `<div class="pair"><label class="field">Von<select>
            ${stations.map((s, i) => option(i ? s.id : '', esc(s.name), route?.from ?? '')).join('')}
            </select></label><label class="field">Bis<select>
            ${stations.slice(1).map(s => option(s.id, esc(s.name), route?.to)).join('')}
            ${option('', 'Schule', route?.to ?? '')}</select></label></div>`);
        const [from, to] = editor.querySelectorAll('select');
        const update = () => {
            for (const opt of to.options) opt.disabled = opt.index < from.selectedIndex;
            if (to.selectedIndex < from.selectedIndex) to.value = '';
            const value = {};
            if (from.value) value.from = Number(from.value);
            if (to.value) value.to = Number(to.value);
            return value;
        };
        editor.onchange = () => onChange(update());
        update();
    }

    function service(day) {
        const list = day.companions.slice().sort(byName);
        const planned = new Set(day.plannedIds);
        const missing = day.isActive && day.date >= today ? Math.max(0, minimum - list.length) : 0;
        const manual = day.isActive && (list.length !== planned.size || list.some((p) =>
            !planned.has(p.id) || !sameRoute(p.route, day.plannedRoutes?.[p.id])));
        const override = day.reasonType === 'MANUAL_OVERRIDE';
        const off = day.isActive ? null : day.reasonInfo?.reason || 'Kein Bus';
        return { d: day.date, list, planned, missing, manual, override, off, note: day.note };
    }

    function dayIcons({ manual, override, note }) {
        return `<span class="dayIcons">${note ? icon('note') : ''}${manual || override ? icon('edit') : ''}</span>`;
    }
    const dutyLabel = (p, planned) => esc(p.name) + (planned.has(p.id) ? '' : ' (Vertretung)') +
        (p.route ? ' · ' + esc(routeLabel(p.route)) : '');
    function personTag(p, planned) {
        const cover = !planned.has(p.id);
        const route = p.route ? `<span class="routeTag">${esc(routeLabel(p.route))}</span>` : '';
        return `<span class="personTag${cover ? ' cover' : ''}">${cover ? icon('swap') : ''}${esc(p.name)}${route}</span>`;
    }

    function cell(day, newMonth) {
        const { d, list, manual, override, missing, planned, off, note } = day;
        const label = +d.slice(-2) + (newMonth ? '.' + Number(d.slice(5, 7)) : '');
        const names = list.map((p) => dutyLabel(p, planned));
        const summary = off
            ? (override ? 'Abgesagt · ' : '') + esc(off)
            : [
                  names.length + ' Begleiter',
                  names.join(', '),
                  missing ? missing + (missing === 1 ? ' fehlt' : ' fehlen') : '',
                  manual || override ? 'Manuell geändert' : '',
              ]
                  .filter(Boolean)
                  .join(' · ');
        const past = d < today;
        return `<button type="button" data-action="date" data-date="${d}"
  class="day ${off ? (override ? 'cancelled' : 'off') : missing ? 'open' : ''} ${d === today ? 'today' : past ? 'past' : ''}"
  aria-label="${longDate(d)}, ${summary}${note ? ' · Notiz vorhanden' : ''}" title="${summary}" ${d === today ? 'aria-current="date"' : ''}>
  <span class="top${newMonth ? ' first' : ''}">
      <span>${label}</span>${dayIcons(day)}
  </span>
  ${off ? '<span class="holiday">' + esc(off) + '</span>' : list.map((p) => personTag(p, planned)).join('')}
  ${missing ? `<span class="missing">${missing} ${missing === 1 ? 'fehlt' : 'fehlen'}</span>` : ''}</button>`;
    }

    function roster() {
        const columns = keys.flatMap((key, i) =>
            activeDays.includes(key) || rosterDays.some((day, j) => j % 7 === i && day.isActive) ? [i] : [],
        );
        const days = rosterDays.filter((_, i) => columns.includes(i % 7)).map(service);
        const weeks = rosterDays.length / 7;
        const open = days.filter((day) => day.missing);
        if (!open.length) onlyOpen = false;
        const banner = open.length
            ? `<button class="banner" data-action="filter" aria-pressed="${onlyOpen}">${icon('needs')}<span>${open.length === 1 ? 'An einem Tag fehlt Begleitung' : 'An ' + open.length + ' Tagen fehlen Begleiter'}</span><b>${onlyOpen ? 'Alle Tage' : 'Anzeigen'}${icon('right')}</b></button>`
            : '';
        const range = days.length
            ? fmt(days[0].d) + ' – ' + fmt(days.at(-1).d, { day: 'numeric', month: 'short', year: 'numeric' })
            : 'Dienstplan';
        let body = '';
        if (onlyOpen) {
            body =
                heading('Offene Dienste', open.length, 'needs') +
                open
                    .map(
                        ({ d, list, planned, missing, ...flags }) =>
                            `<button data-action="date" data-date="${d}" class="line"><span class="flex1"><span class="name">${longDate(d)} ${dayIcons(flags)}</span><span class="desc">${list.length ? list.length + ' eingeteilt · ' + list.map((p) => dutyLabel(p, planned)).join(', ') : 'Niemand eingeteilt'}</span></span><span class="meta">${missing} ${missing === 1 ? 'fehlt' : 'fehlen'}</span>${icon('right')}</button>`,
                    )
                    .join('');
        } else if (!days.length) {
            body =
                heading(range, weeks + ' Wochen') +
                '<p class="p-3">Keine Fahrten im angezeigten Zeitraum.</p>';
        } else {
            body =
                heading(range, weeks + ' Wochen') +
                `<div class="calendar ${columns.length > 5 ? 'scrollable' : ''}" style="--columns:${columns.length}"
                    ${columns.length > 5 ? 'tabindex="0" role="region" aria-label="Dienstplan, seitlich verschiebbar"' : ''}>` +
                columns.map((i) => '<div class="weekday">' + weekdays[i].slice(0, 2) + '</div>').join('') +
                days
                    .map((day, i) => cell(day, i > 0 && day.d.slice(0, 7) !== days[i - 1].d.slice(0, 7)))
                    .join('') +
                '</div>';
        }
        const warning = rosterDays.find(day => day.holidayWarning)?.holidayWarning;
        return (
            (warning ? `<p class="holiday-warning">${esc(warning)}</p>` : '') +
            banner +
            '<div class="rosterCard">' +
            body +
            '</div>' +
            (onlyOpen
                ? ''
                : `<div class="key"><span><i class="swatch"></i>Besetzt</span><span><i class="swatch open"></i>Offen</span><span><i class="swatch off"></i>Kein Bus</span><span><i class="swatch cancelled"></i>Abgesagt</span><span>${icon('edit')}Geändert</span><span>${icon('note')}Notiz</span><span>${icon('swap', 'coverIcon')}Vertretung</span></div>`) +
            `<button class="wide outline" data-action="more">${icon('plus')}Weitere Woche laden</button>
 <p class="note">Tippe auf einen Tag für Begleiter, Bus und Notizen.</p>`
        );
    }

    function option(v, label, chosen) {
        return `<option value="${v}" ${v === chosen ? 'selected' : ''}>${label}</option>`;
    }

    function hasDay(p, i) {
        return p.days.includes(i) || p.rules.some((r) => r.day === i);
    }

    function personSchedule(p) {
        const weekly = p.raw.weeklyRoutes || {};
        const duties = p.mode === 'spring' ? [{ route: weekly.spring }] : [
            ...p.days.map(day => ({ day, route: weekly[keys[day]] })),
            ...p.rules,
        ].sort((a, b) => a.day - b.day || (a.start || '').localeCompare(b.start || ''));

        return duties.map(({ day, route, every }) => {
            const weekday = weekdays[day] || 'Springer';
            const section = companionRouteLabel(route, stations);
            const rhythm = every > 1 ? 'alle ' + every + ' Wochen' : '';
            const description = [section || (duties.length > 1 ? 'Ganze Strecke' : ''), rhythm]
                .filter(Boolean).join(', ');
            const text = duties.length > 1 ? description : description.charAt(0).toUpperCase() + description.slice(1);
            return {
                visible: duties.length > 1 ? weekday.slice(0, 2) + ': ' + text : text,
                accessible: text ? weekday + ': ' + text : weekday,
            };
        });
    }

    function personLine(p, columns) {
        const duties = personSchedule(p);
        const description = duties.map(duty => duty.accessible).join(', ');
        const lines = duties.filter(duty => duty.visible)
            .map(duty => `<span class="desc">${esc(duty.visible)}</span>`).join('');
        const strip = p.mode === 'spring' ? '' : `<span class="weekStrip ${columns.length > 5 ? 'many' : ''}" style="--columns:${columns.length}" aria-hidden="true">
            ${columns.map((i) => `<b class="${hasDay(p, i) ? 'on' : ''}">${weekdays[i].slice(0, 2)}</b>`).join('')}
        </span>`;
        return `<button class="line personLine" data-action="person" data-id="${p.id}" aria-label="${esc(p.name)}, ${esc(description)}, bearbeiten">
 <span class="avatar ${p.mode}">${esc((Array.from(p.name)[0] || '').toUpperCase())}</span>
 <span class="flex1">
    <span class="flex"><span class="name flex1">${esc(p.name)}</span>${strip}</span>
    ${lines}
 </span>
 ${icon('edit')}</button>`;
    }

    function peopleTab() {
        const columns = keys.flatMap((key, i) =>
            i < 5 || activeDays.includes(key) || people.some((p) => hasDay(p, i)) ? [i] : [],
        );
        const groups = [
            ['regular', 'Mit festen Tagen'],
            ['spring', 'Springer'],
        ];
        const choices = [
            ['all', 'Alle anzeigen'],
            ...groups,
            ...columns.map((i) => [String(i), weekdays[i]]),
        ];
        if (!choices.some(([key]) => key === peopleFilter)) peopleFilter = 'all';
        // Nur die Übersicht gruppieren. Im Tageseditor bleibt die gemeinsame A–Z-Liste.
        const visible = { regular: [], spring: [] };
        const filterDay = Number(peopleFilter);
        for (const p of people) {
            const group = p.mode === 'spring' ? 'spring' : 'regular';
            const matchesDay = Number.isInteger(filterDay) && hasDay(p, filterDay);
            if (peopleFilter === 'all' || peopleFilter === group || matchesDay) visible[group].push(p);
        }
        const count = visible.regular.length + visible.spring.length;
        const sections = groups.map(([key, label]) => {
            const members = visible[key];
            if (!members.length) return '';
            return `<section class="peopleGroup ${key}" aria-labelledby="group-${key}">
                <h3 id="group-${key}" class="flex">${icon(key === 'spring' ? 'swap' : 'calendar')}${label}<span>${members.length}</span></h3>
                ${members.map((p) => personLine(p, columns)).join('')}
            </section>`;
        }).join('');
        return `<label class="peopleHead">Mindestanzahl pro Tag<select id="minimum">${numbers(6)
            .map((n) => option(n, n ? n + ' Begleiter' : 'Keine', minimum))
            .join('')}</select></label>
 <button class="primary wide personAdd" data-action="new">${icon('plus')}Begleiter anlegen</button>
 <div class="rosterCard"><div class="bar flex peopleBar">${icon('group')}<h2>Begleiter</h2><strong>${count}</strong><span class="flex1"></span>
 <select id="peopleFilter" aria-label="Begleiter filtern">${choices.map(([v, label]) => option(v, label, peopleFilter)).join('')}</select></div>
 ${sections || '<p style="padding:18px">Keine passenden Begleiter.</p>'}</div>
 <p class="note">Tippe auf einen Namen, um den Regelplan zu ändern.</p>`;
    }

    function draw() {
        for (const button of root.querySelectorAll('[data-key]'))
            button.setAttribute('aria-pressed', String(button.dataset.key === tab));
        const offset = $('.calendar')?.scrollLeft;
        $('#panel').innerHTML = tab === 'plan' ? roster() : peopleTab();
        const grid = $('.calendar.scrollable');
        if (grid) {
            grid.scrollLeft = offset || 0;
            if (grid.offsetHeight === grid.clientHeight) showScrollPosition(grid);
        }
    }

    // Mobile Browser blenden die native Scrollleiste außerhalb der Wischbewegung aus.
    function showScrollPosition(grid) {
        const track = document.createElement('div');
        track.className = 'scrollTrack';
        track.setAttribute('aria-hidden', 'true');
        const thumb = document.createElement('span');
        track.append(thumb);
        grid.before(track);
        function update() {
            thumb.style.width = (100 * grid.clientWidth / grid.scrollWidth) + '%';
            thumb.style.transform = `translateX(${100 * grid.scrollLeft / grid.clientWidth}%)`;
        }
        grid.addEventListener('scroll', update, { passive: true });
        update();
    }

    function show(title, html, action, submit = 'Speichern', danger = false) {
        $('.content').onclick = null;
        $('.content').oninput = null;
        $('.notice').hidden = true;
        $('.title').innerHTML =
            `<h2 id="modalHeading" class="flex1">${title}</h2>${tool('close', 'x', 'Schließen')}`;
        $('.content').innerHTML = html + '<p class="error" role="alert"></p>';
        $('.bottom').innerHTML = action
            ? `<button type="button" data-action="close">Abbrechen</button><button type="submit" class="${danger ? 'danger' : 'primary'}">${submit}</button>`
            : '<button type="button" data-action="close">Schließen</button>';
        form.onsubmit = (e) => {
            e.preventDefault();
            action?.();
        };
        if (!dialog.open) dialog.showModal();
        $('.content').scrollTop = 0;
    }

    function ask(title, body, ok, action) {
        show(title, `<p>${body}</p>`, action, ok, true);
    }

    const dayModal = $('#reasonModal');
    // Sonderfahrten außerhalb des Fahrplans werden im großen Kalender angelegt.
    function setDayTabs(date, active, reasonType, showDuty) {
        $('#dutyTab').hidden = !showDuty;
        $('#statusTab').hidden = !active && reasonType !== 'MANUAL_OVERRIDE' &&
            !activeDays.includes(keys[weekday(date)]);
        $('#dayTabs').hidden = !showDuty && $('#statusTab').hidden;
    }
    const openDay = createDayEditor((cell, day, statusChange) => {
        if (statusChange) {
            // Bis zum Neuladen keine veraltete Besetzung anbieten.
            setDayTabs(day.date, day.is_active, day.reason_type, false);
            dayModal.addEventListener('hidden.bs.modal', () => load(), { once: true });
        } else {
            rosterDays.find((item) => item.date === day.date).note = day.note;
            draw();
            return $(`[data-date="${day.date}"]`);
        }
    });

    dayModal.addEventListener('hide.bs.modal', (event) => {
        if (busy) event.preventDefault();
    });

    function editDay(cell) {
        const d = cell.dataset.date;
        const day = rosterDays.find((item) => item.date === d);
        const { list, manual, planned, off } = service(day);
        if (d < today) {
            const info = off ? esc(off) : list.map((p) => dutyLabel(p, planned)).join(', ') || 'Niemand eingeteilt';
            return show(longDate(d), '<p>Vergangene Dienste sind schreibgeschützt.</p>' +
                '<p class="help">' + info + '</p>' +
                (day.note ? '<p class="help"><b>Notiz:</b> ' + esc(day.note) + '</p>' : ''));
        }
        setDayTabs(d, day.isActive, day.reasonType, !off);
        openDay(cell, {
            date: d, is_active: day.isActive, reason_type: day.reasonType,
            reason: day.reasonInfo?.reason || '', original_reason: day.originalReason, note: day.note,
        });
        if (off) return;
        $('#dutyBody').scrollTop = 0;
        $('#dutyError').textContent = '';
        const chosen = new Set(list.map((p) => p.id));
        const plannedRoutes = day.plannedRoutes || {};
        const previousRoutes = Object.fromEntries(list.filter(p => p.route).map(p => [p.id, p.route]));
        const routes = new Map(people.map(p => [p.id, chosen.has(p.id)
            ? previousRoutes[p.id] || {}
            : plannedRoutes[p.id] || p.raw.weeklyRoutes?.spring || {}]));
        const rows = people.map(({ id, name }) => `
            <div class="dutyRow">
                <div class="checkrow">
                    <label class="flex1 name" for="check${id}">${esc(name)}</label>
                    <button type="button" class="dutyRoute" id="toggleRoute${id}"
                        aria-controls="route${id}" aria-expanded="false" hidden><span></span></button>
                    <input id="check${id}" type="checkbox" value="${id}">
                </div>
                <div id="route${id}" class="dutyFields" hidden></div>
            </div>`);
        function setOpen(id, open) {
            const holder = $('#route' + id);
            $('#toggleRoute' + id).setAttribute('aria-expanded', String(open));
            holder.hidden = !open;
            if (open && !holder.childElementCount) {
                routeFields(holder, routes.get(id), value => {
                    routes.set(id, value);
                    fill();
                });
            }
        }
        const fill = () => {
            const delta = minimum - chosen.size;
            $('#status').className = 'status flex ' + (delta <= 0 ? 'good' : '');
            $('#status').innerHTML =
                icon(delta > 0 ? 'needs' : 'check') +
                chosen.size +
                ' eingeteilt · ' +
                (delta > 0
                    ? delta === 1
                        ? '1 Begleiter fehlt'
                        : delta + ' Begleiter fehlen'
                    : minimum
                      ? 'Dienst besetzt'
                      : 'Kein Minimum');
            for (const p of people) {
                $('#check' + p.id).checked = chosen.has(p.id);
                const toggle = $('#toggleRoute' + p.id);
                toggle.hidden = !chosen.has(p.id) || stations.length < 2;
                if (toggle.hidden) {
                    setOpen(p.id, false);
                    continue;
                }
                const text = routeLabel(routes.get(p.id)) || 'Ganze Strecke';
                toggle.firstElementChild.textContent = text;
                toggle.title = text;
                toggle.setAttribute('aria-label', 'Begleitstrecke für ' + p.name + ': ' + text);
            }
            $('#restore').disabled =
                chosen.size === planned.size && [...planned].every((id) =>
                    chosen.has(id) && sameRoute(routes.get(id), plannedRoutes[id]));
        };
        $('#dutyPeople').innerHTML = rows.join('') || '<p>Lege zuerst einen Begleiter an.</p>';
        for (const { id } of people) {
            const toggle = $('#toggleRoute' + id);
            toggle.onclick = () => setOpen(id, toggle.getAttribute('aria-expanded') !== 'true');
        }
        $('#saveDuty').onclick = () => {
            const restored = manual && $('#restore').disabled;
            save(
                '/api/companions/roster/' + d,
                'PUT',
                { ids: [...chosen], previousIds: list.map((p) => p.id), plannedIds: [...planned],
                    plannedRoutes, previousRoutes,
                    routes: Object.fromEntries([...chosen].map(id => [id, routes.get(id)])) },
                restored ? 'Regelplan wiederhergestellt' : 'Einteilung für ' + fmt(d) + ' gespeichert',
            );
        };
        for (const el of $('#dutyPeople').querySelectorAll('input'))
            el.onchange = () => {
                el.checked ? chosen.add(+el.value) : chosen.delete(+el.value);
                fill();
            };
        $('#restore').onclick = () => {
            chosen.clear();
            for (const p of people) {
                if (planned.has(p.id)) chosen.add(p.id);
                routes.set(p.id, plannedRoutes[p.id] || p.raw.weeklyRoutes?.spring || {});
                setOpen(p.id, false);
                $('#route' + p.id).replaceChildren();
            }
            fill();
        };
        fill();
    }

    function editPerson(id) {
        const old = people.find((p) => p.id === id);
        let mode = old?.mode || 'weekly';
        const days = new Set(old?.days || []);
        const weekly = { ...old?.raw.weeklyRoutes };

        function weeklyFields() {
            const holder = $('#weeklyRoutes');
            holder.replaceChildren();
            if (!days.size || stations.length < 2) return;
            holder.innerHTML = '<div class="block"><strong>Begleitstrecke</strong></div>';
            keys.forEach((key, index) => {
                if (days.has(index)) routeEditor(holder, weekdays[index], weekly[key], v => weekly[key] = v);
            });
        }

        const rules = old?.rules.length
            ? old.rules.map((r) => ({ ...r }))
            : [{ day: weekday(today), every: 2, start: today, end: '' }];
        // Bereits vorhandene Kombinationen aus festen Tagen und individuellen Regeln beibehalten.
        const combined = old?.mode === 'custom' && old.days.length > 0;
        function preview(r) {
            if (!r.start || (r.end && r.start > r.end)) return 'Bitte Zeitraum prüfen';
            const dayMS = 86400000;
            const first = Date.parse(r.start) + ((r.day - weekday(r.start) + 7) % 7) * dayMS;
            const period = r.every * 7 * dayMS;
            const next = first + Math.max(0, Math.ceil((Date.parse(today) - first) / period)) * period;
            const dates = numbers(3)
                .map((i) => new Date(next + i * period).toISOString().slice(0, 10))
                .filter((d) => !r.end || d <= r.end);
            return dates.length ? dates.map((d) => fmt(d)).join(' · ') : 'Kein weiterer Termin im Zeitraum';
        }
        function fields() {
            $('#modes').innerHTML = Object.entries(modes)
                .map(
                    ([m, title]) =>
                        `<button type="button" data-mode="${m}" aria-pressed="${m === mode}">${title}</button>`,
                )
                .join('');
            const target = $('#fields');
            $('.error').textContent = '';
            target.innerHTML = '';
            if (mode === 'spring')
                target.innerHTML =
                    '<p class="help">Springer haben keine festen Tage. Du kannst sie im Dienstplan für einzelne Tage auswählen.</p>';
            if (mode === 'weekly' || (mode === 'custom' && combined))
                target.innerHTML = `<div class="block"><strong>Feste Wochentage</strong><div class="days">${weekdays.map((d, i) => `<button type="button" data-weekday="${i}" aria-pressed="${days.has(i)}">${d.slice(0, 2)}</button>`).join('')}</div></div><div id="weeklyRoutes"></div>`;
            if (mode === 'custom')
                target.innerHTML +=
                    rules
                        .map(
                            (r, i) => `<div class="rule" data-index="${i}">
   <div class="pair"><label class="field">Wochentag<select data-field="day">${weekdays.map((d, j) => option(j, d, r.day)).join('')}</select></label>
   <label class="field">Rhythmus<select data-field="every">${numbers(12)
       .map((j) => option(j + 1, j ? 'Alle ' + (j + 1) + ' Wochen' : 'Jede Woche', r.every))
       .join('')}</select></label></div>
   <div class="pair"><label class="field">Startdatum<input data-field="start" type="date" max="9999-12-31" required value="${r.start}"></label>
   <label class="field">Ende (optional)<input data-field="end" type="date" max="9999-12-31" value="${r.end}"></label></div>
   <div class="ruleRoute"></div><div class="flex" style="margin-top:10px"><span class="preview flex1">${preview(r)}</span>${rules.length > 1 ? tool('removeRule', 'trash', 'Regel entfernen') : ''}</div></div>`,
                        )
                        .join('') +
                    '<button type="button" data-action="addRule" class="restore">' +
                    icon('plus') +
                    'Weitere Regel</button><p class="sm" style="margin-top:8px">Vorschau der nächsten Termine. Schulfreie Tage entfallen im Dienstplan.</p>';
            if ($('#weeklyRoutes')) weeklyFields();
            if (mode === 'spring') routeEditor(target, 'Begleitstrecke', weekly.spring, v => weekly.spring = v);
            target.querySelectorAll('.ruleRoute').forEach((holder, i) => {
                routeEditor(holder, 'Begleitstrecke', rules[i].route, v => rules[i].route = v);
            });
            if (old && mode !== old.mode)
                target.insertAdjacentHTML(
                    'beforeend',
                    '<p class="help">Beim Speichern wird der bisherige Regelplan ersetzt. Einzelne Änderungen im Dienstplan bleiben erhalten.</p>',
                );
        }
        show(
            old ? 'Begleiter bearbeiten' : 'Begleiter anlegen',
            `<label class="field">Name<input type="text" id="name" maxlength="100" required autocomplete="off" placeholder="Name" value="${esc(old?.name || '')}"></label>
 <div class="block"><strong>Einsatz</strong><div id="modes" class="switch"></div></div><div id="fields"></div>
 ${old ? '<button type="button" id="delete" class="dangerText" style="margin-top:16px">' + icon('trash') + 'Begleiter löschen</button>' : ''}`,
            () => {
                const name = $('#name').value.trim(),
                    error = $('.error');
                function invalid(message) {
                    error.textContent = message;
                    error.scrollIntoView({ block: 'nearest' });
                }
                if (!name) return invalid('Bitte einen Namen eingeben.');
                if (mode === 'weekly' && !days.size)
                    return invalid('Wähle mindestens einen Wochentag oder „Springer“.');
                if (
                    mode === 'custom' &&
                    rules.some((r) => !r.start || (r.end && (r.end < r.start || r.end < today)))
                )
                    return invalid('Prüfe Start- und Enddatum.');

                const fixed = mode === 'weekly' || (mode === 'custom' && combined);
                const data = {
                    name,
                    is_substitute: mode === 'spring',
                    previous: old?.raw,
                    weeklyRoutes: Object.fromEntries(Object.entries(weekly).filter(([key]) =>
                        key === 'spring' ? mode === 'spring' : fixed && days.has(keys.indexOf(key)))),
                    customSchedules:
                        mode === 'custom'
                            ? rules.map((r) => ({
                                  id: r.id,
                                  weekday: r.day,
                                  route: r.route || {},
                                  interval_weeks: r.every,
                                  start_date: r.start,
                                  end_date: r.end || null,
                              }))
                            : [],
                };
                keys.forEach((key, i) => (data[key] = fixed && days.has(i)));
                save(
                    old ? '/api/companions/' + id : '/api/companions',
                    old ? 'PUT' : 'POST',
                    data,
                    'Begleiter gespeichert',
                );
            },
        );
        const area = $('.content');
        area.onclick = (e) => {
            const b = e.target.closest('button');
            if (!b) return;
            if (b.dataset.mode) {
                mode = b.dataset.mode;
                fields();
            }
            if (b.hasAttribute('data-weekday')) {
                const day = +b.dataset.weekday;
                days.has(day) ? days.delete(day) : days.add(day);
                b.setAttribute('aria-pressed', String(days.has(day)));
                weeklyFields();
                $('.error').textContent = '';
            }
            if (b.dataset.action === 'addRule') {
                rules.push({ day: (rules.at(-1).day + 1) % 7, every: 2, start: today, end: '' });
                fields();
                area.querySelector('.rule:last-of-type')?.scrollIntoView({ block: 'nearest' });
            }
            if (b.dataset.action === 'removeRule') {
                rules.splice(+b.closest('.rule').dataset.index, 1);
                fields();
            }
            if (b.id === 'delete')
                ask(
                    'Begleiter löschen?',
                    esc(old.name) + ' wird auch aus allen Diensten entfernt.',
                    'Löschen',
                    () => {
                        save('/api/companions/' + id, 'DELETE', undefined, 'Begleiter gelöscht');
                    },
                );
        };
        area.oninput = (e) => {
            const key = e.target.dataset.field;
            if (!key) return;
            const holder = e.target.closest('.rule'),
                r = rules[+holder.dataset.index];
            r[key] = ['day', 'every'].includes(key) ? +e.target.value : e.target.value;
            holder.querySelector('.preview').textContent = preview(r);
        };
        fields();
    }

    root.addEventListener('click', (e) => {
        const b = e.target.closest('button[data-action]');
        if (!b || busy) return;
        switch (b.dataset.action) {
            case 'close':
                dialog.close();
                break;
            case 'tab':
                tab = b.dataset.key;
                onlyOpen = false;
                if (rosterDays.length) draw();
                break;
            case 'filter':
                onlyOpen = !onlyOpen;
                draw();
                break;
            case 'more':
                load(true);
                break;
            case 'retry':
                load();
                break;
            case 'date':
                editDay(b);
                break;
            case 'person':
                editPerson(+b.dataset.id);
                break;
            case 'new':
                editPerson();
                break;
        }
    });
    root.addEventListener('change', (e) => {
        if (e.target.id === 'peopleFilter') {
            peopleFilter = e.target.value;
            draw();
        }
        if (e.target.id === 'minimum')
            save(
                '/api/walking-bus-settings',
                'POST',
                { min_companions: +e.target.value },
                'Mindestanzahl gespeichert',
            );
    });
    dialog.addEventListener('click', (e) => {
        if (!busy && e.target === dialog) dialog.close();
    });
    dialog.addEventListener('cancel', (e) => {
        if (busy) e.preventDefault();
    });
    window.addEventListener('pageshow', (event) => {
        if (event.persisted && !dialog.open && !dayModal.classList.contains('show')) load();
    });
    load().finally(globalThis.revealMenuPage);
})();
