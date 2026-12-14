import json

from apps.event.enums import EVENT_DISPLAY_CATEGORY
from apps.event.helpers import get_display_category
from apps.shared.models import Area, BaseModel
from config.settings import RIDE_EVENT_PREFIX
from django.contrib.gis.db import models
from django.contrib.gis.geos import GEOSGeometry
from django.core.serializers.json import DjangoJSONEncoder
from django_prometheus.models import ExportModelOperationsMixin


class Event(ExportModelOperationsMixin('event'), BaseModel):
    id = models.CharField(max_length=32, primary_key=True)

    # Description
    description = models.CharField(max_length=2048)
    event_type = models.CharField(max_length=32)
    event_sub_type = models.CharField(max_length=32, blank=True, default='')
    situation_name = models.CharField(max_length=128, blank=True, default='')

    # General status
    status = models.CharField(max_length=32)
    severity = models.CharField(max_length=32)
    closed = models.BooleanField(default=False)

    # Location
    direction = models.CharField(max_length=32)
    location = models.GeometryField()
    polygon = models.GeometryField(null=True)
    route_at = models.CharField(max_length=1024)
    route_from = models.CharField(max_length=1024)
    route_to = models.CharField(max_length=1024, blank=True)
    area = models.ManyToManyField(Area, blank=True)

    # CARS API info
    highway_segment_names = models.CharField(max_length=1024, blank=True, default='')
    location_description = models.CharField(max_length=2048, blank=True, default='')
    closest_landmark = models.CharField(max_length=1024, blank=True, default='')
    next_update = models.DateTimeField(null=True, blank=True)
    start_point_linear_reference = models.FloatField(null=True)

    # Update status
    first_created = models.DateTimeField()
    last_updated = models.DateTimeField()

    # Schedule
    schedule = models.JSONField(default=dict)

    # Scheduled start and end
    start = models.DateTimeField(null=True)
    end = models.DateTimeField(null=True)

    # Timezone
    timezone = models.CharField(max_length=32, null=True, blank=True)

    # RIDE details, lists as sent by RIDE
    impacts = models.JSONField(default=list, blank=True)
    restrictions = models.JSONField(default=list, blank=True)
    conditions = models.JSONField(default=list, blank=True)
    schedules = models.JSONField(default=list, blank=True)
    delay_amount = models.PositiveIntegerField(default=0)
    delay_unit = models.CharField(max_length=16, default='minutes')
    additional = models.TextField(blank=True, default='')
    link = models.URLField(max_length=2048, blank=True, default='')

    # Display category for emails
    display_category = models.CharField(max_length=32, blank=True, default='', db_index=True)

    def save(self, *args, **kwargs):
        uses_polygon = self.event_type in ['ROAD_CONDITION', 'WEATHER_CONDITION']
        width = 1500 if self.event_type == 'CHAIN_UP' else 2000

        # For road conditions or chain up events with linestring geometry
        # generate a polygon based on the linestring
        if uses_polygon and self.location and self.location.geom_type == 'LineString':
            # Transform to SRID 3857 before generating buffer for better
            # looking polygon; under 4326, the shape looks skewed
            self.location.transform(3857)
            self.location = self.location.simplify(50, preserve_topology=True)
            self.polygon = self.location.buffer_with_style(width, end_cap_style=2)
            self.polygon = self.polygon.simplify(50, preserve_topology=True)

            # Transform back to 4326 before saving because we emit lng/lat
            self.location.transform(4326)
            self.polygon.transform(4326)

            # Reduce precision to 5 decimal places
            geojson = json.loads(self.polygon.json)

            def round_coords(coords):
                if not coords:
                    return coords
                if isinstance(coords[0], (int, float)):
                    return [round(c, 5) for c in coords]
                return [round_coords(c) for c in coords]

            geojson['coordinates'] = round_coords(geojson['coordinates'])
            self.polygon = GEOSGeometry(json.dumps(geojson), srid=4326)

        self.display_category = get_display_category(self)

        super().save(*args, **kwargs)

    # Workaround for wagtail logging error during unit tests
    def get_admin_display_title(self):
        return 'event'

    @property
    def display_category_title(self):
        if self.display_category == EVENT_DISPLAY_CATEGORY.FUTURE_DELAYS:
            return 'Future Delay'
        elif self.display_category == EVENT_DISPLAY_CATEGORY.CLOSURE:
            return 'Closure'
        elif self.display_category == EVENT_DISPLAY_CATEGORY.ROAD_CONDITION:
            return 'Road Condition'
        elif self.display_category == EVENT_DISPLAY_CATEGORY.CHAIN_UP:
            return 'Chain Up'
        elif self.display_category == EVENT_DISPLAY_CATEGORY.MAJOR_DELAYS:
            return 'Major Delay'
        else:
            return 'Minor Delay'

    @property
    def optimized_description(self):
        from apps.event.serializers import optimize_description
        return self.description if RIDE_EVENT_PREFIX in self.id else optimize_description(self.description)


class QueuedEventNotification(ExportModelOperationsMixin('queued_event_notifications'), BaseModel):
    route_id = models.PositiveIntegerField()
    event_id = models.CharField(max_length=32)

    # event state before update (None = new); last state if cleared
    previous_state = models.JSONField(null=True, blank=True, encoder=DjangoJSONEncoder)
    cleared = models.BooleanField(default=False)

    class Meta:
        unique_together = ('route_id', 'event_id')


class QueuedDistrictEventNotification(ExportModelOperationsMixin('queued_district_event_notifications'), BaseModel):
    subscription_id = models.PositiveIntegerField()
    event_ids = models.JSONField(default=list, blank=True)  # list of Event IDs

    # {event_id: state before update / last state if cleared}
    previous_states = models.JSONField(default=dict, blank=True, encoder=DjangoJSONEncoder)
    cleared_event_ids = models.JSONField(default=list, blank=True)
