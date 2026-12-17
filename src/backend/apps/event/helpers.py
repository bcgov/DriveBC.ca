import datetime
from zoneinfo import ZoneInfo

from apps.event.enums import EVENT_DIRECTION, EVENT_DISPLAY_CATEGORY, EVENT_SEVERITY
from apps.feed.constants import DIRECTIONS
from django.conf import settings


def parse_direction_from_text(*texts):
    '''
    Derive EVENT_DIRECTION from free-text fields that contain
    eastbound/westbound/northbound/southbound phrases.

    Used for chain-ups where RIDE encodes direction in route_from
    (e.g. "Hwy 20, Westbound, ...").
    '''
    for text in texts:
        if not text:
            continue
        lower = text.lower()
        # "Both Directions" appears in chain-up names; check before cardinals
        if 'both directions' in lower:
            return EVENT_DIRECTION.BOTH
        for phrase, code in DIRECTIONS.items():
            if phrase in lower:
                return code
    return EVENT_DIRECTION.NONE


# Match EventsListPage handleRoute ("View on map") for area notification emails
_EVENT_VIEW_ZOOM = 11


def build_event_site_link(event, route=None):
    """
    Full DriveBC map URL for an event, centred on the event as in the delays
    list's "View on map" (event location, zoom 11).

    Route notifications add the saved route's ID. The frontend loads that route
    for a signed-in owner and fits the map to it. The link never carries the
    route's addresses or coordinates, so they stay out of server logs,
    analytics and Referer headers.
    """
    link = (
        f'{settings.FRONTEND_BASE_URL}?type=event'
        f'&display_category={event.display_category}&id={event.id}'
    )

    if route is not None:
        link += f'&route={route.id}'

    location = getattr(event, 'location', None)
    if location is not None and not location.empty:
        if location.geom_type == 'Point':
            pan_lon, pan_lat = location.x, location.y
        else:
            centroid = location.centroid
            pan_lon, pan_lat = centroid.x, centroid.y
        link += f'&pan={pan_lon},{pan_lat}&zoom={_EVENT_VIEW_ZOOM}'

    return link


def parse_recurring_datetime(date_string, time_string):
    # Parse the date and time strings into datetime objects
    stripped_date_string = date_string.split("T")[0]
    date = datetime.datetime.strptime(stripped_date_string, "%Y-%m-%d").date()
    time = datetime.datetime.strptime(time_string, "%H:%M").time()

    # Combine the date and time into a single datetime object
    dt = datetime.datetime.combine(date, time)

    # Convert the datetime object to Pacific Time and return
    return dt.replace(tzinfo=ZoneInfo('America/Vancouver'))


def get_display_category(event, test_datetime=None):
    current_datetime = test_datetime if test_datetime else datetime.datetime.now(ZoneInfo('UTC'))
    if event.start and current_datetime < event.start:
        return EVENT_DISPLAY_CATEGORY.FUTURE_DELAYS

    if 'recurring_schedules' in event.schedule and len(event.schedule['recurring_schedules']):
        recurring_schedules = event.schedule['recurring_schedules'][0]
        start_datetime = parse_recurring_datetime(
            recurring_schedules['start_date'],
            recurring_schedules['daily_start_time']
        )

        if current_datetime < start_datetime:
            return EVENT_DISPLAY_CATEGORY.FUTURE_DELAYS

    if event.closed:
        return EVENT_DISPLAY_CATEGORY.CLOSURE

    if event.event_type == 'ROAD_CONDITION' or event.event_type == 'WEATHER_CONDITION':
        return EVENT_DISPLAY_CATEGORY.ROAD_CONDITION
    elif event.event_type == 'CHAIN_UP':
        return EVENT_DISPLAY_CATEGORY.CHAIN_UP

    return EVENT_DISPLAY_CATEGORY.MAJOR_DELAYS \
        if event.severity == EVENT_SEVERITY.MAJOR \
        else EVENT_DISPLAY_CATEGORY.MINOR_DELAYS


SCHEDULE_DAYS = {
    'mon': 'Monday', 'tue': 'Tuesday', 'wed': 'Wednesday', 'thu': 'Thursday',
    'fri': 'Friday', 'sat': 'Saturday', 'sun': 'Sunday',
}


def format_schedule_time(value):
    # RIDE 'HH:MM' -> '5:04 pm'
    try:
        return datetime.datetime.strptime(value, '%H:%M').strftime('%-I:%M %p').lower()
    except (TypeError, ValueError):
        return None


def get_schedule_text(schedule):
    '''Mirrors RIDE desc(), e.g. "Monday to Friday, 7:00 am to 5:00 pm"'''
    groups = [[]]
    for day, name in SCHEDULE_DAYS.items():
        if schedule.get(day):
            groups[-1].append(name)
        elif groups[-1]:
            groups.append([])

    names = []
    for group in groups:
        if len(group) == 7:
            names.append('Every day')
        elif len(group) > 2:
            names.append(f'{group[0]} to {group[-1]}')
        else:
            names.extend(group)

    days = ', '.join(names)
    if schedule.get('allDay'):
        return f'{days}, all day'

    start = format_schedule_time(schedule.get('startTime'))
    end = format_schedule_time(schedule.get('endTime'))
    if start and end:
        # zero-padded 'HH:MM' compares correctly as strings
        next_day = ' next day' if schedule['endTime'] < schedule['startTime'] else ''
        return f'{days}, {start} to {end}{next_day}'
    if start:
        return f'{days}, from {start}'
    if end:
        return f'{days}, until {end}'
    return days


def format_in_effect_datetime(value, tz):
    dt = value.astimezone(ZoneInfo(tz or 'America/Vancouver'))
    return dt.strftime('%-I:%M %p').lower() + dt.strftime(' on %A, %B %-d, %Y')


def get_in_effect_items(event):
    '''Lines for the "In effect" section; empty for ongoing events with no end or schedule'''
    start = event.start and event.start > datetime.datetime.now(datetime.timezone.utc)
    start_text = f'From {format_in_effect_datetime(event.start, event.timezone)}' if start else ''
    schedules = [get_schedule_text(schedule) for schedule in event.schedules or []]

    if event.end:
        end_text = f'until {format_in_effect_datetime(event.end, event.timezone)}'
    elif start or schedules:
        end_text = 'until further notice'
    else:
        return []

    period = f'{start_text} {end_text}' if start_text else 'U' + end_text[1:]
    return [period] + schedules


def get_traffic_impact_items(event):
    unit = (event.delay_unit or 'minutes').rstrip('s')
    delay = [f'Estimated {event.delay_amount} {unit} delay'] if event.delay_amount else []
    return delay + [impact.get('label', '') for impact in event.impacts or []]


def get_restriction_items(event):
    return [f"{item.get('label', '')} {item.get('text') or ''}".strip() for item in event.restrictions or []]


def get_condition_items(event):
    return [item.get('label', '') for item in event.conditions or []]


# "For N km" on extents; RIDE sends no length
# TODO: populate and send this from RIDE
def get_location_length(event):
    if not event.location or event.location.geom_type == 'Point':
        return ''

    geom = event.location.clone()
    geom.srid = geom.srid or 4326
    geom.transform(3005)  # BC Albers, metres
    km = geom.length / 1000
    return f'{km:.0f}' if km >= 10 else f'{km:.1f}'
