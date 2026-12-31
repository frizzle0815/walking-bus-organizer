(() => {
    'use strict';
    const {api, node, icon, routeSwatch, points, mapController} = window.WBRegistration;
    const list = document.getElementById('public-routes');
    const status = document.getElementById('map-status');
    let map;
    let selected;
    const action = node('a', 'btn wb-btn-outline wb-selected-action w-100', 'Für diese Route anmelden');
    action.hidden = true;
    list.after(action);
    function select(route, button) {
        selected?.classList.remove('selected');
        selected?.setAttribute('aria-pressed', 'false');
        selected = button;
        button.classList.add('selected');
        button.setAttribute('aria-pressed', 'true');
        action.href = '/register?route=' + encodeURIComponent(route.id);
        action.hidden = false;
        map?.focusRoute(route);
    }
    document.getElementById('map-reset').addEventListener('click', () => {
        selected?.classList.remove('selected');
        selected?.setAttribute('aria-pressed', 'false');
        selected = null;
        action.hidden = true;
        map?.reset();
    });
    async function load() {
        try {
            const [config, routes] = await Promise.all([api('/api/config'), api('/api/routes')]);
            if (window.L) {
                map = mapController('public-map', config, document.getElementById('public-tiles'));
            } else {
                status.textContent = 'Karte konnte nicht geladen werden.';
                document.getElementById('public-tiles').disabled = true;
            }
            const rows = new Map();
            for (const route of routes) {
                const button = node('button', 'wb-route-row');
                button.type = 'button';
                button.setAttribute('aria-pressed', 'false');
                const description = node('span', 'wb-route-text');
                description.append(node('strong', '', route.name));
                if (route.description) description.append(node('small', '', route.description));
                else if (points(route).length < 2) description.append(node('small', '', 'Strecke noch in Planung'));
                button.append(routeSwatch(route), description, icon('chevron-right'));
                button.addEventListener('click', () => select(route, button));
                rows.set(route.id, button);
                list.append(button);
            }
            if (!routes.length) list.append(node('p', 'text-muted small mb-0', 'Es sind noch keine Routen veröffentlicht.'));
            if (map) {
                map.setRoutes(routes, route => select(route, rows.get(route.id)));
                status.textContent = routes.length ? 'Wähle eine Route aus.' : 'Noch keine veröffentlichten Routen.';
                if (config.interest_areas_enabled) {
                    try { map.setAreas(await api('/api/interest-areas')); } catch { /* Routes remain usable. */ }
                }
                map.reset();
            }
        } catch (error) {
            status.textContent = error.message;
            list.replaceChildren(node('p', 'text-muted small mb-0', 'Routen konnten nicht geladen werden. Die Anmeldung ohne Route ist weiterhin möglich.'));
            document.getElementById('public-tiles').disabled = true;
        }
    }
    load();
})();
