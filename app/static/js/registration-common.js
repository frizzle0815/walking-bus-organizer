/* Shared UI utilities for the registration application; no dependency on the main app's auth. */
(() => {
    'use strict';
    let csrf = '';
    function setCsrf(token) { csrf = token || ''; }

    async function api(path, options = {}) {
        const headers = {Accept: 'application/json'};
        if (options.body !== undefined) headers['Content-Type'] = 'application/json';
        if (csrf) headers['X-CSRF-Token'] = csrf;
        let response;
        try {
            response = await fetch(path, {
                method: options.method || 'GET',
                credentials: 'same-origin',
                headers,
                body: options.body === undefined ? undefined : JSON.stringify(options.body),
                cache: 'no-store'
            });
        } catch {
            throw new Error('Keine Verbindung. Bitte überprüfe dein Netzwerk und versuche es erneut.');
        }
        let result;
        try { result = await response.json(); } catch { result = {}; }
        if (!response.ok) {
            const error = new Error(result.error || 'Das Laden ist fehlgeschlagen. Bitte versuche es erneut.');
            error.status = response.status;
            error.field = result.field;
            error.manualLocationAllowed = result.manual_location_allowed === true;
            throw error;
        }
        return result;
    }

    function node(tag, className = '', content = '') {
        const el = document.createElement(tag);
        if (className) el.className = className;
        if (content !== '') el.textContent = content;
        return el;
    }
    function icon(name) {
        const i = node('i', 'bi bi-' + name);
        i.setAttribute('aria-hidden', 'true');
        return i;
    }
    function showError(element, error, focus = false) {
        element.textContent = error.message || String(error);
        element.hidden = false;
        if (focus) element.focus();
    }
    function color(value) { return /^#[0-9a-f]{6}$/i.test(value || '') ? value : '#1262d6'; }
    function position(lat, lon) {
        return typeof lat === 'number' && typeof lon === 'number' &&
            Number.isFinite(lat) && Number.isFinite(lon) &&
            Math.abs(lat) <= 90 && Math.abs(lon) <= 180;
    }
    function points(route) {
        return Array.isArray(route.route_coordinates)
            ? route.route_coordinates.filter(p => Array.isArray(p) && p.length === 2 && position(...p)) : [];
    }
    function routeSwatch(route) {
        const swatch = node('span', 'wb-route-swatch');
        swatch.style.setProperty('--line-color', color(route.color));
        return swatch;
    }
    function popup(title, description = '') {
        const box = node('div');
        box.append(node('strong', '', title));
        if (description) box.append(node('p', '', description));
        return box;
    }
    // Leaflet uses the supplied HTML only for fixed, developer-controlled icon classes.
    function schoolMarker(coords, name) {
        const markerIcon = L.divIcon({className: '', html: '<div class="wb-map-marker"><i class="bi bi-mortarboard-fill" aria-hidden="true"></i></div>',
            iconSize: [38, 38], iconAnchor: [19, 19]});
        return L.marker(coords, {icon: markerIcon, title: name, alt: name, zIndexOffset: 1000}).bindPopup(popup(name, 'Gemeinsames Ziel'));
    }
    function mapController(id, config, tileButton) {
        const el = document.getElementById(id);
        const fallback = [51.1, 10.4];
        let coords = Array.isArray(config.school_coordinates) && position(...config.school_coordinates) ? config.school_coordinates : null;
        const map = L.map(el, {scrollWheelZoom: false, maxZoom: 19, minZoom: 6}).setView(coords || fallback, coords ? 14 : 6);
        let school = coords ? schoolMarker(coords, config.school_name).addTo(map) : null;
        const lines = L.layerGroup().addTo(map);
        const areas = L.layerGroup().addTo(map);
        const locations = L.layerGroup().addTo(map);
        const drafts = L.layerGroup().addTo(map);
        let bounds = L.latLngBounds(coords ? [coords, coords] : []);
        let tiles = null;
        tileButton?.addEventListener('click', () => {
            if (tiles) {
                map.removeLayer(tiles);
                tiles = null;
                tileButton.textContent = 'Straßenkarte laden';
                return;
            }
            tiles = L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png', {
                maxZoom: 19, attribution: '&copy; <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener noreferrer">OpenStreetMap</a>'
            });
            tiles.addTo(map);
            tileButton.textContent = 'Straßenkarte ausblenden';
        });
        function setSchool(newCoords, name) {
            if (school) map.removeLayer(school);
            coords = Array.isArray(newCoords) && position(...newCoords) ? newCoords : null;
            school = coords ? schoolMarker(coords, name).addTo(map) : null;
            bounds = L.latLngBounds(coords ? [coords, coords] : []);
        }
        function setRoutes(routes, onClick) {
            lines.clearLayers();
            bounds = L.latLngBounds(coords ? [coords, coords] : []);
            const byId = new Map();
            for (const route of routes) {
                const coords = points(route);
                if (coords.length < 2) continue;
                // Thin dark contrast outline plus colored foreground, visible on all map tiles.
                L.polyline(coords, {color: '#fff', opacity: .9, weight: 9, interactive: false}).addTo(lines);
                const path = L.polyline(coords, {color: color(route.color), weight: 5, opacity: .96,
                    dashArray: route.is_active === false ? '8 7' : undefined}).addTo(lines);
                if (onClick) path.on('click', () => onClick(route));
                else path.bindPopup(popup(route.name, route.description));
                L.circleMarker(coords[0], {radius: 6, color: '#fff', weight: 2, fillColor: color(route.color),
                    fillOpacity: 1, interactive: false}).addTo(lines);
                bounds.extend(path.getBounds());
                byId.set(route.id, path);
            }
            return byId;
        }
        function setAreas(items) {
            areas.clearLayers();
            for (const item of items) {
                if (!Array.isArray(item.bounds) || item.bounds.length !== 2 ||
                    !item.bounds.every(p => Array.isArray(p) && p.length === 2 && position(...p))) continue;
                const shape = L.rectangle(item.bounds, {color: '#7953aa', weight: 2, dashArray: '5 5',
                    fillColor: '#a184c8', fillOpacity: .16, interactive: false}).addTo(areas);
                bounds.extend(shape.getBounds());
            }
        }
        function reset() {
            if (!bounds.isValid() || bounds.getSouthWest().equals(bounds.getNorthEast())) map.setView(coords || fallback, coords ? 14 : 6);
            else map.fitBounds(bounds, {padding: [35, 35], maxZoom: 15});
        }
        function focusRoute(route) {
            const routePoints = points(route);
            if (routePoints.length >= 2) map.fitBounds(L.latLngBounds(routePoints), {padding: [35, 35], maxZoom: 16});
        }
        return {map, lines, areas, locations, drafts, setSchool, setRoutes, setAreas, reset, focusRoute, get school() { return school; }, get coords() { return coords; }};
    }
    window.WBRegistration = {api, setCsrf, node, icon, showError, color, position, points, routeSwatch, popup, mapController};
})();
