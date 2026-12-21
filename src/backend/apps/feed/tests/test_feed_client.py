import json
import logging
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
import requests
from apps.feed.client import OPEN511, FeedClient
from apps.feed.constants import REST_STOP
from apps.feed.serializers import EventAPISerializer
from apps.shared.tests import BaseTest
from apps.webcam.models import CameraSource
from django.conf import settings
from django.core.cache import cache
from httpx import HTTPStatusError

logging.getLogger().setLevel(logging.CRITICAL)


def create_mock_response(status_code=200, json_data=None):
    """Helper to create a mock HTTP response."""
    mock_response = MagicMock()
    mock_response.status_code = status_code
    mock_response.json.return_value = json_data or {}
    return mock_response


class TestFeedClientHelperMethods(BaseTest):
    """Test helper methods in FeedClient."""

    def setUp(self):
        super().setUp()
        self.client = FeedClient()

    def test_get_response_data_or_raise_success(self):
        mock_response = create_mock_response(200, {'key': 'value'})
        result = self.client._get_response_data_or_raise(mock_response)
        assert result == {'key': 'value'}

    def test_get_response_data_or_raise_bad_request(self):
        mock_response = create_mock_response(400, {'error': 'bad request'})
        result = self.client._get_response_data_or_raise(mock_response)
        assert result == {'error': 'bad request'}

    def test_get_response_data_or_raise_unauthorized(self):
        mock_response = MagicMock()
        mock_response.status_code = 401
        mock_response.raise_for_status.side_effect = HTTPStatusError(
            'Unauthorized', request=MagicMock(), response=mock_response
        )
        with pytest.raises(HTTPStatusError):
            self.client._get_response_data_or_raise(mock_response)

    def test_get_response_data_or_raise_server_error(self):
        mock_response = MagicMock()
        mock_response.status_code = 500
        mock_response.raise_for_status.side_effect = HTTPStatusError(
            'Server Error', request=MagicMock(), response=mock_response
        )
        with pytest.raises(HTTPStatusError):
            self.client._get_response_data_or_raise(mock_response)


class TestFeedClientWeatherToken(BaseTest):
    """Test weather token authentication methods."""

    def setUp(self):
        super().setUp()
        self.client = FeedClient()

    @patch('apps.feed.client.requests.post')
    def test_get_new_weather_access_token(self, mock_post):
        mock_response = MagicMock()
        mock_response.json.return_value = {'access_token': 'test_token_123'}
        mock_response.raise_for_status = MagicMock()
        mock_post.return_value = mock_response

        token = self.client.get_new_weather_access_token()
        assert token == 'test_token_123'

    @patch('apps.feed.client.requests.post')
    def test_get_new_weather_access_token_raises(self, mock_post):
        mock_response = MagicMock()
        mock_response.raise_for_status.side_effect = HTTPStatusError(
            'Error', request=MagicMock(), response=mock_response
        )
        mock_post.return_value = mock_response
        with pytest.raises(HTTPStatusError):
            self.client.get_new_weather_access_token()

    @patch('apps.feed.client.requests.get')
    @patch.object(FeedClient, 'get_new_weather_access_token')
    def test_make_weather_request_with_cached_token(self, mock_get_token, mock_get):
        cache.set('weather_access_token', 'cached_token')
        mock_response = create_mock_response(200)
        mock_get.return_value = mock_response

        result = self.client.make_weather_request(settings.DRIVEBC_WEATHER_CURRENT_API_BASE_URL)
        assert result == mock_response
        mock_get_token.assert_not_called()

    @patch('apps.feed.client.requests.get')
    @patch.object(FeedClient, 'get_new_weather_access_token')
    def test_make_weather_request_fetches_new_token(self, mock_get_token, mock_get):
        mock_response = create_mock_response(200)
        mock_get.return_value = mock_response
        mock_get_token.return_value = 'new_token'

        result = self.client.make_weather_request(settings.DRIVEBC_WEATHER_CURRENT_API_BASE_URL, mock_token=None)
        assert result == mock_response

    @patch('apps.feed.client.requests.get')
    @patch.object(FeedClient, 'get_new_weather_access_token')
    def test_make_weather_request_token_expiry_retry(self, mock_get_token, mock_get):
        expired_response = MagicMock()
        expired_response.status_code = 401
        expired_response.text = 'Token expired'
        new_response = create_mock_response(200)
        mock_get.side_effect = [expired_response, new_response]
        mock_get_token.return_value = 'new_token'

        result = self.client.make_weather_request(settings.DRIVEBC_WEATHER_CURRENT_API_BASE_URL)
        assert result == new_response
        assert mock_get.call_count == 2

    @patch('apps.feed.client.requests.get')
    @patch.object(FeedClient, 'get_new_weather_access_token')
    def test_make_weather_request_with_explicit_token(self, mock_get_token, mock_get):
        mock_response = create_mock_response(200)
        mock_get.return_value = mock_response

        result = self.client.make_weather_request(settings.DRIVEBC_WEATHER_CURRENT_API_BASE_URL, mock_token='explicit_token')
        assert result == mock_response
        mock_get_token.assert_not_called()


