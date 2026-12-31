(() => {
    'use strict';
    const W = window.WBRegistration;
    const $ = id => document.getElementById(id);
    const statusLabels = {active: 'Neu', contacted: 'In Kontakt', enrolled: 'Aufgenommen', declined: 'Abgeschlossen'};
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

    const status = $('prospect-filter'), line = $('line-filter'), missing = $('only-missing'), search = $('prospect-search');
    const numbers = new Map();
    const pins = new Map();
    function updateSummary() {
        const open = prospects.filter(openProspect);
        numbers.clear();
        prospects.forEach((p, index) => numbers.set(p.id, index + 1));
        for (const [key, count] of Object.entries({
            open: open.length, active: open.filter(p => p.status === 'active').length,
            contacted: open.filter(p => p.status === 'contacted').length,
            unassigned: open.filter(p => !p.walking_bus_route_id).length,
            unlocated: open.filter(p => !hasLocation(p)).length
        })) $('summary-' + key).textContent = count;
    }
    function filteredProspects() {
        const query = search.value.trim().toLocaleLowerCase('de');
        return prospects.filter(p =>
            (status.value === 'all' || (status.value === 'open' ? openProspect(p) : status.value === p.status)) &&
            (!missing.checked || !hasLocation(p)) &&
            (!line.value || (line.value === 'unassigned' ? !p.walking_bus_route_id : String(p.walking_bus_route_id) === line.value)) &&
            [name(p), p.school_class, p.phone, p.phone_secondary, p.walking_bus_route_name]
                .some(v => v && v.toLocaleLowerCase('de').includes(query)));
    }
    // Local tangent plane, distance to each segment, not walking distance.
    function nearestLine(p) {
        if (!hasLocation(p)) return 'Adresse noch offen. Standort auf der Karte setzen oder die Adresse erneut prüfen.';
        const scale = Math.cos(p.latitude * Math.PI / 180);
        let best = Infinity, label;
        for (const r of routes.filter(r => r.is_active)) {
            const path = W.points(r).map(([lat,lon]) => [(lon-p.longitude)*scale*111320,(lat-p.latitude)*111320]);
            for (let i=1; i<path.length; i++) {
                const [x,y] = path[i-1], dx = path[i][0]-x, dy = path[i][1]-y;
                const t = Math.max(0, Math.min(1, -(x*dx+y*dy)/(dx*dx+dy*dy || 1)));
                const distance = Math.hypot(x+t*dx, y+t*dy);
                if (distance < best) { best = distance; label = r.name; }
            }
        }
        return label ? 'Nächste Linie · ' + label + ' · ca. ' + Math.round(best) + ' m Luftlinie zur Strecke' : 'Noch keine aktive Strecke zum Vergleichen.';
    }
    function closeProspect() {
        selectedProspect = null;
        placing = false;
        manualPosition = null;
        prospectMap?.drafts.clearLayers();
        $('prospect-detail').hidden = true;
        $('prospect-overview').hidden = false;
        $('work-queue').hidden = $('panel-prospects').hidden;
        paintPins();
    }
    function fitProspects() {
        if (!prospectMap) return;
        const bounds = L.latLngBounds([]);
        if (config.school_coordinates) bounds.extend(config.school_coordinates);
        for (const p of filteredProspects().filter(hasLocation)) bounds.extend([p.latitude,p.longitude]);
        for (const r of visibleRoutes()) for (const point of W.points(r)) bounds.extend(point);
        if (bounds.isValid()) prospectMap.map.fitBounds(bounds, {padding:[36,36],maxZoom:16,animate:false});
        else prospectMap.reset();
    }
    function visibleRoutes() {
        return routes.filter(r => !line.value || line.value === 'unassigned' ? r.is_active : String(r.id) === line.value);
    }
    function pinContent(p) {
        return W.node('span', 'wb-number ' + p.status, String(numbers.get(p.id)));
    }
    function paintPins() {
        if (!prospectMap) return;
        const {map,locations} = prospectMap;
        locations.clearLayers();
        pins.clear();
        const groups = [];
        const located = filteredProspects().filter(hasLocation);
        located.sort((a,b) => Number(b.id === selectedProspect) - Number(a.id === selectedProspect));
        for (const p of located) {
            const pos = [p.latitude,p.longitude], point = map.project(pos);
            const group = groups.find(g => g.point.distanceTo(point) < 34);
            if (group) group.items.push(p);
            else groups.push({point,pos,items:[p]});
        }
        $('map-key').querySelector('.grouped')?.remove();
        if (groups.some(group => group.items.length > 1)) {
            $('map-key').append(W.node('span','key-status grouped','× Anfragen am selben Ort oder in der Nähe'));
        }
        for (const {items,pos} of groups) {
            const p = items[0], multi = items.length > 1;
            const selected = items.some(item => item.id === selectedProspect);
            const title = multi ? items.length + ' Anfragen in diesem Bereich' : name(p) + ' · ' + statusLabels[p.status];
            const content = multi && !selected ? W.node('span','wb-number grouped', '×' + items.length) : pinContent(p);
            const icon = L.divIcon({className: 'wb-pin' + (selected ? ' chosen' : ''), html:content, iconSize:[32,32]});
            const marker = L.marker(pos,{icon,title,alt:title,zIndexOffset:selected ? 2000 : 1100}).addTo(locations);
            for (const item of items) pins.set(item.id,marker);
            marker.bindTooltip(W.popup(title, multi ? 'Zur Auswahl öffnen' : p.walking_bus_route_name));
            if (!multi) { marker.on('click', () => selectProspect(p.id, false)); continue; }
            const menu = W.node('div','pin-menu');
            for (const item of items) {
                const button = W.node('button','',name(item));
                button.type = 'button';
                button.prepend(pinContent(item));
                button.addEventListener('click', () => { map.closePopup(); selectProspect(item.id); });
                menu.append(button);
            }
            marker.bindPopup(menu);
        }
    }
    function renderProspects() {
        const items = filteredProspects(), list = $('prospect-list');
        const located = items.filter(hasLocation).length;
        $('match-count').textContent = items.length;
        $('map-count').textContent = located + ' auf der Karte · ' + (items.length-located) + ' ohne Standort';
        for (const btn of document.querySelectorAll('[data-queue]')) {
            const current = search.value ? '' : missing.checked && !line.value && status.value === 'open' ? 'unlocated' :
                !missing.checked && line.value === 'unassigned' && status.value === 'open' ? 'unassigned' :
                !line.value && !missing.checked ? status.value : '';
            btn.setAttribute('aria-pressed', String(current === btn.dataset.queue));
        }
        list.replaceChildren();
        for (const p of items) {
            const btn = W.node('button', 'wb-admin-item');
            btn.type = 'button';
            const body = W.node('span','person-body'), top = W.node('span','wb-item-top');
            top.append(W.node('strong','',name(p)), W.node('span','wb-chip '+p.status,statusLabels[p.status]));
            const meta = W.node('small','person-meta');
            const r = routes.find(r => r.id === p.walking_bus_route_id);
            meta.append(p.school_class === 'offen' ? 'Klasse offen' : 'Kl. ' + p.school_class, ' · ');
            if (r) meta.append(W.routeSwatch(r), r.name);
            else meta.append('Ohne Route');
            body.append(top,meta);
            const foot = W.node('small','person-meta');
            if (!hasLocation(p)) foot.append(W.node('b','missing-address','Adresse offen'));
            if (p.accompaniment_type === 'companion') foot.append(W.icon('people'), 'Begleitung');
            if (p.accompaniment_type === 'substitute') foot.append(W.icon('people'), 'Vertretung');
            if (p.created_at) foot.append(W.node('time','',new Date(p.created_at).toLocaleDateString('de-DE',{day:'2-digit',month:'2-digit',year:'2-digit'})));
            body.append(foot);
            btn.append(hasLocation(p) ? pinContent(p) : W.icon('geo-alt'), body);
            for (const event of ['mouseenter','focus']) btn.addEventListener(event, () => {
                const marker = pins.get(p.id);
                marker?.getElement()?.classList.add('highlight');
                marker?.openTooltip();
            });
            for (const event of ['mouseleave','blur']) btn.addEventListener(event, () => {
                const marker = pins.get(p.id);
                marker?.getElement()?.classList.remove('highlight');
                marker?.closeTooltip();
            });
            btn.addEventListener('click', () => selectProspect(p.id));
            list.append(btn);
        }
        if (!items.length) list.append(W.node('p', 'text-muted small p-3', 'Keine Anfragen für diese Auswahl.'));
        const key = $('map-key');
        key.replaceChildren();
        for (const state of new Set(items.filter(hasLocation).map(p=>p.status))) key.append(W.node('span','key-status '+state,statusLabels[state]));
        for (const r of visibleRoutes()) {
            const row = W.node('span','',r.name);
            row.prepend(W.routeSwatch(r));
            key.append(row);
        }

        prospectMap?.setRoutes(visibleRoutes());
        paintPins();
    }
    function applyFilters() { closeProspect(); renderProspects(); fitProspects(); }
    function setQueue(key) {
        search.value = '';
        status.value = ['active','contacted'].includes(key) ? key : 'open';
        line.value = key === 'unassigned' ? key : '';
        missing.checked = key === 'unlocated';
        applyFilters();
    }
    for (const button of document.querySelectorAll('[data-queue]')) button.addEventListener('click', () => setQueue(button.dataset.queue));
    $('clear-filters').addEventListener('click', () => setQueue('open'));
    $('back-prospects').addEventListener('click', () => { closeProspect(); fitProspects(); });
    $('fit-prospects').addEventListener('click', fitProspects);
    for (const field of [status,line,missing]) field.addEventListener('change', applyFilters);
    search.addEventListener('input', applyFilters);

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
        $('prospect-overview').hidden = true;
        $('proximity').textContent = nearestLine(p);
        $('prospect-detail').closest('.wb-admin-card').scrollTop = 0;
        manualPosition = null;
        placing = false;
        prospectMap?.drafts.clearLayers();
        $('manual-location').textContent = 'Standort auf Karte setzen';
        $('prospect-detail').hidden = false;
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
        paintPins();
        prospectMap?.map.invalidateSize();
        if (move && hasLocation(p)) prospectMap?.map.panTo([p.latitude, p.longitude]);
        $('prospect-detail-title').textContent = (hasLocation(p) ? numbers.get(p.id) + ' · ' : '') + name(p);
        if (!hasLocation(p)) fitProspects();
        if (matchMedia('(max-width: 850px)').matches) $('prospect-detail').scrollIntoView({block:'start'});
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
        prospectMap.map.on('zoomend', paintPins);
        renderProspects();
        fitProspects();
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
            closeProspect();
            fitProspects();
            notice('Interessent gespeichert.');
        } catch (error) { failure(error); } finally { submit.disabled = false; }
    });
    $('delete-prospect').addEventListener('click', async () => {
        const p = selectedData();
        if (!p || !confirm('Anmeldung von ' + name(p) + ' endgültig löschen?')) return;
        try {
            await W.api('/api/prospects/' + p.id, {method: 'DELETE'});
            closeProspect();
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
            const assigned = prospects.filter(p => p.walking_bus_route_id === route.id);
            const pending = assigned.filter(openProspect);
            btn.append(top, W.node('small', '', pending.length + ' offen · ' + assigned.length + ' insgesamt · ' +
                pending.filter(p => p.accompaniment_type === 'companion').length + ' mit Begleitangebot'));
            if (route.description) btn.append(W.node('small', 'route-excerpt', route.description));
            btn.addEventListener('click', () => selectRoute(route));
            list.append(btn);
        }
        if (!routes.length) list.append(W.node('p', 'text-muted small mb-0', 'Noch keine Routen angelegt.'));
        if (routeMap) {
            routeMap.setRoutes(routes.filter(r => r.id !== editingRoute), selectRoute);
            drawDemand();
        }
    }
    function drawDemand() {
        if (!routeMap) return;
        routeMap.locations.clearLayers();
        if (!$('show-demand').checked) return;
        for (const p of prospects.filter(p => openProspect(p) && !p.walking_bus_route_id && hasLocation(p))) {
            L.circleMarker([p.latitude,p.longitude], {interactive:false, radius:8, color:'#fff', weight:2,
                fillColor:'#7043a7', fillOpacity:.85}).addTo(routeMap.locations);
        }
    }
    $('show-demand').addEventListener('change', () => {
        drawDemand();
        if (!routeMap || !$('show-demand').checked) return;
        const bounds = L.latLngBounds([]);
        if (config.school_coordinates) bounds.extend(config.school_coordinates);
        for (const route of routes) for (const point of W.points(route)) bounds.extend(point);
        for (const point of drawing) bounds.extend(point);
        routeMap.locations.eachLayer(marker => bounds.extend(marker.getLatLng()));
        if (bounds.isValid()) routeMap.map.fitBounds(bounds, {padding:[32,32],maxZoom:16});
    });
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
        $('route-overview').hidden = true;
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
        else if ($('show-demand').checked) $('show-demand').dispatchEvent(new Event('change'));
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
    $('back-routes').addEventListener('click', () => {
        editingRoute = null;
        $('route-detail').hidden = $('route-drawing').hidden = true;
        $('route-overview').hidden = false;
        routeMap?.drafts.clearLayers();
        renderRoutes();
        routeMap?.reset();
    });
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
            await W.api('/api/routes' + (creating ? '' : '/' + editingRoute), {method: creating ? 'POST' : 'PUT', body: data});
            await refresh();
            $('back-routes').click();
            notice('Route gespeichert.');
        } catch (error) { failure(error); } finally { submit.disabled = false; }
    });
    $('delete-route').addEventListener('click', async () => {
        const route = routes.find(r => r.id === editingRoute);
        if (!route || !confirm('Route "' + route.name + '" endgültig löschen?')) return;
        try {
            await W.api('/api/routes/' + route.id, {method: 'DELETE'});
            $('route-overview').hidden = false;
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
        $('work-queue').hidden = tab !== 'prospects' || selectedProspect !== null;
        for (const name of ['prospects','routes','school']) {
            $('panel-' + name).hidden = name !== tab;
            $('tab-' + name).classList.toggle('active', name === tab);
            $('tab-' + name).setAttribute('aria-pressed', String(name === tab));
        }
        if (!window.L) return;
        if (tab === 'prospects') {
            setupProspectMap();
            prospectMap.map.invalidateSize();
            if (selectedProspect === null) fitProspects();
        }
        else if (tab === 'routes') { setupRouteMap(); routeMap.map.invalidateSize(); }
        else { setupSchoolMap(); schoolMap.map.invalidateSize(); }
    }
    for (const tab of ['prospects','routes','school']) $('tab-' + tab).addEventListener('click', () => showTab(tab));

    async function refresh() {
        [prospects, routes] = await Promise.all([W.api('/api/prospects'), W.api('/api/admin/routes')]);
        const line = $('line-filter');
        const current = line.value;
        line.replaceChildren(option('', 'Alle Routen'), option('unassigned', 'Ohne Route'),
            ...routes.map(r => option(r.id, r.name + (r.is_active ? '' : ' (inaktiv)'))));
        line.value = current;
        if (line.selectedIndex < 0) line.value = '';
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
