from django.contrib.auth import get_user_model
from django.test import TestCase

User = get_user_model()


class LocalAccountRoutesTests(TestCase):
    def test_signup_route_removed(self):
        assert self.client.get('/accounts/signup/').status_code == 404
        assert self.client.post('/accounts/signup/', {
            'email': 'attacker@example.com',
            'password1': 'Str0ng-pass-123',
            'password2': 'Str0ng-pass-123',
        }).status_code == 404
        assert not User.objects.filter(email='attacker@example.com').exists()

    def test_password_reset_route_removed(self):
        assert self.client.get('/accounts/password/reset/').status_code == 404

    def test_password_login_rejected(self):
        User.objects.create_user(
            username='victim', email='victim@example.com', password='Str0ng-pass-123'
        )
        response = self.client.post('/accounts/login/', {
            'login': 'victim@example.com',
            'password': 'Str0ng-pass-123',
        })
        assert response.status_code == 403
        assert '_auth_user_id' not in self.client.session

    def test_social_login_routes_still_available(self):
        assert self.client.get('/accounts/oidc/otp/login/').status_code == 200
        assert self.client.get('/accounts/oidc/idir/login/').status_code == 200