class TestFeedClientGetSingleFeed(BaseTest):
    """Test get_single_feed method."""

    def setUp(self):
        super().setUp()
        self.client = FeedClient()
        self.valid_webcam_data = {
            'id': 123,
            'camName': 'Test Cam',
            'caption': 'Test caption',
            'dbcMark': 'test',
            'credit': 'Test credit',
            'region': {'name': 'Test', 'group': 1},
            'regionGroup': {'highwayGroup': 1, 'highwayCamOrder': 1},
            'highway': {'number': 5, 'locationDescription': 'Test'},
            'location': {'latitude': 49.0, 'longitude': -123.0, 'elevation': 100},
            'orientation': 'N',
            'isOn': True,
            'shouldAppear': True,
            'isNew': False,
            'isOnDemand': False,
            'message': {'short': '', 'long': ''},
            'imageStats': {
                'markedStale': False,
                'markedDelayed': False,
                'lastAttempt': {'time': '2023-06-09 16:58:04', 'seconds': 360},
                'lastModified': {'time': '2023-06-09 16:58:04', 'seconds': 360},
                'updatePeriodMean': 899,
                'updatePeriodStdDev': 12
            }
        }


class TestFeedClientGetListFeed(BaseTest):
    """Test get_list_feed method."""

    def setUp(self):
        super().setUp()
        self.client = FeedClient()

    @patch('apps.feed.client.httpx.get')
    def test_get_list_feed_with_params(self, mock_get):
        mock_response = create_mock_response(200, {'events': []})
        mock_get.return_value = mock_response

        result = self.client.get_list_feed(OPEN511, 'events', EventAPISerializer, {'limit': 500})
        assert 'events' in result


class TestFeedClientWebcam(BaseTest):
    """Test webcam feed methods."""

    def populate_webcam_data(self, mock_data=None):
        for cam in mock_data['webcams']:
            CameraSource.objects.using('mssql').create(
                id=cam['id'],
                cam_internetname=cam['cam_internetname'],
                cam_internetcaption=cam['cam_internetcaption'],
                cam_internetcredit=cam['cam_internetcredit'],
                cam_internetdbc_mark=cam['cam_internetdbc_mark'],
                cam_locationsregion=cam['cam_locationsregion'],
                cam_locationshighway=cam['cam_locationshighway'],
                cam_controldisabled=cam['cam_controldisabled'],
                cam_controldisappear=cam['cam_controldisappear'],
                isnew=cam['isnew'],
                cam_maintenanceis_on_demand=cam['cam_maintenanceis_on_demand'],
                seq=cam['seq']
            )

    def setUp(self):
        super().setUp()
        self.client = FeedClient()

    def test_get_webcam_list(self):
        fake_cam = MagicMock()
        fake_cam.cam_internetname = "TestWebCam New"
        with patch("apps.webcam.models.CameraSource.objects.using") as mock_using:
            mock_qs = MagicMock()
            mock_qs.all.return_value = [fake_cam]
            mock_using.return_value = mock_qs
            result = self.client.get_webcam_list()
            assert len(result) == 1
            assert result[0].cam_internetname == "TestWebCam New"

    def test_get_webcam_list_exception(self):
        with patch("apps.webcam.models.CameraSource.objects.using") as mock_using:
            mock_using.side_effect = Exception("DB error")

            result = self.client.get_webcam_list()

            assert result == []


