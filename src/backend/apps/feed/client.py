import logging
import time
from datetime import datetime
from typing import Dict
from urllib.parse import urljoin

import httpx
import requests
from apps.event.serializers import CarsEventSerializer
from apps.feed.constants import (  # WEBCAM,
    CURRENT_WEATHER,
    CURRENT_WEATHER_STATIONS,
    DISTRICT_BOUNDARIES,
    DIT,
    DMS,
    FORECAST_WEATHER,
    INLAND_FERRY,
    OPEN511,
    REGIONAL_WEATHER,
    REGIONAL_WEATHER_AREAS,
    REST_STOP,
    WILDFIRE,
    WILDFIRE_AREAS,
)
from apps.feed.serializers import (
    CarsClosureSerializer,
    CurrentWeatherSerializer,
    EventAPISerializer,
    EventFeedSerializer,
    FerryAPISerializer,
    RestStopSerializer,
)
from apps.shared.serializers import DistrictAPISerializer
from apps.weather.models import CurrentWeather
from apps.webcam.models import CameraSource
from apps.wildfire.enums import WILDFIRE_FETCH_STAGES
from apps.wildfire.serializers import WildfireAreaSerializer, WildfirePointSerializer
from django.conf import settings
from django.contrib.gis.geos import Point
from django.core.cache import cache
from rest_framework.exceptions import ValidationError

# Maps the key for our client API's serializer fields to the matching pair of
# the source API's DataSetName and DisplayName fields
#   serializer              DataSetName               DisplayName                value field
SERIALIZER_TO_DATASET_MAPPING = {
    "air_temperature":      ("air_temp",               "Air Temp"),
    "road_temperature":     ("sfc_temp",               "Pavement Temp"),
    "road_surface":         ("sfc_stat_derived_state", "Pavement Status (State)", "MeaningfulValue"),
    "precipitation":        ("pcpn_amt_pst1hr",        "Precip Hourly"),
    "precipitation_stdobs": ("pcpn_amt_snc_std_obs",   "Precip New"),
    "snow":                 ("snwfl_amt_pst1hr",       "Snowfall (hourly)"),
    "snow_stdobs":          ("snwfl_amt_snc_std_obs",  "Snowfall (new)"),
    "snow_depth":           ("snw_dpth",               "Snowpack Depth"),
    "wind_direction":       ("mean_wnd_dir_pst1hr",    "Wind Direction (mean)"),
    "average_wind":         ("mean_wnd_spd_pst1hr",    "Wind Speed (mean)"),
    "maximum_wind":         ("max_wnd_spd_pst1hr",     "Wind Speed (max)"),
    "visibility":           ("vis_pst10mins",          "Visibility (10 min)"),
    "present_weather":      ("wx_code_pst15mins",      "Weather Code (15 min)"),
    "pavement_status":      ("sfc_stat_derived_state", "Pavement Status (State)"),
    "pavement_grip":        ("sfc_grip_lvl",           "Pavement Grip"),
    "present_weather":      ("wx_code_pst15mins",      "Weather Code (15 min)")
}

# Generated list of DataSetName values for filtering excluded dataset entries
#     ['air_temp', 'sfc_temp', ...]
DATASETNAMES = [value[0] for value in SERIALIZER_TO_DATASET_MAPPING.values()]

# Generated mapping of DataSetName to DisplayName
#    { "air_temp": "Air Temp", ... }
DISPLAYNAME_MAPPING = {value[0]: value[1] for value in SERIALIZER_TO_DATASET_MAPPING.values()}

# Generated mapping of DataSetName to Serializer field
#    { "air_temp": "air_temperature", ... }
SERIALIZER_MAPPING = {value[0]: key for key, value in SERIALIZER_TO_DATASET_MAPPING.items()}

# Generated mapping of DataSetName to the name of the value field in the tuple;
# defaults to "Value"
#    { "air_temp": "Value", "road_surface": "MeanginfulValue", ...}
VALUE_FIELD_MAPPING = {value[0]: (value[2] if len(value) > 2 else "Value")
                       for value in SERIALIZER_TO_DATASET_MAPPING.values()}

logger = logging.getLogger(__name__)


