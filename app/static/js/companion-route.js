// Stationsnamen immer aus derselben Ansicht wie die Einteilung lesen.
function companionRouteLabel(route, stations, compact = false) {
    if (!route) return '';
    const from = stations.find(s => s.id === route.from)?.name;
    const to = stations.find(s => s.id === route.to)?.name;
    if (from && to) return compact ? from + ' → ' + to : 'von ' + from + ' bis ' + to;
    return from ? 'ab ' + from : to ? 'bis ' + to : '';
}