class TestFeedClientEvent(BaseTest):
    """Test event feed methods."""

    def setUp(self):
        super().setUp()
        self.client = FeedClient()

    @patch('apps.feed.client.httpx.get')
    def test_get_event_list(self, mock_get):
        mock_response = create_mock_response(200, {'events': []})
        mock_get.return_value = mock_response

        result = self.client.get_event_list()
        assert result is not None

    @patch('apps.feed.client.FeedClient.get_single_feed')
    def test_get_event(self, mock_get_single):
        mock_get_single.return_value = {'id': 'event1', 'status': 'closed'}

        class MockEvent:
            id = 'event1'

        result = self.client.get_event(MockEvent())
        assert result == {'id': 'event1', 'status': 'closed'}

    @patch('apps.feed.client.FeedClient.get_single_feed')
    @patch('apps.feed.client.FeedClient.get_list_feed')
    def test_get_dit_event_dict(self, mock_get_list, mock_get_single):
        mock_get_list.return_value = [
            {'id': 'event1', 'status': 'closed'},
            {'id': 'DBCCNUP001', 'status': 'active'}
        ]

        mock_serializer = MagicMock()
        mock_serializer.validated_data = {'id': 'DBCCNUP001'}
        mock_get_single.return_value = mock_serializer

        closures, chain_ups = self.client.get_dit_event_dict()

        assert len(closures) == 2
        assert 'event1' in closures
        assert 'DBCCNUP001' in closures
        assert len(chain_ups) == 1


class TestFeedClientGetListFeedWithErrors(BaseTest):
    """Test get_list_feed with error handling."""

    def setUp(self):
        super().setUp()
        self.client = FeedClient()


class TestFeedClientFerry(BaseTest):
    """Test ferry feed methods."""

    def setUp(self):
        super().setUp()
        self.client = FeedClient()

    @patch('apps.feed.client.httpx.get')
    def test_get_ferries_list(self, mock_get):
        mock_response = create_mock_response(200, {'features': []})
        mock_get.return_value = mock_response

        result = self.client.get_ferries_list()
        assert result is not None


