import datetime
import re
from unittest.mock import patch
from zoneinfo import ZoneInfo

from apps.authentication.models import DriveBCUser, SavedRoutes
from apps.event.enums import (
    EVENT_DIRECTION,
    EVENT_DISPLAY_CATEGORY,
    EVENT_SEVERITY,
    EVENT_STATUS,
    EVENT_SUB_TYPE,
    EVENT_TYPE,
)
from apps.event.models import Event
from apps.event.tasks import (
    generate_settings_message,
    get_event_state,
    queue_event_notifications,
    send_queued_notifications,
)
from apps.event.templatetags.event_extras import item_changes, no_autolink
from django.conf import settings
from django.contrib.gis.geos import LineString, MultiLineString, Point
from django.core import mail
from django.test import TestCase

all_display_categories = [
    EVENT_DISPLAY_CATEGORY.ADVISORY,
    EVENT_DISPLAY_CATEGORY.CLOSURE,
    EVENT_DISPLAY_CATEGORY.MAJOR_DELAYS,
    EVENT_DISPLAY_CATEGORY.MINOR_DELAYS,
    EVENT_DISPLAY_CATEGORY.FUTURE_DELAYS,
    EVENT_DISPLAY_CATEGORY.ROAD_CONDITION,
    EVENT_DISPLAY_CATEGORY.CHAIN_UP
]


