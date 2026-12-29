(() => {
    'use strict';
    const root = document.getElementById('roster');
    const $ = (selector) => root.querySelector(selector);
    const view = $('#view'),
        dialog = $('dialog'),
        form = $('form');
    const keys = ['monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday', 'sunday'];
    const full = ['Montag', 'Dienstag', 'Mittwoch', 'Donnerstag', 'Freitag', 'Samstag', 'Sonntag'];
    const day = full.map((label) => label.slice(0, 2));
    const icons = {
        user: 'user',
        bus: 'bus',
        group: 'users',
        edit: 'pen',
        clock: 'clock',
        plus: 'plus',
        trash: 'trash-can',
        x: 'xmark',
        grip: 'grip-vertical',
        up: 'chevron-up',
        arrow: 'chevron-down',
        sort: 'arrow-down-up-across-line',
    };
    const icon = (key) => `<i class="fas fa-${icons[key]}" aria-hidden="true"></i>`;
    const esc = (value) =>
        String(value)
            .replaceAll('&', '&amp;')
            .replaceAll('<', '&lt;')
            .replaceAll('>', '&gt;')
            .replaceAll('"', '&quot;');
    let tab = 0,
        stops = [],
        unassigned,
        week,
        timer,
        busy = false;
    const station = (id) => [unassigned, ...stops].find((s) => s.id === Number(id));
    const snapshot = () => ({ before: stops.map((s) => s.id), beforeTimes: stops.map((s) => s.time) });
    const timesValid = (times) => times.every((t, i) => t && (!i || t > times[i - 1]));

    function notice(text, duration = 2400) {
        clearTimeout(timer);
        $('.notice').textContent = text;
        $('.notice').hidden = false;
        timer = setTimeout(() => ($('.notice').hidden = true), duration);
    }
    async function request(url, method = 'GET', data) {
        const response = await fetchWithAuth(url, {
            method,
            cache: 'no-store',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(data),
        });
        if (!response?.ok) {
            const info = await response?.json().catch(() => null);
            const error = new Error(info?.error || 'Anfrage fehlgeschlagen');
            error.status = response?.status;
            throw error;
        }
        return response.json();
    }
    function setBusy(value) {
        busy = value;
        root.setAttribute('aria-busy', String(value));
        view.inert = form.inert = $('.tabs').inert = value;
    }
    async function load(focusId) {
        setBusy(true);
        $('#rosterError').hidden = true;
        try {
            const [data, schedule] = await Promise.all([
                request('/api/stations?admin=1'),
                request('/api/walking-bus-schedule'),
            ]);
            week = keys.map((k) => ({
                on: schedule[k].active,
                start: schedule[k].start,
                end: schedule[k].end,
            }));
            stops = [];
            unassigned = { id: 0, name: 'Ohne Station', people: [] };
            for (const entry of data) {
                const people = entry.participants.map((p) => ({
                    id: p.id,
                    name: p.name,
                    days: keys.map((k) => p[k]),
                }));
                if (entry.id === 'unassigned') unassigned.people = people;
                else stops.push({ id: entry.id, name: entry.name, time: entry.arrival_time, people });
            }
            render();
            if (focusId) $(`.entry[data-id="${focusId}"]`)?.scrollIntoView({ block: 'nearest' });
        } catch (error) {
            console.error('Teilnehmerverwaltung', error);
            $('#rosterError span').textContent = 'Die aktuelle Liste konnte nicht geladen werden.';
            $('#rosterError').hidden = false;
            view.replaceChildren();
        } finally {
            setBusy(false);
        }
    }
    async function saveChange(url, method, data, message) {
        if (busy) return;
        const container = dialog.open ? form : view;
        container.querySelector('.foot .error').hidden = true;
        const button = container.querySelector('.primary');
        const original = button.innerHTML;
        button.innerHTML = '<i class="fas fa-spinner fa-spin" aria-hidden="true"></i> Speichern …';
        setBusy(true);
        let result;
        try {
            result = await request(url, method, data);
        } catch (error) {
            if (error.status === 400) {
                const hint = container.querySelector('.foot .error');
                hint.textContent = error.message;
                hint.hidden = false;
                return;
            }
            // Bei Verbindungsabbruch kann der Schreibvorgang bereits abgeschlossen sein.
            if (dialog.open) dialog.close();
            await load();
            if (data?.previous && error.status === 409) {
                notice(error.message, 6500);
                return;
            }
            notice(
                error.status === 409
                    ? 'Die Liste wurde inzwischen geändert. Bitte erneut prüfen.'
                    : 'Speichern konnte nicht bestätigt werden. Bitte prüfe die Liste.'
            );
            return;
        } finally {
            button.innerHTML = original;
            setBusy(false);
        }
        if (dialog.open) dialog.close();
        await load(result.id);
        notice(message);
    }
    function actions(id, count) {
        return `<div class="actions">
 ${count > 1 ? `<button class="order" data-act="sort" data-id="${id}">${icon('sort')}Reihenfolge</button>` : ''}
 ${id !== 0 ? `<button data-act="add" data-id="${id}">${icon('plus')}${id === 'all' ? 'Station' : 'Teilnehmer'}</button>` : ''}
 </div>`;
    }
    function roster(s) {
        const active = keys.map((_, i) => i).filter((i) => week[i].on);
        const rows = s.people.map((p) => {
            const days = active
                .map(
                    (i) =>
                        `<span class="${p.days[i] ? 'yes' : ''}" aria-label="${full[i]} ${p.days[i] ? 'dabei' : 'frei'}">${day[i]}</span>`
                )
                .join('');
            return `<button class="entry line" data-act="person" data-id="${p.id}">
 <span class="name">${esc(p.name)}</span><span class="week" style="--n:${active.length}">${days}</span>${icon('edit')}</button>`;
        });
        return `<article class="box" data-stop="${s.id}">
 <h2 class="bar flex">${icon(s.id ? 'bus' : 'user')}<span class="name">${esc(s.name)}</span>
 ${s.time ? `<strong>${icon('clock')}${esc(s.time)}</strong>` : ''}
 <strong>${icon('group')}${s.people.length}</strong></h2>
 ${rows.join('') || '<p class="sm pad">Noch keine Teilnehmer</p>'}
 ${actions(s.id, s.people.length)}</article>`;
    }
    function render() {
        $('.tabs')
            .querySelectorAll('button')
            .forEach((b, i) => b.setAttribute('aria-pressed', String(i === tab)));
        if (tab === 0) {
            view.innerHTML =
                (unassigned.people.length ? roster(unassigned) : '') +
                stops.map(roster).join('') +
                (!stops.length
                    ? `<button class="add" data-act="add" data-id="all">${icon('plus')}Station anlegen</button>`
                    : '');
        } else if (tab === 1) {
            const needsFix = !timesValid(snapshot().beforeTimes);
            const rows = stops.map(
                (s, i) => `<button class="entry stop line" data-act="stop" data-id="${s.id}">
 <span class="num">${i + 1}</span><span class="name">${esc(s.name)}<span class="sm">${s.people.length} Teilnehmer</span></span>
 <span class="time">${icon('clock')}${esc(s.time || '–')}</span>${icon('edit')}</button>`
            );
            view.innerHTML =
                (needsFix
                    ? `<div class="note">Bitte ergänze fehlende Uhrzeiten und prüfe, ob jede Station später erreicht wird als die vorherige.
 <button class="repair" data-act="repair">Zeiten korrigieren</button></div>`
                    : '') +
                `<section class="box"><h2 class="bar flex">${icon('bus')}<span class="name">Stationen</span><strong>${stops.length}</strong></h2>
 ${rows.join('')}${needsFix ? '' : actions('all', stops.length)}</section>`;
        } else {
            view.replaceChildren($('#scheduleTemplate').content.cloneNode(true));
            $('#view .box').insertAdjacentHTML(
                'beforeend',
                week
                    .map(
                        (d, i) => `<div class="sched">
 <label><input type="checkbox" ${d.on ? 'checked' : ''}>${day[i]}</label>
 ${['start', 'end'].map((k) => `<input type="time" aria-label="${full[i]} ${k === 'start' ? 'Start' : 'Ende'}" value="${esc(d[k] || '')}" ${d.on ? '' : 'disabled'} aria-describedby="issue${i}">`).join('')}
 <p class="error" role="alert" id="issue${i}" hidden></p></div>`
                    )
                    .join('')
            );
            validateWeek();
        }
    }
    function modal(title, body, save, submit, danger = false) {
        $('.notice').hidden = true;
        form.innerHTML = `<h2 class="bar flex" id="heading"><span class="name">${esc(title)}</span>
 <button type="button" class="tool" aria-label="Schließen" data-act="close">${icon('x')}</button></h2>
 ${body}<div class="foot flex"><p class="error" role="alert" hidden></p>
 <button type="button" class="secondary" data-act="close">Abbrechen</button>
 <button class="primary ${danger ? 'danger' : ''}">${save}</button></div>`;
        form.onsubmit = (e) => {
            e.preventDefault();
            if (!busy && !$('form .primary').disabled) submit();
        };
        if (!dialog.open) dialog.showModal();
    }
    function repairTimes() {
        const fields = stops
            .map(
                (s) =>
                    `<label>${esc(s.name)}<input type="time" required value="${esc(s.time || '')}"></label>`
            )
            .join('');
        modal(
            'Stationszeiten',
            `<div class="content">${fields}<p class="sm smallHint">Jede Uhrzeit muss später sein als die vorherige.</p></div>`,
            'Speichern',
            () => {
                const times = validate();
                if (timesValid(times))
                    saveChange(
                        '/api/stations/order',
                        'PUT',
                        { ...snapshot(), after: stops.map((s) => s.id), times },
                        'Zeiten gespeichert'
                    );
            }
        );
        function validate() {
            const times = Array.from(form.querySelectorAll('input'), (input) => input.value);
            form.querySelectorAll('input').forEach((input, i) =>
                input.setAttribute(
                    'aria-invalid',
                    String(!times[i] || Boolean(i && times[i] <= times[i - 1]))
                )
            );
            $('form .primary').disabled = !timesValid(times);
            return times;
        }
        $('.content').oninput = validate;
        validate();
    }

    function edit(s, p, person) {
        const item = person ? p : s,
            adding = !item;
        const key = person ? 'Teilnehmer' : 'Station';
        const days = p ? p.days.slice() : week.map((d) => d.on);
        const name = `<label>Name<input id="name" autocomplete="off" maxlength="100" required pattern=".*\\S.*" value="${esc(item?.name || '')}"></label>`;
        let fields;
        if (person) {
            const prompt = stops.length ? 'Bitte Station wählen' : 'Bitte zuerst eine Station anlegen';
            fields = `<label>Station<select id="dest" required ${stops.length ? '' : 'disabled'}>
 ${s === unassigned ? `<option value="" disabled selected hidden>${prompt}</option>` : ''}
 ${stops.map((t) => `<option value="${t.id}" ${t === s ? 'selected' : ''}>${esc(t.name)}</option>`).join('')}
 </select></label><p class="sm smallHint" id="move" hidden>Wird an der neuen Station unten angefügt.</p>
 <fieldset><legend>Regelmäßige Teilnahme</legend><div class="days">
 ${day.map((d, i) => `<button type="button" class="day" data-day="${i}" aria-pressed="${days[i] && week[i].on}" ${!week[i].on ? 'disabled' : ''}>${d}</button>`).join('')}
 </div><p class="sm">Manuelle Zu- und Absagen bleiben unverändert</p></fieldset>`;
        } else {
            fields =
                !s && stops.length
                    ? `<label>Position<select id="position"><option value="0">Am Anfang</option>
 ${stops.map((stop, i) => `<option value="${i + 1}" ${i === stops.length - 1 ? 'selected' : ''}>Nach ${esc(stop.name)}</option>`).join('')}</select></label>`
                    : '';
            fields += `<label>Uhrzeit an der Station<input id="time" type="time" required aria-describedby="range" value="${esc(s?.time || '')}"></label>
 <p class="sm smallHint" id="range" aria-live="polite"></p>`;
        }
        const url = (person ? '/api/participants' : '/api/stations') + (item ? '/' + item.id : '');
        const remove = item
            ? `<button class="remove" type="button">${icon('trash')}${key} löschen</button>`
            : '';
        modal(
            key + (adding ? ' hinzufügen' : ' bearbeiten'),
            `<div class="content">${name}${fields}${remove}</div>`,
            adding ? 'Hinzufügen' : 'Speichern',
            () => {
                const name = $('#name').value.trim();
                if (!name) return;
                const data = {};
                if (!item || name !== item.name) data.name = name;
                if (person) {
                    const destination = Number($('#dest').value);
                    if (!destination) return;
                    if (!p || s.id !== destination) data.station_id = destination;
                    if (p) data.previous_station_id = s.id || null;
                    keys.forEach((key, i) => {
                        if (!p || days[i] !== p.days[i]) data[key] = days[i];
                    });
                } else {
                    if (!validateTime()) return;
                    Object.assign(data, snapshot(), { arrival_time: $('#time').value });
                    if (!s) data.position = position();
                }
                saveChange(
                    url,
                    adding ? 'POST' : 'PUT',
                    data,
                    key + (adding ? ' hinzugefügt' : ' gespeichert')
                );
            }
        );
        if (person) {
            const dest = $('#dest');
            dest.onchange = () => {
                $('form .primary').disabled = !dest.value;
                $('#move').hidden = !dest.value || Number(dest.value) === s.id;
            };
            dest.onchange();
            $('.days').onclick = (e) => {
                const b = e.target.closest('button');
                if (!b) return;
                const i = +b.dataset.day;
                days[i] = !days[i];
                b.setAttribute('aria-pressed', String(days[i]));
            };
        } else {
            const input = $('#time');
            input.oninput = () => {
                input.dataset.touched = 'true';
                validateTime();
            };
            if ($('#position')) $('#position').onchange = validateTime;
            validateTime();
        }
        function position() {
            return s ? stops.indexOf(s) : Number($('#position')?.value || 0);
        }
        function validateTime() {
            const at = position(),
                before = stops[at - 1]?.time,
                after = stops[at + (s ? 1 : 0)]?.time;
            const input = $('#time'),
                value = input.value;
            const bounds = [before && 'nach ' + before + ' Uhr', after && 'vor ' + after + ' Uhr']
                .filter(Boolean)
                .join(' und ');
            const valid = !!value && (!before || value > before) && (!after || value < after);
            const invalid = !valid && (!!value || input.dataset.touched === 'true');
            input.setAttribute('aria-invalid', String(invalid));
            const hint = $('#range');
            hint.textContent =
                !value && invalid
                    ? 'Bitte gib eine Uhrzeit ein.'
                    : bounds
                      ? 'Die Uhrzeit muss ' + bounds + ' liegen.'
                      : '';
            hint.classList.toggle('error', invalid);
            $('form .primary').disabled = !valid;
            return valid;
        }
        if (item)
            $('.remove').onclick = () => {
                const extra =
                    !person && s.people.length
                        ? ' Die Teilnehmer bleiben unter „Ohne Station“ erhalten.'
                        : '';
                modal(
                    key + ' löschen?',
                    `<p class="content">„${esc(item.name)}“ wirklich löschen?${extra}</p>`,
                    'Löschen',
                    () => {
                        saveChange(url, 'DELETE', undefined, key + ' gelöscht');
                    },
                    true
                );
            };
    }
    function reorder(s) {
        const items = s ? s.people : stops;
        const rows = items
            .map(
                (x) => `<div class="orderRow" data-key="${x.id}">
 <span class="grip" aria-hidden="true">${icon('grip')}</span><span class="num"></span>
 <span class="name">${esc(x.name)}${s ? '' : '<span class="sm"></span>'}</span>
 ${[-1, 1].map((n) => `<button type="button" aria-label="${esc(x.name)} ${n < 0 ? 'nach oben' : 'nach unten'}" data-step="${n}">${icon(n < 0 ? 'up' : 'arrow')}</button>`).join('')}</div>`
            )
            .join('');
        modal(
            s ? s.name : 'Stationen ordnen',
            `<p class="orderHint">Am Griff ziehen oder mit den Pfeilen verschieben.${s ? '' : ' Die Zeiten bleiben an ihrer Position. Prüfe die neue Zuordnung vor dem Speichern.'}</p><div class="orderBody">${rows}</div>`,
            'Speichern',
            () => {
                const after = Array.from(list.children, (r) => +r.dataset.key);
                if (s) {
                    saveChange(
                        '/api/participants/order',
                        'PUT',
                        [{ id: s.id || null, before: items.map((x) => x.id), after }],
                        'Reihenfolge gespeichert'
                    );
                } else {
                    saveChange(
                        '/api/stations/order',
                        'PUT',
                        { ...snapshot(), after },
                        'Reihenfolge gespeichert'
                    );
                }
            }
        );

        const list = $('.orderBody'),
            save = $('form .primary');
        function update(mark) {
            let changed = false;
            Array.from(list.children).forEach((r, i) => {
                changed ||= +r.dataset.key !== items[i].id;
                r.classList.toggle('moved', r === mark);
                r.querySelector('.num').textContent = i + 1;
                if (!s) {
                    const label = r.querySelector('.sm'),
                        original = station(r.dataset.key).time;
                    label.textContent = items[i].time + ' Uhr';
                    label.classList.toggle('reassigned', original !== items[i].time);
                }
                r.querySelector('[data-step="-1"]').disabled = !i;
                r.querySelector('[data-step="1"]').disabled = i === items.length - 1;
            });
            save.disabled = !changed;
        }
        update();
        // Nur der Griff übernimmt die Touch-Geste. Die restliche Zeile bleibt scrollbar.
        let drag = null;
        list.onclick = (e) => {
            const b = e.target.closest('button');
            if (!b || drag) return;
            const r = b.closest('.orderRow'),
                up = b.dataset.step === '-1';
            if (up) r.previousElementSibling?.before(r);
            else r.nextElementSibling?.after(r);
            update(r);
            (b.disabled ? r.querySelector('button:enabled') : b).focus({ preventScroll: true });
            r.scrollIntoView({ block: 'nearest' });
        };
        function move() {
            if (!drag) return;
            const { r, y, offset } = drag,
                rect = list.getBoundingClientRect();
            const delta = y < rect.top + 20 ? -7 : y > rect.bottom - 20 ? 7 : 0;
            if (delta) list.scrollTop += delta;
            // Lücke ohne die gezogene Zeile berechnen, auch bei mehrzeiligen Namen.
            let cursor = rect.top - list.scrollTop;
            const next = Array.from(list.children).find((el) => {
                if (el === r) return false;
                const height = el.getBoundingClientRect().height;
                cursor += height;
                return cursor - height / 2 > y - offset;
            });
            if (next !== r.nextElementSibling) {
                list.insertBefore(r, next || null);
                update(r);
            }
            const top = r.getBoundingClientRect().top - (drag.shift || 0);
            drag.shift = Math.max(rect.top, Math.min(rect.bottom - r.offsetHeight, y - offset)) - top;
            r.style.transform = 'translateY(' + drag.shift + 'px)';
            drag.frame = requestAnimationFrame(move);
        }
        list.onpointerdown = (e) => {
            if (!e.target.closest('.grip') || drag || e.button !== 0) return;
            const r = e.target.closest('.orderRow');
            list.setPointerCapture(e.pointerId);
            drag = {
                r,
                id: e.pointerId,
                y: e.clientY,
                offset: e.clientY - r.getBoundingClientRect().top,
                next: r.nextElementSibling,
            };
            r.classList.add('dragging');
        };
        list.onpointermove = (e) => {
            if (drag && drag.id === e.pointerId) {
                drag.y = e.clientY;
                if (!drag.frame) move();
            }
        };
        function release(e) {
            if (!drag || drag.id !== e.pointerId) return;
            const { r, next, frame } = drag;
            cancelAnimationFrame(frame);
            if (e.type === 'pointercancel') list.insertBefore(r, next);
            r.classList.remove('dragging');
            r.style.transform = '';
            drag = null;
            update(r);
        }
        list.onpointerup = list.onpointercancel = list.onlostpointercapture = release;
        dialog.addEventListener(
            'close',
            () => {
                if (drag) cancelAnimationFrame(drag.frame);
            },
            { once: true }
        );
    }
    function validateWeek() {
        let invalid = false;
        const next = Array.from(view.querySelectorAll('.sched'), (r, i) => {
            const [on, a, b] = r.querySelectorAll('input');
            if (!on.checked) {
                a.value = week[i].start;
                b.value = week[i].end;
            }
            a.disabled = b.disabled = !on.checked;
            const problem = on.checked && (!a.value || !b.value || a.value >= b.value);
            invalid ||= problem;
            const message = r.querySelector('.error');
            message.hidden = !problem;
            message.textContent = problem
                ? !a.value || !b.value
                    ? 'Bitte gib Start und Ende an.'
                    : 'Das Ende muss nach dem Start liegen.'
                : '';
            for (const t of [a, b]) t.setAttribute('aria-invalid', String(problem));
            return { on: on.checked, start: a.value, end: b.value };
        });
        const dirty = JSON.stringify(next) !== JSON.stringify(week);
        $('#view .foot').hidden = !dirty;
        $('[data-act=saveWeek]').disabled = invalid || !dirty;
        return invalid ? null : next;
    }
    view.oninput = view.onchange = (e) => {
        if (tab === 2 && e.target.closest('.sched')) validateWeek();
    };
    dialog.oncancel = (e) => {
        if (busy) e.preventDefault();
    };
    root.onclick = (e) => {
        const b = e.target.closest('[data-act]');
        if (!b || busy) return;
        if (b.dataset.act === 'retry') {
            load();
            return;
        }
        if (!$('#rosterError').hidden) return;
        const id = b.dataset.id,
            s = station(id);
        switch (b.dataset.act) {
            case 'tab':
                if (tab === +id) return;
                if (
                    tab === 2 &&
                    !$('#view .foot').hidden &&
                    !window.confirm('Ungespeicherte Änderungen am Fahrplan verwerfen?')
                )
                    return;
                $('.notice').hidden = true;
                tab = +id;
                render();
                break;
            case 'close':
                dialog.close();
                break;
            case 'add':
                edit(s, null, id !== 'all');
                break;
            case 'repair':
                repairTimes();
                break;
            case 'stop':
                edit(s, null, false);
                break;
            case 'person': {
                const origin = station(b.closest('article').dataset.stop);
                edit(
                    origin,
                    origin.people.find((p) => p.id === +id),
                    true
                );
                break;
            }
            case 'sort':
                reorder(s);
                break;
            case 'undo':
                render();
                break;
            case 'saveWeek': {
                const next = validateWeek();
                if (!next) return;
                const days = (rows) => Object.fromEntries(
                    keys.map((key, i) => [
                        key,
                        { active: rows[i].on, start: rows[i].start, end: rows[i].end },
                    ])
                );
                const data = { ...days(next), previous: days(week) };
                saveChange('/api/walking-bus-schedule', 'PUT', data, 'Fahrplan gespeichert');
                break;
            }
        }
    };
    load().finally(globalThis.revealMenuPage);
})();