class TestFeedClientRestStop(BaseTest):
    """Test rest stop feed methods."""

    def setUp(self):
        super().setUp()
        self.client = FeedClient()

    @patch('apps.feed.client.requests.get')
    def test_get_rest_stop_list_feed(self, mock_get):
        mock_response = create_mock_response(200, {
            'features': [{'id': '1', 'geometry': {}, 'properties': {}, 'bbox': []}]
        })
        mock_get.return_value = mock_response

        from apps.feed.serializers import RestStopSerializer
        result = self.client.get_rest_stop_list_feed(REST_STOP, 'reststop', RestStopSerializer)
        assert result is not None

    def test_get_rest_stop_list_feed_retries_transient_connection_error(self):
        mock_response = create_mock_response(200, {
            'features': [{'id': '1', 'geometry': {}, 'properties': {}, 'bbox': []}]
        })

        with patch('time.sleep') as mock_sleep, \
                patch('apps.feed.client.requests.get') as mock_get:
            mock_get.side_effect = [requests.ConnectionError("feed unavailable"), mock_response]

            from apps.feed.serializers import RestStopSerializer
            result = self.client.get_rest_stop_list_feed(
                REST_STOP, 'reststop', RestStopSerializer
            )

        assert result is not None
        assert mock_get.call_count == 2
        assert mock_get.call_args.kwargs['timeout'] == 15.0
        mock_sleep.assert_called_once_with(1)

    def test_get_rest_stop_list_feed_retries_transient_http_error(self):
        from apps.feed.serializers import RestStopSerializer

        for status_code in (408, 429, 503):
            with self.subTest(status_code=status_code):
                error_response = create_mock_response(status_code)
                error_response.raise_for_status.side_effect = requests.HTTPError(
                    response=error_response
                )
                mock_response = create_mock_response(200, {
                    'features': [{'id': '1', 'geometry': {}, 'properties': {}, 'bbox': []}]
                })

                with patch('time.sleep') as mock_sleep, \
                        patch('apps.feed.client.requests.get') as mock_get:
                    mock_get.side_effect = [error_response, mock_response]

                    result = self.client.get_rest_stop_list_feed(
                        REST_STOP, 'reststop', RestStopSerializer
                    )

                assert result is not None
                assert mock_get.call_count == 2
                mock_sleep.assert_called_once_with(1)

    def test_get_rest_stop_list_feed_does_not_retry_permanent_http_error(self):
        error_response = create_mock_response(404)
        error_response.raise_for_status.side_effect = requests.HTTPError(
            response=error_response
        )
        with patch('apps.feed.client.requests.get', return_value=error_response) as mock_get:
            from apps.feed.serializers import RestStopSerializer
            with pytest.raises(requests.HTTPError):
                self.client.get_rest_stop_list_feed(
                    REST_STOP, 'reststop', RestStopSerializer
                )

        mock_get.assert_called_once()

    @patch('apps.feed.client.FeedClient.get_rest_stop_list_feed')
    def test_get_rest_stop_list(self, mock_get_list_feed):
        mock_get_list_feed.return_value = [{'id': '1'}]

        result = self.client.get_rest_stop_list()
        assert result == [{'id': '1'}]


class TestFeedClientDistrict(BaseTest):
    """Test district feed methods."""

    def setUp(self):
        super().setUp()
        self.client = FeedClient()

    @patch('apps.feed.client.httpx.get')
    def test_get_district_list(self, mock_get):
        mock_response = create_mock_response(200, {'features': []})
        mock_get.return_value = mock_response

        result = self.client.get_district_list()
        assert result is not None


class TestFeedClientWildfire(BaseTest):
    """Test wildfire feed methods."""

    def setUp(self):
        super().setUp()
        self.client = FeedClient()
        test_data_dir = Path(__file__).resolve().parents[2] / 'wildfire' / 'tests' / 'test_data'
        with open(test_data_dir / 'wildfire_feed_location_list.json') as wildfire_location_feed_data:
            self.mock_wildfire_location_feed_result = json.load(wildfire_location_feed_data)

    @patch('apps.feed.client.httpx.get')
    def test_get_wildfire_area_list(self, mock_get):
        mock_response = create_mock_response(200, {'features': []})
        mock_get.return_value = mock_response

        result = self.client.get_wildfire_area_list()
        assert result is not None

    @patch('apps.feed.client.httpx.get')
    def test_get_wildfire_list(self, mock_get):
        mock_response = create_mock_response(200, self.mock_wildfire_location_feed_result)
        mock_get.return_value = mock_response

        result = self.client.get_wildfire_list()

        assert len(result['features']) == 7
        assert result['features'][0]['id'] == 'G90400'
        assert result['features'][0]['status'] == 'Being Held'
        assert result['features'][3]['id'] == 'K70659'
        assert result['features'][3]['status'] == 'Out of Control'


