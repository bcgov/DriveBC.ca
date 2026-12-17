import base64

from apps.authentication.models import DriveBCUser
from django.test import TestCase
from rest_framework.test import APIClient

USER_ENDPOINTS = [
    '/api/users/routes/',
    '/api/users/webcams/',
    '/api/users/email-subscriptions/',
]


class UserApiAuthenticationTest(TestCase):
    def setUp(self):
        self.user = DriveBCUser.objects.create_user(
            username='admin', email='admin@example.com', password='Str0ng-pass-123')
        self.client = APIClient()

    def test_basic_auth_is_not_accepted(self):
        # Basic auth allowed unlimited password guessing against these endpoints
        credentials = base64.b64encode(b'admin:Str0ng-pass-123').decode()
        self.client.credentials(HTTP_AUTHORIZATION=f'Basic {credentials}')

        for url in USER_ENDPOINTS:
            with self.subTest(url=url):
                assert self.client.get(url).status_code in (401, 403)

    def test_session_auth_is_accepted(self):
        self.client.force_login(self.user)

        for url in USER_ENDPOINTS:
            with self.subTest(url=url):
                assert self.client.get(url).status_code == 200
