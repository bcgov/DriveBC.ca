from allauth.account.internal.flows.login import record_authentication
from allauth.socialaccount.models import SocialAccount
from apps.authentication.idir import is_idir_session
from apps.authentication.models import DriveBCUser
from apps.cms.urls import require_idir_auth
from config.admin import DriveBCAdminSite
from django.contrib.auth.models import AnonymousUser
from django.contrib.sessions.middleware import SessionMiddleware
from django.http import HttpResponse
from django.test import RequestFactory, TestCase, override_settings


def claims(identity_provider):
    return {'id_token': {'identity_provider': identity_provider},
            'userinfo': {'identity_provider': identity_provider}}


class IdirSessionTest(TestCase):
    def setUp(self):
        # Username suffix alone no longer grants anything
        self.user = DriveBCUser.objects.create_user(
            username='staff@azureidir', email='staff@example.com', is_staff=True, is_superuser=True)
        SocialAccount.objects.create(user=self.user, provider='idir', uid='idir-uid',
                                     extra_data=claims('azureidir'))
        SocialAccount.objects.create(user=self.user, provider='otp', uid='otp-uid',
                                     extra_data=claims('otp'))

    def request(self, method=None, provider='idir', uid='idir-uid', user=None):
        request = RequestFactory().get('/drivebc-admin/')
        SessionMiddleware(lambda r: None).process_request(request)
        request.user = user or self.user
        if method:
            record_authentication(request, request.user, method, provider=provider, uid=uid)
        return request

    def test_idir_login_passes(self):
        assert is_idir_session(self.request('socialaccount'))

    def test_password_login_fails(self):
        assert not is_idir_session(self.request())
        assert not is_idir_session(self.request('password'))

    def test_otp_login_fails(self):
        assert not is_idir_session(self.request('socialaccount', provider='otp', uid='otp-uid'))

    def test_idir_flow_with_another_identity_provider_fails(self):
        # The idp hint was changed during the idir login, so Keycloak
        # authenticated the user some other way
        SocialAccount.objects.filter(uid='idir-uid').update(extra_data=claims('otp'))
        assert not is_idir_session(self.request('socialaccount'))

    def test_preferred_username_used_without_identity_provider_claim(self):
        account = SocialAccount.objects.get(uid='idir-uid')
        account.extra_data = {'id_token': {'preferred_username': 'abc@azureidir'}}
        account.save()
        assert is_idir_session(self.request('socialaccount'))

        account.extra_data = {'id_token': {'preferred_username': 'abc@otp'}}
        account.save()
        assert not is_idir_session(self.request('socialaccount'))

    def test_anonymous_fails(self):
        assert not is_idir_session(self.request(user=AnonymousUser()))

    @override_settings(FORCE_IDIR_AUTHENTICATION=True)
    def test_admin_requires_idir_session(self):
        site = DriveBCAdminSite()
        assert site.has_permission(self.request('socialaccount'))
        assert not site.has_permission(self.request('password'))

    def test_cms_requires_idir_session(self):
        view = require_idir_auth(lambda request: HttpResponse('ok'))

        assert view(self.request('socialaccount')).content == b'ok'
        assert view(self.request('password')).status_code == 302