class TestFeedClientDMS(BaseTest):
    """Test DMS feed methods."""

    def setUp(self):
        super().setUp()
        self.client = FeedClient()

    @patch('apps.feed.client.httpx.get')
    def test_get_dms_list(self, mock_get):
        mock_get.side_effect = [
            create_mock_response(200, [{'Id': 1, 'Name': 'DMS 1'}]),
            create_mock_response(200, [{'Id': 1, 'Status': 'Ok'}]),
        ]

        result = self.client.get_dms_list()
        assert result == {
            'signs': [{'Id': 1, 'Name': 'DMS 1'}],
            'statuses': [{'Id': 1, 'Status': 'Ok'}],
        }
        assert mock_get.call_count == 2
        assert mock_get.call_args_list[0].args[0].endswith('/Signs')
        assert mock_get.call_args_list[1].args[0].endswith('/Signs/Statuses')
        assert mock_get.call_args_list[1].kwargs['params'] == {
            'api_key': settings.DRIVEBC_DMS_API_KEY,
        }

    @patch('apps.feed.client.httpx.get')
    def test_get_dms_list_http_error(self, mock_get):
        mock_response = MagicMock()
        mock_response.status_code = 500
        mock_request = MagicMock()
        mock_request.url = settings.DRIVEBC_WEATHER_CURRENT_API_BASE_URL
        mock_request.method = 'GET'
        mock_request.headers = {}
        mock_response.raise_for_status.side_effect = HTTPStatusError(
            'Server Error', request=mock_request, response=mock_response
        )
        mock_get.return_value = mock_response

        with pytest.raises(HTTPStatusError):
            self.client.get_dms_list()


