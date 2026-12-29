"""Gemeinsame Fahrtregeln für Ansichten, Bearbeitung und Erinnerungen."""

from .. import WEEKDAY_MAPPING


def day_status(date, schedule, override, holiday, *, finished=False):
    if override:
        status = override.is_active, override.reason, 'MANUAL_OVERRIDE'
    else:
        status = base_day_status(date, schedule, holiday, True)
    # Nur eine tatsächlich angesetzte Fahrt kann beendet sein.
    if finished and status[0]:
        return False, 'Der Walking Bus hat heute bereits stattgefunden.', 'TIME_PASSED'
    return status


def base_day_status(date, schedule, holiday, include_reason):
    if holiday:
        short_reason = holiday.name
        full_reason = f"Es sind {holiday.name}."
        return (False, {"short_reason": short_reason, "full_reason": full_reason}, "HOLIDAY") if include_reason else False

    if not schedule:
        return (False, "Achtung: Keine Planung angelegt!", "NO_SCHEDULE") if include_reason else False

    # Check weekday schedule
    weekday = date.weekday()
    weekday_names = ['Montags', 'Dienstags', 'Mittwochs', 'Donnerstags', 'Freitags', 'Samstags', 'Sonntags']
    if not getattr(schedule, WEEKDAY_MAPPING[weekday], False):
        if weekday < 5:
            return (False, f"{weekday_names[weekday]} findet kein Walking Bus statt.", "INACTIVE_WEEKDAY") if include_reason else False
        else:
            return (False, "Am Wochenende findet kein Walking Bus statt.", "WEEKEND") if include_reason else False

    # Base case: Walking Bus is active
    return (True, "Active", "ACTIVE") if include_reason else True
