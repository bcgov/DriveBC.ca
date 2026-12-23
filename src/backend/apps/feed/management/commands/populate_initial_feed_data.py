from apps.dms.tasks import populate_all_dms_data
from apps.event.tasks import populate_all_event_data
from apps.ferry.tasks import populate_all_ferry_data, populate_coastal_ferry_data
from apps.rest.tasks import populate_all_rest_stop_data
from apps.shared.tasks import populate_all_district_data, update_object_relations
from apps.weather.tasks import (
    populate_all_high_elevation_forecast_data,
    populate_all_local_weather_data,
    populate_all_regional_weather_data,
)
from apps.webcam.tasks import populate_all_webcam_data, update_camera_nearby_objs
from apps.wildfire.tasks import populate_all_wildfire_data
from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Populate feed data and derived relations for a new PR environment."

    def handle(self, *args, **options):
        tasks = (
            ("populate_all_district_data", populate_all_district_data),
            ("populate_all_ferry_data", populate_all_ferry_data),
            ("populate_coastal_ferry_data", populate_coastal_ferry_data),
            ("populate_all_rest_stop_data", populate_all_rest_stop_data),
            ("populate_all_webcam_data", populate_all_webcam_data),
            ("populate_all_event_data", populate_all_event_data),
            ("populate_all_regional_weather_data", populate_all_regional_weather_data),
            ("populate_all_local_weather_data", populate_all_local_weather_data),
            (
                "populate_all_high_elevation_forecast_data",
                populate_all_high_elevation_forecast_data,
            ),
            ("populate_all_wildfire_data", populate_all_wildfire_data),
            ("populate_all_dms_data", populate_all_dms_data),
            ("update_object_relations", update_object_relations),
            ("update_camera_nearby_objs", update_camera_nearby_objs),
        )

        for task_name, task in tasks:
            self.stdout.write(f"Running {task_name}...")
            task()