class TestFeedClientHighElevation(BaseTest):
    """Test high elevation forecast methods."""

    def setUp(self):
        super().setUp()
        self.client = FeedClient()
        self.valid_area_response = create_mock_response(200, [
            {'AreaType': 'ECHIGHELEVN', 'AreaCode': 'ABC', 'AreaName': 'Test Area'}
        ])

    @patch('apps.feed.client.FeedClient.make_weather_request')
    def test_get_high_elevation_forecast_list_empty(self, mock_weather_request):
        mock_response = create_mock_response(200, [])
        mock_weather_request.return_value = mock_response

        result = self.client.get_high_elevation_forecast_list()
        assert result == []

    @patch('apps.feed.client.FeedClient.make_weather_request')
    def test_get_high_elevation_forecast_list_with_data(self, mock_weather_request):
        forecast_response = create_mock_response(200, {
            'Location': {'Name': {'Latitude': '50N', 'Longitude': '120W'}},
            'ForecastIssuedUtc': '2024-01-01T12:00:00',
            'ForecastGroup': {
                'Forecasts': [
                    {
                        'Period': {'TextForecastName': 'Today'},
                        'TextSummary': 'Sunny',
                        'AbbreviatedForecast': {'IconCode': {'Code': '00'}}
                    }
                ]
            }
        })
        mock_weather_request.side_effect = [self.valid_area_response, forecast_response]

        result = self.client.get_high_elevation_forecast_list()
        assert len(result) == 1
        assert result[0]['code'] == 'ABC'

    @patch('apps.feed.client.FeedClient.make_weather_request')
    def test_get_high_elevation_forecast_list_warnings(self, mock_weather_request):
        forecast_response = create_mock_response(200, {
            'Location': {'Name': {'Latitude': '50N', 'Longitude': '120W'}},
            'ForecastIssuedUtc': '2024-01-01T12:00:00',
            'Warnings': {'Events': [{'Type': 'warning'}]},
            'ForecastGroup': {'Forecasts': []}
        })
        mock_weather_request.side_effect = [self.valid_area_response, forecast_response]

        result = self.client.get_high_elevation_forecast_list()
        assert len(result) == 1
        assert result[0]['warnings'] is not None

    @patch('apps.feed.client.FeedClient.make_weather_request')
    def test_get_high_elevation_forecast_list_warnings_ended(self, mock_weather_request):
        forecast_response = create_mock_response(200, {
            'Location': {'Name': {'Latitude': '50N', 'Longitude': '120W'}},
            'ForecastIssuedUtc': '2024-01-01T12:00:00',
            'Warnings': {'Events': [{'Type': 'ended'}]},
            'ForecastGroup': {'Forecasts': []}
        })
        mock_weather_request.side_effect = [self.valid_area_response, forecast_response]

        result = self.client.get_high_elevation_forecast_list()
        assert len(result) == 1
        assert result[0]['warnings'] is None

    @patch('apps.feed.client.FeedClient.make_weather_request')
    def test_get_high_elevation_forecast_list_204_no_content(self, mock_weather_request):
        forecast_response = MagicMock()
        forecast_response.status_code = 204
        mock_weather_request.side_effect = [self.valid_area_response, forecast_response]

        result = self.client.get_high_elevation_forecast_list()
        assert len(result) == 0

    @patch('apps.feed.client.FeedClient.make_weather_request')
    def test_get_high_elevation_forecast_list_invalid_issued_time(self, mock_weather_request):
        forecast_response = create_mock_response(200, {
            'Location': {'Name': {'Latitude': '50N', 'Longitude': '120W'}},
            'ForecastIssuedUtc': 'invalid-date',
            'ForecastGroup': {'Forecasts': []}
        })
        mock_weather_request.side_effect = [self.valid_area_response, forecast_response]

        result = self.client.get_high_elevation_forecast_list()
        assert len(result) == 1
        assert result[0]['issued_utc'] is None

    @patch('apps.feed.client.FeedClient.make_weather_request')
    def test_get_high_elevation_forecast_list_skips_non_echighelevn(self, mock_weather_request):
        area_response = create_mock_response(200, [
            {'AreaType': 'OTHER', 'AreaCode': 'ABC', 'AreaName': 'Other Area'},
            {'AreaType': 'ECHIGHELEVN', 'AreaCode': 'DEF', 'AreaName': 'High Elev'}
        ])
        forecast_response = create_mock_response(200, {
            'Location': {'Name': {'Latitude': '50N', 'Longitude': '120W'}},
            'ForecastIssuedUtc': '2026-01-01T12:00:00',
            'ForecastGroup': {'Forecasts': []}
        })
        mock_weather_request.side_effect = [area_response, forecast_response]

        result = self.client.get_high_elevation_forecast_list()
        assert len(result) == 1
        assert result[0]['code'] == 'DEF'

    @patch('apps.feed.client.FeedClient.make_weather_request')
    def test_get_high_elevation_forecast_list_request_exception(self, mock_weather_request):
        import requests
        area_response = create_mock_response(200, [
            {'AreaType': 'ECHIGHELEVN', 'AreaCode': 'ABC', 'AreaName': 'Test Area'}
        ])
        mock_weather_request.side_effect = [area_response, requests.RequestException("API Error")]

        result = self.client.get_high_elevation_forecast_list()
        assert result == []

    @patch('apps.feed.client.FeedClient.make_weather_request')
    def test_get_high_elevation_forecast_list_outer_exception(self, mock_weather_request):
        import requests
        mock_weather_request.side_effect = requests.RequestException("Connection Error")

        result = self.client.get_high_elevation_forecast_list()
        assert result == []

    @patch('apps.feed.client.FeedClient.make_weather_request')
    def test_get_high_elevation_forecast_list_valid_issued_date(self, mock_weather_request):
        area_response = create_mock_response(200, [
            {'AreaType': 'ECHIGHELEVN', 'AreaCode': 'ABC', 'AreaName': 'Test Area'}
        ])
        forecast_response = create_mock_response(200, {
            'Location': {'Name': {'Latitude': '50N', 'Longitude': '120W'}},
            'ForecastIssuedUtc': '2024-01-15T10:00:00',
            'ForecastGroup': {'Forecasts': []}
        })
        mock_weather_request.side_effect = [area_response, forecast_response]

        result = self.client.get_high_elevation_forecast_list()
        assert len(result) == 1
        assert result[0].get('issued_utc') is not None

    @patch('apps.feed.client.FeedClient.make_weather_request')
    def test_get_high_elevation_forecast_list_invalid_data(self, mock_weather_request):
        """Test that valid items are returned and errors are logged when some entries have invalid data."""

        # Area list with one valid and one invalid entry
        area_list_response = create_mock_response(200, [
            {'AreaType': 'ECHIGHELEVN', 'AreaCode': 'ABC', 'AreaName': 'Valid Area'},
            {'AreaType': 'ECHIGHELEVN', 'AreaCode': 'XYZ', 'AreaName': 'Invalid Area'},
        ])

        valid_forecast_response = create_mock_response(200, {
            'Location': {'Name': {'Latitude': '50N', 'Longitude': '120W'}},
            'ForecastIssuedUtc': '2024-01-01T12:00:00',
            'ForecastGroup': {
                'Forecasts': [
                    {
                        'Period': {'TextForecastName': 'Today'},
                        'TextSummary': 'Sunny',
                        'AbbreviatedForecast': {'IconCode': {'Code': '00'}}
                    }
                ]
            }
        })

        invalid_forecast_response = create_mock_response(200, {
            'Location': {'Name': {'Latitude': 'INVALID', 'Longitude': 'INVALID'}},
            'ForecastIssuedUtc': '2024-01-01T12:00:00',
            'ForecastGroup': {'Forecasts': []},
        })

        mock_weather_request.side_effect = [area_list_response, valid_forecast_response, invalid_forecast_response]

        with patch('apps.feed.client.logging.exception') as mock_log:
            result = self.client.get_high_elevation_forecast_list()

            # Only valid item is returned
            assert len(result) == 1
            assert result[0]['code'] == 'ABC'

            # Error was logged for the invalid item
            mock_log.assert_called_once()
            assert 'XYZ' in str(mock_log.call_args)


