from unittest.mock import MagicMock, patch
from urllib.parse import quote

from apps.cms.models import EmergencyAlert, EmergencyAlertDetail
from apps.cms.preview import make_preview_token
from apps.cms.wagtail_hooks import CopyPreviewURLMenuItem
from django.test import TestCase
from rest_framework.test import APIClient
from wagtail.models import Page


class EmergencyAlertPreviewTest(TestCase):

    def setUp(self):
        root = Page.objects.get(depth=1)
        self.alert = root.add_child(instance=EmergencyAlert(
            title='Alert', slug='test-alert', alert='<p>Draft alert</p>', live=False,
        ))
        self.detail = self.alert.add_child(instance=EmergencyAlertDetail(
            title='Detail', slug='test-detail', live=False,
        ))
        self.client = APIClient()

    def render_menu_item(self, page):
        context = {'page': MagicMock(specific=page)}
        with patch.dict('os.environ', {'FRONTEND_BASE_URL': 'https://drivebc.ca/'}):
            return CopyPreviewURLMenuItem(order=100).render_html(context)

    def test_no_copy_preview_url_for_emergency_alert(self):
        assert self.render_menu_item(self.alert) == ''

    def test_copy_preview_url_for_emergency_alert_detail(self):
        html = self.render_menu_item(self.detail)
        token = make_preview_token(self.detail)
        assert ('https://drivebc.ca/emergency-alert-detail/test-detail'
                f'?preview=true&amp;preview_token={quote(token)}') in html

    def test_unpublished_alert_never_returned(self):
        url = '/api/cms/emergency-alert/test-alert/'
        assert self.client.get(url).status_code == 404
        assert self.client.get(url, {'preview': 'true'}).status_code == 404

    def test_alert_preview_returns_live_not_draft(self):
        self.alert.save_revision().publish()
        self.alert.alert = '<p>Draft alert v2</p>'
        self.alert.save_revision()

        response = self.client.get('/api/cms/emergency-alert/test-alert/', {'preview': 'true'})
        assert response.status_code == 200
        assert 'v2' not in response.data['alert']

    def test_unpublished_detail_only_returned_with_preview_token(self):
        url = '/api/cms/emergency-alert-detail/test-detail/'
        assert self.client.get(url).status_code == 404
        assert self.client.get(url, {'preview': 'true'}).status_code == 404

        token = make_preview_token(self.detail)
        response = self.client.get(url, {'preview': 'true', 'preview_token': token})
        assert response.status_code == 200
        assert response.data['slug'] == 'test-detail'

    def test_preview_templates_render(self):
        # moderator email preview links render page templates
        for page in (self.alert, self.detail):
            response = page.serve_preview(MagicMock(), page.default_preview_mode)
            assert response.render().status_code == 200
