(() => {
    'use strict';
    const W = window.WBRegistration;
    const $ = id => document.getElementById(id);
    const statusLabels = {active: 'Neu', contacted: 'Kontaktiert', enrolled: 'Aufgenommen', declined: 'Abgeschlossen'};
    let config, prospects = [], routes = [], prospectMap, routeMap, schoolMap, selectedProspect = null, editingRoute = null;
    let drawing = [], manualPosition = null, placing = false;
    const prospectForm = $('prospect-edit');
    const routeForm = $('route-edit');
    const schoolForm = $('school-edit');

    function clearMessages() { $('admin-error').hidden = true; $('admin-notice').hidden = true; }
    function notice(text) { clearMessages(); $('admin-notice').textContent = text; $('admin-notice').hidden = false; }
    function failure(error) {
        if (error.status === 403) {
            // Reload discards all private DOM and map content when a session has expired.
            location.reload();
            return;
        }
        W.showError($('admin-error'), error, true);
        $('admin-error').scrollIntoView({block: 'nearest'});
    }
    function option(value, text) {
        const el = W.node('option', '', text);
        el.value = value;
        return el;
    }
    function openProspect(p) { return p.status === 'active' || p.status === 'contacted'; }
    function hasLocation(p) { return W.position(p.latitude, p.longitude); }
    function name(p) { return [p.child_first_name, p.child_last_name].filter(Boolean).join(' '); }
    function selectedData() { return prospects.find(p => p.id === selectedProspect); }

    function updateSummary() {
        $('summary-new').textContent = prospects.filter(p => p.status === 'active').length;
        $('summary-pending').textContent = prospects.filter(p => openProspect(p) && (p.status === 'contacted' || !hasLocation(p))).length;
        $('summary-routes').textContent = routes.filter(r => r.is_active).length;
    }

    function filteredProspects() {
        const filter = $('prospect-filter').value;
        const search = $('prospect-search').value.trim().toLocaleLowerCase('de');
        return prospects.filter(p => {
            const matches = filter === 'all' || (filter === 'open' && openProspect(p)) ||
                (filter === 'unlocated' && !hasLocation(p)) || p.status === filter;
            return matches && [name(p), p.school_class, p.phone, p.phone_secondary, p.walking_bus_route_name]
                .filter(Boolean).join(' ').toLocaleLowerCase('de').includes(search);
        });
    }

    function drawProspectMap(items) {
        if (!prospectMap) return;
        prospectMap.setRoutes(routes.filter(r => r.is_active));
        prospectMap.locations.clearLayers();
        for (const p of items) {
            if (!hasLocation(p)) continue;
            const marker = L.circleMarker([p.latitude, p.longitude], {
                radius: selectedProspect === p.id ? 9 : 6,
                weight: 2, color: '#fff', fillColor: '#08796f', fillOpacity: 1
            }).addTo(prospectMap.locations);
            marker.bindTooltip(W.popup(name(p), p.walking_bus_route_name || 'Ohne Route'));
            marker.on('click', () => selectProspect(p.id, false));
        }
    }

    function renderProspects() {
        const items = filteredProspects();
        const list = $('prospect-list');
        list.replaceChildren();
        for (const p of items) {
            const btn = W.node('button', 'wb-admin-item' + (p.id === selectedProspect ? ' selected' : ''));
            btn.type = 'button';
            btn.setAttribute('aria-pressed', String(p.id === selectedProspect));
            const top = W.node('div', 'wb-item-top');
            top.append(W.node('strong', '', name(p)), W.node('span', 'wb-chip ' + p.status, statusLabels[p.status] || 'Offen'));
            btn.append(top, W.node('small', '', [p.school_class === 'offen' ? 'Klasse offen' : 'Klasse ' + p.school_class,
                p.walking_bus_route_name || 'Ohne Route', hasLocation(p) ? '' : 'Adresse offen'].filter(Boolean).join(' · ')));
            btn.addEventListener('click', () => selectProspect(p.id));
            list.append(btn);
        }
        if (!items.length) list.append(W.node('p', 'text-muted small mb-0', 'Keine passenden Interessenten.'));
        drawProspectMap(items);
    }

    function linkAction(label, iconName, href, external = false) {
        const a = W.node('a', 'btn wb-btn-outline', label);
        a.prepend(W.icon(iconName));
        a.href = href;
        if (external) { a.target = '_blank'; a.rel = 'noopener noreferrer'; }
        return a;
    }
    function whatsappNumber(phone) {
        const normalized = String(phone || '').replace(/[\s()/.-]/g, '');
        if (/^\+[0-9]{6,19}$/.test(normalized)) return normalized.slice(1);
        if (/^00[0-9]{6,19}$/.test(normalized)) return normalized.slice(2);
        // Die Registrierung ist für deutsche Schulen vorgesehen.
        if (/^0[1-9][0-9]{5,18}$/.test(normalized)) return '49' + normalized.slice(1);
        return null;
    }
    function contactActions(p) {
        const container = $('prospect-contact');
        container.replaceChildren();
        const number = whatsappNumber(p.phone);
        if (number) container.append(linkAction('WhatsApp öffnen', 'whatsapp', 'https://wa.me/' + number, true));
        const phone = String(p.phone || '').replace(/[^+0-9]/g, '');
        if (phone) container.append(linkAction('Anrufen', 'telephone', 'tel:' + phone));
        if (p.email) container.append(linkAction('E-Mail', 'envelope', 'mailto:' + encodeURIComponent(p.email)));
    }
    function selectProspect(id, move = true) {
        const p = prospects.find(item => item.id === id);
        if (!p) return;
        selectedProspect = id;
        manualPosition = null;
        placing = false;
        prospectMap?.drafts.clearLayers();
        $('manual-location').textContent = 'Standort auf Karte setzen';
        $('prospect-detail').hidden = false;
        $('prospect-detail-title').textContent = name(p);
        contactActions(p);
        const fields = ['child_first_name', 'child_last_name', 'school_class', 'phone', 'phone_secondary',
            'email', 'accompaniment_type', 'status', 'notes'];
        for (const key of fields) prospectForm.elements[key].value = p[key] || '';
        const select = prospectForm.elements.walking_bus_route_id;
        select.replaceChildren(option('', 'Keine Route / nur Interesse'));
        for (const route of routes) select.append(option(route.id, route.name + (route.is_active ? '' : ' (inaktiv)')));
        select.value = p.walking_bus_route_id == null ? '' : String(p.walking_bus_route_id);
        prospectForm.elements.address.value = '';
        $('location-hint').textContent = p.pending_address
            ? 'Noch offene Adresse: ' + p.pending_address + '. Zum erneuten Zuordnen übernehmen oder auf der Karte setzen.'
            : 'Eine neue Adresse wird erst beim Speichern zugeordnet. Die bisherige Position bleibt ansonsten erhalten.';
        if (p.pending_address) {
            const retry = W.node('button', 'wb-text-button', 'Adresse übernehmen');
            retry.type = 'button';
            retry.addEventListener('click', () => { prospectForm.elements.address.value = p.pending_address; prospectForm.elements.address.focus(); });
            $('location-hint').append(' ', retry);
        }
        $('edit-interest-area-wrap').hidden = !p.share_interest_area;
        $('edit-interest-area').checked = Boolean(p.share_interest_area);
        if (!prospectForm.elements.school_class.value) {
            prospectForm.elements.school_class.append(option(p.school_class || 'offen', p.school_class || 'Noch nicht bekannt'));
            prospectForm.elements.school_class.value = p.school_class || 'offen';
        }
        if (!prospectForm.elements.accompaniment_type.value) prospectForm.elements.accompaniment_type.value = 'undecided';
        renderProspects();
        if (move && hasLocation(p)) prospectMap?.map.setView([p.latitude, p.longitude], 16);
        if (matchMedia('(max-width: 850px)').matches) $('prospect-detail').scrollIntoView({block: 'nearest'});
    }

    function setupProspectMap() {
        if (prospectMap) return;
        prospectMap = W.mapController('prospect-map', config, $('prospect-tiles'));
        prospectMap.map.on('click', e => {
            if (!placing || selectedProspect === null) return;
            manualPosition = [e.latlng.lat, e.latlng.lng];
            prospectMap.drafts.clearLayers();
            L.circleMarker(manualPosition, {radius: 10, color: '#fff', weight: 3, fillColor: '#1262d6', fillOpacity: 1})
                .addTo(prospectMap.drafts);
            placing = false;
            prospectForm.elements.address.value = '';
            $('location-hint').textContent = 'Neuer Standort ausgewählt. Erst beim Speichern wird er übernommen.';
            $('manual-location').textContent = 'Standort auf Karte setzen';
        });
        drawProspectMap(filteredProspects());
        const located = filteredProspects().filter(hasLocation);
        if (located.length) prospectMap.map.fitBounds(L.latLngBounds([...located.map(p => [p.latitude,p.longitude]), ...(config.school_coordinates ? [config.school_coordinates] : [])]), {padding:[30,30], maxZoom:15});
        else prospectMap.reset();
    }

    $('manual-location').addEventListener('click', () => {
        if (selectedProspect === null) return;
        placing = !placing;
        $('manual-location').textContent = placing ? 'Standortwahl abbrechen' : 'Standort auf Karte setzen';
        if (placing) {
            $('location-hint').textContent = 'Auf der Karte den Standort auswählen.';
            $('prospect-map').scrollIntoView({block: 'nearest'});
        } else $('location-hint').textContent = 'Die Standortwahl wurde beendet.';
    });
    $('prospect-search').addEventListener('input', renderProspects);
    $('prospect-filter').addEventListener('change', renderProspects);

    prospectForm.addEventListener('submit', async e => {
        e.preventDefault();
        if (selectedProspect === null || !prospectForm.reportValidity()) return;
        const id = selectedProspect;
        const submit = prospectForm.querySelector('button[type="submit"]');
        if (submit.disabled) return;
        const data = Object.fromEntries(new FormData(prospectForm));
        if (!$('edit-interest-area').checked) data.share_interest_area = false;
        if (!data.address.trim()) delete data.address;
        if (manualPosition && !data.address) [data.latitude, data.longitude] = manualPosition;
        submit.disabled = true;
        clearMessages();
        try {
            await W.api('/api/prospects/' + id, {method: 'PUT', body: data});
            await refresh();
            selectProspect(id);
            notice('Interessent gespeichert.');
        } catch (error) { failure(error); } finally { submit.disabled = false; }
    });
    $('delete-prospect').addEventListener('click', async () => {
        const p = selectedData();
        if (!p || !confirm('Anmeldung von ' + name(p) + ' endgültig löschen?')) return;
        try {
            await W.api('/api/prospects/' + p.id, {method: 'DELETE'});
            selectedProspect = null;
            $('prospect-detail').hidden = true;
            prospectMap?.drafts.clearLayers();
            await refresh();
            notice('Anmeldung gelöscht.');
        } catch (error) { failure(error); }
    });

    function renderRoutes() {
        const list = $('admin-route-list');
        list.replaceChildren();
        for (const route of routes) {
            const btn = W.node('button', 'wb-admin-item' + (editingRoute === route.id ? ' selected' : ''));
            btn.type = 'button';
            const top = W.node('div', 'wb-item-top');
            const title = W.node('strong', 'd-flex align-items-center gap-2');
            title.append(W.routeSwatch(route), document.createTextNode(route.name));
            top.append(title, W.node('span', 'wb-chip ' + (route.is_active ? 'active' : ''), route.is_active ? 'Veröffentlicht' : 'Inaktiv'));
            btn.append(top, W.node('small', '', (route.prospect_count || 0) + ' zugeordnete Anmeldungen · ' + W.points(route).length + ' Wegpunkte'));
            btn.addEventListener('click', () => selectRoute(route));
            list.append(btn);
        }
        if (!routes.length) list.append(W.node('p', 'text-muted small mb-0', 'Noch keine Routen angelegt.'));
        if (routeMap) routeMap.setRoutes(routes.filter(r => r.id !== editingRoute), selectRoute);
    }
    function drawDraft() {
        if (!routeMap) return;
        routeMap.drafts.clearLayers();
        const color = W.color(routeForm.elements.color.value);
        if (drawing.length > 1) L.polyline(drawing, {color, weight: 6, dashArray: '8 6', interactive: false}).addTo(routeMap.drafts);
        drawing.forEach((point, index) => {
            const markerIcon = L.divIcon({className: '', html: '<div class="wb-prospect-marker"><i class="bi bi-grip-horizontal" aria-hidden="true"></i></div>',
                iconSize:[25,25], iconAnchor:[12,12]});
            const marker = L.marker(point, {icon: markerIcon, draggable: true, title: 'Wegpunkt ' + (index + 1)}).addTo(routeMap.drafts);
            marker.on('dragend', e => {
                const position = e.target.getLatLng();
                drawing[index] = [position.lat, position.lng];
                drawDraft();
            });
        });
        $('waypoint-count').textContent = drawing.length;
        $('undo-point').disabled = drawing.length < 1;
    }
    function selectRoute(route) {
        editingRoute = route?.id ?? 'new';
        drawing = route ? W.points(route).map(p => [...p]) : [];
        routeForm.elements.name.value = route?.name || '';
        routeForm.elements.description.value = route?.description || '';
        routeForm.elements.color.value = W.color(route?.color);
        // A newly drawn route is private until explicitly published.
        routeForm.elements.is_active.checked = route ? !!route.is_active : false;
        $('route-detail').hidden = false;
        $('route-detail-title').textContent = route ? 'Route bearbeiten' : 'Neue Route anlegen';
        $('delete-route').hidden = !route;
        $('route-drawing').hidden = false;
        renderRoutes();
        drawDraft();
        if (route && drawing.length) routeMap?.focusRoute(route);
        else if (config.school_coordinates) routeMap?.map.setView(config.school_coordinates, 15);
        else routeMap?.reset();
        if (!route) routeForm.elements.name.focus();
    }
    function setupRouteMap() {
        if (routeMap) return;
        routeMap = W.mapController('route-map', config, $('route-tiles'));
        routeMap.map.on('click', e => {
            if (editingRoute === null || drawing.length >= 2000) return;
            drawing.push([e.latlng.lat, e.latlng.lng]);
            drawDraft();
        });
        renderRoutes();
        routeMap.reset();
    }
    $('new-route').addEventListener('click', () => selectRoute(null));
    $('undo-point').addEventListener('click', () => { drawing.pop(); drawDraft(); });
    $('clear-points').addEventListener('click', () => { drawing = []; drawDraft(); });
    $('finish-school').addEventListener('click', () => {
        if (config.school_coordinates && drawing.length < 2000) {
            const last = drawing[drawing.length - 1];
            if (!last || !L.latLng(last).equals(L.latLng(config.school_coordinates))) drawing.push([...config.school_coordinates]);
            drawDraft();
        }
    });
    routeForm.elements.color.addEventListener('input', drawDraft);
    routeForm.addEventListener('submit', async e => {
        e.preventDefault();
        if (editingRoute === null || !routeForm.reportValidity()) return;
        if (drawing.length < 2) { failure(new Error('Bitte mindestens zwei Wegpunkte auf der Karte setzen.')); return; }
        const data = Object.fromEntries(new FormData(routeForm));
        data.is_active = routeForm.elements.is_active.checked;
        data.route_coordinates = drawing;
        const creating = editingRoute === 'new';
        const submit = routeForm.querySelector('button[type="submit"]');
        if (submit.disabled) return;
        submit.disabled = true;
        try {
            const result = await W.api('/api/routes' + (creating ? '' : '/' + editingRoute), {method: creating ? 'POST' : 'PUT', body: data});
            await refresh();
            selectRoute(routes.find(r => r.id === result.id));
            notice('Route gespeichert.');
        } catch (error) { failure(error); } finally { submit.disabled = false; }
    });
    $('delete-route').addEventListener('click', async () => {
        const route = routes.find(r => r.id === editingRoute);
        if (!route || !confirm('Route "' + route.name + '" endgültig löschen?')) return;
        try {
            await W.api('/api/routes/' + route.id, {method: 'DELETE'});
            editingRoute = null;
            $('route-detail').hidden = true;
            $('route-drawing').hidden = true;
            routeMap?.drafts.clearLayers();
            await refresh();
            routeMap?.reset();
            notice('Route gelöscht.');
        } catch (error) { failure(error); }
    });

    function fillSchool(profile) {
        for (const key of ['school_name','school_address','school_principal','contact_name','contact_address','contact_phone','contact_email','school_radius']) {
            schoolForm.elements[key].value = profile[key] ?? '';
        }
        schoolForm.elements.school_classes.value = profile.school_classes.filter(c => c !== 'offen').join(', ');
        schoolForm.elements.latitude.value = profile.school_coordinates?.[0] ?? '';
        schoolForm.elements.longitude.value = profile.school_coordinates?.[1] ?? '';
        updateSchoolMarker(true);
    }
    function draftCoordinates() {
        return [schoolForm.elements.latitude.valueAsNumber, schoolForm.elements.longitude.valueAsNumber];
    }
    function updateSchoolMarker(move = false) {
        if (!schoolMap) return;
        const coords = draftCoordinates();
        schoolMap.setSchool(coords, schoolForm.elements.school_name.value || 'Schule');
        if (move) schoolMap.reset();
    }
    function setupSchoolMap() {
        if (schoolMap) return;
        schoolMap = W.mapController('school-map', config, $('school-tiles'));
        schoolMap.map.on('click', e => {
            schoolForm.elements.latitude.value = e.latlng.lat.toFixed(7);
            schoolForm.elements.longitude.value = e.latlng.lng.toFixed(7);
            updateSchoolMarker();
        });
        updateSchoolMarker(true);
    }
    for (const field of ['latitude','longitude','school_name']) schoolForm.elements[field].addEventListener('change', () => updateSchoolMarker(field !== 'school_name'));
    function updateClassOptions() {
        const select = prospectForm.elements.school_class;
        const current = select.value;
        select.replaceChildren(...config.school_classes.map(value => option(value, value === 'offen' ? 'Noch nicht bekannt' : value)));
        if (current && !config.school_classes.includes(current)) select.append(option(current, current));
        select.value = current || 'offen';
    }
    schoolForm.addEventListener('submit', async e => {
        e.preventDefault();
        if (!schoolForm.reportValidity()) return;
        const submit = schoolForm.querySelector('button[type="submit"]');
        if (submit.disabled) return;
        const data = Object.fromEntries(new FormData(schoolForm));
        data.school_coordinates = draftCoordinates();
        data.school_radius = schoolForm.elements.school_radius.valueAsNumber;
        data.school_classes = data.school_classes.split(/[,\n]/).map(c => c.trim()).filter(Boolean);
        delete data.latitude; delete data.longitude;
        submit.disabled = true;
        try {
            const result = await W.api('/api/admin/school', {method:'PUT', body:data});
            config = {...config, ...result.config};
            fillSchool(result.profile);
            updateClassOptions();
            for (const el of document.querySelectorAll('[data-school-name]')) el.textContent = config.school_name;
            for (const controller of [prospectMap, routeMap]) controller?.setSchool(config.school_coordinates, config.school_name);
            renderProspects(); renderRoutes();
            for (const controller of [prospectMap, routeMap]) controller?.reset();
            $('finish-school').disabled = !config.school_configured;
            notice('Schulprofil gespeichert. Die öffentliche Startseite wurde aktualisiert.');
        } catch (error) { failure(error); } finally { submit.disabled = false; }
    });

    function showTab(tab) {
        for (const name of ['prospects','routes','school']) {
            $('panel-' + name).hidden = name !== tab;
            $('tab-' + name).classList.toggle('active', name === tab);
            $('tab-' + name).setAttribute('aria-pressed', String(name === tab));
        }
        if (!window.L) return;
        if (tab === 'prospects') { setupProspectMap(); prospectMap.map.invalidateSize(); }
        else if (tab === 'routes') { setupRouteMap(); routeMap.map.invalidateSize(); }
        else { setupSchoolMap(); schoolMap.map.invalidateSize(); }
    }
    for (const tab of ['prospects','routes','school']) $('tab-' + tab).addEventListener('click', () => showTab(tab));

    async function refresh() {
        [prospects, routes] = await Promise.all([W.api('/api/prospects'), W.api('/api/admin/routes')]);
        updateSummary();
        renderProspects();
        renderRoutes();
    }
    async function enter(token) {
        W.setCsrf(token);
        const [publicConfig, profile] = await Promise.all([W.api('/api/config'), W.api('/api/admin/school')]);
        config = publicConfig;
        fillSchool(profile);
        updateClassOptions();
        $('finish-school').disabled = !config.school_configured;
        $('admin-login').hidden = true;
        $('admin-app').hidden = false;
        $('admin-loading').hidden = true;
        await refresh();
        showTab(config.school_configured ? 'prospects' : 'school');
    }
    $('admin-login-form').addEventListener('submit', async e => {
        e.preventDefault();
        const submit = e.target.querySelector('button');
        submit.disabled = true;
        $('login-error').hidden = true;
        try {
            const result = await W.api('/api/auth/login', {method:'POST', body:{password:$('admin-password').value}});
            e.target.reset();
            await enter(result.csrf_token);
        } catch (error) {
            $('admin-login').hidden = false;
            W.showError($('login-error'), error);
        } finally { submit.disabled = false; }
    });
    $('admin-logout').addEventListener('click', async () => {
        try {
            await W.api('/api/auth/logout', {method:'POST'});
            location.reload();
        } catch (error) { failure(error); }
    });
    W.api('/api/auth/status').then(result => {
        $('admin-loading').hidden = true;
        if (result.is_admin) return enter(result.csrf_token);
        $('admin-login').hidden = false;
    }).catch(error => {
        $('admin-loading').hidden = true;
        $('admin-login').hidden = false;
        W.showError($('login-error'), error);
    });
})();