class FeedClient:
    """ Feed client for external DriveBC APIs. """

    def __init__(self):
        self.resource_map: Dict[str, dict] = {
            OPEN511: {
                "base_url": settings.DRIVEBC_OPEN_511_API_BASE_URL,
            },
            DIT: {
                "base_url": settings.DRIVEBC_DIT_API_BASE_URL,
            },
            INLAND_FERRY: {
                "base_url": settings.DRIVEBC_INLAND_FERRY_API_BASE_URL,
            },
            REGIONAL_WEATHER: {
                "base_url": settings.DRIVEBC_WEATHER_API_BASE_URL,
            },
            REGIONAL_WEATHER_AREAS: {
                "base_url": settings.DRIVEBC_WEATHER_AREAS_API_BASE_URL,
            },
            FORECAST_WEATHER: {
                "base_url": settings.DRIVEBC_WEATHER_FORECAST_API_BASE_URL,
            },
            CURRENT_WEATHER: {
                "base_url": settings.DRIVEBC_WEATHER_CURRENT_API_BASE_URL,
            },
            CURRENT_WEATHER_STATIONS: {
                "base_url": settings.DRIVEBC_WEATHER_CURRENT_STATIONS_API_BASE_URL
            },
            REST_STOP: {
                "base_url": settings.DRIVEBC_REST_STOP_API_BASE_URL,
            },
            DISTRICT_BOUNDARIES: {
                "base_url": settings.DRIVEBC_OPENMAPS_API_URL,
            },
            WILDFIRE: {
                "base_url": settings.DRIVEBC_WILDFIRE_API_URL,
            },
            WILDFIRE_AREAS: {
                "base_url": settings.DRIVEBC_OPENMAPS_API_URL,
            },
        }

    def _get_auth_headers(self, resource_type):
        auth_key = self.resource_map.get(resource_type, {}).get("auth_key")
        if auth_key:
            return {"apiKey": auth_key}
        return {}

    def _get_endpoint(self, resource_type, resource_name):
        base_url = self.resource_map.get(resource_type)["base_url"]  # type: ignore
        return urljoin(base_url, f"{resource_name}")

    @staticmethod
    def _get_response_data_or_raise(response):
        """
        Checks and returns the response if it has usable content.

        All responses with status 401 and up will be raised as an HTTP error.
        """
        if response and response.status_code <= httpx.codes.BAD_REQUEST:
            return response.json()
        elif response.status_code >= httpx.codes.UNAUTHORIZED:
            logger.error(f"An error occurred with status: {response.status_code}")
            response.raise_for_status()

    def _process_get_request(self, endpoint, params, resource_type, timeout=15.0):
        logger.info(f"Requesting GET {endpoint} with params {params}")
        response = httpx.get(
            endpoint,
            headers=self._get_auth_headers(resource_type),
            params=params if params else {},
            timeout=timeout,
            verify=False,
        )
        return self._get_response_data_or_raise(response)

    def get_new_weather_access_token(self):
        """
        Return a bearer token

        The URL and credentials aren't weather specific; they're for the shared
        services API gateway.
        """

        token_url = settings.DRIVEBC_WEATHER_API_TOKEN_URL
        client_id = settings.WEATHER_CLIENT_ID
        client_secret = settings.WEATHER_CLIENT_SECRET

        token_params = {
            "grant_type": "client_credentials",
            "client_id": client_id,
            "client_secret": client_secret,
        }

        response = requests.post(token_url, data=token_params)
        response.raise_for_status()

        token = response.json().get("access_token")
        cache.set('weather_access_token', token, timeout=270)  # Cache for slightly less than 5 minutes

        return token

    def make_weather_request(self, endpoint, mock_token=None):
        token = mock_token or cache.get('weather_access_token') or self.get_new_weather_access_token()
        headers = {"Authorization": f"Bearer {token}"}

        response = requests.get(endpoint, headers=headers)
        if not mock_token and response.status_code == 401 and 'token expired' in response.text.lower():
            # Token expired, get a new one and retry
            new_token = self.get_new_weather_access_token()
            new_headers = {"Authorization": f"Bearer {new_token}"}
            response = requests.get(endpoint, headers=new_headers)

        return response

    def get_single_feed(self, dbo, resource_type, resource_name, serializer_cls, as_serializer=False):
        """
        Get data feed for a single object.

        For objects to be returned as the serializer, rather than the data,
        fetch the current instance if it exists so that calling the serializer's
        .save() method works as expected: create for new intances, update
        existing instances.
        """

        id = dbo if isinstance(dbo, str) else str(dbo.id)
        endpoint = self._get_endpoint(
            resource_type=resource_type, resource_name=resource_name + id
        )
        response_data = self._process_get_request(
            endpoint, resource_type=resource_type, params={}
        )

        # CARS API returns single objects wrapped in list
        if isinstance(response_data, list):
            response_data = response_data[0]

        if as_serializer:
            instance = serializer_cls.Meta.model.objects.filter(id=id).first()
            serializer = serializer_cls(instance, data=response_data, many=False)
            serializer.is_valid(raise_exception=True)
            return serializer

        serializer = serializer_cls(data=response_data, many=False)
        serializer.is_valid(raise_exception=True)
        return serializer.validated_data

    def get_list_feed(self, resource_type, resource_name, serializer_cls, params=None):
        """Get data feed for list of objects."""
        if params is None:
            params = {}
        endpoint = self._get_endpoint(resource_type, resource_name)
        response_data = self._process_get_request(endpoint, params, resource_type)
        serializer = serializer_cls(data=response_data, many=isinstance(response_data, list))

        try:
            serializer.is_valid(raise_exception=True)
            return serializer.validated_data

        except (KeyError, ValidationError):
            # DRF >= 3.18: errors[resource_name] is {index: errors}, only for failing items
            # older DRF: list aligned with items
            resource_errors = serializer.errors.get(resource_name, {})
            if isinstance(resource_errors, list):
                resource_errors = dict(enumerate(resource_errors))

            res = []
            for index, data in enumerate(serializer.data[resource_name]):
                item_errors = resource_errors.get(index)
                if item_errors:
                    id_suffix = f" for ID {data['id']}" if 'id' in data else ""
                    logger.warning(f"Error parsing {resource_name} data{id_suffix}")
                    logger.warning(item_errors)
                else:
                    res.append(data)

            new_serializer = serializer_cls(data={resource_name: res})
            new_serializer.is_valid(raise_exception=True)
            return new_serializer.validated_data

    def get_webcam_list(self):
        try:
            cameras = list(CameraSource.objects.using("mssql").all())
            return cameras

        except Exception as e:
            logging.exception(f"Failed to query camera from Webcam database: {e}")
            return []

    # Events
    def get_event(self, event):
        return self.get_single_feed(event, OPEN511, 'events/', EventFeedSerializer)

    def get_event_list(self):
        return self.get_list_feed(
            OPEN511, 'events', EventAPISerializer
        )

    def get_dit_event_dict(self):
        """ Return a dict of <id>:True for fast lookup of closed events by <id>. """

        closures = {}
        cars_events = self.get_list_feed(
            DIT, 'dbcevents', CarsClosureSerializer,
            {"format": "json", "limit": 500}
        )

        chain_ups = []
        for event in cars_events:
            closures[event['id']] = event
            if event['id'].startswith('DBCCNUP'):
                chain_ups.append(self.get_single_feed(event['id'], DIT, 'dbcevents/', CarsEventSerializer, True))

        return closures, chain_ups

    # Ferries
    def get_ferries_list(self):
        return self.get_list_feed(
            INLAND_FERRY,
            'geoV05/hwy/ows',
            FerryAPISerializer,
            {
                "service": "WFS",
                "version": "1.0.0",
                "request": "GetFeature",
                "typeName": "hwy:ISS_INLAND_FERRY_ROUTE",
                "maxFeatures": 500,
                "outputFormat": "application/json",
                "srsName": "EPSG:4326"
            }
        )

    # High Elevation Forecasts
    def get_high_elevation_forecast_list(self):
        """Get data feed for list of objects."""

        area_code_endpoint = settings.DRIVEBC_SAWSX_API_BASE_URL + '/ec/list/fcstareas'

        json_objects = []
        try:
            response = self.make_weather_request(area_code_endpoint)
            response.raise_for_status()
            json_response = response.json()

            for entry in json_response:
                # only high elevation ares will return anything; skip others
                if entry.get('AreaType') != 'ECHIGHELEVN':
                    continue

                area_code = entry.get("AreaCode")
                api_endpoint = settings.DRIVEBC_SAWSX_API_BASE_URL + f'/ec/hefforecast/{area_code}'

                try:
                    response = self.make_weather_request(api_endpoint)
                    if response.status_code == 204:
                        continue  # empty response, continue with next entry
                    data = response.json()

                    warnings = data.get("Warnings") or {}
                    if warnings.get("Events"):
                        # Filter out any events with Type "ended"
                        warnings["Events"] = [event for event in warnings["Events"] if event.get("Type") != "ended"]
                        if len(warnings["Events"]) == 0:
                            warnings = None
                    else:
                        warnings = None

                    # special handling for HEF locations not using 4326 coords
                    latitude = longitude = None
                    location = data.get('Location', {}).get('Name', {})
                    try:
                        latitude = float(location.get('Latitude').replace('N', ''))
                        longitude = float('-' + location.get('Longitude').replace('W', ''))
                    except ValueError:
                        logging.exception(f"coudn't covert coords for {area_code}: {location}")
                        latitude = longitude = None
                        continue

                    issued = data.get("ForecastIssuedUtc")
                    if issued is not None:
                        try:
                            # Env Canada sends this field as ISO time without
                            # offset, needed for python to parse correctly
                            issued = datetime.fromisoformat(f"{issued}+00:00")
                        except Exception:  # date parsing error
                            logger.error(f"Issued UTC sent by {area_code} as {issued}")
                            issued = None

                    forecast_group = data.get('ForecastGroup', {}) or {}
                    source = forecast_group.get('Forecasts', []) or []

                    forecasts = []
                    for forecast in source:
                        period = forecast.get('Period', {})
                        icon = forecast.get('AbbreviatedForecast', {}).get('IconCode', {})
                        forecasts.append({
                            'label': period.get('TextForecastName'),
                            'summary': forecast.get('TextSummary'),
                            'icon': icon.get('Code'),
                        })

                    json_objects.append({
                        'code': area_code,
                        'name': location.get('Value') or entry.get('AreaName'),
                        'location': Point([longitude, latitude]),
                        'issued_utc': issued,
                        'forecasts': forecasts,
                        'source': source,
                        'warnings': warnings,
                    })

                except requests.RequestException as e:
                    logging.exception(f"Error making API call for Area Code {area_code}: {e}")

        except requests.RequestException as e:
            logging.exception(f"Error fetching data from weather API: {e}")

        return json_objects

    # Current Weather
    def get_current_weather_list_feed(self, serializer_cls, token):
        # Delete existing VMS signs
        serializer_cls.Meta.model.objects.filter(weather_station_name__contains='VMS').delete()

        res = []

        # Get list of stations and iterate to build serializer data
        response = self.make_weather_request(settings.DRIVEBC_WEATHER_CURRENT_STATIONS_API_BASE_URL, token)
        if response.status_code != 200:
            logger.warning('Error fetching list of weather stations')
            return res

        stations_data = response.json()
        for station in stations_data:
            station_number = station.get("WeatherStationNumber")

            # Forecast
            forecast_group = []
            forecast_endpoint = settings.DRIVEBC_WEATHER_FORECAST_API_BASE_URL + f"/{station_number}"
            forecast_response = self.make_weather_request(forecast_endpoint, token)
            if forecast_response.status_code == 200:
                forecast_data = forecast_response.json()
                forecasts_list = forecast_data.get("Forecasts", [])
                for forecast in forecasts_list:
                    period = forecast.get("Period", "")
                    text = forecast.get("Text", "")
                    high_value = self.extract_high_value(text)
                    low_value = self.extract_low_value(text)
                    code = self.get_local_weather_icon_code(text, period)
                    period_key = period.title()

                    forecast_item = {
                        "Period": period_key,
                        "Text": text,
                        "Code": code,
                    }
                    if high_value is not None:
                        forecast_item["High"] = high_value

                    if low_value is not None:
                        forecast_item["Low"] = low_value
                    forecast_group.append(forecast_item)
            elif forecast_response.status_code != 204:
                logger.warning(f"Error fetching hourly forcast for station {station_number}")
                continue

            # General station data
            general_data_endpoint = settings.DRIVEBC_WEATHER_CURRENT_API_BASE_URL + f"{station_number}"
            general_data_response = self.make_weather_request(general_data_endpoint, token)
            if general_data_response.status_code != 200:
                logger.warning(f"Error fetching data for station {station_number}")
                continue

            general_station_data = general_data_response.json()

            weather_station_name = general_station_data.get('WeatherStation').get("WeatherStationName")
            if weather_station_name and 'VMS' in weather_station_name:
                continue  # Do not process VMS stations

            general_station_datasets = general_station_data.get("Datasets") if general_station_data else None
            if general_station_datasets is None:
                if CurrentWeather.objects.filter(code=station_number).exists():
                    logger.warning(f"Empty dataset for station {station_number}")
                continue  # Empty dataset, do not process

            # DBC22-2125 - use CollectionUtc of first dataset instead of IssuedUtc, to be improved
            issuedUtc = general_station_datasets[0].get("CollectionUtc") \
                if general_station_datasets and len(general_station_datasets) else None

            if issuedUtc is not None:
                try:
                    # SAWSx sends this field as ISO time without
                    # offset, needed for python to parse correctly
                    issuedUtc = datetime.fromisoformat(f"{issuedUtc}+00:00")

                except Exception:  # date parsing error
                    logger.warning(f"Issued UTC sent by {station_number} as {issuedUtc}")
                    continue

            quality_map = {}
            for dataset in general_station_datasets:
                ds_name = dataset.get("DataSetName") or ""
                if "_snsr_qn" in ds_name:
                    s_type = dataset.get("SensorTypeName")
                    try:
                        # Convert to int; handle potential nulls or non-numeric strings
                        quality_val = int(float(dataset.get("Value", 0)))
                        quality_map[s_type] = quality_val
                    except (ValueError, TypeError):
                        quality_map[s_type] = -1  # Default to "bad" if unreadable

            mapped_datasets = [
                ds for ds in general_station_datasets
                if ds.get("DataSetName") in DATASETNAMES
            ]

            def precedence_sort(ds):
                p = ds.get("Precedence")
                return p if p is not None else 99

            mapped_datasets.sort(key=precedence_sort)

            filtered_dataset = {}
            for dataset in mapped_datasets:
                dataset_name = dataset.get("DataSetName")
                serializer_name = SERIALIZER_MAPPING.get(dataset_name)

                if not serializer_name or serializer_name in filtered_dataset:
                    continue

                sensor_type = dataset.get("SensorTypeName")
                display_name = DISPLAYNAME_MAPPING.get(dataset_name)
                value_field = VALUE_FIELD_MAPPING.get(dataset_name, "Value")

                sensor_quality = quality_map.get(sensor_type, 0)

                if sensor_quality >= 0 and display_name == dataset.get("DisplayName"):
                    val = dataset.get(value_field)
                    if val not in (None, ""):
                        filtered_dataset[serializer_name] = {
                            "value": val,
                            "unit": dataset.get("Unit"),
                        }

            # DBC22-2126 - skip stations where no valid weather data was found after quality filtering
            if not filtered_dataset:
                continue

            weather_station = general_station_data.get('WeatherStation') or {}
            current_weather_data = {
                'code': station_number,
                'weather_station_name': weather_station_name,
                'elevation': weather_station.get("Elevation"),
                'location_description': weather_station.get("LocationDescription"),
                'datasets': filtered_dataset,
                'location_longitude': weather_station.get("Longitude"),
                'location_latitude': weather_station.get("Latitude"),
                'issuedUtc': issuedUtc,
                'forecast_group': forecast_group,
            }

            serializer = serializer_cls(data=current_weather_data)
            if serializer.is_valid(raise_exception=False):
                res.append(current_weather_data)

            else:
                logger.warning(f"Data error for station {station_number}")

        return res

    def get_current_weather_list(self, token):
        return self.get_current_weather_list_feed(CurrentWeatherSerializer, token)

    # Rest Stop
    def get_rest_stop_list_feed(self, resource_type, resource_name, serializer_cls, params=None):
        """Get data feed for list of objects."""
        rest_stop_api_url = settings.DRIVEBC_REST_STOP_API_BASE_URL

        max_attempts = 3
        for attempt in range(max_attempts):
            try:
                response = requests.get(rest_stop_api_url, timeout=15.0)
                response.raise_for_status()
                break
            except requests.RequestException as error:
                error_response = getattr(error, "response", None)
                status_code = error_response.status_code if error_response else None
                retryable = (
                    isinstance(error, (requests.ConnectionError, requests.Timeout))
                    or status_code in (408, 429)
                    or (status_code is not None and status_code >= 500)
                )
                if not retryable or attempt == max_attempts - 1:
                    raise

                logger.warning(
                    "REST stop feed request failed (attempt %s/%s), retrying: %s",
                    attempt + 1,
                    max_attempts,
                    error,
                )
                time.sleep(2 ** attempt)

        data = response.json()
        json_response = data
        json_objects = []
        for entry in json_response["features"]:
            rest_stop_id = entry['id']
            geometry = entry["geometry"]
            properties = entry["properties"]
            bbox = entry["bbox"]
            rest_stop_data = {
                    'rest_stop_id': rest_stop_id,
                    'geometry': geometry,
                    'properties': properties,
                    'bbox': bbox,
                }

            serializer = serializer_cls(data=rest_stop_data, many=isinstance(rest_stop_data, list))
            json_objects.append(rest_stop_data)

        try:
            serializer.is_valid(raise_exception=True)
            return json_objects

        except (KeyError, ValidationError):
            field_errors = serializer.errors
            for field, errors in field_errors.items():
                logger.warning(f"Field: {field}, Errors: {errors}")

    def get_rest_stop_list(self):
        return self.get_rest_stop_list_feed(
            REST_STOP, 'reststop', RestStopSerializer,
            {"format": "json", "limit": 500}
        )

    # District Boundaries
    def get_district_list(self):
        return self.get_list_feed(
            DISTRICT_BOUNDARIES,
            'geo/pub/WHSE_ADMIN_BOUNDARIES.TADM_MOT_DISTRICT_BNDRY_POLY/ows',
            DistrictAPISerializer,
            {
                "service": "WFS",
                "request": "GetFeature",
                "typeName": "pub:WHSE_ADMIN_BOUNDARIES.TADM_MOT_DISTRICT_BNDRY_POLY",
                "feature_info_type": "text/plain",
                "srsName": "EPSG:4326",
                "outputFormat": "json",
            }
        )

    def get_wildfire_area_list(self):
        return self.get_list_feed(
            WILDFIRE_AREAS,
            'geo/ows',
            WildfireAreaSerializer,
            {
                "service": "WFS",
                "version": "1.1.0",
                "request": "GetFeature",
                "typeName": "pub:WHSE_LAND_AND_NATURAL_RESOURCE.PROT_CURRENT_FIRE_POLYS_SP",
                "srsName": "EPSG:4326",
                "outputFormat": "json",
            }
        )

    def get_wildfire_list(self):
        return self.get_list_feed(
            WILDFIRE,
            '',
            WildfirePointSerializer,
            [("stageOfControlList", stage.name) for stage in WILDFIRE_FETCH_STAGES]
        )

    def _get_dms_endpoint(self, base_url, path):
        return f"{base_url.rstrip('/')}/{path.lstrip('/')}"

    def _request_with_failover(self, path):
        base_urls = [
            settings.DRIVEBC_DMS_API_BASE_URL1,
            settings.DRIVEBC_DMS_API_BASE_URL2,
        ]
        params = {"api_key": settings.DRIVEBC_DMS_API_KEY}

        for i, base_url in enumerate(base_urls):
            try:
                endpoint = self._get_dms_endpoint(base_url, path)
                return self._process_get_request(endpoint, params, DMS)
            except (httpx.HTTPStatusError, httpx.RequestError) as e:
                is_last = i == len(base_urls) - 1
                logging.warning(
                    f"DMS API request failed on {'primary' if i == 0 else 'failover'} URL ({base_url})",
                    extra={
                        "url": str(getattr(e, "request", None) and e.request.url),
                        "status_code": getattr(getattr(e, "response", None), "status_code", None),
                    },
                    exc_info=is_last,  # Logs full stack trace only on final failure
                )
                if is_last:
                    raise

        raise RuntimeError("DMS API failover request did not return a response")

    def get_dms_list(self):
        signs = self._request_with_failover("Signs")
        statuses = self._request_with_failover("Signs/Statuses")

        return {"signs": signs, "statuses": statuses}

    def get_local_weather_icon_code(self, text, period):
        """
        Maps text descriptions to Environment Canada Forecast Icon Codes.
        period: string containing 'day' or 'night'
        """
        f = text.lower()
        is_night = 'night' in period.lower()

        # --- 1. SEVERE / THUNDERSTORMS ---
        if 'thunder' in f:
            # Separate 'Chance of' (9/39) from 'Thunderstorm' (19)
            if any(x in f for x in ['chance', 'risk', 'possible', 'few', 'spotty', 'stray']):
                return '39' if is_night else '09'
            return '19'

        # --- 2. FREEZING PRECIPITATION ---
        # Prioritize freezing conditions over standard rain
        if 'freezing' in f:
            if 'drizzle' in f:
                return '28'  # Freezing drizzle
            return '14'  # Freezing rain

        # --- 3. MIXED PRECIPITATION ---
        if 'ice pellet' in f or 'hail' in f:
            return '27'

        # Catch cases like "Rain mixed with snow" or "Wintry mix"
        if ('rain' in f and ('snow' in f or 'flurries' in f)) or 'mixed' in f or 'wintry mix' in f:
            if any(x in f for x in ['chance', 'risk', 'possible', 'few', 'spotty', 'stray']):
                return '37' if is_night else '07'
            return '15'

        # --- 4. SNOW ---
        if 'snow' in f or 'flurries' in f or 'flurry' in f:
            # Specific check for Blowing/Drifting snow
            if 'blowing' in f or 'drifting' in f:
                return '40'

            # Heavy Snow
            if 'heavy' in f or 'squall' in f:
                return '17'

            # Probability / Light Snow
            # Includes "A few flurries" -> 08/38
            if any(x in f for x in ['chance', 'risk', 'possible', 'few', 'spotty', 'stray', 'occasional']):
                return '38' if is_night else '08'

            # Steady Snow / Light Snow
            return '16'

        # --- 5. RAIN / DRIZZLE ---
        if 'rain' in f or 'shower' in f or 'drizzle' in f or 'sprinkle' in f:
            if 'drizzle' in f and 'rain' not in f:
                return '28'  # Drizzle

            if any(x in f for x in ['chance', 'risk', 'possible', 'few', 'spotty', 'stray', 'sprinkle']):
                return '36' if is_night else '06'

            # Heavy Rain
            if 'heavy' in f:
                return '13'

            # Showers (Code 12)
            if 'shower' in f:
                return '12'

            # Default for  "Rain"
            return '13'

        # --- 6. OBSCURATION ---
        if 'smoke' in f:
            return '44'
        if 'fog' in f or 'haze' in f or 'mist' in f:
            if 'haze' in f:
                return '23'
            return '24'

        # --- 7. SKY CONDITIONS ---
        # Change in cloud cover
        if 'increasing' in f and 'cloud' in f:
            return '34' if is_night else '04'
        if 'clearing' in f:
            return '35' if is_night else '05'

        # Sunny / Clear
        if 'sun' in f or 'clear' in f:
            if 'mix' in f or 'cloud' in f:
                return '02'  # Sunny with cloudy periods
            if 'mostly' in f:
                return '31' if is_night else '01'  # Mostly clear/sunny
            return '30' if is_night else '00'  # Clear/Sunny

        # Partly Cloudy / Variable
        if 'partly' in f or 'variable' in f or 'mix' in f:
            return '32' if is_night else '22'

        # Cloudy / Overcast
        if 'overcast' in f or 'mostly cloudy' in f or 'cloud' in f:
            return '33' if is_night else '10'

        # --- 8. WIND ---
        if 'wind' in f or 'breezy' in f or 'gusty' in f:
            return '43'

        # --- 9. DRY ---
        if 'dry' in f or 'frigid' in f or 'cold' in f:
            if is_night:
                return '31'
            return '01'

        # --- 10. FALLBACK ---
        return ''  # Default to nothing

    def extract_high_value(self, text):
        """Extract the High temperature from forecast text."""
        if not text or "High: " not in text:
            return None

        high_start = text.index("High: ") + 6  # After "High: "
        high_end = text.find(".", high_start)
        if high_end != -1:
            return float(text[high_start:high_end].strip())
        return None

    def extract_low_value(self, text):
        """Extract the Low temperature from forecast text."""
        if not text or "Low: " not in text:
            return None

        low_start = text.index("Low: ") + 5  # After "Low: "
        low_end = text.find(".", low_start)
        if low_end != -1:
            return float(text[low_start:low_end].strip())
        return None
