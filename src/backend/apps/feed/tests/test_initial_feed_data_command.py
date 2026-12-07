from unittest.mock import DEFAULT, Mock, call, patch

from apps.feed.management.commands import populate_initial_feed_data
from django.core.management import call_command
from django.test import SimpleTestCase


class TestPopulateInitialFeedDataCommand(SimpleTestCase):
    def test_runs_feed_populations_before_derived_relations(self):
        task_names = (
            "populate_all_district_data",
            "populate_all_ferry_data",
            "populate_coastal_ferry_data",
            "populate_all_rest_stop_data",
            "populate_all_webcam_data",
            "populate_all_event_data",
            "populate_all_regional_weather_data",
            "populate_all_local_weather_data",
            "populate_all_high_elevation_forecast_data",
            "populate_all_wildfire_data",
            "populate_all_dms_data",
            "update_object_relations",
            "update_camera_nearby_objs",
        )

        with patch.multiple(
            populate_initial_feed_data,
            **{name: DEFAULT for name in task_names},
        ) as tasks:
            calls = Mock()
            for name, task in tasks.items():
                calls.attach_mock(task, name)

            call_command("populate_initial_feed_data")

        self.assertEqual(calls.mock_calls, [getattr(call, name)() for name in task_names])