class SendEventNotificationsTest(TestCase):
    def setUp(self):
        self.verified_user = DriveBCUser.objects.create_user(
            username='verifieduser',
            email='verifieduser@example.com',
            password='password',
            verified=True,
            consent=True
        )

        self.unverified_user = DriveBCUser.objects.create_user(
            username='unverifieduser',
            email='unverifieduser@example.com',
            password='password',
            verified=False
        )

        # Case 1: Always active route
        self.saved_route_always_active = SavedRoutes.objects.create(
            user=self.verified_user,
            label='Always Active Route',
            start='Start Point',
            start_point=Point(0, 0),
            end='End Point',
            end_point=Point(1, 1),
            route=MultiLineString(LineString((0, 0), (1, 1))),
            notification=True,
            notification_types=all_display_categories,
            notification_days=[],
            notification_start_date=None,
            notification_end_date=None,
            notification_start_time=None,
            notification_end_time=None
        )

        # Duplicate route for unverified user
        self.unverified_route = self.saved_route_always_active
        self.unverified_route.id = 999
        self.unverified_route.label = 'Unverified Always Active Route'
        self.unverified_route.user = self.unverified_user
        self.unverified_route.save()

        # Case 2: Route matching day of week and time frame
        self.saved_route_day_time = SavedRoutes.objects.create(
            user=self.verified_user,
            label='Day and Time Route',
            start='Start Point',
            start_point=Point(0, 0),
            end='End Point',
            end_point=Point(1, 1),
            route=MultiLineString(LineString((0, 0), (1, 1))),
            notification=True,
            notification_types=all_display_categories,
            notification_days=['Monday', 'Tuesday'],
            notification_start_date=None,
            notification_end_date=None,
            notification_start_time=datetime.time(8, 0),
            notification_end_time=datetime.time(18, 0)
        )

        # Case 3: Route matching date period and time frame
        self.saved_route_date_time = SavedRoutes.objects.create(
            user=self.verified_user,
            label='Date and Time Range Route',
            start='Start Point',
            start_point=Point(0, 0),
            end='End Point',
            end_point=Point(1, 1),
            route=MultiLineString(LineString((0, 0), (1, 1))),
            notification=True,
            notification_types=all_display_categories,
            notification_days=[],
            notification_start_date=datetime.date(2023, 10, 10),
            notification_end_date=datetime.date(2023, 10, 20),
            notification_start_time=datetime.time(8, 0),
            notification_end_time=datetime.time(18, 0)
        )

        # Case 4: Route matching specific date and time frame
        self.saved_route_specific_date_time = SavedRoutes.objects.create(
            user=self.verified_user,
            label='Specific Date and Time Route',
            start='Start Point',
            start_point=Point(0, 0),
            end='End Point',
            end_point=Point(1, 1),
            route=MultiLineString(LineString((0, 0), (1, 1))),
            notification=True,
            notification_types=all_display_categories,
            notification_days=[],
            notification_start_date=datetime.date(2023, 10, 11),
            notification_end_date=None,
            notification_start_time=datetime.time(8, 0),
            notification_end_time=datetime.time(18, 0)
        )

        # Case 5: Always active route with restricted notification types
        self.saved_route_restricted_types = SavedRoutes.objects.create(
            user=self.verified_user,
            label='Always Active Minor Route',
            start='Start Point',
            start_point=Point(0, 0),
            end='End Point',
            end_point=Point(1, 1),
            route=MultiLineString(LineString((0, 0), (1, 1))),
            notification=True,
            notification_types=[EVENT_DISPLAY_CATEGORY.MINOR_DELAYS],
            notification_days=[],
            notification_start_date=None,
            notification_end_date=None,
            notification_start_time=None,
            notification_end_time=None
        )

        # Intersecting event with EVENT_DISPLAY_CATEGORY.MAJOR_DELAYS
        self.intersecting_event = Event.objects.create(
            id='intersecting',
            description='Intersecting Event',
            event_type=EVENT_TYPE.INCIDENT,
            event_sub_type=EVENT_SUB_TYPE.HAZARD,
            status=EVENT_STATUS.ACTIVE,
            severity=EVENT_SEVERITY.MAJOR,
            closed=False,
            direction=EVENT_DIRECTION.NORTH,
            location=Point(0.5, 0.5),
            polygon=None,
            route_at='Route 1',
            route_from='Point A',
            route_to='Point B',
            highway_segment_names='Segment 1',
            location_description='Near Point A',
            closest_landmark='Landmark 1',
            next_update=None,
            start_point_linear_reference=0.5,
            first_created=datetime.datetime(2023, 10, 10, 10, 0, tzinfo=ZoneInfo('America/Vancouver')),
            last_updated=datetime.datetime(2023, 10, 10, 10, 0, tzinfo=ZoneInfo('America/Vancouver')),
            schedule={},
            start=datetime.datetime(2023, 10, 10, 10, 0, tzinfo=ZoneInfo('America/Vancouver')),
            end=None
        )

        # Intersecting event with EVENT_DISPLAY_CATEGORY.MINOR_DELAYS
        self.intersecting_event_minor = self.intersecting_event
        self.intersecting_event_minor.id = 'intersecting_minor'
        self.intersecting_event_minor.description = 'Intersecting Event Minor'
        self.intersecting_event_minor.severity = EVENT_SEVERITY.MINOR
        self.intersecting_event_minor.event_type = EVENT_TYPE.INCIDENT
        self.intersecting_event_minor.save()

        # Intersecting event with EVENT_DISPLAY_CATEGORY.MINOR_DELAYS
        self.non_intersecting_event = self.intersecting_event
        self.non_intersecting_event.id = 'non_intersecting'
        self.non_intersecting_event.location = Point(0.5, 0.5)
        self.non_intersecting_event.save()

    always_dt = datetime.datetime(2025, 1, 8, 10, 0, tzinfo=ZoneInfo('America/Vancouver'))

    def test_always_active_route(self):
        queue_event_notifications(
            ['intersecting'],
            dt=datetime.datetime(
                2025, 1, 8, 10, 0,
                tzinfo=ZoneInfo('America/Vancouver')
            )
        )

        send_queued_notifications()

        # One email for always active route
        assert len(mail.outbox) == 1
        email = mail.outbox[0]
        assert 'Always Active Route' in email.subject
        assert 'Intersecting Event' in email.body
        assert 'verifieduser@example.com' in email.to

        html = email.alternatives[0][0]
        route_id = SavedRoutes.objects.get(label='Always Active Route').id
        assert f'&amp;route={route_id}&amp;' in html
        assert 'zoom=' in html
        # The link identifies the route by ID only
        for private in ('route_start', 'route_end', 'route_distance', 'Start Point'):
            assert private not in html, private

    def test_day_and_time_route(self):
        queue_event_notifications(
            ['intersecting'],
            dt=datetime.datetime(
                2025, 1, 7, 10, 0,
                tzinfo=ZoneInfo('America/Vancouver')
            )
        )

        send_queued_notifications()

        # One email for always active route and one for day and time route
        assert len(mail.outbox) == 2
        subjects = [email.subject for email in mail.outbox]
        assert any('Always Active Route' in subject for subject in subjects)
        assert any('Day and Time Route' in subject for subject in subjects)

    def test_date_and_time_range_route(self):
        queue_event_notifications(
            ['intersecting'],
            dt=datetime.datetime(
                2023, 10, 12, 10, 0,
                tzinfo=ZoneInfo('America/Vancouver')
            )
        )

        send_queued_notifications()

        # One email for always active route and one for date and time range route
        assert len(mail.outbox) == 2
        subjects = [email.subject for email in mail.outbox]
        assert any('Always Active Route' in subject for subject in subjects)
        assert any('Date and Time Range Route' in subject for subject in subjects)

    def test_specific_date_and_time_route(self):
        queue_event_notifications(
            ['intersecting'],
            dt=datetime.datetime(
                2023, 10, 11, 10, 0,
                tzinfo=ZoneInfo('America/Vancouver')
            )
        )

        send_queued_notifications()

        # One more email for specific date and time route
        assert len(mail.outbox) == 3
        subjects = [email.subject for email in mail.outbox]
        assert any('Always Active Route' in subject for subject in subjects)
        assert any('Date and Time Range Route' in subject for subject in subjects)
        assert any('Specific Date and Time Route' in subject for subject in subjects)

    def test_restricted_types(self):
        queue_event_notifications(
            ['intersecting_minor'],
            dt=datetime.datetime(
                2025, 1, 8, 10, 0,
                tzinfo=ZoneInfo('America/Vancouver')
            )
        )

        send_queued_notifications()

        # One email for always active route and one for restricted types route
        assert len(mail.outbox) == 2
        subjects = [email.subject for email in mail.outbox]
        bodies = [email.body for email in mail.outbox]
        assert any('Always Active Route' in subject for subject in subjects)
        assert any('Always Active Minor Route' in subject for subject in subjects)
        assert any('Intersecting Event Minor' in body for body in bodies)

    def test_updated_event_highlights_changes(self):
        event = Event.objects.get(id='intersecting')
        previous_state = {**get_event_state(event), 'additional': 'Old additional info'}
        queue_event_notifications(['intersecting'], dt=self.always_dt, previous_states={'intersecting': previous_state})

        send_queued_notifications()

        assert len(mail.outbox) == 1
        email = mail.outbox[0]
        assert email.subject == 'Updated major incident on Always Active Route'
        assert email.from_email == settings.DRIVEBC_FROM_EMAIL_SENDER
        html = email.alternatives[0][0]
        assert 'Old additional info' in html
        assert 'line-through' in html
        assert '>Description<' not in html

    def test_updated_event_item_changes(self):
        event = Event.objects.get(id='intersecting')
        previous_state = {**get_event_state(event), 'impacts': [{'label': 'Right lane closed'}]}
        event.impacts = [{'label': 'Both lanes closed'}]
        event.restrictions = [{'label': 'Speed limit', 'text': '50 km/h'}]
        event.conditions = [{'id': 28, 'label': 'Snowing'}]
        event.additional = 'Work delayed by weather'
        event.save()
        queue_event_notifications(['intersecting'], dt=self.always_dt, previous_states={'intersecting': previous_state})

        send_queued_notifications()

        html = mail.outbox[0].alternatives[0][0]
        assert 'Traffic impact' in html
        assert 'Both lanes closed' in html
        assert 'Right lane closed' in html
        assert 'Speed limit 50 km/h' in html
        assert '>Conditions<' in html
        assert 'Snowing' in html
        assert 'cid:condition-snowflake' in html
        assert 'Work delayed by weather' in html

    def test_updated_event_extent_location(self):
        event = Event.objects.get(id='intersecting')
        previous_state = {
            **get_event_state(event), 'location_description': 'Starts: <br>Point A<br><br>Ends: <br>Point B',
        }
        event.location_description = 'Starts: <br>Point A<br><br>Ends: <br>Point C'
        event.location = LineString((0.5, 0.4), (0.5, 0.6), srid=4326)
        event.save()
        queue_event_notifications(['intersecting'], dt=self.always_dt, previous_states={'intersecting': previous_state})

        send_queued_notifications()

        email = mail.outbox[0]
        html = email.alternatives[0][0]
        assert 'cid:circle-dot' in html
        assert 'cid:location-dot' in html
        assert '>Starts<' in html
        assert '>Ends<' in html
        assert 'Point C' in html
        assert 'Point B' in html
        assert '>For ' in html  # km exact in test_event_extras; fixture is far from BC
        # only images the html uses; unused ones show as attachments in mobile Gmail
        attached = {part['Content-ID'] for part in email.attachments}
        assert attached == {f'<{cid}>' for cid in re.findall(r'cid:([\w-]+)', html)}
        assert {'<circle-dot>', '<location-dot>'} <= attached
        assert '<map-pin>' not in attached
        assert '<restriction-triangle>' not in attached

    def test_cleared_event(self):
        event = Event.objects.get(id='intersecting')
        state = get_event_state(event)
        # queued before purge, same as populate_all_event_data
        queue_event_notifications(
            ['intersecting'], dt=self.always_dt, previous_states={'intersecting': state}, cleared=True
        )
        event.delete()

        send_queued_notifications()

        assert len(mail.outbox) == 1
        email = mail.outbox[0]
        assert email.subject == 'Cleared major incident on Always Active Route'
        assert 'has been cleared' in email.alternatives[0][0]

    def test_closure_sent_separately(self):
        Event.objects.filter(id='intersecting_minor').delete()
        closure = Event.objects.get(id='intersecting')
        closure.id = 'closure'
        closure.closed = True
        closure.save()
        queue_event_notifications(['intersecting', 'closure'], dt=self.always_dt)

        send_queued_notifications()

        subjects = sorted(email.subject for email in mail.outbox)
        assert subjects == ['New closure on Always Active Route', 'New major incident on Always Active Route']

    def test_generate_footer_message(self):
        # All notification types
        route = SavedRoutes(notification_types=[
            EVENT_DISPLAY_CATEGORY.ADVISORY,
            EVENT_DISPLAY_CATEGORY.CLOSURE,
            EVENT_DISPLAY_CATEGORY.MAJOR_DELAYS,
            EVENT_DISPLAY_CATEGORY.MINOR_DELAYS,
            EVENT_DISPLAY_CATEGORY.ROAD_CONDITION
        ])
        msg = generate_settings_message(route)
        assert 'all new and updated information ' in msg

        # Two notification types
        route = SavedRoutes(notification_types=[
            EVENT_DISPLAY_CATEGORY.CLOSURE,
            EVENT_DISPLAY_CATEGORY.MAJOR_DELAYS
        ])
        msg = generate_settings_message(route)
        assert 'closures and major delays ' in msg

        # Three notification types
        route = SavedRoutes(notification_types=[
            EVENT_DISPLAY_CATEGORY.CLOSURE,
            EVENT_DISPLAY_CATEGORY.MAJOR_DELAYS,
            EVENT_DISPLAY_CATEGORY.MINOR_DELAYS
        ])
        msg = generate_settings_message(route)
        assert 'closures, major delays, and minor delays ' in msg

        # Any time
        route = SavedRoutes(
            notification_types=[EVENT_DISPLAY_CATEGORY.MAJOR_DELAYS],
        )
        msg = generate_settings_message(route)
        assert 'at any time.' in msg

        # Specific date
        route = SavedRoutes(
            notification_types=[EVENT_DISPLAY_CATEGORY.MAJOR_DELAYS],
            notification_start_time=datetime.time(8, 0),
            notification_end_time=datetime.time(17, 0),
            notification_start_date=datetime.date(2023, 1, 1)
        )
        msg = generate_settings_message(route)
        assert 'on January 01.' in msg

        # Date range - always PDT (BC no longer observes daylight saving)
        route = SavedRoutes(
            notification_types=[EVENT_DISPLAY_CATEGORY.MAJOR_DELAYS],
            notification_start_time=datetime.time(8, 0),
            notification_end_time=datetime.time(17, 0),
            notification_start_date=datetime.date(2023, 1, 1),
            notification_end_date=datetime.date(2023, 1, 7)
        )
        with patch('apps.event.tasks.PCT_START', datetime.datetime.max.replace(tzinfo=datetime.timezone.utc)):
            msg = generate_settings_message(route)
        assert 'between 08:00am and 05:00pm Pacific Daylight Time (PDT) ' in msg
        assert 'from January 01 and January 07.' in msg

        with patch('apps.event.tasks.PCT_START', datetime.datetime.min.replace(tzinfo=datetime.timezone.utc)):
            msg = generate_settings_message(route)
        assert 'between 08:00am and 05:00pm Pacific Time (PCT) ' in msg

        # Days of the week
        route = SavedRoutes(
            notification_types=[EVENT_DISPLAY_CATEGORY.MAJOR_DELAYS],
            notification_start_time=datetime.time(12, 0),
            notification_end_time=datetime.time(23, 0),
            notification_days=['Monday', 'Wednesday', 'Friday']
        )
        msg = generate_settings_message(route)
        assert 'between 12:00pm and 11:00pm ' in msg
        assert 'every Monday, Wednesday, Friday.' in msg

        # Every day
        route = SavedRoutes(
            notification_types=[EVENT_DISPLAY_CATEGORY.MAJOR_DELAYS],
            notification_start_time=datetime.time(8, 0),
            notification_end_time=datetime.time(17, 0),
            notification_days=['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday']
        )
        msg = generate_settings_message(route)
        assert 'every day.' in msg


class NoAutolinkFilterTest(TestCase):
    def test_breaks_address_detection(self):
        assert no_autolink('Highway 20') == 'Highway ‌20'
        assert no_autolink('Northbound on Highway 5') == 'Northbound ‌on ‌Highway ‌5'


class ItemChangesFilterTest(TestCase):
    def test_marks_added_and_removed(self):
        previous = Event(impacts=[{'label': 'Right lane closed'}, {'label': 'Blasting'}], delay_amount=20)
        event = Event(impacts=[{'label': 'Both lanes closed'}, {'label': 'Blasting'}], delay_amount=0)
        event.previous = previous

        assert item_changes(event, 'impacts') == [
            ('Both lanes closed', 'added'),
            ('Blasting', ''),
            ('Estimated 20 minute delay', 'removed'),
            ('Right lane closed', 'removed'),
        ]

    def test_no_previous_is_unchanged(self):
        event = Event(restrictions=[{'label': 'Speed limit', 'text': '50 km/h'}])

        assert item_changes(event, 'restrictions') == [('Speed limit 50 km/h', '')]
