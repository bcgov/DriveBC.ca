from apps.event.helpers import build_event_site_link
from django.contrib.gis.geos import LineString, MultiLineString, Point
from django.test import SimpleTestCase, override_settings


class FakeEvent:
    id = 'EVT-1'
    display_category = 'closures'
    location = Point(-120.5, 50.25)


class FakeRoute:
    id = 42
    start = '123 Main St & 4th Ave'
    end = 'B'
    start_point = Point(0, 0)
    end_point = Point(1, 1)
    distance = 12.3
    route = MultiLineString(LineString((0, 0), (1, 1)))


class BuildEventSiteLinkTest(SimpleTestCase):
    @override_settings(FRONTEND_BASE_URL='https://example.drivebc.ca/')
    def test_area_link_matches_view_on_map(self):
        link = build_event_site_link(FakeEvent())
        assert link == (
            'https://example.drivebc.ca/?type=event'
            '&display_category=closures&id=EVT-1'
            '&pan=-120.5,50.25&zoom=11'
        )
        assert 'route_distance=' not in link

    @override_settings(FRONTEND_BASE_URL='https://example.drivebc.ca/')
    def test_area_linestring_uses_centroid(self):
        event = FakeEvent()
        event.location = LineString((-120, 50), (-118, 52))
        link = build_event_site_link(event)
        assert 'zoom=11' in link
        assert 'route_distance=' not in link
        assert 'pan=-119.' in link

    @override_settings(FRONTEND_BASE_URL='https://example.drivebc.ca/')
    def test_route_link_uses_route_id_not_addresses(self):
        link = build_event_site_link(FakeEvent(), route=FakeRoute())
        assert link == (
            'https://example.drivebc.ca/?type=event'
            '&display_category=closures&id=EVT-1&route=42'
            '&pan=-120.5,50.25&zoom=11'
        )
        for private in ('Main St', 'route_start', 'route_end', 'route_distance', 'pan=0.5'):
            assert private not in link