class TestFeedClientCurrentWeather(BaseTest):
    """Test current weather feed methods."""

    def setUp(self):
        super().setUp()
        self.client = FeedClient()

    @patch('apps.feed.client.FeedClient.make_weather_request')
    def test_get_current_weather_list(self, mock_weather_request):
        stations_response = create_mock_response(200, [{'WeatherStationNumber': '123'}])
        forecast_response = create_mock_response(200, {
            'Forecasts': [{'Period': 'Today', 'Text': 'Sunny. High: 20.', 'IconCode': {'Code': '00'}}]
        })
        current_response = create_mock_response(200, {
            'WeatherStation': {
                'WeatherStationName': 'Test Station',
                'Elevation': 100,
                'LocationDescription': 'Test',
                'Longitude': -123.0,
                'Latitude': 49.0
            },
            'Datasets': [{'DataSetName': 'air_temp', 'DisplayName': 'Air Temp', 'Value': '20', 'Unit': 'C'}]
        })
        mock_weather_request.side_effect = [stations_response, forecast_response, current_response]

        result = self.client.get_current_weather_list('test_token')
        assert result is not None

    @patch('apps.feed.client.FeedClient.make_weather_request')
    def test_get_current_weather_list_empty_stations(self, mock_weather_request):
        stations_response = create_mock_response(200, [])
        mock_weather_request.return_value = stations_response

        result = self.client.get_current_weather_list('test_token')
        assert result == []

    @patch('apps.feed.client.FeedClient.make_weather_request')
    def test_get_current_weather_list_stations_error(self, mock_weather_request):
        stations_response = create_mock_response(500, {})
        mock_weather_request.return_value = stations_response

        result = self.client.get_current_weather_list('test_token')
        assert result == []

    @patch('apps.feed.client.FeedClient.make_weather_request')
    def test_get_current_weather_list_with_vms_station(self, mock_weather_request):
        stations_response = create_mock_response(200, [{'WeatherStationNumber': 'VMS001'}])
        forecast_response = create_mock_response(200, {'Forecasts': []})
        current_response = create_mock_response(200, {
            'WeatherStation': {
                'WeatherStationName': 'VMS Station',
                'Elevation': 100,
                'LocationDescription': 'Test',
                'Longitude': -123.0,
                'Latitude': 49.0
            },
            'Datasets': [{'DataSetName': 'air_temp', 'DisplayName': 'Air Temp', 'Value': '20', 'Unit': 'C'}]
        })
        mock_weather_request.side_effect = [stations_response, forecast_response, current_response]

        from apps.feed.serializers import CurrentWeatherSerializer
        result = self.client.get_current_weather_list_feed(CurrentWeatherSerializer, 'test_token')
        assert result == []

    @patch('apps.feed.client.FeedClient.make_weather_request')
    def test_get_current_weather_list_no_datasets(self, mock_weather_request):
        stations_response = create_mock_response(200, [{'WeatherStationNumber': '123'}])
        forecast_response = create_mock_response(200, {'Forecasts': []})
        current_response = create_mock_response(200, {
            'WeatherStation': {
                'WeatherStationName': 'Test Station',
                'Elevation': 100,
                'LocationDescription': 'Test',
                'Longitude': -123.0,
                'Latitude': 49.0
            },
            'Datasets': None
        })
        mock_weather_request.side_effect = [stations_response, forecast_response, current_response]

        from apps.feed.serializers import CurrentWeatherSerializer
        result = self.client.get_current_weather_list_feed(CurrentWeatherSerializer, 'test_token')
        assert result == []

    @patch('apps.feed.client.FeedClient.make_weather_request')
    def test_get_current_weather_list_forecast_error(self, mock_weather_request):
        stations_response = create_mock_response(200, [{'WeatherStationNumber': '123'}])
        forecast_response = create_mock_response(500, {})
        mock_weather_request.side_effect = [stations_response, forecast_response]

        from apps.feed.serializers import CurrentWeatherSerializer
        result = self.client.get_current_weather_list_feed(CurrentWeatherSerializer, 'test_token')
        assert result == []

    @patch('apps.feed.client.FeedClient.make_weather_request')
    def test_get_current_weather_list_general_data_error(self, mock_weather_request):
        stations_response = create_mock_response(200, [{'WeatherStationNumber': '123'}])
        forecast_response = create_mock_response(200, {'Forecasts': []})
        general_response = create_mock_response(500, {})
        mock_weather_request.side_effect = [stations_response, forecast_response, general_response]

        from apps.feed.serializers import CurrentWeatherSerializer
        result = self.client.get_current_weather_list_feed(CurrentWeatherSerializer, 'test_token')
        assert result == []

    @patch('apps.feed.client.FeedClient.make_weather_request')
    def test_get_current_weather_list_with_collection_utc(self, mock_weather_request):
        stations_response = create_mock_response(200, [{'WeatherStationNumber': '123'}])
        forecast_response = create_mock_response(200, {'Forecasts': []})
        current_response = create_mock_response(200, {
            'WeatherStation': {
                'WeatherStationName': 'Test Station',
                'Elevation': 100,
                'LocationDescription': 'Test',
                'Longitude': -123.0,
                'Latitude': 49.0
            },
            'Datasets': [
                {
                    'DataSetName': 'air_temp',
                    'DisplayName': 'Air Temp',
                    'CollectionUtc': '2024-01-01T12:00:00',
                    'Value': '20',
                    'Unit': 'C',
                    'Precedence': 1
                }
            ]
        })
        mock_weather_request.side_effect = [stations_response, forecast_response, current_response]

        from apps.feed.serializers import CurrentWeatherSerializer
        result = self.client.get_current_weather_list_feed(CurrentWeatherSerializer, 'test_token')
        assert len(result) == 1

    @patch('apps.feed.client.FeedClient.make_weather_request')
    def test_get_current_weather_list_collection_utc_parse_error(self, mock_weather_request):
        stations_response = create_mock_response(200, [{'WeatherStationNumber': '123'}])
        forecast_response = create_mock_response(200, {'Forecasts': []})
        current_response = create_mock_response(200, {
            'WeatherStation': {
                'WeatherStationName': 'Test Station',
                'Elevation': 100,
                'LocationDescription': 'Test',
                'Longitude': -123.0,
                'Latitude': 49.0
            },
            'Datasets': [{'DataSetName': 'air_temp', 'CollectionUtc': 'invalid-date', 'Value': '20', 'Unit': 'C'}]
        })
        mock_weather_request.side_effect = [stations_response, forecast_response, current_response]

        from apps.feed.serializers import CurrentWeatherSerializer
        result = self.client.get_current_weather_list_feed(CurrentWeatherSerializer, 'test_token')
        assert len(result) == 0
