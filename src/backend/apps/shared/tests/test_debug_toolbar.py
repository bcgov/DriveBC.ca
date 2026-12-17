from unittest.mock import patch

from config.settings import django as django_settings
from django.contrib.auth.models import AnonymousUser
from django.test import RequestFactory, SimpleTestCase


class Staff:
    is_staff = True


class Visitor:
    is_staff = False


class DebugToolbarCallbackTest(SimpleTestCase):
    def request(self, user):
        request = RequestFactory().get('/')
        request.user = user
        return request

    def test_only_staff_see_the_toolbar_when_enabled(self):
        with patch.object(django_settings, 'SHOW_DEBUG_TOOLBAR', True):
            assert django_settings.show_debug_toolbar(self.request(Staff()))
            assert not django_settings.show_debug_toolbar(self.request(Visitor()))
            assert not django_settings.show_debug_toolbar(self.request(AnonymousUser()))
            assert not django_settings.show_debug_toolbar(RequestFactory().get('/'))

    def test_hidden_when_disabled(self):
        with patch.object(django_settings, 'SHOW_DEBUG_TOOLBAR', False):
            assert not django_settings.show_debug_toolbar(self.request(Staff()))

    def test_history_panel_not_available(self):
        assert 'debug_toolbar.panels.history.HistoryPanel' not in django_settings.DEBUG_TOOLBAR_PANELS
