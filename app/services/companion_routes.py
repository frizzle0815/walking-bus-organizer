"""Strecken enthalten nur die von Start und Schule abweichenden Stations-IDs."""

from ..models import Companion, CompanionCustomSchedule, CompanionSchedule


def checked_route(route, stops):
    if (not isinstance(route, dict) or route.keys() - {'from', 'to'}
            or any(type(value) is not int or value not in stops for value in route.values())):
        raise ValueError
    start = stops.index(route['from']) if 'from' in route else 0
    if 'to' in route and stops.index(route['to']) <= start:
        raise ValueError
    return {key: value for key, value in route.items() if key != 'from' or start}


def reconcile_routes(bus_id, stops):
    """Nach Stationswechsel ungültige Grenzen entfernen, die Einteilung bleibt erhalten."""
    def remaining(route):
        try:
            return checked_route({k: v for k, v in route.items() if v in stops}, stops)
        except ValueError:
            return {}

    for person in Companion.query.filter_by(walking_bus_id=bus_id).filter(Companion.weekly_routes.isnot(None)):
        routes = {k: remaining(v) for k, v in person.weekly_routes.items()}
        person.weekly_routes = {k: v for k, v in routes.items() if v} or None
    for model in (CompanionCustomSchedule, CompanionSchedule):
        for entry in model.query.filter_by(walking_bus_id=bus_id).filter(model.route.isnot(None)):
            entry.route = remaining(entry.route)
